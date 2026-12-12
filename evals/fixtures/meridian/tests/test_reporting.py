import datetime as dt
import unittest
from decimal import Decimal

from meridian.app import App
from meridian.clock import BusinessClock, parse_day
from meridian.model import OrderLine
from meridian.money import Money


UTC = dt.timezone.utc


def line(sku, qty, price="10.00"):
    return OrderLine(sku=sku, qty=qty, unit_price=Money.of(price))


def at(y, m, d, hh, mm=0):
    """Build in local time, then store as UTC."""
    return dt.datetime(y, m, d, hh, mm, tzinfo=dt.timezone(dt.timedelta(hours=8))).astimezone(UTC)


class ClockTest(unittest.TestCase):
    def test_business_date_shifts_before_opening(self):
        c = BusinessClock("Asia/Shanghai", start_hour=8)
        # local 2026-12-12 03:00 -> belongs to 12-11
        self.assertEqual(c.business_date(at(2026, 12, 12, 3)), dt.date(2026, 12, 11))

    def test_business_date_after_opening(self):
        c = BusinessClock("Asia/Shanghai", start_hour=8)
        self.assertEqual(c.business_date(at(2026, 12, 12, 9)), dt.date(2026, 12, 12))

    def test_day_range_is_utc_and_half_open(self):
        c = BusinessClock("Asia/Shanghai", start_hour=8)
        start, end = c.day_range(dt.date(2026, 12, 12))
        self.assertEqual(start, dt.datetime(2026, 12, 12, 0, 0, tzinfo=UTC))
        self.assertEqual(end, dt.datetime(2026, 12, 13, 0, 0, tzinfo=UTC))
        self.assertEqual((end - start).total_seconds(), 86400)

    def test_shift_days_skips_weekend(self):
        c = BusinessClock("Asia/Shanghai")
        # 2026-12-11 is a Friday
        self.assertEqual(c.shift_days(dt.date(2026, 12, 11), 1), dt.date(2026, 12, 14))

    def test_holidays(self):
        c = BusinessClock("Asia/Shanghai", holidays=["2026-12-14"])
        self.assertFalse(c.is_business_day(dt.date(2026, 12, 14)))
        self.assertEqual(c.next_business_day(dt.date(2026, 12, 11)), dt.date(2026, 12, 15))

    def test_parse_day_rejects_other_formats(self):
        with self.assertRaises(Exception):
            parse_day("12/12/2026")


class ReportingTest(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.app.seed()

    def tearDown(self):
        self.app.close()

    def order_at(self, when, qty=1, price="10.00"):
        o = self.app.orders.make_order("c", [line("FH-0007", qty, price)], when=when)
        self.app.orders.place(o)
        self.app.orders.pay(o, o.total(), when=when)
        return o

    def test_utc_vs_local_boundary(self):
        """Local 12-12 09:00 = UTC 12-12 01:00, same day on both; but local 08:30 = 00:30 UTC is still 12-12."""
        self.order_at(at(2026, 12, 12, 9))
        self.assertEqual(self.app.reporter.daily(dt.date(2026, 12, 11)).to_dict()["orders"], 0)
        self.assertEqual(self.app.reporter.daily(dt.date(2026, 12, 12)).to_dict()["orders"], 1)

    def test_daily_totals(self):
        self.order_at(at(2026, 12, 12, 10), qty=2, price="10.00")
        report = self.app.reporter.daily(dt.date(2026, 12, 12)).to_dict()
        self.assertEqual(report["orders"], 1)
        self.assertEqual(report["items"], 2)
        self.assertEqual(report["gross"], "20.00 CNY")

    def test_cancelled_not_counted(self):
        o = self.app.orders.make_order("c", [line("FH-0007", 1)], when=at(2026, 12, 12, 10))
        self.app.orders.place(o)
        self.app.orders.cancel(o)
        self.assertEqual(self.app.reporter.daily(dt.date(2026, 12, 12)).to_dict()["orders"], 0)

    def test_range_daily_length(self):
        rows = self.app.reporter.range_daily(dt.date(2026, 12, 10), dt.date(2026, 12, 13))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["day"], "2026-12-10")

    def test_by_hour_uses_local_hour(self):
        self.order_at(at(2026, 12, 12, 9))
        hours = {h["hour"]: h["orders"] for h in self.app.reporter.by_hour(dt.date(2026, 12, 12))}
        self.assertEqual(hours[9], 1)
        self.assertEqual(hours[1], 0)

    def test_reconcile_balanced(self):
        self.order_at(at(2026, 12, 12, 10))
        result = self.app.reporter.reconcile_ledger(dt.date(2026, 12, 12))
        self.assertTrue(result["balanced"])


if __name__ == "__main__":
    unittest.main()