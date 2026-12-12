import unittest

from meridian.service.importer import CsvImporter


class BugTest(unittest.TestCase):
    def setUp(self):
        self.imp = CsvImporter()

    def test_leading_zero_kept(self):
        lines = self.imp.parse_lines("sku,qty,unit_price\nFH-0007,1,1.00\n")
        self.assertEqual(lines[0].sku, "FH-0007")

    def test_alphanumeric_sku(self):
        lines = self.imp.parse_lines("sku,qty,unit_price\nELEC-0031,2,29.00\n")
        self.assertEqual(lines[0].sku, "ELEC-0031")

    def test_whitespace_trimmed_but_string_kept(self):
        lines = self.imp.parse_lines("sku,qty,unit_price\n  FOOD-0001 ,1,39.00\n")
        self.assertEqual(lines[0].sku, "FOOD-0001")


if __name__ == "__main__":
    unittest.main()
