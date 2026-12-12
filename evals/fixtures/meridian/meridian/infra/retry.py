"""Retry.

Only retry what is genuinely retryable: network blips, 5xx, rate limits. Retrying a business
error (bad argument, out of stock) ten thousand times is still wrong, so it must surface at once.

Callers must pass in an idempotent function - we cannot guarantee that for you - and we refuse
to retry anything marked non-retryable, so one charge does not become two.
"""

import time
import random

from ..errors import MeridianError

RETRYABLE_CODES = {"timeout", "unavailable", "rate_limited", "connection_reset"}


class Retryable(Exception):
    """Raised inside a retried action to say explicitly: this error may be retried."""


def is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, Retryable):
        return True
    if isinstance(exc, MeridianError):
        return exc.code in RETRYABLE_CODES
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return True
    return False


def call(fn, attempts: int = 3, base_delay: float = 0.05, max_delay: float = 1.0,
         on_retry=None, sleep=time.sleep, jitter: float = 0.1):
    """Retry fn() and return its result.

    attempts is the total number of tries, not the number of retries: attempts=3 means at most
    """
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    last = None
    for i in range(attempts):
        try:
            return fn()
        except BaseException as exc:      # noqa: BLE001  - inspect it, then re-raise as-is
            last = exc
            if not is_retryable(exc) or i == attempts - 1:
                raise
            if on_retry:
                on_retry(exc, i + 1)
            delay = min(max_delay, base_delay * (2 ** i))
            if jitter:
                delay += random.uniform(0, delay * jitter)
            sleep(delay)
    raise last      # unreachable in theory


def once(fn, *args, **kwargs):
    """No retry; a wrapper that just normalises the return type."""
    return fn(*args, **kwargs)