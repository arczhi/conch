import unittest

from meridian.audit import AuditLog, redact
from meridian.api.middleware import Auth, body_limit, compose, request_id
from meridian.api.router import Request
from meridian.errors import Forbidden, Unauthorized, ValidationError
from meridian.infra.cache import KeyedCache, TTLCache


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def tick(self, dt):
        self.t += dt


class CacheTest(unittest.TestCase):
    def test_hit_and_miss(self):
        c = TTLCache(ttl=10)
        self.assertIsNone(c.get("a"))
        c.set("a", 1)
        self.assertEqual(c.get("a"), 1)
        self.assertEqual(c.stats()["hits"], 1)
        self.assertEqual(c.stats()["misses"], 1)

    def test_expires(self):
        clk = FakeClock()
        c = TTLCache(ttl=1.0, clock=clk)
        c.set("a", 1)
        clk.tick(1.01)
        self.assertIsNone(c.get("a"))

    def test_lru_eviction(self):
        c = TTLCache(ttl=100, maxsize=2)
        c.set("a", 1)
        c.set("b", 2)
        c.get("a")
        c.set("c", 3)
        self.assertEqual(c.get("b"), None)
        self.assertEqual(c.get("a"), 1)
        self.assertEqual(c.stats()["evictions"], 1)

    def test_get_or_set_only_calls_once(self):
        c = TTLCache(ttl=10)
        calls = []

        def producer():
            calls.append(1)
            return 42

        self.assertEqual(c.get_or_set("k", producer), 42)
        self.assertEqual(c.get_or_set("k", producer), 42)
        self.assertEqual(len(calls), 1)

    def test_prefix_invalidate(self):
        c = KeyedCache()
        c.set("report", "2026-12-11", value=1)
        c.set("report", "2026-12-12", value=2)
        c.set("sku", "FH-1", value=3)
        self.assertEqual(c.drop_domain("report"), 2)
        self.assertIsNone(c.get("report", "2026-12-11"))
        self.assertEqual(c.get("sku", "FH-1"), 3)

    def test_zero_ttl_rejected(self):
        with self.assertRaises(ValueError):
            TTLCache(ttl=0)


class AuditTest(unittest.TestCase):
    def test_record_and_query(self):
        log = AuditLog()
        log.record("amy", "order.cancel", "ord_1", before={"status": "placed"}, after={"status": "cancelled"})
        log.record("bob", "order.cancel", "ord_2")
        self.assertEqual(len(log.for_target("ord_1")), 1)
        self.assertEqual(len(log.by_actor("bob")), 1)
        self.assertEqual(log.entries[0]["after"]["status"], "cancelled")

    def test_redact_secrets(self):
        payload = {"api_key": "sk-123", "nested": {"token": "t"}, "ok": 1}
        out = redact(payload)
        self.assertEqual(out["api_key"], "***")
        self.assertEqual(out["nested"]["token"], "***")
        self.assertEqual(out["ok"], 1)

    def test_requires_actor(self):
        with self.assertRaises(ValidationError):
            AuditLog().record("", "x", "y")

    def test_sink_failure_swallowed(self):
        def boom(entry):
            raise RuntimeError("disk full")

        log = AuditLog(sink=boom)
        entry = log.record("amy", "x", "y")
        self.assertEqual(entry["actor"], "amy")

    def test_cap(self):
        log = AuditLog(max_entries=3)
        for i in range(5):
            log.record("amy", "x", f"t{i}")
        self.assertEqual(len(log.entries), 3)
        self.assertEqual(log.entries[0]["target"], "t2")


class MiddlewareTest(unittest.TestCase):
    def test_auth_resolves_actor(self):
        auth = Auth()
        token = auth.issue("amy", roles=("manager",))
        req = Request("GET", "/x", headers={"authorization": f"Bearer {token}"})
        auth.resolve(req)
        self.assertEqual(req.actor, "amy")
        self.assertIn("manager", req.roles)

    def test_auth_rejects_missing(self):
        with self.assertRaises(Unauthorized):
            Auth().resolve(Request("GET", "/x"))

    def test_auth_rejects_bad_token(self):
        with self.assertRaises(Unauthorized):
            Auth().resolve(Request("GET", "/x", headers={"authorization": "Bearer nope"}))

    def test_revoke(self):
        auth = Auth()
        token = auth.issue("amy")
        self.assertTrue(auth.revoke(token))
        with self.assertRaises(Unauthorized):
            auth.resolve(Request("GET", "/x", headers={"authorization": f"Bearer {token}"}))

    def test_require_role(self):
        auth = Auth()
        token = auth.issue("amy", roles=("cashier",))
        mw = auth.require_role("manager")
        with self.assertRaises(Forbidden):
            mw(Request("GET", "/x", headers={"authorization": f"Bearer {token}"}), None)

    def test_body_limit(self):
        mw = body_limit(16)
        mw(Request("POST", "/x", body="1234567890123456"), None)
        with self.assertRaises(ValidationError):
            mw(Request("POST", "/x", body="1" * 17), None)

    def test_compose_runs_in_order(self):
        seen = []
        m1 = lambda req, route: seen.append("a")     # noqa: E731
        m2 = lambda req, route: seen.append("b")     # noqa: E731
        compose(m1, m2)(Request("GET", "/x"), None)
        self.assertEqual(seen, ["a", "b"])

    def test_request_id_sets_attr(self):
        req = Request("GET", "/x")
        request_id(req, None)
        self.assertTrue(req.request_id.startswith("req_"))


if __name__ == "__main__":
    unittest.main()