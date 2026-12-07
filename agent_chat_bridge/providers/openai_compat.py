"""Zero-dependency OpenAI-compatible HTTP chat completions provider."""
from __future__ import annotations
import json
import os
from typing import Callable, Sequence
import urllib.error
import urllib.request

from ..types import ProviderResult
from .base import AgentProvider, ProviderError


class OpenAICompatProvider(AgentProvider):
    """Calls any `/v1/chat/completions` compatible endpoint (OpenAI, DeepSeek, Ollama, vLLM)."""

    name = 'openai_compat'

    def __init__(
        self,
        *,
        base_url: str = 'https://api.openai.com/v1',
        model: str = 'gpt-4o-mini',
        api_key: str = '',
        api_key_env: str = 'OPENAI_API_KEY',
        timeout_seconds: float = 60.0,
        temperature: float = 0.7,
        urlopen: Callable[..., object] | None = None,
    ):
        self.base_url = str(base_url or 'https://api.openai.com/v1').rstrip('/')
        self.model = str(model or 'gpt-4o-mini').strip()
        self.api_key = str(api_key or (os.environ.get(api_key_env) if api_key_env else '') or '').strip()
        self.timeout_seconds = float(timeout_seconds or 60.0)
        self.temperature = float(temperature)
        self._urlopen = urlopen or urllib.request.urlopen

    def _redact(self, text: str) -> str:
        msg = str(text or '')
        if self.api_key:
            msg = msg.replace(self.api_key, '***')
        return msg

    def complete(
        self,
        messages: Sequence[dict[str, str]],
        *,
        chat_id: str = 'default',
        system_prompt: str = '',
        json_mode: bool = False,
    ) -> ProviderResult:
        payload_msgs = []
        if system_prompt.strip():
            payload_msgs.append({'role': 'system', 'content': system_prompt.strip()})
        for m in messages:
            role = str(m.get('role') or 'user').strip()
            content = str(m.get('content') or '').strip()
            if content:
                payload_msgs.append({'role': role, 'content': content})

        body: dict[str, object] = {
            'model': self.model,
            'messages': payload_msgs,
            'temperature': self.temperature,
        }
        if json_mode:
            body['response_format'] = {'type': 'json_object'}

        headers = {
            'Content-Type': 'application/json',
            'User-Agent': 'agent-chat-bridge/0.1',
        }
        if self.api_key:
            headers['Authorization'] = f'Bearer {self.api_key}'

        url = f'{self.base_url}/chat/completions'
        req = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
            headers=headers,
            method='POST',
        )
        try:
            with self._urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode('utf-8', errors='replace')
        except urllib.error.HTTPError as exc:
            raise ProviderError(f'openai_compat HTTP {exc.code}: {self._redact(exc.reason)}') from None
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise ProviderError(f'openai_compat network error: {self._redact(exc)}') from None

        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise ProviderError(f'openai_compat invalid JSON: {exc}') from None
        choices = parsed.get('choices') or []
        if not choices or not isinstance(choices[0], dict):
            raise ProviderError('openai_compat response missing choices')
        msg = choices[0].get('message') or {}
        content = str(msg.get('content') or '').strip()
        if not content:
            raise ProviderError('openai_compat returned empty content')
        return ProviderResult(text=content, speak=True, thread_id=chat_id, raw=parsed)
