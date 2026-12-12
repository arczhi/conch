import unittest
from decimal import Decimal

from meridian.app import App
from meridian.errors import ExceededRefund, Conflict
from meridian.model import OrderLine, OrderStatus
from meridian.money import Money


def line(sku, qty, price="10.00", tax="0"):
    return OrderLine(sku=sku, qty=qty, unit_price=Money.of(price), tax_rate=Decimal(tax))


class RefundTest(unittest.TestCase):
    def setUp(self):
        self.app = App(discounts=[])
        self.app.seed()
        self.order = self.app.orders.make_order("c1", [line("FH-0007", 4, "25.00")])
        self.app.orders.confirm_and_pay(self.order)

    def tearDown(self):
        self.app.close()

    def test_partial_refund_amount(self):
        r = self.app.refunds.request(self.order, {"FH-0007": 1})
        self.assertEqual(r.total().minor, 2500)

    def test_cannot_exceed_bought(self):
        with self.assertRaises(ExceededRefund):
            self.app.refunds.request(self.order, {"FH-0007": 5})

    def test_settle_moves_money(self):
        r = self.app.refunds.request(self.order, {"FH-0007": 2})
        self.app.refunds.approve(r.id)
        self.app.refunds.settle(r.id)
        fresh = self.app.orders.get(self.order.id)
        self.assertEqual(fresh.refunded().minor, 5000)
        self.assertEqual(fresh.refundable().minor, 5000)

    def test_settle_without_approve_fails(self):
        r = self.app.refunds.request(self.order, {"FH-0007": 1})
        with self.assertRaises(Exception):
            self.app.refunds.settle(r.id)

    def test_reject_frees_quota(self):
        r = self.app.refunds.request(self.order, {"FH-0007": 4})
        self.app.refunds.reject(r.id, "no")
        again = self.app.refunds.request(self.order, {"FH-0007": 4})
        self.assertEqual(again.total().minor, 10000)

    def test_settle_restocks(self):
        before = self.app.inventory.get("FH-0007").on_hand
        r = self.app.refunds.request(self.order, {"FH-0007": 1})
        self.app.refunds.approve(r.id)
        self.app.refunds.settle(r.id, restock=True)
        self.assertEqual(self.app.inventory.get("FH-0007").on_hand, before + 1)

    def test_ledger_has_refund_entry(self):
        r = self.app.refunds.request(self.order, {"FH-0007": 1})
        self.app.refunds.approve(r.id)
        self.app.refunds.settle(r.id)
        kinds = [e.kind for e in self.app.orders.history(self.order.id)]
        self.assertEqual(kinds, ["charge", "refund"])

    def test_refund_amount_uses_line_total_with_tax(self):
        o = self.app.orders.make_order("c2", [line("FH-0102", 2, "50.00", "0.13")])
        self.app.orders.confirm_and_pay(o)
        r = self.app.refunds.request(o, {"FH-0102": 1})
        # 50 + 6.5 = 56.50
        self.assertEqual(r.total().minor, 5650)

    def test_cannot_refund_unpaid(self):
        o = self.app.orders.make_order("c3", [line("FH-0007", 1)])
        self.app.orders.place(o)
        with self.assertRaises(Conflict):
            self.app.refunds.request(o, {"FH-0007": 1})

    def test_settled_total(self):
        r = self.app.refunds.request(self.order, {"FH-0007": 2})
        self.app.refunds.approve(r.id)
        self.app.refunds.settle(r.id)
        self.assertEqual(self.app.refunds.settled_total(self.order.id).minor, 5000)


if __name__ == "__main__":
    unittest.main()