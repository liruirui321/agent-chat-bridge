"""Drop-in adapter connecting RSI-Agent (or any custom IM worker) with agent-chat-bridge."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Sequence

from ..plugins import PluginRegistry, create_plugins
from ..plugins.base import ChatPlugin
from ..types import IncomingMessage


class RSIBridgeAdapter:
    """In-process plugin & prompt facade for external WeChat/IM reply loops."""

    DEFAULT_PLUGINS: tuple[str, ...] | None = None

    def __init__(
        self,
        *,
        bot_name: str = 'BridgeBot',
        plugins: PluginRegistry | None = None,
        plugin_config: dict[str, Any] | None = None,
        plugin_modules: Sequence[str] = (),
        extra_plugins: Sequence[ChatPlugin] = (),
    ):
        self.bot_name = str(bot_name or 'BridgeBot').strip()
        if plugins is not None:
            self.plugins = plugins
        else:
            self.plugins = create_plugins(plugin_config, plugin_modules=plugin_modules)
        for plugin in extra_plugins:
            self.plugins.register(plugin)

    @classmethod
    def from_env(
        cls,
        *,
        bot_name: str = 'BridgeBot',
        plugin_config: dict[str, Any] | None = None,
        plugin_modules: Sequence[str] = (),
        extra_plugins: Sequence[ChatPlugin] = (),
    ) -> 'RSIBridgeAdapter':
        """Create an adapter configured from `plugin_config`, `plugin_modules`, and `ACB_PLUGIN_MODULES`."""
        return cls(
            bot_name=bot_name,
            plugin_config=plugin_config,
            plugin_modules=plugin_modules,
            extra_plugins=extra_plugins,
        )

    def _selected_plugins(self, enabled_plugins: Sequence[str] | None) -> list[ChatPlugin]:
        names = tuple(enabled_plugins) if enabled_plugins is not None else tuple(self.plugins.all_names)
        return self.plugins.for_names(names)

    def try_handle_tier1(
        self,
        text: str,
        *,
        chat_id: str = 'default',
        sender_id: str = 'user',
        quote_text: str = '',
        enabled_plugins: Sequence[str] | None = DEFAULT_PLUGINS,
        is_group: bool = False,
        mentioned: bool = False,
    ) -> str | None:
        """Run enabled plugins' Tier-1 fast-path commands in order."""
        msg = IncomingMessage(
            chat_id=chat_id,
            sender_id=sender_id,
            text=text or '',
            quote_text=quote_text or '',
            is_group=is_group,
            mentioned=mentioned,
        )
        for plugin in self._selected_plugins(enabled_plugins):
            reply = plugin.try_handle(msg, bot_name=self.bot_name)
            if reply:
                return reply
        return None

    def build_system_prompt(self, enabled_plugins: Sequence[str] | None = DEFAULT_PLUGINS) -> str:
        """Join enabled plugins' Tier-2 system prompt instructions cleanly."""
        blocks = []
        for plugin in self._selected_plugins(enabled_plugins):
            block = plugin.system_prompt().strip()
            if block:
                blocks.append(block)
        return '\n\n'.join(blocks)

    def resolve_directives(
        self,
        reply_text: str,
        *,
        enabled_plugins: Sequence[str] | None = DEFAULT_PLUGINS,
    ) -> str:
        """Execute any Tier-2 directive tags in `reply_text` across enabled plugins."""
        if not isinstance(reply_text, str) or not reply_text:
            return ''
        out = reply_text
        for plugin in self._selected_plugins(enabled_plugins):
            out = plugin.resolve_directive(out)
        return out


class HTTPBridgeClient:
    """Lightweight stdlib client for out-of-process `agent-chat-bridge serve` sidecars."""

    def __init__(
        self,
        base_url: str = 'http://127.0.0.1:8787',
        *,
        bearer_token: str = '',
        timeout_seconds: float = 30.0,
        urlopen=None,
    ):
        self.base_url = str(base_url or 'http://127.0.0.1:8787').rstrip('/')
        self.bearer_token = str(bearer_token or '').strip()
        self.timeout_seconds = float(timeout_seconds or 30.0)
        self._urlopen = urlopen or urllib.request.urlopen

    def _headers(self) -> dict[str, str]:
        hdrs = {'Content-Type': 'application/json', 'User-Agent': 'agent-chat-bridge-client/0.1'}
        if self.bearer_token:
            hdrs['Authorization'] = f'Bearer {self.bearer_token}'
        return hdrs

    def health(self) -> dict:
        req = urllib.request.Request(f'{self.base_url}/health', headers=self._headers(), method='GET')
        with self._urlopen(req, timeout=self.timeout_seconds) as resp:
            return json.loads(resp.read().decode('utf-8'))

    def send_message(
        self,
        *,
        chat_id: str,
        text: str,
        sender_id: str = 'user',
        sender_name: str = '',
        is_group: bool = False,
        mentioned: bool = False,
        quote_text: str = '',
        history: list[dict[str, str]] | None = None,
    ) -> dict:
        payload = {
            'chat_id': chat_id,
            'sender_id': sender_id,
            'sender_name': sender_name,
            'text': text,
            'is_group': is_group,
            'mentioned': mentioned,
            'quote_text': quote_text,
            'history': list(history or ()),
        }
        req = urllib.request.Request(
            f'{self.base_url}/v1/message',
            data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            headers=self._headers(),
            method='POST',
        )
        try:
            with self._urlopen(req, timeout=self.timeout_seconds) as resp:
                return json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode('utf-8', errors='replace') if exc.fp else ''
            raise RuntimeError(f'HTTPBridgeClient HTTP {exc.code}: {body[:160]}') from None
