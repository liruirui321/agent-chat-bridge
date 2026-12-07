"""Built-in offline MockProvider for 30-second quickstart demos and unit tests."""
from __future__ import annotations
import json
from typing import Sequence

from ..types import ProviderResult
from .base import AgentProvider


class MockProvider(AgentProvider):
    """Deterministic demo provider supporting quickstart chat and Tier-2 directive demos."""

    name = 'mock'

    def complete(
        self,
        messages: Sequence[dict[str, str]],
        *,
        chat_id: str = 'default',
        system_prompt: str = '',
        json_mode: bool = False,
    ) -> ProviderResult:
        del chat_id, system_prompt
        last_user = ''
        for m in reversed(messages):
            if str(m.get('role') or 'user') == 'user':
                last_user = str(m.get('content') or '').strip()
                break

        reply = self._draft_reply(last_user)
        if json_mode:
            payload = json.dumps({'speak': True, 'text': reply}, ensure_ascii=False)
            return ProviderResult(text=payload, speak=True, thread_id='mock')
        return ProviderResult(text=reply, speak=True, thread_id='mock')

    @staticmethod
    def _draft_reply(text: str) -> str:
        low = text.lower()
        if '测试插件' in text or 'demo echo' in low:
            return f'正在演示二级插件指令解析：\n[[ECHO:{text}]]'
        return f'收到：{text}（当前运行在 mock 演示后端，可在 config.json 中切换为 agy / codex / claude / openai_compat）。'
