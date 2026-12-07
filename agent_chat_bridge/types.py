"""Core data models shared across transports, router, providers, and plugins."""
from __future__ import annotations
from dataclasses import dataclass, field


@dataclass
class IncomingMessage:
    """Normalized inbound chat message from any transport."""

    chat_id: str
    sender_id: str
    text: str
    sender_name: str = ''
    chat_name: str = ''
    is_group: bool = False
    mentioned: bool = False
    quote_text: str = ''
    message_id: str = ''
    follows_self: bool = False
    history: list[dict[str, str]] = field(default_factory=list)


@dataclass
class ChatPolicy:
    """Per-chat routing, moderation, persona, and plugin permissions."""

    chat_id: str
    enabled: bool = True
    mode: str = 'selective'  # 'reply_all' | 'selective' | 'mention_only'
    plain_text: bool = True
    persona: str = ''
    enabled_plugins: tuple[str, ...] = ()


@dataclass
class ProviderResult:
    """Result returned by any AgentProvider backend."""

    text: str
    speak: bool = True
    thread_id: str = ''
    raw: dict = field(default_factory=dict)


@dataclass
class OutgoingReply:
    """Reply returned by ChatBridgeEngine to a transport."""

    chat_id: str
    speak: bool
    text: str = ''
    route: str = ''
    plugin_used: str = ''
    meme_tag: str = ''
    blocked_reason: str = ''
