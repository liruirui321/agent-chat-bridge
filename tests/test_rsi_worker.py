from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from agent_chat_bridge.config import BridgeConfig, ConfigError
from agent_chat_bridge.core.router import ChatBridgeEngine
from agent_chat_bridge.providers.base import AgentProvider
from agent_chat_bridge.transports.rsi_worker import RSIWorkerTransport, load_worker_token
from agent_chat_bridge.types import ProviderResult


class _CountingProvider(AgentProvider):
    name = 'counting_stub'

    def __init__(self, reply_text: str):
        self.reply_text = reply_text
        self.calls: list[dict] = []

    def complete(self, messages, *, chat_id='default', system_prompt='', json_mode=False):
        self.calls.append({
            'chat_id': chat_id,
            'system': system_prompt,
            'json_mode': json_mode,
            'messages': list(messages),
        })
        return ProviderResult(text=self.reply_text, speak=True, thread_id=chat_id)


def _http_json(url: str, *, method: str = 'GET', token: str = '', payload: dict | None = None) -> tuple[int, dict]:
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode('utf-8'))


def _poll_until_completed(base_url: str, token: str, payload: dict) -> dict:
    status, body = _http_json(f'{base_url}/requests', method='POST', token=token, payload=payload)
    if status == 202:
        for _ in range(40):
            time.sleep(0.02)
            status, body = _http_json(f'{base_url}/requests', method='POST', token=token, payload=payload)
            if status == 200:
                return body
    if status == 200:
        return body
    raise AssertionError(f'Unexpected worker response: {status} {body}')


