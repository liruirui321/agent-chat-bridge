"""Vendor-neutral multi-agent chat bridge framework."""
from __future__ import annotations

from .types import ChatPolicy, IncomingMessage, OutgoingReply, ProviderResult

__all__ = [
    'ChatPolicy',
    'IncomingMessage',
    'OutgoingReply',
    'ProviderResult',
    '__version__',
]

__version__ = '0.1.0'
