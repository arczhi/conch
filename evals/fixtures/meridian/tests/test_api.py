import json
import unittest
from decimal import Decimal

from meridian.app import App
from meridian.api.router import Router, Request, Response
from meridian.errors import ValidationError, NotFound


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.r = Router()
        self.r.get("/ping", lambda req, **_: {"pong": True})
        self.r.get("/items/:id", lambda req, id: {"id": id})
        self.r.post("/items", lambda req, **_: ({"created": True}, 201))

    def call(self, method, path, body=None, query=None):
        return self.r.handle(Request(method, path, body or {}, query or {}))

    def test_simple(self):
        self.assertEqual(self.call("GET", "/ping").body, {"pong": True})

    def test_path_param(self):
        self.assertEqual(self.call("GET", "/items/abc").body, {"id": "abc"})

    def test_query_string_stripped(self):
        self.assertEqual(self.call("GET", "/items/9?x=1").body, {"id": "9"})

    def test_not_found(self):
        resp = self.call("GET", "/nope")
        self.assertEqual(resp.status, 404)
        self.assertEqual(resp.body["error"]["code"], "not_found")

    def test_method_not_allowed_message(self):
        resp = self.call("DELETE", "/items")
        self.assertIn("方法不允许", resp.body["error"]["message"])

    def test_status_tuple(self):
        self.assertEqual(self.call("POST", "/items").status, 201)

    def test_domain_error_mapped(self):
        self.r.get("/boom", lambda req, **_: (_ for _ in ()).throw(ValidationError("bad")))
        resp = self.call("GET", "/boom")
        self.assertEqual(resp.status, 400)
        self.assertEqual(resp.body["error"]["message"], "bad")

    def test_unhandled_hidden(self):
        self.r.get("/crash", lambda req, **_: 1 / 0)
        resp = self.call("GET", "/crash")
        self.assertEqual(resp.status, 500)
        self.assertNotIn("ZeroDivision", json.dumps(resp.body))

    def test_debug_exposes_detail(self):
        r = Router(debug=True)
        r.get("/crash", lambda req, **_: 1 / 0)
        resp = r.handle(Request("GET", "/crash"))
        self.assertIn("division", resp.body["error"]["detail"])

    def test_stats(self):
        self.call("GET", "/ping")
        self.call("GET", "/nope")
        self.assertEqual(self.r.stats["hits"], 2)
        self.assertEqual(self.r.stats["errors"], 1)


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.app.seed()

    def tearDown(self):
        self.app.close()

    def post(self, path, body):
        return self.app.call("POST", path, body)

    def test_create_order(self):
        resp = self.post("/orders", {
            "customer": "张三",
            "lines": [{"sku": "FH-0007", "qty": 2, "unit_price": "19.90", "tax_rate": "13"}],
        })
        self.assertEqual(resp.status, 201)
        self.assertEqual(resp.body["order"]["items"], 2)

    def test_create_order_missing_field(self):
        resp = self.post("/orders", {"lines": []})
        self.assertEqual(resp.status, 400)

    def test_list_orders_pagination(self):
        for i in range(5):
            self.post("/orders", {"customer": f"c{i}",
                                  "lines": [{"sku": "FH-0007", "qty": 1, "unit_price": "10.00"}]})
        page1 = self.app.call("GET", "/orders", query={"page": "1", "size": "2"}).body
        page2 = self.app.call("GET", "/orders", query={"page": "2", "size": "2"}).body
        self.assertEqual(len(page1["orders"]), 2)
        self.assertEqual(page1["total"], 5)
        ids1 = {o["id"] for o in page1["orders"]}
        ids2 = {o["id"] for o in page2["orders"]}
        self.assertEqual(ids1 & ids2, set())

    def test_list_rejects_bad_page(self):
        resp = self.app.call("GET", "/orders", query={"page": "0"})
        self.assertEqual(resp.status, 400)

    def test_stock_flow(self):
        resp = self.post("/stock/FH-0007/receive", {"qty": 5})
        self.assertEqual(resp.body["stock"]["on_hand"], 45)

    def test_refund_flow(self):
        created = self.post("/orders", {"customer": "c",
                                        "lines": [{"sku": "FH-0007", "qty": 2, "unit_price": "10.00"}]})
        oid = created.body["order"]["id"]
        self.post(f"/orders/{oid}/pay", {"amount": "20.00"})
        r = self.post(f"/orders/{oid}/refunds", {"lines": [{"sku": "FH-0007", "qty": 1}]})
        self.assertEqual(r.status, 201)
        rid = r.body["refund"]["id"]
        self.assertEqual(self.post(f"/refunds/{rid}/approve", {}).status, 200)
        self.assertEqual(self.post(f"/refunds/{rid}/settle", {}).status, 200)

    def test_report_endpoint(self):
        resp = self.app.call("GET", "/reports/daily", query={"day": "2026-12-12"})
        self.assertEqual(resp.status, 200)
        self.assertIn("report", resp.body)

    def test_unknown_warehouse(self):
        resp = self.post("/orders", {"customer": "c", "warehouse": "WH-X",
                                     "lines": [{"sku": "FH-0007", "qty": 1, "unit_price": "1.00"}]})
        self.assertEqual(resp.status, 404)


if __name__ == "__main__":
    unittest.main()