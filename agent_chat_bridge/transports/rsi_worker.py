"""Drop-in HTTP worker compatible with TashanGKD/RSI-Agent's `local-codex` endpoint."""
from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import stat
import threading
from typing import Any

from ..config import ConfigError
from ..core.router import ChatBridgeEngine
from ..middleware.wechat_style import sanitize_plain_text
from ..providers.base import ProviderError
from ..types import IncomingMessage
from .base import ChatTransport

_JOB_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
_CODE_FENCE_RE = re.compile(r'^```(?:json)?\s*(.*?)\s*```$', re.DOTALL | re.IGNORECASE)


def load_worker_token(*, token_file: str | Path = '', token_env: str = 'RSI_WORKER_TOKEN') -> str:
    """Load Bearer token from a strict 0600 file or environment variable."""
    raw_path = str(token_file or '').strip()
    if raw_path:
        path = Path(raw_path).expanduser()
        if path.is_symlink():
            raise ConfigError(f'Symlink token file refused: {path}')
        try:
            st = path.stat()
        except OSError as exc:
            raise ConfigError(f'Cannot stat token file {path}: {exc}') from None
        if not stat.S_ISREG(st.st_mode):
            raise ConfigError(f'Regular file required for token: {path}')
        if os.name == 'posix' and (st.st_mode & 0o077):
            raise ConfigError(f'Private 0600 permissions required for token file: {path}')
        token = path.read_text(encoding='utf-8').strip()
        if not token:
            raise ConfigError(f'Empty token file: {path}')
        return token
    env_name = str(token_env or 'RSI_WORKER_TOKEN').strip()
    return str(os.environ.get(env_name) or '').strip()


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str) and item.strip():
                parts.append(item)
            elif isinstance(item, dict) and item.get('type') == 'text' and isinstance(item.get('text'), str):
                parts.append(item['text'])
        return '\n'.join(parts).strip()
    if isinstance(content, dict) and isinstance(content.get('text'), str):
        return content['text']
    return '' if content is None else str(content)


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    text = (raw_text or '').strip()
    if not text:
        return None
    fenced = _CODE_FENCE_RE.match(text)
    if fenced:
        text = fenced.group(1).strip()
    for candidate in (text,):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    start = text.find('{')
    end = text.rfind('}')
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start:end + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return None


def _coerce_schema_field(val: Any, prop: dict[str, Any]) -> Any:
    enum_vals = prop.get('enum') if isinstance(prop.get('enum'), list) else None
    ptype = prop.get('type')
    types = list(ptype) if isinstance(ptype, list) else ([ptype] if isinstance(ptype, str) else [])
    allows_null = 'null' in types

    if val is None:
        if allows_null:
            return None
        if 'boolean' in types:
            return False
        if 'integer' in types:
            return 0
        if 'number' in types:
            return 0.0
        if 'string' in types:
            return ''
        return None

    if 'boolean' in types:
        val = val if isinstance(val, bool) else str(val).strip().lower() in ('1', 'true', 'yes')
    elif 'integer' in types and not isinstance(val, bool):
        try:
            val = int(val)
        except (TypeError, ValueError):
            val = None if allows_null else 0
    elif 'string' in types and not isinstance(val, str):
        val = str(val)

    if enum_vals is not None and val not in enum_vals:
        return None if None in enum_vals else enum_vals[0]
    return val


