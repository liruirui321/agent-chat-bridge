from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import types
import unittest

from agent_chat_bridge.config import BridgeConfig, ConfigError, load_private_json
from agent_chat_bridge.core.router import ChatBridgeEngine
from agent_chat_bridge.plugins import ChatPlugin, PluginRegistry, create_plugins
from agent_chat_bridge.providers.base import AgentProvider, ProviderError
from agent_chat_bridge.types import IncomingMessage, ProviderResult


class _StubProvider(AgentProvider):
    name = 'stub'

    def __init__(self, reply_text='{"speak": true, "text": "收到 **普通** 回复"}'):
        self.reply_text = reply_text
        self.calls = []

    def complete(self, messages, *, chat_id='default', system_prompt='', json_mode=False):
        self.calls.append({'chat_id': chat_id, 'system': system_prompt, 'json_mode': json_mode, 'messages': list(messages)})
        return ProviderResult(text=self.reply_text, speak=True, thread_id=chat_id)


class _DummyExternalPlugin(ChatPlugin):
    name = 'dummy_ext'

    def __init__(self, tag: str = 'OK'):
        self.tag = tag

    def try_handle(self, msg: IncomingMessage, bot_name: str = 'BridgeBot') -> str | None:
        del bot_name
        if msg.text.strip() == 'ext':
            return f'ext:{self.tag}'
        return None

    def system_prompt(self) -> str:
        return '[DUMMY_EXT] emit [[EXT]]'

    def resolve_directive(self, reply_text: str) -> str:
        return reply_text.replace('[[EXT]]', f'ext:{self.tag}')


