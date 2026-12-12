import csv
import io
import unittest
from decimal import Decimal

from meridian.app import App
from meridian.model import OrderLine
from meridian.money import Money
from meridian.service.exporter import CsvExporter, ORDER_HEADER
from meridian.service.importer import CsvImporter, RowError, merge_duplicates


class ExporterTest(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.app.seed()
        self.exp = CsvExporter()

    def tearDown(self):
        self.app.close()

    def test_quote_and_comma_survive_roundtrip(self):
        o = self.app.orders.make_order('张三, "大客户"', [OrderLine("FH-0007", 1, Money.of("10.00"))])
        text = self.exp.orders([o])
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0], ORDER_HEADER)
        self.assertEqual(rows[1][2], '张三, "大客户"')
        self.assertEqual(len(rows[1]), len(ORDER_HEADER))

    def test_newline_in_customer(self):
        o = self.app.orders.make_order("张\n三", [OrderLine("FH-0007", 1, Money.of("10.00"))])
        text = self.exp.orders([o])
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][2], "张\n三")

    def test_one_row_per_line(self):
        o = self.app.orders.make_order("c", [
            OrderLine("FH-0007", 1, Money.of("10.00")),
            OrderLine("FH-0102", 2, Money.of("5.00")),
        ])
        rows = list(csv.reader(io.StringIO(self.exp.orders([o]))))
        self.assertEqual(len(rows), 3)

    def test_money_two_decimals(self):
        o = self.app.orders.make_order("c", [OrderLine("FH-0007", 1, Money.of("10.5"))])
        rows = list(csv.reader(io.StringIO(self.exp.orders([o]))))
        self.assertEqual(rows[1][7], "10.50")

    def test_bom_file(self):
        import tempfile, os

        path = os.path.join(tempfile.mkdtemp(), "x.csv")
        self.exp.write_file(path, self.exp.stock(self.app.inventory))
        with open(path, "rb") as fh:
            self.assertTrue(fh.read(3) == b"\xef\xbb\xbf")


class ImporterTest(unittest.TestCase):
    def setUp(self):
        self.imp = CsvImporter()

    def test_basic(self):
        lines = self.imp.parse_lines("sku,qty,unit_price\nFH-0007,2,19.90\n")
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].qty, 2)
        self.assertEqual(lines[0].unit_price.minor, 1990)

    def test_thousand_separator(self):
        lines = self.imp.parse_lines('sku,qty,unit_price\nFH-1,1,"1,234.50"\n')
        self.assertEqual(lines[0].unit_price.minor, 123450)

    def test_rejects_half_item(self):
        with self.assertRaises(RowError):
            self.imp.parse_lines("sku,qty,unit_price\nFH-1,1.5,1.00\n")

    def test_error_has_row_number(self):
        with self.assertRaises(RowError) as ctx:
            self.imp.parse_lines("sku,qty,unit_price\nFH-1,1,1.00\nFH-2,x,1.00\n")
        self.assertIn("第 3 行", str(ctx.exception))

    def test_blank_rows_skipped(self):
        lines = self.imp.parse_lines("sku,qty,unit_price\n\nFH-1,1,1.00\n\n")
        self.assertEqual(len(lines), 1)

    def test_tax_percent_normalised(self):
        lines = self.imp.parse_lines("sku,qty,unit_price,tax_rate\nFH-1,1,1.00,13\n")
        self.assertEqual(lines[0].tax_rate, Decimal("0.13"))

    def test_merge_duplicates(self):
        a = OrderLine("FH-1", 1, Money.of("1.00"))
        b = OrderLine("FH-1", 2, Money.of("1.00"))
        merged = merge_duplicates([a, b])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].qty, 3)

    def test_merge_conflicting_price(self):
        a = OrderLine("FH-1", 1, Money.of("1.00"))
        b = OrderLine("FH-1", 2, Money.of("2.00"))
        with self.assertRaises(RowError):
            merge_duplicates([a, b])

    def test_template_parses(self):
        self.assertEqual(len(self.imp.parse_lines(self.imp.template())), 1)


if __name__ == "__main__":
    unittest.main()