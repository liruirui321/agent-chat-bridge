from __future__ import annotations

import json
import unittest
import urllib.error
import urllib.request

from agent_chat_bridge.config import BridgeConfig
from agent_chat_bridge.core.router import ChatBridgeEngine
from agent_chat_bridge.transports.http_bridge import HTTPBridgeTransport


class HTTPBridgeTests(unittest.TestCase):
    def test_health_auth_and_message_endpoint(self):
        cfg = BridgeConfig.from_dict({
            'bot_name': 'BridgeBot',
            'provider': {'type': 'mock'},
            'chats': {
                'g1': {'enabled': True, 'mode': 'reply_all', 'enabled_plugins': ['echo']},
            },
        })
        engine = ChatBridgeEngine(cfg)
        transport = HTTPBridgeTransport(engine, host='127.0.0.1', port=0, bearer_token='test-token-123')
        port = transport.start_background()
        self.addCleanup(transport.stop)

        with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=5) as resp:
            health = json.loads(resp.read().decode('utf-8'))
        self.assertEqual(health['status'], 'ok')
        self.assertEqual(health['provider'], 'mock')

        # Unauthorized without Bearer token
        bad_req = urllib.request.Request(
            f'http://127.0.0.1:{port}/v1/message',
            data=json.dumps({'chat_id': 'g1', 'text': 'hi'}).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_req, timeout=5)
        self.assertEqual(ctx.exception.code, 401)

        # Authorized request succeeds
        ok_req = urllib.request.Request(
            f'http://127.0.0.1:{port}/v1/message',
            data=json.dumps({'chat_id': 'g1', 'sender_id': 'u1', 'text': '你好', 'is_group': True}).encode('utf-8'),
            headers={'Content-Type': 'application/json', 'Authorization': 'Bearer test-token-123'},
            method='POST',
        )
        with urllib.request.urlopen(ok_req, timeout=5) as resp:
            body = json.loads(resp.read().decode('utf-8'))
        self.assertTrue(body['speak'])
        self.assertEqual(body['chat_id'], 'g1')
        self.assertIn('BridgeBot' if 'BridgeBot' in body['text'] else 'mock', body['text'])
