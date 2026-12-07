"""Zero-dependency HTTP webhook bridge transport."""
from __future__ import annotations
from dataclasses import asdict
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading

from ..core.router import ChatBridgeEngine
from ..types import IncomingMessage, OutgoingReply
from .base import ChatTransport


class HTTPBridgeTransport(ChatTransport):
    """HTTP JSON server exposing `GET /health` and `POST /v1/message`."""

    def __init__(
        self,
        engine: ChatBridgeEngine,
        *,
        host: str = '127.0.0.1',
        port: int = 8787,
        bearer_token: str = '',
    ):
        self.engine = engine
        self.host = host or '127.0.0.1'
        self.port = int(port)
        self.bearer_token = str(bearer_token or '').strip()
        self.server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def _make_handler(self):
        transport = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # noqa: A002
                del fmt, args

            def _write_json(self, status: int, payload: dict) -> None:
                raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _authorized(self) -> bool:
                if not transport.bearer_token:
                    return True
                header = self.headers.get('Authorization') or ''
                prefix = 'Bearer '
                if not header.startswith(prefix):
                    return False
                provided = header[len(prefix):].strip()
                return hmac.compare_digest(provided, transport.bearer_token)

            def do_GET(self):
                if self.path.split('?', 1)[0] == '/health':
                    self._write_json(200, {
                        'status': 'ok',
                        'bot_name': transport.engine.config.bot_name,
                        'provider': transport.engine.provider.name,
                        'plugins': transport.engine.plugins.all_names,
                        'chats': list(transport.engine.config.chats.keys()),
                    })
                    return
                self._write_json(404, {'error': 'not_found'})

            def do_POST(self):
                if self.path.split('?', 1)[0] != '/v1/message':
                    self._write_json(404, {'error': 'not_found'})
                    return
                if not self._authorized():
                    self._write_json(401, {'error': 'unauthorized'})
                    return
                length = int(self.headers.get('Content-Length') or 0)
                if length <= 0 or length > 1_000_000:
                    self._write_json(400, {'error': 'invalid_content_length'})
                    return
                try:
                    data = json.loads(self.rfile.read(length).decode('utf-8'))
                except (ValueError, UnicodeDecodeError):
                    self._write_json(400, {'error': 'invalid_json'})
                    return
                if not isinstance(data, dict) or not data.get('chat_id') or not data.get('text'):
                    self._write_json(400, {'error': 'chat_id and text are required'})
                    return
                msg = IncomingMessage(
                    chat_id=str(data['chat_id']),
                    sender_id=str(data.get('sender_id') or 'external'),
                    text=str(data['text']),
                    sender_name=str(data.get('sender_name') or ''),
                    chat_name=str(data.get('chat_name') or ''),
                    is_group=bool(data.get('is_group', False)),
                    mentioned=bool(data.get('mentioned', False)),
                    quote_text=str(data.get('quote_text') or ''),
                    message_id=str(data.get('message_id') or ''),
                    follows_self=bool(data.get('follows_self', False)),
                    history=list(data.get('history') or []),
                )
                reply = transport.engine.handle_message(msg)
                self._write_json(200, asdict(reply))

        return Handler

    def start_background(self) -> int:
        if self.server is not None:
            return self.server.server_address[1]
        self.server = ThreadingHTTPServer((self.host, self.port), self._make_handler())
        bound_port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        return bound_port

    def start(self) -> None:
        if self.server is None:
            self.server = ThreadingHTTPServer((self.host, self.port), self._make_handler())
        try:
            self.server.serve_forever()
        finally:
            self.stop()

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def send(self, chat_id: str, reply: OutgoingReply) -> None:
        del chat_id, reply  # Synchronous HTTP responses carry OutgoingReply directly.


def resolve_bearer_token(http_cfg: dict) -> str:
    explicit = str((http_cfg or {}).get('bearer_token') or '').strip()
    if explicit:
        return explicit
    env_name = str((http_cfg or {}).get('bearer_token_env') or 'ACB_BRIDGE_TOKEN').strip()
    return str(os.environ.get(env_name) or '').strip()
