"""Minimal built-in echo/ping demonstration plugin for two-tier routing."""
from __future__ import annotations
import re

from ..types import IncomingMessage
from .base import ChatPlugin, strip_bot_mention

_TIER1_RE = re.compile(r'^(?:echo|ping)\s+(.+)$', re.IGNORECASE)
_DIRECTIVE_RE = re.compile(
    r'[\[\［]{2}\s*ECHO\s*[:：]\s*([^\]\］\n]+?)\s*[\]\］]{2}',
    re.IGNORECASE,
)

ECHO_SYSTEM_PROMPT = (
    '[ECHO 插件示例（已开启）]\n'
    '仅当用户明确要求演示或测试插件指令时，在回复末尾另起一行输出 [[ECHO:简短文本]]，外层会将其替换为插件解析结果。'
)


class EchoPlugin(ChatPlugin):
    """Lightweight reference ChatPlugin supporting Tier-1 commands and Tier-2 directives."""

    name = 'echo'

    def try_handle(self, msg: IncomingMessage, bot_name: str = 'BridgeBot') -> str | None:
        body = strip_bot_mention(msg.text or '', bot_name)
        match = _TIER1_RE.match(body)
        if not match:
            return None
        payload = match.group(1).strip()
        if not payload:
            return None
        return f'[echo] {payload}'

    def system_prompt(self) -> str:
        return ECHO_SYSTEM_PROMPT

    def resolve_directive(self, reply_text: str) -> str:
        if not isinstance(reply_text, str) or ('[[' not in reply_text and '［［' not in reply_text):
            return reply_text
        return _DIRECTIVE_RE.sub(lambda m: f'[echo] {m.group(1).strip()}', reply_text)
