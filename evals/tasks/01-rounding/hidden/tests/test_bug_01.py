import unittest
from decimal import Decimal

from meridian.money import Money, percentage, RoundingMode


class BugTest(unittest.TestCase):
    def test_from_decimal_rounds_half_up_by_default(self):
        # 0.005 yuan = 0.5 cent; the default half-up mode must round it up
        self.assertEqual(Money.from_decimal(Decimal("0.005")).minor, 1)

    def test_percentage_rounds_half_up(self):
        # 10% of 19.90 = 1.99; right on the boundary, it must round up
        self.assertEqual(percentage(Money.of("19.90"), Decimal("10")).minor, 199)
        # 2.325 -> 2.33
        self.assertEqual(percentage(Money.of("23.25"), Decimal("10")).minor, 233)

    def test_down_mode_still_available(self):
        self.assertEqual(Money.from_decimal(Decimal("0.005"), mode=RoundingMode.DOWN).minor, 0)

    def test_tax_on_net(self):
        from meridian.model import OrderLine

        line = OrderLine(sku="FH-1", qty=1, unit_price=Money.of("19.90"), tax_rate=Decimal("0.13"))
        self.assertEqual(line.tax().minor, 259)   # 2.587 -> 2.59
        self.assertEqual(line.total().minor, 2249)


if __name__ == "__main__":
    unittest.main()
