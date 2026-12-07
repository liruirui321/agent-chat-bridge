"""Abstract AgentProvider interface and persistent per-chat thread store."""
from __future__ import annotations
from abc import ABC, abstractmethod
import json
import os
from pathlib import Path
import threading
from typing import Sequence

from ..types import ProviderResult


class ProviderError(RuntimeError):
    """Raised when an AgentProvider backend fails or returns malformed output."""


class ThreadStore:
    """Thread-safe JSON mapping of chat_id -> provider session/thread ID."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._map: dict[str, str] = {}
        if self.path and self.path.exists() and not self.path.is_symlink():
            try:
                loaded = json.loads(self.path.read_text(encoding='utf-8'))
                if isinstance(loaded, dict):
                    self._map = {str(k): str(v) for k, v in loaded.items() if str(v).strip()}
            except (OSError, ValueError):
                self._map = {}

    def get(self, chat_id: str) -> str:
        with self._lock:
            return self._map.get(chat_id, '')

    def set(self, chat_id: str, thread_id: str) -> None:
        tid = str(thread_id or '').strip()
        if not tid:
            return
        with self._lock:
            self._map[chat_id] = tid
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(self.path.suffix + '.tmp')
                raw = json.dumps(self._map, ensure_ascii=False, indent=2).encode('utf-8')
                fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(raw)
                os.replace(tmp, self.path)


class AgentProvider(ABC):
    """Pluggable LLM / Coding Agent backend."""

    name: str = 'base'

    @abstractmethod
    def complete(
        self,
        messages: Sequence[dict[str, str]],
        *,
        chat_id: str = 'default',
        system_prompt: str = '',
        json_mode: bool = False,
    ) -> ProviderResult:
        """Execute one chat turn and return a normalized ProviderResult."""
