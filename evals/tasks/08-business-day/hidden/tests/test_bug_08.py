import datetime as dt
import unittest

from meridian.clock import BusinessClock

TZ8 = dt.timezone(dt.timedelta(hours=8))


def at(y, m, d, hh, mm=0):
    return dt.datetime(y, m, d, hh, mm, tzinfo=TZ8)


class BugTest(unittest.TestCase):
    def setUp(self):
        self.clock = BusinessClock("Asia/Shanghai", start_hour=8)

    def test_before_opening_belongs_to_previous_day(self):
        self.assertEqual(self.clock.business_date(at(2026, 12, 12, 2)), dt.date(2026, 12, 11))
        self.assertEqual(self.clock.business_date(at(2026, 12, 12, 7, 59)), dt.date(2026, 12, 11))

    def test_at_opening_belongs_to_today(self):
        self.assertEqual(self.clock.business_date(at(2026, 12, 12, 8)), dt.date(2026, 12, 12))

    def test_day_range_covers_24h(self):
        start, end = self.clock.day_range(dt.date(2026, 12, 12))
        self.assertEqual((end - start).total_seconds(), 86400)

    def test_order_at_2am_lands_in_previous_report(self):
        from meridian.app import App
        from meridian.model import OrderLine
        from meridian.money import Money

        app = App()
        app.seed()
        o = app.orders.make_order("c", [OrderLine("FH-0007", 1, Money.of("10.00"))],
                                  when=at(2026, 12, 12, 2))
        app.orders.place(o)
        app.orders.pay(o, o.total(), when=at(2026, 12, 12, 2))
        self.assertEqual(app.reporter.daily(dt.date(2026, 12, 11)).to_dict()["orders"], 1)
        self.assertEqual(app.reporter.daily(dt.date(2026, 12, 12)).to_dict()["orders"], 0)
        app.close()


if __name__ == "__main__":
    unittest.main()