class RouterAndPolicyTests(unittest.TestCase):
    def test_private_json_enforces_0600_and_non_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'secret.json'
            p.write_text('{"k": "v"}', encoding='utf-8')
            os.chmod(p, 0o644)
            with self.assertRaises(ConfigError):
                load_private_json(p, required_keys=('k',))
            os.chmod(p, 0o600)
            self.assertEqual(load_private_json(p, required_keys=('k',))['k'], 'v')
            sym = Path(td) / 'sym.json'
            os.symlink(p, sym)
            with self.assertRaises(ConfigError):
                load_private_json(sym)

    def test_mention_only_blocks_unmentioned_before_tier1_and_allows_mentioned(self):
        cfg = BridgeConfig.from_dict({
            'bot_name': 'BridgeBot',
            'provider': {'type': 'mock'},
            'chats': {
                'quiet_group': {
                    'enabled': True,
                    'mode': 'mention_only',
                    'enabled_plugins': ['echo'],
                },
                'off_group': {
                    'enabled': False,
                    'mode': 'reply_all',
                    'enabled_plugins': ['echo'],
                },
            },
        })
        stub = _StubProvider('ok')
        engine = ChatBridgeEngine(cfg, provider=stub)

        # Disabled chat is always quiet
        out_off = engine.handle_message(IncomingMessage(chat_id='off_group', sender_id='u1', text='echo hello', is_group=True, mentioned=True))
        self.assertFalse(out_off.speak)
        self.assertEqual(out_off.blocked_reason, 'chat_disabled')

        # Unmentioned Tier-1 command inside mention_only must stay quiet
        out_un = engine.handle_message(IncomingMessage(chat_id='quiet_group', sender_id='u1', text='echo hello', is_group=True, mentioned=False))
        self.assertFalse(out_un.speak)
        self.assertEqual(out_un.blocked_reason, 'mention_only')
        self.assertEqual(len(stub.calls), 0)

        # Mentioned Tier-1 fast-path executes without invoking provider
        out_t1 = engine.handle_message(IncomingMessage(chat_id='quiet_group', sender_id='u1', text='@BridgeBot ping world', is_group=True, mentioned=True))
        self.assertTrue(out_t1.speak)
        self.assertEqual(out_t1.route, 'tier1_plugin')
        self.assertEqual(out_t1.text, '[echo] world')
        self.assertEqual(len(stub.calls), 0)

        # Mentioned normal chat passes to Tier 2
        out_ok = engine.handle_message(IncomingMessage(chat_id='quiet_group', sender_id='u1', text='@BridgeBot 你好', is_group=True, mentioned=False))
        self.assertTrue(out_ok.speak)
        self.assertEqual(out_ok.text, 'ok')

    def test_tier2_echo_directive_and_dynamic_plugin_modules(self):
        mod_name = '_acb_test_dynamic_plugin_mod'
        mod = types.ModuleType(mod_name)

        def register_plugins(registry: PluginRegistry, cfg: dict | None = None):
            tag = str(((cfg or {}).get('dummy_ext') or {}).get('tag') or 'V1')
            registry.register(_DummyExternalPlugin(tag=tag))
            return registry

        mod.register_plugins = register_plugins
        sys.modules[mod_name] = mod
        self.addCleanup(sys.modules.pop, mod_name, None)

        reg = create_plugins({
            'plugin_modules': [mod_name],
            'echo': {'enabled': True},
            'dummy_ext': {'tag': 'DYN'},
        })
        self.assertEqual(reg.all_names, ['echo', 'dummy_ext'])

        cfg = BridgeConfig.from_dict({
            'chats': {'default': {'enabled': True, 'mode': 'reply_all', 'enabled_plugins': ['echo', 'dummy_ext']}},
        })
        engine = ChatBridgeEngine(cfg, provider=_StubProvider('结果：\n[[ECHO:hi]] & [[EXT]]'), plugins=reg)
        res = engine.handle_message(IncomingMessage(chat_id='default', sender_id='u1', text='你好'))
        self.assertEqual(res.text, '结果：\n[echo] hi & ext:DYN')

    def test_selective_json_mode_and_plain_text_sanitization(self):
        cfg = BridgeConfig.from_dict({
            'bot_name': 'BridgeBot',
            'chats': {
                'sel': {'enabled': True, 'mode': 'selective', 'plain_text': True, 'enabled_plugins': []},
            },
        })
        stub = _StubProvider('{"speak": false, "text": ""}')
        engine = ChatBridgeEngine(cfg, provider=stub)
        res = engine.handle_message(IncomingMessage(chat_id='sel', sender_id='u1', text='大家聊得真开心', is_group=True))
        self.assertFalse(res.speak)
        self.assertEqual(res.route, 'quiet')

        stub2 = _StubProvider('{"speak": true, "text": "**加粗** 与 `代码`"}')
        engine2 = ChatBridgeEngine(cfg, provider=stub2)
        res2 = engine2.handle_message(IncomingMessage(chat_id='sel', sender_id='u1', text='在吗？', is_group=True))
        self.assertTrue(res2.speak)
        self.assertEqual(res2.text, '加粗 与 代码')

    def test_provider_failure_trips_circuit_breaker(self):
        class _FailProvider(AgentProvider):
            name = 'fail'

            def complete(self, *_args, **_kwargs):
                raise ProviderError('boom')

        with tempfile.TemporaryDirectory() as td:
            cfg = BridgeConfig.from_dict({
                'state_dir': td,
                'humanize': {'enabled': True, 'min_gap': 0, 'circuit_threshold': 2},
                'chats': {'default': {'enabled': True, 'mode': 'reply_all', 'enabled_plugins': []}},
            })
            engine = ChatBridgeEngine(cfg, provider=_FailProvider())
            r1 = engine.handle_message(IncomingMessage(chat_id='default', sender_id='u1', text='hi'))
            self.assertEqual(r1.route, 'provider_error')
            self.assertFalse(engine.circuit_breaker.is_tripped())
            engine.handle_message(IncomingMessage(chat_id='default', sender_id='u1', text='hi'))
            self.assertTrue(engine.circuit_breaker.is_tripped())
