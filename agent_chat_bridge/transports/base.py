"""Abstract ChatTransport interface."""
from __future__ import annotations
from abc import ABC, abstractmethod

from ..types import OutgoingReply


class ChatTransport(ABC):
    """Base interface for chat channel transports (CLI simulator, HTTP webhook, custom bridges)."""

    @abstractmethod
    def start(self) -> None:
        """Start receiving messages from the channel."""

    @abstractmethod
    def stop(self) -> None:
        """Stop receiving messages gracefully."""

    @abstractmethod
    def send(self, chat_id: str, reply: OutgoingReply) -> None:
        """Deliver an OutgoingReply back to `chat_id`."""
