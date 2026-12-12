import unittest

from meridian.errors import InsufficientStock
from meridian.inventory import Inventory


class BugTest(unittest.TestCase):
    def test_partial_reserve_rolls_back(self):
        inv = Inventory("WH-MAIN")
        inv.register("A", 10)
        inv.register("B", 1)
        with self.assertRaises(InsufficientStock):
            inv.reserve({"A": 5, "B": 5})
        self.assertEqual(inv.available("A"), 10)     # A must not stay reserved
        self.assertEqual(inv.available("B"), 1)

    def test_failed_reserve_leaves_nothing(self):
        inv = Inventory("WH-MAIN")
        inv.register("A", 3)
        with self.assertRaises(InsufficientStock):
            inv.reserve({"A": 3, "ZZZ": 1})
        self.assertEqual(inv.available("A"), 3)

    def test_successful_reserve_still_works(self):
        inv = Inventory("WH-MAIN")
        inv.register("A", 10)
        inv.register("B", 10)
        inv.reserve({"A": 4, "B": 6})
        self.assertEqual(inv.available("A"), 6)
        self.assertEqual(inv.available("B"), 4)


if __name__ == "__main__":
    unittest.main()
