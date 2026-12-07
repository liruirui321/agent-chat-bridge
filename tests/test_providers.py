import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from agent_chat_bridge.providers import (
    AntigravityProvider,
    ClaudeCodeProvider,
    CodexProvider,
    GenericCLIProvider,
    MockProvider,
    OpenAICompatProvider,
    ProviderError,
    ThreadStore,
    create_provider,
)


class _FakeHTTPResp:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode('utf-8')

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class ProviderTests(unittest.TestCase):
    def test_cli_providers_build_expected_commands_and_persist_threads(self):
        with tempfile.TemporaryDirectory() as td:
            threads = ThreadStore(Path(td) / 'threads.json')
            seen_cmds = []

            def fake_runner(cmd, **_kwargs):
                seen_cmds.append(cmd)
                return subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout=json.dumps({'result': 'ok reply', 'session_id': 'sess-42'}),
                    stderr='',
                )

            agy = AntigravityProvider(model='gemini-3-flash', effort='medium', threads=threads, runner=fake_runner)
            res = agy.complete([{'role': 'user', 'content': 'hi'}], chat_id='g1')
            self.assertEqual(res.text, 'ok reply')
            self.assertEqual(res.thread_id, 'sess-42')
            self.assertEqual(threads.get('g1'), 'sess-42')

            # Second turn should pass --conversation sess-42
            agy.complete([{'role': 'user', 'content': 'again'}], chat_id='g1')
            self.assertIn('--conversation', seen_cmds[1])
            self.assertIn('sess-42', seen_cmds[1])

            codex = CodexProvider(model='gpt-5', threads=threads, runner=fake_runner)
            codex.complete([{'role': 'user', 'content': 'code'}], chat_id='g2')
            self.assertEqual(Path(seen_cmds[2][0]).name, 'codex')
            self.assertEqual(seen_cmds[2][1], 'exec')

            claude = ClaudeCodeProvider(model='sonnet', threads=threads, runner=fake_runner)
            claude.complete([{'role': 'user', 'content': 'review'}], chat_id='g3')
            self.assertIn('--output-format', seen_cmds[3])

            gen = GenericCLIProvider('myagent --session {session_id} --ask {prompt}', threads=threads, runner=fake_runner)
            gen.complete([{'role': 'user', 'content': 'ping'}], chat_id='g1')
            self.assertIn('sess-42', seen_cmds[4])

    def test_openai_compat_provider_and_error_redaction(self):
        seen_headers = {}

        def fake_urlopen(req, timeout=10):
            del timeout
            seen_headers.update(dict(req.header_items()))
            return _FakeHTTPResp({'choices': [{'message': {'content': 'hello from api'}}]})

        p = OpenAICompatProvider(base_url='https://api.example.com/v1', model='test-m', api_key='sk-secret-xyz', urlopen=fake_urlopen)
        res = p.complete([{'role': 'user', 'content': 'hey'}], system_prompt='sys')
        self.assertEqual(res.text, 'hello from api')
        self.assertEqual(seen_headers.get('Authorization'), 'Bearer sk-secret-xyz')

        def fail_urlopen(_req, timeout=10):
            del timeout
            raise OSError('connection error with sk-secret-xyz')

        p_bad = OpenAICompatProvider(api_key='sk-secret-xyz', urlopen=fail_urlopen)
        with self.assertRaises(ProviderError) as ctx:
            p_bad.complete([{'role': 'user', 'content': 'hey'}])
        self.assertNotIn('sk-secret-xyz', str(ctx.exception))

    def test_mock_provider_and_factory(self):
        p = create_provider({'type': 'mock'})
        self.assertIsInstance(p, MockProvider)
        r = p.complete([{'role': 'user', 'content': '测试插件 hello'}])
        self.assertIn('[[ECHO:测试插件 hello]]', r.text)
        rj = p.complete([{'role': 'user', 'content': 'hello'}], json_mode=True)
        parsed = json.loads(rj.text)
        self.assertTrue(parsed['speak'])
