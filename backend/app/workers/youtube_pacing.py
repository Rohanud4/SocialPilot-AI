"""Single scheduler process. Poll cursors and reply idempotency live in SQL."""

import math
import time
from dataclasses import dataclass
from app.core.config import env


def setting(key, default, low, high):
    try:
        return min(high, max(low, int(env(key, str(default)))))
    except ValueError:
        return default


# A burst expires even when no dashboard is open. Normal restarts default to zero.
test_ends = time.monotonic() + setting("YOUTUBE_TEST_SECONDS", 0, 0, 900)


@dataclass
class Pace:
    pages: int = 1
    idle: int = 0
    failures: int = 0
    retry_at: float = 0
    interval: int = 60
    last_ok: str = ""

    def delay(self, channels, live, trial=False):
        # Estimate list requests from the last complete traversal, sharing the
        # production allowance across channels. Inserts use a separate reserve.
        fast = trial or (live and time.monotonic() < test_ends)
        budget = setting("YOUTUBE_LIST_READS_PER_DAY", 3000, 100, 10000)
        floor = math.ceil(86400 * self.pages * channels / budget)
        if fast:
            # Bounded burst. Slow down when pagination or multiple accounts
            # multiply the number of API requests per cycle.
            interval = setting("YOUTUBE_TEST_INTERVAL_SECONDS", 12, 10, 15)
            return max(interval * self.pages * channels, math.ceil(floor / 3))
        if not live:
            return max(floor, 60 * setting("POLL_MINUTES", 15, 1, 1440))
        return max(floor, 30 if self.idle < 6 else 60 if self.idle < 20 else 120)

    def success(self, started, pages, activity):
        self.pages = max(1, pages)
        self.last_ok = started
        self.idle = 0 if activity else self.idle + 1
        self.failures = 0
        self.retry_at = 0

    def failed(self, exc):
        self.failures += 1
        delay = min(900, 15 * 2 ** min(self.failures - 1, 6))
        if "quota exhausted" in str(exc).lower():
            delay = 3600
        elif "rate limit" in str(exc).lower():
            delay = max(60, delay)
        delay = max(delay, getattr(exc, "retry_after", 0))
        self.retry_at = time.monotonic() + delay
        return delay


states = {}


def status():
    return [
        {
            "last_success": p.last_ok or None,
            "interval_seconds": p.interval,
            "failures": p.failures,
            "backoff_seconds": max(0, math.ceil(p.retry_at - time.monotonic())),
        }
        for p in states.copy().values()
    ]
