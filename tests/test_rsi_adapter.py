from __future__ import annotations

import unittest

from agent_chat_bridge.adapters.rsi_bridge import HTTPBridgeClient, RSIBridgeAdapter
from agent_chat_bridge.config import BridgeConfig
from agent_chat_bridge.core.router import ChatBridgeEngine
from agent_chat_bridge.plugins import PluginRegistry
from agent_chat_bridge.plugins.base import ChatPlugin
from agent_chat_bridge.plugins.echo import EchoPlugin
from agent_chat_bridge.transports.http_bridge import HTTPBridgeTransport
from agent_chat_bridge.types import IncomingMessage


class _CustomTagPlugin(ChatPlugin):
    name = 'custom_tag'

    def try_handle(self, msg: IncomingMessage, bot_name: str = 'BridgeBot') -> str | None:
        del bot_name
        if msg.text.strip().startswith('tag '):
            return 'tagged:' + msg.text.strip()[4:]
        return None

    def system_prompt(self) -> str:
        return '[CUSTOM_TAG] emit [[TAG:val]] when needed.'

    def resolve_directive(self, reply_text: str) -> str:
        return reply_text.replace('[[TAG:ok]]', 'TAG_RESOLVED')


class RSIAdapterTests(unittest.TestCase):
    def test_adapter_tier1_tier2_filtering_and_custom_plugin(self):
        reg = PluginRegistry([EchoPlugin()])
        adapter = RSIBridgeAdapter(
            bot_name='BridgeBot',
            plugins=reg,
            extra_plugins=[_CustomTagPlugin()],
        )

        # Tier-1 filtered out when plugin not in enabled_plugins
        self.assertIsNone(adapter.try_handle_tier1('tag hello', enabled_plugins=('echo',)))
        self.assertEqual(adapter.try_handle_tier1('tag hello', enabled_plugins=('echo', 'custom_tag')), 'tagged:hello')
        self.assertEqual(adapter.try_handle_tier1('echo demo'), '[echo] demo')

        prompt = adapter.build_system_prompt(('echo', 'custom_tag'))
        self.assertIn('[[ECHO:', prompt)
        self.assertIn('[CUSTOM_TAG]', prompt)

        resolved = adapter.resolve_directives('prefix [[ECHO:hi]] [[TAG:ok]]', enabled_plugins=('echo', 'custom_tag'))
        self.assertEqual(resolved, 'prefix [echo] hi TAG_RESOLVED')

    def test_http_bridge_client_against_ephemeral_server(self):
        cfg = BridgeConfig.from_dict({
            'bot_name': 'BridgeBot',
            'provider': {'type': 'mock'},
            'chats': {'vip': {'enabled': True, 'mode': 'reply_all', 'enabled_plugins': ['echo']}},
        })
        transport = HTTPBridgeTransport(ChatBridgeEngine(cfg), host='127.0.0.1', port=0, bearer_token='tok-99')
        port = transport.start_background()
        self.addCleanup(transport.stop)

        client = HTTPBridgeClient(f'http://127.0.0.1:{port}', bearer_token='tok-99')
        health = client.health()
        self.assertEqual(health['status'], 'ok')
        res = client.send_message(chat_id='vip', sender_id='u1', text='你好', is_group=True)
        self.assertTrue(res['speak'])
        self.assertIn('mock', res['text'])
