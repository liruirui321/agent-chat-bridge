"""Abstract ChatPlugin interface for two-tier deterministic + LLM-directive plugins."""
from __future__ import annotations
from abc import ABC, abstractmethod
import re

from ..types import IncomingMessage


def strip_bot_mention(text: str, bot_name: str = 'BridgeBot') -> str:
    """Strip leading or inline `@bot_name` mentions cleanly."""
    clean_name = re.escape((bot_name or 'BridgeBot').strip())
    pattern = re.compile(rf'[\u2005\s]*@{clean_name}[\u2005\s,，:：]*', re.IGNORECASE)
    return re.sub(r'\s+', ' ', pattern.sub(' ', (text or '').strip())).strip()


class ChatPlugin(ABC):
    """Base class for plugins supporting Tier-1 fast-path commands and Tier-2 LLM directives."""

    name: str = 'base'

    @abstractmethod
    def try_handle(self, msg: IncomingMessage, bot_name: str = 'BridgeBot') -> str | None:
        """Return an immediate reply for explicit commands, or None to defer to the LLM."""

    @abstractmethod
    def system_prompt(self) -> str:
        """Return system instructions describing when the LLM should emit a directive."""

    @abstractmethod
    def resolve_directive(self, reply_text: str) -> str:
        """Replace emitted directive tags inside `reply_text` with live API results."""
