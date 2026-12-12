import unittest

from meridian.errors import InvalidTransition
from meridian.model import OrderStatus


class BugTest(unittest.TestCase):
    def test_shipped_cannot_be_cancelled(self):
        self.assertFalse(OrderStatus.can(OrderStatus.SHIPPED, OrderStatus.CANCELLED))
        self.assertFalse(OrderStatus.can(OrderStatus.COMPLETED, OrderStatus.CANCELLED))

    def test_shipped_can_be_returned(self):
        self.assertTrue(OrderStatus.can(OrderStatus.SHIPPED, OrderStatus.RETURNED))
        self.assertTrue(OrderStatus.can(OrderStatus.COMPLETED, OrderStatus.RETURNED))

    def test_cancel_allowed_before_shipping(self):
        self.assertTrue(OrderStatus.can(OrderStatus.PLACED, OrderStatus.CANCELLED))
        self.assertTrue(OrderStatus.can(OrderStatus.PAID, OrderStatus.CANCELLED))
        self.assertTrue(OrderStatus.can(OrderStatus.PICKING, OrderStatus.CANCELLED))

    def test_terminal_states_stay_terminal(self):
        self.assertEqual(OrderStatus.TRANSITIONS[OrderStatus.CANCELLED], set())
        self.assertEqual(OrderStatus.TRANSITIONS[OrderStatus.RETURNED], set())


if __name__ == "__main__":
    unittest.main()
