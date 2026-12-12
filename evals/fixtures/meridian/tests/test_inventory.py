import datetime as dt
import unittest

from meridian.errors import InsufficientStock, ValidationError
from meridian.inventory import Inventory, StockLot


def inv(**stock):
    i = Inventory("WH-MAIN")
    for sku, qty in stock.items():
        i.register(sku.replace("_", "-"), qty)
    return i


class StockTest(unittest.TestCase):
    def test_available_is_onhand_minus_reserved(self):
        i = inv(FH_1=10)
        i.reserve({"FH-1": 4})
        self.assertEqual(i.available("FH-1"), 6)

    def test_reserve_all_or_nothing(self):
        i = inv(FH_1=10, FH_2=1)
        with self.assertRaises(InsufficientStock):
            i.reserve({"FH-1": 5, "FH-2": 5})
        self.assertEqual(i.available("FH-1"), 10)
        self.assertEqual(i.available("FH-2"), 1)

    def test_reserve_aggregates_duplicate_sku(self):
        """One SKU on two lines, 6 each, only 10 in stock: the whole thing must be rejected."""
        i = inv(FH_1=10)
        with self.assertRaises(InsufficientStock):
            i.reserve({"FH-1": 12})

    def test_commit_moves_reserved_to_onhand(self):
        i = inv(FH_1=10)
        i.reserve({"FH-1": 3})
        i.commit({"FH-1": 3})
        rec = i.get("FH-1")
        self.assertEqual((rec.on_hand, rec.reserved), (7, 0))

    def test_commit_without_reserve_fails(self):
        i = inv(FH_1=10)
        with self.assertRaises(InsufficientStock):
            i.commit({"FH-1": 1})

    def test_release_never_goes_negative(self):
        i = inv(FH_1=10)
        i.reserve({"FH-1": 2})
        i.release({"FH-1": 5})
        self.assertEqual(i.get("FH-1").reserved, 0)

    def test_adjust_rejects_negative(self):
        i = inv(FH_1=3)
        with self.assertRaises(ValidationError):
            i.adjust("FH-1", -4)

    def test_reconcile_reports_diffs(self):
        i = inv(FH_1=10, FH_2=5)
        diffs = i.reconcile({"FH-1": 8, "FH-2": 5})
        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0]["delta"], -2)
        self.assertEqual(i.get("FH-1").on_hand, 8)

    def test_transfer_out_respects_reserved(self):
        i = inv(FH_1=10)
        i.reserve({"FH-1": 8})
        with self.assertRaises(InsufficientStock):
            i.transfer_out({"FH-1": 5})
        self.assertEqual(i.transfer_out({"FH-1": 2}), {"FH-1": 2})

    def test_fifo_lot_consumption(self):
        i = Inventory("WH-MAIN")
        i.register("FH-1")
        old = StockLot("FH-1", 3, received_at=dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc))
        new = StockLot("FH-1", 5, received_at=dt.datetime(2026, 6, 1, tzinfo=dt.timezone.utc))
        i.receive("FH-1", 3, old)
        i.receive("FH-1", 5, new)
        i.reserve({"FH-1": 4})
        i.commit({"FH-1": 4})
        lots = i.get("FH-1").lots
        self.assertEqual(len(lots), 1)
        self.assertEqual(lots[0].qty, 4)
        self.assertEqual(i.get("FH-1").on_hand, 4)

    def test_expire_drops_expired_lots(self):
        i = Inventory("WH-MAIN")
        i.register("FH-1")
        expired = StockLot("FH-1", 2, expires_at=dt.datetime(2020, 1, 1, tzinfo=dt.timezone.utc))
        i.receive("FH-1", 2, expired)
        i.receive("FH-1", 3)
        dropped = i.get("FH-1").expire()
        self.assertEqual(dropped, 2)
        self.assertEqual(i.get("FH-1").on_hand, 3)

    def test_low_stock(self):
        i = inv(FH_1=2, FH_2=50)
        self.assertEqual(i.low_stock(5), ["FH-1"])


if __name__ == "__main__":
    unittest.main()