"""CLI-based AgentProviders: Antigravity (agy), Codex, Claude Code, and generic shell CLI."""
from __future__ import annotations
import json
import shlex
import shutil
import subprocess
from typing import Callable, Sequence

from ..types import ProviderResult
from .base import AgentProvider, ProviderError, ThreadStore


def _format_prompt(messages: Sequence[dict[str, str]], system_prompt: str) -> str:
    parts: list[str] = []
    if system_prompt.strip():
        parts.append(f'[system]\n{system_prompt.strip()}')
    for msg in messages:
        role = str(msg.get('role') or 'user').strip()
        content = str(msg.get('content') or '').strip()
        if content:
            parts.append(f'[{role}]\n{content}')
    return '\n\n'.join(parts)


def _extract_json_payload(stdout: str) -> tuple[str, str]:
    """Extract (reply_text, session_id) from JSON or JSONL CLI output."""
    text = (stdout or '').strip()
    if not text:
        return '', ''
    # Try whole document JSON first, then line-by-line JSON objects (reverse order).
    candidates = [text] + [line.strip() for line in reversed(text.splitlines()) if line.strip()]
    session_id = ''
    for cand in candidates:
        if not cand.startswith('{'):
            continue
        try:
            obj = json.loads(cand)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        for sid_key in ('session_id', 'conversation_id', 'thread_id', 'sessionId', 'threadId'):
            if obj.get(sid_key):
                session_id = str(obj[sid_key]).strip()
                break
        for txt_key in ('result', 'response', 'text', 'content', 'output', 'message'):
            val = obj.get(txt_key)
            if isinstance(val, str) and val.strip():
                return val.strip(), session_id
            if isinstance(val, dict) and isinstance(val.get('content'), str):
                return val['content'].strip(), session_id
    return text, session_id


class BaseCLIProvider(AgentProvider):
    """Shared subprocess runner with per-chat thread persistence."""

    default_binary: str = ''

    def __init__(
        self,
        *,
        binary: str = '',
        model: str = '',
        effort: str = '',
        timeout_seconds: float = 120.0,
        cwd: str = '',
        threads: ThreadStore | None = None,
        runner: Callable[..., subprocess.CompletedProcess] | None = None,
        extra_args: Sequence[str] = (),
    ):
        self.binary = (binary or self.default_binary).strip()
        self.model = str(model or '').strip()
        self.effort = str(effort or '').strip()
        self.timeout_seconds = float(timeout_seconds or 120.0)
        self.cwd = str(cwd or '').strip()
        self.threads = threads or ThreadStore()
        self._runner = runner or subprocess.run
        self.extra_args = list(extra_args)

    def _build_command(self, prompt: str, thread_id: str, json_mode: bool) -> list[str]:
        raise NotImplementedError

    def _resolve_binary(self) -> str:
        resolved = shutil.which(self.binary)
        return resolved or self.binary

    def complete(
        self,
        messages: Sequence[dict[str, str]],
        *,
        chat_id: str = 'default',
        system_prompt: str = '',
        json_mode: bool = False,
    ) -> ProviderResult:
        if not self.binary:
            raise ProviderError(f'{self.name}: CLI binary path is not configured')
        prompt = _format_prompt(messages, system_prompt)
        thread_id = self.threads.get(chat_id)
        cmd = self._build_command(prompt, thread_id, json_mode)
        try:
            proc = self._runner(
                cmd,
                cwd=self.cwd or None,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
            )
        except OSError as exc:
            raise ProviderError(f'{self.name}: failed to launch CLI {self.binary!r}: {exc}') from None
        except subprocess.TimeoutExpired:
            raise ProviderError(f'{self.name}: CLI timed out after {self.timeout_seconds}s') from None
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or '').strip()[:240]
            raise ProviderError(f'{self.name}: CLI exited with {proc.returncode}: {err}')
        text, new_tid = _extract_json_payload(proc.stdout)
        if not text:
            raise ProviderError(f'{self.name}: CLI returned empty output')
        if new_tid:
            self.threads.set(chat_id, new_tid)
        return ProviderResult(text=text, speak=True, thread_id=new_tid or thread_id)


class AntigravityProvider(BaseCLIProvider):
    """Provider wrapping the Antigravity (`agy`) headless CLI."""

    name = 'agy'
    default_binary = 'agy'

    def _build_command(self, prompt: str, thread_id: str, json_mode: bool) -> list[str]:
        cmd = [self._resolve_binary()]
        if thread_id:
            cmd.extend(['--conversation', thread_id])
        if self.model:
            cmd.extend(['--model', self.model])
        if self.effort:
            cmd.extend(['--effort', self.effort])
        cmd.extend(['--disable-slash-commands', '--output-format', 'json' if json_mode or True else 'text'])
        cmd.extend(self.extra_args)
        cmd.append(f'-p={prompt}')
        return cmd


class CodexProvider(BaseCLIProvider):
    """Provider wrapping the OpenAI Codex (`codex`) CLI."""

    name = 'codex'
    default_binary = 'codex'

    def _build_command(self, prompt: str, thread_id: str, json_mode: bool) -> list[str]:
        del json_mode
        cmd = [self._resolve_binary(), 'exec']
        if self.model:
            cmd.extend(['-m', self.model])
        if thread_id:
            cmd.extend(['resume', thread_id])
        cmd.append('--json')
        cmd.extend(self.extra_args)
        cmd.append(prompt)
        return cmd


class ClaudeCodeProvider(BaseCLIProvider):
    """Provider wrapping Anthropic Claude Code (`claude`) CLI."""

    name = 'claude'
    default_binary = 'claude'

    def _build_command(self, prompt: str, thread_id: str, json_mode: bool) -> list[str]:
        del json_mode
        cmd = [self._resolve_binary(), '-p', prompt, '--output-format', 'json']
        if self.model:
            cmd.extend(['--model', self.model])
        if thread_id:
            cmd.extend(['--resume', thread_id])
        cmd.extend(self.extra_args)
        return cmd


class GenericCLIProvider(BaseCLIProvider):
    """Custom shell template provider using `{prompt}` and `{session_id}` placeholders."""

    name = 'cli'

    def __init__(self, template: str, **kwargs):
        self.template = str(template or '').strip()
        if not self.template:
            raise ValueError('GenericCLIProvider requires a non-empty command template')
        tokens = shlex.split(self.template)
        kwargs.setdefault('binary', tokens[0])
        super().__init__(**kwargs)
        self._tokens = tokens

    def _build_command(self, prompt: str, thread_id: str, json_mode: bool) -> list[str]:
        del json_mode
        built = []
        for tok in self._tokens:
            replaced = tok.replace('{prompt}', prompt).replace('{session_id}', thread_id)
            if replaced:
                built.append(replaced)
        return built
