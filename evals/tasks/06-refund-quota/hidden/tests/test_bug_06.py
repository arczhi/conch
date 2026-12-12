import unittest
from decimal import Decimal

from meridian.app import App
from meridian.errors import ExceededRefund
from meridian.model import OrderLine
from meridian.money import Money


class BugTest(unittest.TestCase):
    def setUp(self):
        self.app = App(discounts=[])
        self.app.seed()
        line = OrderLine(sku="FH-0007", qty=4, unit_price=Money.of("25.00"))
        self.order = self.app.orders.make_order("c", [line])
        self.app.orders.confirm_and_pay(self.order)

    def tearDown(self):
        self.app.close()

    def test_pending_refunds_count_against_quota(self):
        self.app.refunds.request(self.order, {"FH-0007": 3})
        with self.assertRaises(ExceededRefund):
            self.app.refunds.request(self.order, {"FH-0007": 2})

    def test_rejected_refund_returns_quota(self):
        r = self.app.refunds.request(self.order, {"FH-0007": 4})
        self.app.refunds.reject(r.id, "no")
        again = self.app.refunds.request(self.order, {"FH-0007": 4})
        self.assertEqual(again.total().minor, 10000)

    def test_settled_still_counts(self):
        r = self.app.refunds.request(self.order, {"FH-0007": 2})
        self.app.refunds.approve(r.id)
        self.app.refunds.settle(r.id)
        with self.assertRaises(ExceededRefund):
            self.app.refunds.request(self.order, {"FH-0007": 3})


if __name__ == "__main__":
    unittest.main()