class RSIWorkerTests(unittest.TestCase):
    def test_health_auth_receipts_heartbeat_and_token_permissions(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            tok_path = root / 'token.txt'
            tok_path.write_text('a' * 64 + '\n', encoding='utf-8')
            os.chmod(tok_path, 0o644)
            with self.assertRaises(ConfigError):
                load_worker_token(token_file=tok_path)
            os.chmod(tok_path, 0o600)
            token = load_worker_token(token_file=tok_path)
            self.assertEqual(token, 'a' * 64)

            cfg = BridgeConfig.from_dict({'state_dir': str(root / 'state')})
            transport = RSIWorkerTransport(
                ChatBridgeEngine(cfg, provider=_CountingProvider('ok')),
                host='127.0.0.1',
                port=0,
                bearer_token=token,
            )
            port = transport.start_background()
            self.addCleanup(transport.stop)
            base = f'http://127.0.0.1:{port}'

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                _http_json(f'{base}/health')
            self.assertEqual(ctx.exception.code, 401)

            status, health = _http_json(f'{base}/health', token=token)
            self.assertEqual(status, 200)
            self.assertEqual(health['backend'], 'local-codex')
            self.assertTrue(health['ready'])

            s_rec, b_rec = _http_json(f'{base}/delivery-receipts', method='POST', token=token, payload={'id': 'r1'})
            self.assertEqual((s_rec, b_rec), (200, {'state': 'recorded'}))
            s_hb, b_hb = _http_json(f'{base}/runtime-heartbeat', method='POST', token=token, payload={'ok': True})
            self.assertEqual((s_hb, b_hb), (200, {'state': 'ok'}))

    def test_async_idempotency_tier1_tier2_multimodal_and_schemas(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = BridgeConfig.from_dict({
                'bot_name': 'BridgeBot',
                'state_dir': str(root / 'state'),
                'chats': {
                    '1001@chatroom': {'enabled': True, 'mode': 'selective', 'plain_text': True, 'enabled_plugins': ['echo']},
                    'owner_peer': {'enabled': True, 'mode': 'reply_all', 'plain_text': True, 'enabled_plugins': ['echo']},
                },
            })

            # 1. Group schema + Tier-2 directive + markdown stripping + idempotent disk cache
            group_prov = _CountingProvider('```json\n{"speak": true, "text": "**收到** [[ECHO:grp]]", "reply_to_index": null, "sticker": "bad_label"}\n```')
            t1 = RSIWorkerTransport(ChatBridgeEngine(cfg, provider=group_prov), host='127.0.0.1', port=0, bearer_token='tok')
            p1 = t1.start_background()
            self.addCleanup(t1.stop)
            b1 = f'http://127.0.0.1:{p1}'

            group_req = {
                'id': 'job_group_1',
                'mode': 'chat',
                'scope': ['self', '1001@chatroom'],
                'messages': [
                    {'role': 'system', 'content': 'group rules'},
                    {'role': 'user', 'content': [{'type': 'text', 'text': '你好呀'}, {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,xx'}}]},
                ],
                'schema': {
                    'type': 'object',
                    'properties': {
                        'speak': {'type': 'boolean'},
                        'text': {'type': 'string'},
                        'reply_to_index': {'type': ['integer', 'null']},
                        'sticker': {'type': ['string', 'null'], 'enum': ['wave', None]},
                    },
                    'required': ['speak', 'text', 'reply_to_index', 'sticker'],
                },
            }
            done = _poll_until_completed(b1, 'tok', group_req)
            parsed = json.loads(done['text'])
            self.assertEqual(parsed, {'speak': True, 'text': '收到 [echo] grp', 'reply_to_index': None, 'sticker': None})
            self.assertEqual(len(group_prov.calls), 1)
            self.assertEqual(group_prov.calls[0]['messages'][0]['content'], '你好呀')

            # Second poll returns disk/memory cache without invoking provider again
            again_status, again_body = _http_json(f'{b1}/requests', method='POST', token='tok', payload=group_req)
            self.assertEqual(again_status, 200)
            self.assertEqual(again_body['text'], done['text'])
            self.assertEqual(len(group_prov.calls), 1)

            job_file = root / 'state' / 'rsi_jobs' / 'job_group_1.json'
            self.assertTrue(job_file.is_file())
            self.assertEqual(stat.S_IMODE(job_file.stat().st_mode), 0o600)

            # 2. Tier-1 fast-path skips provider completely
            tier1_req = {
                'id': 'job_tier1_1',
                'mode': 'chat',
                'scope': ['self', 'owner_peer'],
                'messages': [{'role': 'user', 'content': 'ping quick'}],
                'schema': None,
            }
            t1_res = _poll_until_completed(b1, 'tok', tier1_req)
            self.assertEqual(t1_res['text'], '[echo] quick')
            self.assertEqual(len(group_prov.calls), 1)

            # 3. Owner engineering schema normalization
            owner_prov = _CountingProvider('{"engineering": false, "text": "收到 [[ECHO:dm]]"}')
            t2 = RSIWorkerTransport(ChatBridgeEngine(cfg, provider=owner_prov), host='127.0.0.1', port=0, bearer_token='tok2')
            p2 = t2.start_background()
            self.addCleanup(t2.stop)
            owner_req = {
                'id': 'job_owner_1',
                'mode': 'chat',
                'scope': ['self', 'owner_peer'],
                'messages': [{'role': 'user', 'content': 'hello'}],
                'schema': {
                    'type': 'object',
                    'properties': {'engineering': {'type': 'boolean'}, 'text': {'type': 'string'}},
                    'required': ['engineering', 'text'],
                },
            }
            o_res = _poll_until_completed(f'http://127.0.0.1:{p2}', 'tok2', owner_req)
            self.assertEqual(json.loads(o_res['text']), {'engineering': False, 'text': '收到 [echo] dm'})

    def test_setup_rsi_wechat_script_generates_strict_private_bundle(self):
        repo_root = Path(__file__).resolve().parent.parent
        script = repo_root / 'scripts' / 'setup_rsi_wechat.sh'
        with tempfile.TemporaryDirectory() as td:
            priv = Path(td) / 'priv'
            proc = subprocess.run(
                ['sh', str(script), '--skip-clone', '--private-dir', str(priv), '--worker-port', '19101', '--tunnel-port', '19102'],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)

            tok = priv / 'rsi-token.txt'
            prefs = priv / 'preferences.txt'
            backend = priv / 'rsi-backend.json'
            state = priv / 'rsi-state'

            self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)
            for p in (tok, prefs, backend):
                self.assertTrue(p.is_file())
                self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)

            token_val = tok.read_text(encoding='utf-8').strip()
            self.assertEqual(len(token_val), 64)
            self.assertTrue(all(c in '0123456789abcdef' for c in token_val))

            cfg = json.loads(backend.read_text(encoding='utf-8'))
            self.assertEqual(
                set(cfg.keys()),
                {'backend', 'endpoint', 'token_file', 'state', 'model', 'preferences_file', 'engineering'},
            )
            self.assertEqual(cfg['backend'], 'local-codex')
            self.assertEqual(cfg['endpoint'], 'http://127.0.0.1:19102')
            self.assertFalse(cfg['engineering'])
            self.assertEqual(load_worker_token(token_file=tok), token_val)
