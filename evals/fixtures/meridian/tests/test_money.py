import unittest
from decimal import Decimal

from meridian.money import Money, allocate, percentage, CNY, JPY, RoundingMode


class MoneyTest(unittest.TestCase):
    def test_of_rejects_sub_minor(self):
        with self.assertRaises(ValueError):
            Money.of("1.005")

    def test_of_accepts_exact(self):
        self.assertEqual(Money.of("19.90").minor, 1990)
        self.assertEqual(Money.of(Decimal("0.01")).minor, 1)
        self.assertEqual(Money.of("1200", JPY).minor, 1200)

    def test_add_sub_mul(self):
        a = Money.of("10.00")
        self.assertEqual((a + Money.of("2.50")).minor, 1250)
        self.assertEqual((a - Money.of("2.50")).minor, 750)
        self.assertEqual((a * 3).minor, 3000)

    def test_currency_mismatch(self):
        with self.assertRaises(ValueError):
            _ = Money.of("1.00", CNY) + Money.of("1.00", JPY)

    def test_div_rounds_half_up(self):
        # 60.71 / 3 = 20.2366.. -> 20.24
        self.assertEqual((Money.of("60.71") / 3).minor, 2024)

    def test_percentage(self):
        self.assertEqual(percentage(Money.of("59.70"), Decimal("10")).minor, 597)
        self.assertEqual(percentage(Money.of("0.05"), Decimal("10"), RoundingMode.DOWN).minor, 0)

    def test_allocate_sums_exactly(self):
        parts = allocate(Money.of("100.00"), [1, 1, 1])
        self.assertEqual(sum(p.minor for p in parts), 10000)
        self.assertEqual([p.minor for p in parts], [3334, 3333, 3333])

    def test_allocate_zero_weight(self):
        parts = allocate(Money.of("10.00"), [0, 5, 5])
        self.assertEqual(sum(p.minor for p in parts), 1000)
        self.assertEqual(parts[0].minor, 0)

    def test_negative_amount_format(self):
        self.assertEqual(str(Money.of("-1.50")), "-1.50 CNY")


if __name__ == "__main__":
    unittest.main()