"""Interactive terminal simulator transport for instant local testing."""
from __future__ import annotations
import sys

from ..core.router import ChatBridgeEngine
from ..types import IncomingMessage, OutgoingReply
from .base import ChatTransport


class CLISimulatorTransport(ChatTransport):
    """Interactive REPL allowing developers to test private/group policies and plugins in 30 seconds."""

    def __init__(self, engine: ChatBridgeEngine, *, default_chat: str = 'default', stdin=None, stdout=None):
        self.engine = engine
        self.chat_id = default_chat
        self.is_group = False
        self.sender_name = 'User'
        self._stdin = stdin or sys.stdin
        self._stdout = stdout or sys.stdout
        self._running = False

    def send(self, chat_id: str, reply: OutgoingReply) -> None:
        if not reply.speak:
            reason = f' ({reply.blocked_reason})' if reply.blocked_reason else ''
            self._stdout.write(f'[{chat_id}][quiet]{reason}\n')
        else:
            tag = f' [{reply.plugin_used or reply.route}]'
            self._stdout.write(f'[{chat_id}]{tag} {reply.text}\n')
        self._stdout.flush()

    def start(self) -> None:
        self._running = True
        self._stdout.write(
            f'agent-chat-bridge CLI simulator | bot={self.engine.config.bot_name} | '
            f'provider={self.engine.provider.name} | chat={self.chat_id}\n'
            'Commands: /chat <id>, /group, /private, /quit\n'
        )
        self._stdout.flush()
        while self._running:
            self._stdout.write(f'({self.chat_id}|{"group" if self.is_group else "dm"})> ')
            self._stdout.flush()
            line = self._stdin.readline()
            if not line:
                break
            text = line.strip()
            if not text:
                continue
            if text in ('/quit', '/exit'):
                break
            if text.startswith('/chat '):
                self.chat_id = text[6:].strip() or 'default'
                self._stdout.write(f'Switched chat_id -> {self.chat_id}\n')
                continue
            if text == '/group':
                self.is_group = True
                self._stdout.write('Mode -> group\n')
                continue
            if text == '/private':
                self.is_group = False
                self._stdout.write('Mode -> private DM\n')
                continue
            msg = IncomingMessage(
                chat_id=self.chat_id,
                sender_id='cli-user',
                sender_name=self.sender_name,
                text=text,
                is_group=self.is_group,
                mentioned=f'@{self.engine.config.bot_name.lower()}' in text.lower(),
            )
            reply = self.engine.handle_message(msg)
            self.send(self.chat_id, reply)
        self._running = False

    def stop(self) -> None:
        self._running = False
