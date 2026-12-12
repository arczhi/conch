import datetime as dt
import unittest
from decimal import Decimal

from meridian.app import App
from meridian.errors import InsufficientStock, InvalidTransition, ValidationError
from meridian.model import OrderLine, OrderStatus
from meridian.money import Money


def make_app():
    app = App()
    app.seed()
    return app


def line(sku, qty, price="10.00", tax="0"):
    return OrderLine(sku=sku, qty=qty, unit_price=Money.of(price), tax_rate=Decimal(tax))


class CheckoutTest(unittest.TestCase):
    def setUp(self):
        self.app = make_app()

    def tearDown(self):
        self.app.close()

    def test_place_reserves_stock(self):
        order = self.app.orders.make_order("c1", [line("FH-0007", 2)])
        self.app.orders.place(order)
        self.assertEqual(self.app.inventory.available("FH-0007"), 38)
        self.assertEqual(order.status, OrderStatus.PLACED)

    def test_place_twice_with_same_key_returns_same_order(self):
        o1 = self.app.orders.make_order("c1", [line("FH-0007", 2)])
        self.app.orders.place(o1, idempotency_key="k1")
        o2 = self.app.orders.make_order("c1", [line("FH-0007", 2)])
        again = self.app.orders.place(o2, idempotency_key="k1")
        self.assertEqual(again.id, o1.id)
        self.assertEqual(self.app.inventory.available("FH-0007"), 38)

    def test_place_failure_releases_stock(self):
        o = self.app.orders.make_order("c1", [line("FH-0007", 2)], note="x" * 10)
        original = self.app.repo.save_order

        def boom(order):
            raise RuntimeError("db down")

        self.app.repo.save_order = boom
        with self.assertRaises(RuntimeError):
            self.app.orders.place(o)
        self.app.repo.save_order = original
        self.assertEqual(self.app.inventory.available("FH-0007"), 40)

    def test_insufficient_stock(self):
        with self.assertRaises(InsufficientStock):
            self.app.orders.place(self.app.orders.make_order("c1", [line("FH-0007", 999)]))

    def test_duplicate_sku_lines_aggregate_for_stock(self):
        o = self.app.orders.make_order("c1", [line("FH-0007", 25), line("FH-0007", 20)])
        with self.assertRaises(InsufficientStock):
            self.app.orders.place(o)
        self.assertEqual(self.app.inventory.available("FH-0007"), 40)

    def test_pay_marks_paid_when_covered(self):
        o = self.app.orders.make_order("c1", [line("FH-0007", 1, "10.00")])
        self.app.orders.place(o)
        self.app.orders.pay(o, Money.of("10.00"))
        self.assertEqual(o.status, OrderStatus.PAID)

    def test_partial_payment_does_not_mark_paid(self):
        o = self.app.orders.make_order("c1", [line("FH-0007", 1, "10.00")])
        self.app.orders.place(o)
        self.app.orders.pay(o, Money.of("4.00"))
        self.assertEqual(o.status, OrderStatus.PLACED)
        self.assertEqual(o.refundable().minor, 400)

    def test_cancel_releases_reservation(self):
        o = self.app.orders.make_order("c1", [line("FH-0007", 5)])
        self.app.orders.place(o)
        self.app.orders.cancel(o, reason="test")
        self.assertEqual(self.app.inventory.available("FH-0007"), 40)
        self.assertEqual(o.status, OrderStatus.CANCELLED)

    def test_ship_commits_stock(self):
        o = self.app.orders.make_order("c1", [line("FH-0007", 5)])
        self.app.orders.confirm_and_pay(o)
        self.app.orders.start_picking(o)
        self.app.orders.ship(o)
        rec = self.app.inventory.get("FH-0007")
        self.assertEqual((rec.on_hand, rec.reserved), (35, 0))

    def test_cannot_pay_cancelled(self):
        o = self.app.orders.make_order("c1", [line("FH-0007", 1)])
        self.app.orders.place(o)
        self.app.orders.cancel(o)
        with self.assertRaises(Exception):
            self.app.orders.pay(o, Money.of("10.00"))

    def test_transition_table(self):
        o = self.app.orders.make_order("c1", [line("FH-0007", 1, "10.00")])
        self.app.orders.place(o)
        with self.assertRaises(InvalidTransition):
            o.transition(OrderStatus.COMPLETED)

    def test_history_has_charge(self):
        o = self.app.orders.make_order("c1", [line("FH-0007", 1, "10.00")])
        self.app.orders.confirm_and_pay(o)
        kinds = [e.kind for e in self.app.orders.history(o.id)]
        self.assertEqual(kinds, ["charge"])

    def test_empty_customer_rejected(self):
        with self.assertRaises(ValidationError):
            self.app.orders.make_order("", [line("FH-0007", 1)])


if __name__ == "__main__":
    unittest.main()