"""Rate limiting.

Sliding window: record every call's timestamp and ignore what falls outside the window. A fixed
window lets twice the traffic through at the boundary, and one retry jitter at the checkout desk

Single-process; multi-instance deployments need a gateway. Do not add anything here beyond the lock.
"""

import time
import threading
from collections import deque

from ..errors import RateLimited


class SlidingWindow:
    def __init__(self, limit: int, window: float = 1.0, clock=time.monotonic):
        if limit <= 0:
            raise ValueError("limit 必须为正")
        if window <= 0:
            raise ValueError("window 必须为正")
        self.limit = limit
        self.window = float(window)
        self.clock = clock
        self._hits = deque()
        self._lock = threading.Lock()

    def _trim(self, now: float):
        edge = now - self.window
        while self._hits and self._hits[0] <= edge:
            self._hits.popleft()

    def try_acquire(self, n: int = 1) -> bool:
        if n <= 0:
            raise ValueError("n 必须为正")
        with self._lock:
            now = self.clock()
            self._trim(now)
            if len(self._hits) + n > self.limit:
                return False
            for _ in range(n):
                self._hits.append(now)
            return True

    def acquire(self, n: int = 1, key: str = ""):
        if not self.try_acquire(n):
            raise RateLimited(f"请求过于频繁: {key or 'default'}", key=key, limit=self.limit)
        return True

    def remaining(self) -> int:
        with self._lock:
            self._trim(self.clock())
            return max(0, self.limit - len(self._hits))

    def reset(self):
        with self._lock:
            self._hits.clear()


class Limiter:
    """One sliding window per key."""

    def __init__(self, limit: int, window: float = 1.0, clock=time.monotonic):
        self.limit = limit
        self.window = window
        self.clock = clock
        self._buckets = {}
        self._lock = threading.Lock()

    def bucket(self, key: str) -> SlidingWindow:
        with self._lock:
            win = self._buckets.get(key)
            if win is None:
                win = SlidingWindow(self.limit, self.window, self.clock)
                self._buckets[key] = win
            return win

    def acquire(self, key: str, n: int = 1):
        return self.bucket(key).acquire(n, key)

    def try_acquire(self, key: str, n: int = 1) -> bool:
        return self.bucket(key).try_acquire(n)

    def remaining(self, key: str) -> int:
        return self.bucket(key).remaining()

    def keys(self) -> list:
        return sorted(self._buckets)