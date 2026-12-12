import unittest
from decimal import Decimal

from meridian.money import Money
from meridian.model import Order, OrderLine, Warehouse
from meridian.pricing import (Pricer, Discount, DiscountKind, select_discounts,
                              compute_discount_total, apply_discount)


def line(sku, qty, price, tax="0"):
    return OrderLine(sku=sku, qty=qty, unit_price=Money.of(price), tax_rate=Decimal(tax))


def order(*lines):
    return Order(id="o1", warehouse=Warehouse(code="WH-MAIN", name="main"), customer="c", lines=list(lines))


class PricingBase(unittest.TestCase):
    def setUp(self):
        self.wh = Warehouse(code="WH-MAIN", name="main")

    def make(self, *lines, **kw):
        return Order(id=kw.pop("id", "o1"), warehouse=self.wh, customer="c", lines=list(lines), **kw)


class DiscountSelectTest(PricingBase):
    def test_exclusive_takes_best(self):
        o = self.make(line("FH-1", 1, "100.00"))
        a = Discount(code="A", kind=DiscountKind.PERCENT, value="5", stackable=False)
        b = Discount(code="B", kind=DiscountKind.PERCENT, value="20", stackable=False)
        chosen = select_discounts(o, [a, b])
        self.assertEqual([d.code for d in chosen], ["B"])

    def test_stackable_all_kept(self):
        o = self.make(line("FH-1", 1, "100.00"))
        a = Discount(code="A", kind=DiscountKind.PERCENT, value="5")
        b = Discount(code="B", kind=DiscountKind.FIXED, value="10")
        self.assertEqual([d.code for d in select_discounts(o, [a, b])], ["A", "B"])

    def test_min_subtotal_filters(self):
        o = self.make(line("FH-1", 1, "50.00"))
        d = Discount(code="FULL100", kind=DiscountKind.FIXED, value="10", min_subtotal=Money.of("100"))
        self.assertEqual(select_discounts(o, [d]), [])

    def test_category_filter(self):
        o = self.make(line("FOOD-1", 1, "10.00"))
        d = Discount(code="ELEC", kind=DiscountKind.PERCENT, value="5", categories=("elec",))
        self.assertEqual(select_discounts(o, [d]), [])


class DiscountAmountTest(PricingBase):
    def test_fixed_capped_by_base(self):
        o = self.make(line("FH-1", 1, "30.00"))
        d = Discount(code="BIG", kind=DiscountKind.FIXED, value="100", stackable=False)
        self.assertEqual(compute_discount_total(o, [d]).minor, 3000)

    def test_apply_discount_allocates_to_lines(self):
        o = self.make(line("FH-1", 1, "10.00"), line("FH-2", 1, "20.00"))
        out = apply_discount(o, Money.of("3.00"))
        self.assertEqual([l.discount.minor for l in out], [100, 200])
        self.assertEqual(sum(l.discount.minor for l in out), 300)

    def test_apply_keeps_original(self):
        o = self.make(line("FH-1", 1, "10.00"))
        apply_discount(o, Money.of("1.00"))
        self.assertEqual(o.lines[0].discount.minor, 0)


class QuoteTest(PricingBase):
    def test_total_equals_lines_sum(self):
        pricer = Pricer([])
        o = self.make(line("FH-1", 3, "19.90", tax="0.13"), line("FOOD-1", 1, "5.00"))
        q = pricer.quote(o)
        self.assertEqual(q.total.minor, sum(l.total().minor for l in q.lines))

    def test_discount_allocation_preserves_total(self):
        pricer = Pricer([Discount(code="FIX", kind=DiscountKind.FIXED, value="1.00", stackable=False)])
        o = self.make(line("FH-1", 1, "10.00"), line("FH-2", 1, "10.00"), line("FH-3", 1, "10.00"))
        q = pricer.quote(o)
        self.assertEqual(q.discount.minor, 100)
        self.assertEqual(sum(l.discount.minor for l in q.lines), 100)

    def test_empty_order_rejected(self):
        with self.assertRaises(Exception):
            Pricer([]).quote(self.make())


if __name__ == "__main__":
    unittest.main()