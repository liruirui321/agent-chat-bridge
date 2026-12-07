from pathlib import Path
import tempfile
import unittest

from agent_chat_bridge.middleware import (
    CircuitBreaker,
    MemeCatalog,
    RateLimiter,
    compute_pre_send_delay,
    extract_meme_tag,
    sanitize_plain_text,
)


class HumanizeAndStyleTests(unittest.TestCase):
    def test_sanitize_plain_text_and_meme_extraction(self):
        raw = '# 标题\n**重点** 和 `code`\n- 条目 [官网](https://example.com)\n[meme:smile]'
        cleaned_meme, tag = extract_meme_tag(raw)
        self.assertEqual(tag, 'smile')
        plain = sanitize_plain_text(cleaned_meme)
        self.assertNotIn('**', plain)
        self.assertNotIn('# ', plain)
        self.assertIn('官网 (https://example.com)', plain)

        with tempfile.TemporaryDirectory() as td:
            (Path(td) / 'wave.png').write_bytes(b'fake')
            cat = MemeCatalog(td)
            self.assertEqual(cat.labels, ['wave'])

    def test_rate_limiter_and_circuit_breaker(self):
        with tempfile.TemporaryDirectory() as td:
            limiter = RateLimiter(td, min_gap=15.0, max_per_min=2, max_per_hour=10)
            self.assertEqual(limiter.next_wait(now=100.0), 0.0)
            limiter.record(now=100.0)
            wait = limiter.next_wait(now=105.0)
            self.assertGreater(wait, 9.0)
            self.assertEqual(limiter.next_wait(now=120.0), 0.0)

            breaker = CircuitBreaker(td, threshold=2)
            self.assertFalse(breaker.is_tripped())
            breaker.record_failure('err1')
            self.assertFalse(breaker.is_tripped())
            breaker.record_failure('err2')
            self.assertTrue(breaker.is_tripped())
            breaker.record_success()
            self.assertFalse(breaker.is_tripped())

            delay = compute_pre_send_delay('hello world', min_delay=0.1, max_delay=0.2)
            self.assertGreaterEqual(delay, 0.1)
