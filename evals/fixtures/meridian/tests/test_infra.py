import time
import unittest

from meridian.errors import RateLimited, ValidationError
from meridian.infra.retry import call, Retryable, is_retryable
from meridian.infra.ratelimit import Limiter, SlidingWindow


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def tick(self, dt):
        self.t += dt


class RetryTest(unittest.TestCase):
    def test_returns_first_success(self):
        calls = []

        def fn():
            calls.append(1)
            return "ok"

        self.assertEqual(call(fn, attempts=3, jitter=0), "ok")
        self.assertEqual(len(calls), 1)

    def test_retries_then_succeeds(self):
        state = {"n": 0}

        def fn():
            state["n"] += 1
            if state["n"] < 3:
                raise Retryable("flaky")
            return state["n"]

        self.assertEqual(call(fn, attempts=5, base_delay=0, jitter=0), 3)

    def test_gives_up_after_attempts(self):
        state = {"n": 0}

        def fn():
            state["n"] += 1
            raise Retryable("always")

        with self.assertRaises(Retryable):
            call(fn, attempts=3, base_delay=0, jitter=0)
        self.assertEqual(state["n"], 3)

    def test_business_error_not_retried(self):
        state = {"n": 0}

        def fn():
            state["n"] += 1
            raise ValidationError("bad input")

        with self.assertRaises(ValidationError):
            call(fn, attempts=4, base_delay=0, jitter=0)
        self.assertEqual(state["n"], 1)

    def test_is_retryable_rules(self):
        self.assertTrue(is_retryable(Retryable("x")))
        self.assertTrue(is_retryable(TimeoutError()))
        self.assertFalse(is_retryable(ValidationError("x")))


class RateLimitTest(unittest.TestCase):
    def test_window_slides(self):
        clk = FakeClock()
        win = SlidingWindow(limit=2, window=1.0, clock=clk)
        self.assertTrue(win.try_acquire())
        self.assertTrue(win.try_acquire())
        self.assertFalse(win.try_acquire())
        clk.tick(0.6)
        self.assertFalse(win.try_acquire())
        clk.tick(0.5)          # the first two have left the window
        self.assertTrue(win.try_acquire())
        self.assertTrue(win.try_acquire())
        self.assertFalse(win.try_acquire())

    def test_boundary_does_not_double_burst(self):
        """2 requests before and after the boundary: a fixed window lets them through, sliding does not."""
        clk = FakeClock()
        win = SlidingWindow(limit=2, window=1.0, clock=clk)
        self.assertTrue(win.try_acquire())
        self.assertTrue(win.try_acquire())
        clk.tick(0.99)
        self.assertFalse(win.try_acquire())      # still blocked before the boundary
        clk.tick(0.02)                           # t=1.01
        self.assertEqual(win.remaining(), 2)     # the old requests really did leave the window
        self.assertTrue(win.try_acquire())
        self.assertTrue(win.try_acquire())
        self.assertFalse(win.try_acquire())

    def test_acquire_raises(self):
        clk = FakeClock()
        win = SlidingWindow(limit=1, window=1.0, clock=clk)
        win.acquire()
        with self.assertRaises(RateLimited):
            win.acquire()

    def test_remaining(self):
        clk = FakeClock()
        win = SlidingWindow(limit=3, window=1.0, clock=clk)
        win.acquire(2)
        self.assertEqual(win.remaining(), 1)
        clk.tick(1.1)
        self.assertEqual(win.remaining(), 3)

    def test_limiter_per_key(self):
        clk = FakeClock()
        lim = Limiter(limit=1, window=1.0, clock=clk)
        lim.acquire("a")
        with self.assertRaises(RateLimited):
            lim.acquire("a")
        lim.acquire("b")       # another key is unaffected
        self.assertEqual(lim.keys(), ["a", "b"])

    def test_reset(self):
        clk = FakeClock()
        lim = Limiter(limit=1, window=1.0, clock=clk)
        lim.acquire("a")
        lim.bucket("a").reset()
        lim.acquire("a")


if __name__ == "__main__":
    unittest.main()