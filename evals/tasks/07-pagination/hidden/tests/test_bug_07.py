import unittest

from meridian.app import App


class BugTest(unittest.TestCase):
    def setUp(self):
        self.app = App()
        self.app.seed()
        for i in range(9):
            self.app.call("POST", "/orders", {
                "customer": f"c{i}",
                "lines": [{"sku": "FH-0007", "qty": 1, "unit_price": "1.00"}],
            })

    def tearDown(self):
        self.app.close()

    def ids(self, page, size=3):
        body = self.app.call("GET", "/orders", query={"page": str(page), "size": str(size)}).body
        return [o["id"] for o in body["orders"]]

    def test_pages_do_not_overlap(self):
        seen = []
        for page in (1, 2, 3):
            ids = self.ids(page)
            self.assertEqual(len(ids), 3)
            self.assertEqual(set(ids) & set(seen), set())
            seen.extend(ids)

    def test_first_page_starts_at_newest(self):
        first = self.ids(1, size=1)
        all_rows = self.app.call("GET", "/orders", query={"page": "1", "size": "20"}).body["orders"]
        self.assertEqual(first[0], all_rows[0]["id"])

    def test_page_beyond_end_is_empty(self):
        self.assertEqual(self.ids(99), [])


if __name__ == "__main__":
    unittest.main()
