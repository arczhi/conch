import unittest
from decimal import Decimal

from meridian.money import Money
from meridian.model import Order, OrderLine, Warehouse
from meridian.pricing import Pricer, Discount, DiscountKind


def make():
    wh = Warehouse(code="WH-MAIN", name="main")
    line = OrderLine(sku="FH-1", qty=1, unit_price=Money.of("100.00"))
    return Order(id="o1", warehouse=wh, customer="c", lines=[line])


class BugTest(unittest.TestCase):
    def test_stacked_percent_uses_shrinking_base(self):
        d1 = Discount(code="VIP10", kind=DiscountKind.PERCENT, value="10", stackable=True, priority=1)
        d2 = Discount(code="ACT10", kind=DiscountKind.PERCENT, value="10", stackable=True, priority=2)
        q = Pricer([d1, d2]).quote(make())
        self.assertEqual(q.discount.minor, 1900)     # 10 + 9, not 20

    def test_single_discount_unchanged(self):
        d = Discount(code="VIP10", kind=DiscountKind.PERCENT, value="10")
        self.assertEqual(Pricer([d]).quote(make()).discount.minor, 1000)

    def test_mixed_fixed_after_percent(self):
        d1 = Discount(code="P50", kind=DiscountKind.PERCENT, value="50", stackable=True, priority=1)
        d2 = Discount(code="F20", kind=DiscountKind.FIXED, value="20", stackable=True, priority=2)
        q = Pricer([d1, d2]).quote(make())
        self.assertEqual(q.discount.minor, 7000)     # 50 + 20


if __name__ == "__main__":
    unittest.main()
