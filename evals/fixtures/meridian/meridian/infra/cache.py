"""In-process cache.

Only for read-heavy, expensive things: daily reports, SKU price tables, FX rates. Writes must
invalidate explicitly. No background thread and no TTL sweeper - expiry is checked on read.

Never cache order objects: an order mutates, and a cached copy is a second source of truth.
"""

import threading
import time
from collections import OrderedDict


class TTLCache:
    def __init__(self, ttl: float = 60.0, maxsize: int = 512, clock=time.monotonic):
        if ttl <= 0:
            raise ValueError("ttl 必须为正")
        if maxsize <= 0:
            raise ValueError("maxsize 必须为正")
        self.ttl = float(ttl)
        self.maxsize = maxsize
        self.clock = clock
        self._data = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def get(self, key, default=None):
        with self._lock:
            item = self._data.get(key)
            if item is None:
                self.misses += 1
                return default
            value, expires_at = item
            if expires_at <= self.clock():
                del self._data[key]
                self.misses += 1
                return default
            self._data.move_to_end(key)
            self.hits += 1
            return value

    def set(self, key, value, ttl: float = None):
        with self._lock:
            expires_at = self.clock() + (self.ttl if ttl is None else ttl)
            if key in self._data:
                del self._data[key]
            self._data[key] = (value, expires_at)
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)
                self.evictions += 1
        return value

    def get_or_set(self, key, producer, ttl: float = None):
        sentinel = object()
        hit = self.get(key, sentinel)
        if hit is not sentinel:
            return hit
        value = producer()
        return self.set(key, value, ttl)

    def invalidate(self, key) -> bool:
        with self._lock:
            return self._data.pop(key, None) is not None

    def invalidate_prefix(self, prefix: str) -> int:
        with self._lock:
            doomed = [k for k in self._data if str(k).startswith(prefix)]
            for k in doomed:
                del self._data[k]
            return len(doomed)

    def clear(self):
        with self._lock:
            self._data.clear()

    def stats(self) -> dict:
        total = self.hits + self.misses
        return {
            "size": len(self._data),
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 3) if total else 0.0,
            "evictions": self.evictions,
        }


class KeyedCache:
    """A cache wrapper partitioned by domain, so invalidation needs no string prefixes."""

    def __init__(self, ttl: float = 60.0, maxsize: int = 512):
        self.inner = TTLCache(ttl=ttl, maxsize=maxsize)

    @staticmethod
    def key(domain: str, *parts) -> str:
        return ":".join([domain] + [str(p) for p in parts])

    def get(self, domain, *parts, default=None):
        return self.inner.get(self.key(domain, *parts), default)

    def set(self, domain, *parts, value=None, ttl=None):
        return self.inner.set(self.key(domain, *parts), value, ttl=ttl)

    def drop(self, domain, *parts):
        return self.inner.invalidate(self.key(domain, *parts))

    def drop_domain(self, domain: str) -> int:
        return self.inner.invalidate_prefix(domain + ":")

    def stats(self):
        return self.inner.stats()