import datetime as dt
import unittest
from decimal import Decimal

from meridian.app import App
from meridian.catalog import Catalog, default_catalog
from meridian.clock import BusinessClock
from meridian.errors import Conflict, NotFound, ValidationError
from meridian.model import SKU
from meridian.money import Money, USD
from meridian.promotions import Promotion, Schedule, happy_hour, lunch_food
from meridian.pricing import DiscountKind
from meridian.service.settlement import SettlementService


TZ = dt.timezone(dt.timedelta(hours=8))


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.c = Catalog()
        self.c.add(SKU("FH-1", "雨伞", Money.of("19.90")), barcode="001", aliases=("umbrella",), tags=("rain",))

    def test_add_duplicate(self):
        with self.assertRaises(Conflict):
            self.c.add(SKU("FH-1", "雨伞", Money.of("19.90")))

    def test_barcode_conflict(self):
        with self.assertRaises(Conflict):
            self.c.add(SKU("FH-2", "另一把", Money.of("1.00")), barcode="001")

    def test_by_barcode(self):
        self.assertEqual(self.c.by_barcode("001").code, "FH-1")

    def test_search_by_alias(self):
        self.assertEqual([s.code for s in self.c.search("umbrella")], ["FH-1"])

    def test_search_by_name(self):
        self.assertEqual([s.code for s in self.c.search("雨伞")], ["FH-1"])

    def test_reprice_keeps_code(self):
        sku = self.c.reprice("FH-1", Money.of("25.00"))
        self.assertEqual(sku.price.minor, 2500)
        self.assertEqual(self.c.get("FH-1").price.minor, 2500)

    def test_reprice_currency_locked(self):
        with self.assertRaises(ValidationError):
            self.c.reprice("FH-1", Money.of("1.00", USD))

    def test_deactivate_hidden_from_search(self):
        self.c.deactivate("FH-1")
        self.assertEqual(self.c.search(""), [])
        self.assertEqual(len(self.c.search("", active_only=False)), 1)

    def test_tags(self):
        self.assertEqual(self.c.tags(), {"rain": ["FH-1"]})

    def test_remove(self):
        self.c.remove("FH-1")
        with self.assertRaises(NotFound):
            self.c.get("FH-1")

    def test_default_catalog_prices(self):
        c = default_catalog()
        self.assertEqual(c.get("FH-0007").price.minor, 1990)
        self.assertEqual(c.get("FOOD-0001").tax_rate, Decimal("0.13"))


class PromotionTest(unittest.TestCase):
    def setUp(self):
        self.clock = BusinessClock("Asia/Shanghai")

    def at(self, y, m, d, hh, mm=0):
        return dt.datetime(y, m, d, hh, mm, tzinfo=TZ)

    def test_happy_hour_window(self):
        p = happy_hour()
        self.assertTrue(p.active_at(self.clock, self.at(2026, 12, 11, 18, 30)))
        self.assertFalse(p.active_at(self.clock, self.at(2026, 12, 11, 17, 59)))
        self.assertFalse(p.active_at(self.clock, self.at(2026, 12, 11, 20, 0)))

    def test_weekday_filter(self):
        p = lunch_food()
        self.assertTrue(p.active_at(self.clock, self.at(2026, 12, 11, 12)))   # Friday
        self.assertFalse(p.active_at(self.clock, self.at(2026, 12, 12, 12)))  # Saturday

    def test_bad_window(self):
        with self.assertRaises(ValidationError):
            Promotion("X", DiscountKind.PERCENT, "5", start_hour=20, end_hour=18)

    def test_schedule_active(self):
        s = Schedule([happy_hour(), lunch_food()])
        codes = s.codes_at(self.clock, self.at(2026, 12, 11, 18, 10))
        self.assertEqual(codes, ["HAPPY20"])
        codes = s.codes_at(self.clock, self.at(2026, 12, 11, 12, 10))
        self.assertEqual(codes, ["LUNCH5"])

    def test_schedule_duplicate_code(self):
        s = Schedule([happy_hour()])
        with self.assertRaises(ValidationError):
            s.add(happy_hour())

    def test_remove(self):
        s = Schedule([happy_hour()])
        self.assertTrue(s.remove("HAPPY20"))
        self.assertFalse(s.remove("HAPPY20"))

    def test_to_discount_keeps_priority(self):
        d = happy_hour().to_discount()
        self.assertEqual((d.code, d.priority), ("HAPPY20", 100))


class SettlementTest(unittest.TestCase):
    def setUp(self):
        self.app = App(discounts=[])
        self.app.seed()
        self.svc = SettlementService(self.app.repo)

    def tearDown(self):
        self.app.close()

    def paid_order(self, amount, method="cash", when=None):
        from meridian.model import OrderLine

        o = self.app.orders.make_order("c", [OrderLine("FH-0007", 1, Money.of(amount))], when=when)
        self.app.orders.place(o)
        self.app.orders.pay(o, Money.of(amount), method=method, when=when)
        return o

    def test_expected_sums_by_method(self):
        shift = self.svc.open_shift("amy", Money.of("200.00"))
        self.paid_order("30.00", "cash")
        self.paid_order("50.00", "card")
        exp = self.svc.expected(shift)
        self.assertEqual(exp["cash"].minor, 3000)
        self.assertEqual(exp["card"].minor, 5000)

    def test_balanced_close(self):
        shift = self.svc.open_shift("amy", Money.of("200.00"))
        self.paid_order("30.00", "cash")
        result = self.svc.close_shift(shift.id, {"cash": Money.of("30.00")})
        self.assertTrue(result.balanced)

    def test_shortage_recorded(self):
        shift = self.svc.open_shift("amy", Money.of("200.00"))
        self.paid_order("30.00", "cash")
        result = self.svc.close_shift(shift.id, {"cash": Money.of("28.00")})
        self.assertFalse(result.balanced)
        self.assertEqual(result.diff["cash"].minor, -200)
        adjust = [e for e in self.app.repo.dump("ledger") if e["kind"] == "adjust"]
        self.assertEqual(adjust[0]["amount"], -200)

    def test_cannot_close_twice(self):
        shift = self.svc.open_shift("amy", Money.of("0.00"))
        self.svc.close_shift(shift.id, {})
        with self.assertRaises(Conflict):
            self.svc.close_shift(shift.id, {})

    def test_negative_float_rejected(self):
        with self.assertRaises(ValidationError):
            self.svc.open_shift("amy", Money.of("-1.00"))


if __name__ == "__main__":
    unittest.main()