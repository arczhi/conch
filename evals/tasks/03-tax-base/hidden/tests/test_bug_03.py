import unittest
from decimal import Decimal

from meridian.money import Money
from meridian.model import OrderLine


class BugTest(unittest.TestCase):
    def test_tax_uses_net_not_gross(self):
        line = OrderLine(sku="FH-1", qty=1, unit_price=Money.of("100.00"),
                         discount=Money.of("10.00"), tax_rate=Decimal("0.13"))
        self.assertEqual(line.net().minor, 9000)
        self.assertEqual(line.tax().minor, 1170)
        self.assertEqual(line.total().minor, 10170)

    def test_no_discount_unchanged(self):
        line = OrderLine(sku="FH-1", qty=2, unit_price=Money.of("50.00"), tax_rate=Decimal("0.13"))
        self.assertEqual(line.tax().minor, 1300)

    def test_zero_tax(self):
        line = OrderLine(sku="FH-1", qty=1, unit_price=Money.of("100.00"),
                         discount=Money.of("30.00"), tax_rate=Decimal("0"))
        self.assertEqual(line.tax().minor, 0)


if __name__ == "__main__":
    unittest.main()
