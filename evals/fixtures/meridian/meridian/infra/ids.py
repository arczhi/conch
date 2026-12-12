"""ID generation.

Monotonic within one process rather than uuid4 randomness - tests need to assert ordering.
When cross-process uniqueness is needed, add a uuid4 suffix; see new_id(durable=True).
"""

import itertools
import threading
import time
import uuid

_counter = itertools.count(1)
_lock = threading.Lock()


def new_id(prefix: str, durable: bool = False) -> str:
    if durable:
        return f"{prefix}_{uuid.uuid4().hex[:16]}"
    with _lock:
        n = next(_counter)
    return f"{prefix}_{int(time.time() * 1000):013d}_{n:04d}"


def reset_counter():
    """Tests only."""
    global _counter
    with _lock:
        _counter = itertools.count(1)


def short_id(prefix: str, n: int = 6) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:n]}"