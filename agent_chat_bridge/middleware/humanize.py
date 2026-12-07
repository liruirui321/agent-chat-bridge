"""Anti-ban send humanization, sliding-window rate limiting, and circuit breaker."""
from __future__ import annotations
import json
import os
from pathlib import Path
import random
import time

DEFAULT_MIN_DELAY = 1.5
DEFAULT_MAX_DELAY = 3.5
DEFAULT_MIN_GAP = 10.0
DEFAULT_MAX_PER_MIN = 6
DEFAULT_MAX_PER_HOUR = 120
DEFAULT_BREAKER_THRESHOLD = 3


def _disabled() -> bool:
    return os.environ.get('ACB_HUMANIZE_DISABLE', '').strip().lower() in ('1', 'true', 'yes')


def _atomic_write_json(path: Path, payload: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    raw = json.dumps(payload, sort_keys=True).encode('utf-8')
    fd = os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


def _read_json(path: Path, default: dict) -> dict:
    path = Path(path)
    if not path.exists() or path.is_symlink():
        return dict(default)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else dict(default)
    except (OSError, ValueError):
        return dict(default)


def compute_pre_send_delay(
    text: str = '',
    *,
    min_delay: float = DEFAULT_MIN_DELAY,
    max_delay: float = DEFAULT_MAX_DELAY,
) -> float:
    """Compute a human-like typing delay in seconds scaled subtly by message length."""
    if _disabled():
        return 0.0
    low = float(os.environ.get('ACB_HUMANIZE_MIN_DELAY', min_delay))
    high = max(low, float(os.environ.get('ACB_HUMANIZE_MAX_DELAY', max_delay)))
    base = random.uniform(low, high)
    length_bonus = min(1.7, len((text or '').strip()) * 0.015)
    return round(base + length_bonus, 3)


class RateLimiter:
    """Persistent sliding-window rate limiter preventing burst sends."""

    def __init__(
        self,
        root: str | Path,
        *,
        min_gap: float = DEFAULT_MIN_GAP,
        max_per_min: int = DEFAULT_MAX_PER_MIN,
        max_per_hour: int = DEFAULT_MAX_PER_HOUR,
    ):
        self.path = Path(root) / 'rate-limit.json'
        self.min_gap = float(os.environ.get('ACB_RATE_MIN_GAP', min_gap))
        self.max_per_min = int(os.environ.get('ACB_RATE_MAX_PER_MIN', max_per_min))
        self.max_per_hour = int(os.environ.get('ACB_RATE_MAX_PER_HOUR', max_per_hour))

    def next_wait(self, now: float | None = None) -> float:
        if _disabled():
            return 0.0
        now = time.time() if now is None else float(now)
        state = _read_json(self.path, {'timestamps': []})
        stamps = sorted(float(t) for t in state.get('timestamps', []) if now - float(t) < 3600.0)
        wait = 0.0
        if stamps:
            wait = max(wait, self.min_gap - (now - stamps[-1]))
        recent_min = [t for t in stamps if now - t < 60.0]
        if len(recent_min) >= self.max_per_min:
            wait = max(wait, 60.0 - (now - recent_min[0]) + 0.1)
        if len(stamps) >= self.max_per_hour:
            wait = max(wait, 3600.0 - (now - stamps[0]) + 0.1)
        return max(0.0, round(wait, 3))

    def record(self, now: float | None = None) -> None:
        if _disabled():
            return
        now = time.time() if now is None else float(now)
        state = _read_json(self.path, {'timestamps': []})
        stamps = [float(t) for t in state.get('timestamps', []) if now - float(t) < 3600.0]
        stamps.append(now)
        _atomic_write_json(self.path, {'timestamps': stamps[-self.max_per_hour * 2:]})

    def wait_and_record(self) -> float:
        if _disabled():
            return 0.0
        total_wait = 0.0
        while True:
            wait = self.next_wait()
            if wait <= 0:
                break
            step = min(wait, 30.0)
            time.sleep(step)
            total_wait += step
        self.record()
        return total_wait


class CircuitBreaker:
    """Trips after consecutive transport failures to avoid retry storms."""

    def __init__(self, root: str | Path, *, threshold: int = DEFAULT_BREAKER_THRESHOLD):
        self.path = Path(root) / 'circuit-breaker.json'
        self.threshold = int(os.environ.get('ACB_CIRCUIT_THRESHOLD', threshold))

    def status(self) -> dict:
        return _read_json(self.path, {'consecutive_failures': 0, 'open': False, 'last_reason': ''})

    def is_tripped(self) -> bool:
        if _disabled():
            return False
        return bool(self.status().get('open'))

    def record_success(self) -> None:
        st = self.status()
        if st.get('consecutive_failures') or st.get('open'):
            _atomic_write_json(self.path, {'consecutive_failures': 0, 'open': False, 'last_reason': ''})

    def record_failure(self, reason: str = '') -> dict:
        st = self.status()
        failures = int(st.get('consecutive_failures', 0)) + 1
        tripped = failures >= self.threshold
        payload = {
            'consecutive_failures': failures,
            'open': tripped,
            'last_reason': str(reason or '')[:200],
            'updated_at': time.time(),
        }
        _atomic_write_json(self.path, payload)
        return payload

    def reset(self) -> None:
        _atomic_write_json(self.path, {'consecutive_failures': 0, 'open': False, 'last_reason': ''})
