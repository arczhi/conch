import csv
import io
import unittest

from meridian.app import App
from meridian.model import OrderLine
from meridian.money import Money
from meridian.service.exporter import CsvExporter, ORDER_HEADER


class BugTest(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.app.seed()
        self.exp = CsvExporter()

    def tearDown(self):
        self.app.close()

    def rows(self, customer):
        o = self.app.orders.make_order(customer, [OrderLine("FH-0007", 1, Money.of("10.00"))])
        text = self.exp.orders([o])
        return list(csv.reader(io.StringIO(text)))

    def test_comma_in_customer_is_quoted(self):
        rows = self.rows('张三, 大客户')
        self.assertEqual(rows[0], ORDER_HEADER)
        self.assertEqual(rows[1][2], '张三, 大客户')
        self.assertEqual(len(rows[1]), len(ORDER_HEADER))

    def test_quote_in_customer(self):
        rows = self.rows('李"四"')
        self.assertEqual(rows[1][2], '李"四"')

    def test_newline_in_customer(self):
        rows = self.rows("a\nb")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][2], "a\nb")


if __name__ == "__main__":
    unittest.main()
