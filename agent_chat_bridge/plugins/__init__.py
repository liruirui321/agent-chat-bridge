"""Plugin registry and dynamic module loader."""
from __future__ import annotations
import importlib
import os
from typing import Any, Sequence

from ..config import ConfigError
from .base import ChatPlugin
from .echo import EchoPlugin

__all__ = [
    'ChatPlugin',
    'EchoPlugin',
    'PluginRegistry',
    'create_plugins',
]


class PluginRegistry:
    """Ordered registry of enabled ChatPlugin instances."""

    def __init__(self, plugins: list[ChatPlugin] | None = None):
        self._plugins: dict[str, ChatPlugin] = {}
        for plugin in plugins or []:
            self.register(plugin)

    def register(self, plugin: ChatPlugin) -> None:
        self._plugins[plugin.name] = plugin

    def get(self, name: str) -> ChatPlugin | None:
        return self._plugins.get(name)

    def for_names(self, names: tuple[str, ...] | list[str]) -> list[ChatPlugin]:
        if not names:
            return []
        return [self._plugins[n] for n in names if n in self._plugins]

    @property
    def all_names(self) -> list[str]:
        return list(self._plugins.keys())


def _collect_module_names(raw: dict[str, Any], plugin_modules: Sequence[str]) -> list[str]:
    candidates: list[str] = []
    for item in plugin_modules or ():
        name = str(item or '').strip()
        if name:
            candidates.append(name)

    cfg_mods = raw.get('plugin_modules')
    if isinstance(cfg_mods, str):
        for part in cfg_mods.split(','):
            name = part.strip()
            if name:
                candidates.append(name)
    elif isinstance(cfg_mods, (list, tuple)):
        for item in cfg_mods:
            name = str(item or '').strip()
            if name:
                candidates.append(name)

    env_mods = os.environ.get('ACB_PLUGIN_MODULES', '')
    for part in env_mods.split(','):
        name = part.strip()
        if name:
            candidates.append(name)

    seen: set[str] = set()
    ordered: list[str] = []
    for name in candidates:
        if name not in seen:
            seen.add(name)
            ordered.append(name)
    return ordered


def create_plugins(
    cfg: dict[str, Any] | None = None,
    *,
    plugin_modules: Sequence[str] = (),
) -> PluginRegistry:
    raw = cfg or {}
    reg = PluginRegistry()

    echo_cfg = raw.get('echo') if isinstance(raw.get('echo'), dict) else {'enabled': True}
    if echo_cfg.get('enabled', True):
        reg.register(EchoPlugin())

    for mod_name in _collect_module_names(raw, plugin_modules):
        try:
            mod = importlib.import_module(mod_name)
        except ImportError as exc:
            raise ConfigError(f'Failed to import plugin module {mod_name!r}: {exc}') from None
        fn = getattr(mod, 'register_plugins', None)
        if not callable(fn):
            raise ConfigError(f'Plugin module {mod_name!r} must define a callable register_plugins(registry, cfg)')
        fn(reg, raw)

    return reg
