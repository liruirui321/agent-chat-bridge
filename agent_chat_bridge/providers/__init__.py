"""Provider factory and exports."""
from __future__ import annotations
from pathlib import Path
from typing import Any

from .base import AgentProvider, ProviderError, ThreadStore
from .cli_providers import AntigravityProvider, ClaudeCodeProvider, CodexProvider, GenericCLIProvider
from .mock import MockProvider
from .openai_compat import OpenAICompatProvider

__all__ = [
    'AgentProvider',
    'AntigravityProvider',
    'ClaudeCodeProvider',
    'CodexProvider',
    'GenericCLIProvider',
    'MockProvider',
    'OpenAICompatProvider',
    'ProviderError',
    'ThreadStore',
    'create_provider',
]


def create_provider(cfg: dict[str, Any], *, state_dir: Path | None = None) -> AgentProvider:
    """Instantiate an AgentProvider from config['provider']."""
    kind = str((cfg or {}).get('type') or 'mock').strip().lower()
    threads_raw = str((cfg or {}).get('threads_file') or '').strip()
    if threads_raw:
        tpath = Path(threads_raw).expanduser()
        if not tpath.is_absolute() and state_dir is not None:
            tpath = state_dir.parent / tpath if str(tpath).startswith('./state/') else (state_dir / tpath.name)
    elif state_dir is not None:
        tpath = state_dir / 'threads.json'
    else:
        tpath = None
    threads = ThreadStore(tpath)

    common = {
        'binary': str((cfg or {}).get('binary') or ''),
        'model': str((cfg or {}).get('model') or ''),
        'effort': str((cfg or {}).get('effort') or ''),
        'timeout_seconds': float((cfg or {}).get('timeout_seconds') or 120.0),
        'cwd': str((cfg or {}).get('cwd') or ''),
        'threads': threads,
        'extra_args': list((cfg or {}).get('extra_args') or ()),
    }

    if kind == 'agy' or kind == 'antigravity':
        return AntigravityProvider(**common)
    if kind == 'codex':
        return CodexProvider(**common)
    if kind == 'claude' or kind == 'claude_code':
        return ClaudeCodeProvider(**common)
    if kind == 'cli':
        return GenericCLIProvider(template=str((cfg or {}).get('template') or ''), **common)
    if kind == 'openai_compat' or kind == 'openai':
        return OpenAICompatProvider(
            base_url=str((cfg or {}).get('base_url') or 'https://api.openai.com/v1'),
            model=str((cfg or {}).get('model') or 'gpt-4o-mini'),
            api_key=str((cfg or {}).get('api_key') or ''),
            api_key_env=str((cfg or {}).get('api_key_env') or 'OPENAI_API_KEY'),
            timeout_seconds=float((cfg or {}).get('timeout_seconds') or 60.0),
            temperature=float((cfg or {}).get('temperature', 0.7)),
        )
    if kind == 'mock':
        return MockProvider()
    raise ProviderError(f'Unsupported provider type: {kind!r}')