class RSIWorkerTransport(ChatTransport):
    """HTTP worker implementing `GET /health`, `POST /requests`, `/delivery-receipts`, and `/runtime-heartbeat`."""

    def __init__(
        self,
        engine: ChatBridgeEngine,
        *,
        host: str = '127.0.0.1',
        port: int = 18765,
        bearer_token: str = '',
        state_dir: Path | None = None,
    ):
        self.engine = engine
        self.host = host or '127.0.0.1'
        self.port = int(port)
        self.bearer_token = str(bearer_token or '').strip()
        self.jobs_dir = Path(state_dir or engine.config.state_dir) / 'rsi_jobs'
        self.server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}

    def _ensure_jobs_dir(self) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        if os.name == 'posix':
            os.chmod(self.jobs_dir, 0o700)

    def _job_path(self, job_id: str) -> Path:
        return self.jobs_dir / f'{job_id}.json'

    def _load_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            cached = self._jobs.get(job_id)
            if cached is not None:
                return dict(cached)
        path = self._job_path(job_id)
        if not path.is_file() or path.is_symlink():
            return None
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get('state') not in ('completed', 'error'):
            return None
        with self._lock:
            self._jobs[job_id] = data
        return dict(data)

    def _save_job(self, job_id: str, record: dict[str, Any], *, persist: bool = False) -> None:
        with self._lock:
            self._jobs[job_id] = dict(record)
        if not persist:
            return
        self._ensure_jobs_dir()
        target = self._job_path(job_id)
        tmp = self.jobs_dir / f'.{job_id}.{os.getpid()}.tmp'
        raw = json.dumps(record, ensure_ascii=False).encode('utf-8')
        flags = os.O_CREAT | os.O_WRONLY | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0)
        fd = os.open(tmp, flags, 0o600)
        with os.fdopen(fd, 'wb') as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)

    def _normalize_schema_reply(
        self,
        raw_text: str,
        schema: dict[str, Any],
        active_plugins: list,
        *,
        plain_text: bool,
    ) -> str:
        props = schema.get('properties') if isinstance(schema.get('properties'), dict) else {}
        parsed = _extract_json_object(raw_text)
        if parsed is None:
            fallback_text = raw_text.strip()
            for plugin in active_plugins:
                fallback_text = plugin.resolve_directive(fallback_text)
            if plain_text:
                fallback_text = sanitize_plain_text(fallback_text)
            parsed = {'text': fallback_text}
            if 'speak' in props:
                parsed['speak'] = bool(fallback_text)
            if 'engineering' in props:
                parsed['engineering'] = False

        out: dict[str, Any] = {}
        for key, prop in props.items():
            spec = prop if isinstance(prop, dict) else {}
            val = parsed.get(key)
            if key == 'text' and isinstance(val, str):
                for plugin in active_plugins:
                    val = plugin.resolve_directive(val)
                if plain_text:
                    val = sanitize_plain_text(val)
            out[key] = _coerce_schema_field(val, spec)
        if 'speak' in props and parsed.get('speak') is None:
            out['speak'] = bool(str(out.get('text') or '').strip())
        return json.dumps(out, ensure_ascii=False)

    def _run_job(self, job_id: str, payload: dict[str, Any]) -> None:
        try:
            mode = str(payload.get('mode') or 'chat').strip().lower()
            scope = payload.get('scope')
            chat_id = str(scope[1]).strip() if isinstance(scope, list) and len(scope) >= 2 and scope[1] else 'default'
            is_group = chat_id.endswith('@chatroom')
            schema = payload.get('schema') if isinstance(payload.get('schema'), dict) else None

            raw_msgs = payload.get('messages') if isinstance(payload.get('messages'), list) else []
            system_parts: list[str] = []
            convo_messages: list[dict[str, str]] = []
            last_user_text = ''
            for item in raw_msgs:
                if not isinstance(item, dict):
                    continue
                role = str(item.get('role') or 'user').strip().lower()
                text = _extract_content_text(item.get('content'))
                if role == 'system':
                    if text.strip():
                        system_parts.append(text.strip())
                else:
                    norm_role = role if role in ('user', 'assistant') else 'user'
                    convo_messages.append({'role': norm_role, 'content': text or '[media]'})
                    if norm_role == 'user' and text.strip():
                        last_user_text = text.strip()

            policy = self.engine.config.policy_for(chat_id)
            active_plugins = self.engine.plugins.for_names(policy.enabled_plugins)

            # Tier-1 deterministic fast-path for regular chat turns without JSON schema constraints
            if mode == 'chat' and schema is None and active_plugins and last_user_text:
                msg = IncomingMessage(
                    chat_id=chat_id,
                    sender_id='rsi_user',
                    text=last_user_text,
                    is_group=is_group,
                    mentioned=True,
                )
                for plugin in active_plugins:
                    hit = plugin.try_handle(msg, bot_name=self.engine.config.bot_name)
                    if hit:
                        final = sanitize_plain_text(hit) if policy.plain_text else hit.strip()
                        self._save_job(job_id, {'state': 'completed', 'text': final}, persist=True)
                        return

            for plugin in active_plugins:
                block = plugin.system_prompt().strip()
                if block:
                    system_parts.append(block)
            if schema is not None:
                req_keys = ', '.join(str(k) for k in (schema.get('required') or (schema.get('properties') or {}).keys()))
                system_parts.append(f'Respond strictly with a single valid JSON object containing keys: {req_keys}.')
            combined_system = '\n\n'.join(system_parts)

            res = self.engine.provider.complete(
                convo_messages or [{'role': 'user', 'content': ''}],
                chat_id=chat_id,
                system_prompt=combined_system,
                json_mode=(schema is not None),
            )

            if schema is not None:
                final_text = self._normalize_schema_reply(
                    res.text,
                    schema,
                    active_plugins,
                    plain_text=policy.plain_text,
                )
            else:
                final_text = res.text or ''
                for plugin in active_plugins:
                    final_text = plugin.resolve_directive(final_text)
                if mode == 'chat' and policy.plain_text:
                    final_text = sanitize_plain_text(final_text)

            self._save_job(job_id, {'state': 'completed', 'text': final_text}, persist=True)
        except ProviderError as exc:
            self._save_job(job_id, {'state': 'error', 'error': str(exc)[:200]}, persist=True)
        except Exception as exc:  # noqa: BLE001
            self._save_job(job_id, {'state': 'error', 'error': f'{type(exc).__name__}: {exc}'[:200]}, persist=True)

    def _make_handler(self):
        transport = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # noqa: A002
                del fmt, args

            def _write_json(self, status: int, payload: dict[str, Any]) -> None:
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

            def _read_json_body(self) -> dict[str, Any] | None:
                length = int(self.headers.get('Content-Length') or 0)
                if length <= 0 or length > 10_000_000:
                    self._write_json(400, {'error': 'invalid_content_length'})
                    return None
                try:
                    data = json.loads(self.rfile.read(length).decode('utf-8'))
                except (ValueError, UnicodeDecodeError):
                    self._write_json(400, {'error': 'invalid_json'})
                    return None
                if not isinstance(data, dict):
                    self._write_json(400, {'error': 'json_object_required'})
                    return None
                return data

            def do_GET(self):
                if not self._authorized():
                    self._write_json(401, {'error': 'unauthorized'})
                    return
                if self.path.split('?', 1)[0] == '/health':
                    self._write_json(200, {
                        'backend': 'local-codex',
                        'ready': True,
                        'provider': transport.engine.provider.name,
                        'plugins': transport.engine.plugins.all_names,
                    })
                    return
                self._write_json(404, {'error': 'not_found'})

            def do_POST(self):
                if not self._authorized():
                    self._write_json(401, {'error': 'unauthorized'})
                    return
                route = self.path.split('?', 1)[0]
                if route == '/delivery-receipts':
                    _ = self._read_json_body() if int(self.headers.get('Content-Length') or 0) > 0 else {}
                    self._write_json(200, {'state': 'recorded'})
                    return
                if route == '/runtime-heartbeat':
                    _ = self._read_json_body() if int(self.headers.get('Content-Length') or 0) > 0 else {}
                    self._write_json(200, {'state': 'ok'})
                    return
                if route != '/requests':
                    self._write_json(404, {'error': 'not_found'})
                    return

                payload = self._read_json_body()
                if payload is None:
                    return
                job_id = str(payload.get('id') or '').strip()
                if not _JOB_ID_RE.match(job_id) or not isinstance(payload.get('messages'), list):
                    self._write_json(400, {'error': 'valid id and messages list required'})
                    return

                existing = transport._load_job(job_id)
                if existing is not None:
                    state = existing.get('state')
                    if state == 'completed':
                        self._write_json(200, {'state': 'completed', 'text': existing.get('text', '')})
                        return
                    if state == 'running':
                        self._write_json(202, {'state': 'running'})
                        return
                    self._write_json(500, {'state': 'error', 'error': existing.get('error', 'worker_error')})
                    return

                transport._save_job(job_id, {'state': 'running'}, persist=False)
                worker = threading.Thread(target=transport._run_job, args=(job_id, payload), daemon=True)
                worker.start()
                self._write_json(202, {'state': 'running'})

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

    def send(self, chat_id: str, reply) -> None:
        del chat_id, reply
