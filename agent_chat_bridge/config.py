"""Configuration and strict 0600 private credential loading."""
from __future__ import annotations
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import stat
from typing import Any

from .types import ChatPolicy


class ConfigError(RuntimeError):
    """Raised when configuration or private credentials fail validation."""


def load_json_file(path: str | Path) -> dict[str, Any]:
    """Load a regular JSON object from disk."""
    cfg_path = Path(path).expanduser()
    if cfg_path.is_symlink():
        raise ConfigError(f'Symlink configuration refused: {cfg_path}')
    try:
        st = cfg_path.stat()
    except OSError as exc:
        raise ConfigError(f'Cannot stat configuration {cfg_path}: {exc}') from None
    if not stat.S_ISREG(st.st_mode):
        raise ConfigError(f'Regular file required: {cfg_path}')
    try:
        data = json.loads(cfg_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ConfigError(f'Invalid JSON in {cfg_path}: {exc}') from None
    if not isinstance(data, dict):
        raise ConfigError(f'Configuration must be a JSON object: {cfg_path}')
    return data


def load_private_json(
    path: str | Path | None = None,
    *,
    env_var: str = '',
    required_keys: tuple[str, ...] = (),
    enforce_private_perms: bool = True,
) -> dict[str, Any]:
    """Load a secret-bearing JSON config, enforcing non-symlink regular 0600 files on POSIX."""
    explicit = path or (os.environ.get(env_var) if env_var else '')
    if not explicit:
        raise ConfigError(f'No config path provided (env {env_var or "N/A"})')
    cfg_path = Path(explicit).expanduser()
    if cfg_path.is_symlink():
        raise ConfigError(f'Symlink secret file refused: {cfg_path}')
    try:
        st = cfg_path.stat()
    except OSError as exc:
        raise ConfigError(f'Cannot read private config {cfg_path}: {exc}') from None
    if not stat.S_ISREG(st.st_mode):
        raise ConfigError(f'Regular file required for secret config: {cfg_path}')
    if enforce_private_perms and os.name == 'posix' and (st.st_mode & 0o077):
        raise ConfigError(f'Private 0600 permissions required for {cfg_path}')
    data = load_json_file(cfg_path)
    for key in required_keys:
        if not str(data.get(key) or '').strip():
            raise ConfigError(f'Missing required field {key!r} in {cfg_path}')
    return data


def _resolve_persona(chat_cfg: dict[str, Any], base_dir: Path) -> str:
    inline = str(chat_cfg.get('persona') or '').strip()
    persona_file = str(chat_cfg.get('persona_file') or '').strip()
    if persona_file:
        p = Path(persona_file).expanduser()
        if not p.is_absolute():
            p = base_dir / p
        if p.is_file() and not p.is_symlink():
            file_text = p.read_text(encoding='utf-8').strip()
            return f'{inline}\n{file_text}'.strip() if inline else file_text
    return inline


@dataclass
class BridgeConfig:
    """Top-level bridge configuration."""

    bot_name: str = 'BridgeBot'
    state_dir: Path = Path('./state')
    provider: dict[str, Any] = field(default_factory=lambda: {'type': 'mock'})
    humanize: dict[str, Any] = field(default_factory=dict)
    plugins: dict[str, Any] = field(default_factory=dict)
    chats: dict[str, ChatPolicy] = field(default_factory=dict)
    http_bridge: dict[str, Any] = field(default_factory=lambda: {'host': '127.0.0.1', 'port': 8787})
    rsi_worker: dict[str, Any] = field(
        default_factory=lambda: {
            'host': '127.0.0.1',
            'port': 18765,
            'token_file': '',
            'token_env': 'RSI_WORKER_TOKEN',
        }
    )

    @classmethod
    def from_file(cls, path: str | Path) -> 'BridgeConfig':
        cfg_path = Path(path).expanduser().resolve()
        raw = load_json_file(cfg_path)
        return cls.from_dict(raw, base_dir=cfg_path.parent)

    @classmethod
    def from_dict(cls, raw: dict[str, Any], *, base_dir: Path | None = None) -> 'BridgeConfig':
        root = base_dir or Path.cwd()
        state_raw = Path(str(raw.get('state_dir') or './state')).expanduser()
        state_dir = state_raw if state_raw.is_absolute() else (root / state_raw)
        chats: dict[str, ChatPolicy] = {}
        for chat_id, item in (raw.get('chats') or {}).items():
            if not isinstance(item, dict):
                continue
            mode = str(item.get('mode') or 'selective').strip().lower()
            if mode not in ('reply_all', 'selective', 'mention_only'):
                raise ConfigError(f'Unsupported chat mode {mode!r} for chat {chat_id!r}')
            plugins = tuple(str(p).strip() for p in (item.get('enabled_plugins') or []) if str(p).strip())
            chats[str(chat_id)] = ChatPolicy(
                chat_id=str(chat_id),
                enabled=bool(item.get('enabled', True)),
                mode=mode,
                plain_text=bool(item.get('plain_text', True)),
                persona=_resolve_persona(item, root),
                enabled_plugins=plugins,
            )
        if 'default' not in chats:
            chats['default'] = ChatPolicy(chat_id='default')
        return cls(
            bot_name=str(raw.get('bot_name') or 'BridgeBot').strip(),
            state_dir=state_dir,
            provider=dict(raw.get('provider') or {'type': 'mock'}),
            humanize=dict(raw.get('humanize') or {}),
            plugins=dict(raw.get('plugins') or {}),
            chats=chats,
            http_bridge=dict(raw.get('http_bridge') or {'host': '127.0.0.1', 'port': 8787}),
            rsi_worker=dict(
                raw.get('rsi_worker')
                or {'host': '127.0.0.1', 'port': 18765, 'token_file': '', 'token_env': 'RSI_WORKER_TOKEN'}
            ),
        )

    def policy_for(self, chat_id: str) -> ChatPolicy:
        return self.chats.get(chat_id) or self.chats['default']
