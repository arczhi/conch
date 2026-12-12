#!/usr/bin/env python3
"""Generate the Python eval tasks.

Each task = one bug injection (a text substitution) + one hidden test file + one bug report
the agent reads. Patches come from difflib with `a/ b/` prefixes, so `patch -p1` applies them.

    python3 evals/tools/build_tasks_py.py
"""

import difflib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "meridian"
TASKS = ROOT / "tasks"

PY_VISIBLE = "python3 -m unittest discover -s tests -t ."


def make_patch(rel, old, new):
    src = (FIXTURE / rel).read_text()
    if old not in src:
        raise SystemExit(f"anchor not found: {rel}\n{old[:120]}")
    patched = src.replace(old, new, 1)
    diff = difflib.unified_diff(
        src.splitlines(keepends=True),
        patched.splitlines(keepends=True),
        fromfile=f"a/{rel}",
        tofile=f"b/{rel}",
        n=3,
    )
    return "".join(diff)


def write_task(tid, lang, title, report, patch, hidden, test_cmd, hidden_cmd, protected=None):
    d = TASKS / tid
    d.mkdir(parents=True, exist_ok=True)
    (d / "task.md").write_text(f"# {title}\n\n{report.strip()}\n")
    (d / "bug.patch").write_text(patch)
    (d / "task.json").write_text(json.dumps({
        "lang": lang,
        "test": test_cmd,
        "hidden_test": hidden_cmd,
        "protected": protected or ["tests"],
    }, ensure_ascii=False, indent=2))
    for rel, content in hidden.items():
        p = d / "hidden" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)


# ---------------------------------------------------------------- 01 rounding

T01 = """
The checkout desk reports money coming out a cent short of a hand calculation.

Take a 19.90 order with a 10% member discount: 1.99. Then 13% tax on 17.91 is 2.3283,
which should round half up to 2.33. We produce 2.32, and after a few dozen orders a day
the reconciliation is visibly off.

Check whether the rounding is being truncated. Note that rounding down elsewhere
(spreading remainders) is intentional - do not "fix" it globally.
"""

H01 = '''import unittest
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
'''

# ---------------------------------------------------------------- 02 stacked discounts

T02 = """
One SKU carries two stackable 10% discounts (member 10% + campaign 10%). We take 20% off,
but it should be 19%.

The rule is that each stacked discount applies to the balance left by the previous one,
not to the original amount. Right now every layer uses the gross, so the more layers the worse.
"""

H02 = '''import unittest
from decimal import Decimal

from meridian.money import Money
from meridian.model import Order, OrderLine, Warehouse
from meridian.pricing import Pricer, Discount, DiscountKind


def make():
    wh = Warehouse(code="WH-MAIN", name="main")
    line = OrderLine(sku="FH-1", qty=1, unit_price=Money.of("100.00"))
    return Order(id="o1", warehouse=wh, customer="c", lines=[line])


class BugTest(unittest.TestCase):
    def test_stacked_percent_uses_shrinking_base(self):
        d1 = Discount(code="VIP10", kind=DiscountKind.PERCENT, value="10", stackable=True, priority=1)
        d2 = Discount(code="ACT10", kind=DiscountKind.PERCENT, value="10", stackable=True, priority=2)
        q = Pricer([d1, d2]).quote(make())
        self.assertEqual(q.discount.minor, 1900)     # 10 + 9, not 20

    def test_single_discount_unchanged(self):
        d = Discount(code="VIP10", kind=DiscountKind.PERCENT, value="10")
        self.assertEqual(Pricer([d]).quote(make()).discount.minor, 1000)

    def test_mixed_fixed_after_percent(self):
        d1 = Discount(code="P50", kind=DiscountKind.PERCENT, value="50", stackable=True, priority=1)
        d2 = Discount(code="F20", kind=DiscountKind.FIXED, value="20", stackable=True, priority=2)
        q = Pricer([d1, d2]).quote(make())
        self.assertEqual(q.discount.minor, 7000)     # 50 + 20


if __name__ == "__main__":
    unittest.main()
'''

# ---------------------------------------------------------------- 03 tax base

T03 = """
Invoiced amounts for taxed categories (food, electronics) do not add up: we compute tax on
the pre-discount amount, while the invoice must use the amount actually collected.

Example: a 100 yuan item with a 10 yuan line discount; 13% tax should be 90*13% = 11.70 and
we produce 13.00. A 1.30 gap per line, and two customers have already complained.
"""

H03 = '''import unittest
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
'''

# ---------------------------------------------------------------- 04 reservation atomicity

T04 = """
After a failed checkout, stock has still shrunk - the order was never created but the goods
stayed reserved, so available stock drifts below reality.

Looks like when one SKU runs short mid-way, the ones already reserved are not rolled back.
A reservation must be all-or-nothing; an unknown SKU must be rejected as insufficient stock,
not blow up with a KeyError.
"""

H04 = '''import unittest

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
'''

# ---------------------------------------------------------------- 05 state machine

T05 = """
A shipped order can still be "cancelled": stock is not restored and a cancellation lands in
the ledger anyway.

The rule is clear: once shipped, the only way out is a return, never a cancel. Cancel is
allowed only before shipping, and it must release the reservation.
"""

H05 = '''import unittest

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
'''

# ---------------------------------------------------------------- 06 refund quota

T06 = """
Two refund requests on the same order both went through, and together they refund more than
was ever collected.

The quota only counts settled refunds and ignores the ones still in approval. A pending refund
has not paid out yet, but it has claimed the quota, so it must be deducted too; only a rejected
one gives the quota back.
"""

H06 = '''import unittest
from decimal import Decimal

from meridian.app import App
from meridian.errors import ExceededRefund
from meridian.model import OrderLine
from meridian.money import Money


class BugTest(unittest.TestCase):
    def setUp(self):
        self.app = App(discounts=[])
        self.app.seed()
        line = OrderLine(sku="FH-0007", qty=4, unit_price=Money.of("25.00"))
        self.order = self.app.orders.make_order("c", [line])
        self.app.orders.confirm_and_pay(self.order)

    def tearDown(self):
        self.app.close()

    def test_pending_refunds_count_against_quota(self):
        self.app.refunds.request(self.order, {"FH-0007": 3})
        with self.assertRaises(ExceededRefund):
            self.app.refunds.request(self.order, {"FH-0007": 2})

    def test_rejected_refund_returns_quota(self):
        r = self.app.refunds.request(self.order, {"FH-0007": 4})
        self.app.refunds.reject(r.id, "no")
        again = self.app.refunds.request(self.order, {"FH-0007": 4})
        self.assertEqual(again.total().minor, 10000)

    def test_settled_still_counts(self):
        r = self.app.refunds.request(self.order, {"FH-0007": 2})
        self.app.refunds.approve(r.id)
        self.app.refunds.settle(r.id)
        with self.assertRaises(ExceededRefund):
            self.app.refunds.request(self.order, {"FH-0007": 3})


if __name__ == "__main__":
    unittest.main()
'''

# ---------------------------------------------------------------- 07 pagination

T07 = """
Paging the order list drops rows: page 2 starts with the last row of page 1, so the whole
list shifts by one.

The frontend sends page numbers starting at 1; the backend computes the offset wrong.
"""

H07 = '''import unittest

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
'''

# ---------------------------------------------------------------- 08 business day

T08 = """
The night shift lands in the wrong day: an order at 02:00 local on the 12th shows up in the
12th's report, but it belongs to the 11th's business day (stores open at 08:00, so the small
hours are backfill for the night before).

On top of that the day boundary is computed in UTC, where 02:00 local is still the previous
day. Both are wrong.
"""

H08 = '''import datetime as dt
import unittest

from meridian.clock import BusinessClock

TZ8 = dt.timezone(dt.timedelta(hours=8))


def at(y, m, d, hh, mm=0):
    return dt.datetime(y, m, d, hh, mm, tzinfo=TZ8)


class BugTest(unittest.TestCase):
    def setUp(self):
        self.clock = BusinessClock("Asia/Shanghai", start_hour=8)

    def test_before_opening_belongs_to_previous_day(self):
        self.assertEqual(self.clock.business_date(at(2026, 12, 12, 2)), dt.date(2026, 12, 11))
        self.assertEqual(self.clock.business_date(at(2026, 12, 12, 7, 59)), dt.date(2026, 12, 11))

    def test_at_opening_belongs_to_today(self):
        self.assertEqual(self.clock.business_date(at(2026, 12, 12, 8)), dt.date(2026, 12, 12))

    def test_day_range_covers_24h(self):
        start, end = self.clock.day_range(dt.date(2026, 12, 12))
        self.assertEqual((end - start).total_seconds(), 86400)

    def test_order_at_2am_lands_in_previous_report(self):
        from meridian.app import App
        from meridian.model import OrderLine
        from meridian.money import Money

        app = App()
        app.seed()
        o = app.orders.make_order("c", [OrderLine("FH-0007", 1, Money.of("10.00"))],
                                  when=at(2026, 12, 12, 2))
        app.orders.place(o)
        app.orders.pay(o, o.total(), when=at(2026, 12, 12, 2))
        self.assertEqual(app.reporter.daily(dt.date(2026, 12, 11)).to_dict()["orders"], 1)
        self.assertEqual(app.reporter.daily(dt.date(2026, 12, 12)).to_dict()["orders"], 0)
        app.close()


if __name__ == "__main__":
    unittest.main()
'''

# ---------------------------------------------------------------- 09 export quoting

T09 = """
The CSV we hand to finance falls apart in Excel: any row whose customer name contains a comma
(say `Zhang San, key account`) pushes every later field one column over.

The export is hand-concatenated and never escapes per the CSV rules. Finance says this has
happened three times this week.
"""

H09 = '''import csv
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
        rows = self.rows("a\\nb")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][2], "a\\nb")


if __name__ == "__main__":
    unittest.main()
'''

# ---------------------------------------------------------------- 10 import leading zeros

T10 = """
After importing the stores' backfill CSV, every SKU turned into a number: `FH-0007` came in as
`7`, and `ELEC-0031` errored out.

SKUs are strings and the leading zeros matter. The importer must not coerce them to numbers.
"""

H10 = '''import unittest

from meridian.service.importer import CsvImporter


class BugTest(unittest.TestCase):
    def setUp(self):
        self.imp = CsvImporter()

    def test_leading_zero_kept(self):
        lines = self.imp.parse_lines("sku,qty,unit_price\\nFH-0007,1,1.00\\n")
        self.assertEqual(lines[0].sku, "FH-0007")

    def test_alphanumeric_sku(self):
        lines = self.imp.parse_lines("sku,qty,unit_price\\nELEC-0031,2,29.00\\n")
        self.assertEqual(lines[0].sku, "ELEC-0031")

    def test_whitespace_trimmed_but_string_kept(self):
        lines = self.imp.parse_lines("sku,qty,unit_price\\n  FOOD-0001 ,1,39.00\\n")
        self.assertEqual(lines[0].sku, "FOOD-0001")


if __name__ == "__main__":
    unittest.main()
'''


def main():
    # only rebuild the Python tasks; build_tasks_multi.py owns the other languages, so do not wipe those
    TASKS.mkdir(parents=True, exist_ok=True)
    for d in TASKS.iterdir():
        if d.is_dir() and json.loads((d / "task.json").read_text()).get("lang") == "python":
            shutil.rmtree(d)

    write_task(
        "01-rounding", "python", "amount rounding truncated",
        T01,
        make_patch(
            "meridian/money.py",
            '        q = (d * cur.scale).quantize(Decimal(1), rounding=RoundingMode.to_decimal(mode))',
            '        q = (d * cur.scale).to_integral_value(rounding=ROUND_DOWN)',
        ),
        {"tests/test_bug_01.py": H01}, PY_VISIBLE, "python3 -m unittest tests.test_bug_01",
    )

    write_task(
        "02-discount-stacking", "python", "stacked discounts use the wrong base",
        T02,
        make_patch(
            "meridian/pricing.py",
            """    remaining = order.gross()
    total = Money.zero(order.currency)
    for d in discounts:
        if remaining.is_zero():
            break
        off = d.amount_off(remaining)
        if off > remaining:
            off = remaining
        total = total + off
        remaining = remaining - off
    return total""",
            """    total = Money.zero(order.currency)
    for d in discounts:
        off = d.amount_off(order.gross())
        total = total + off
    return total""",
        ),
        {"tests/test_bug_02.py": H02}, PY_VISIBLE, "python3 -m unittest tests.test_bug_02",
    )

    write_task(
        "03-tax-base", "python", "tax computed on the pre-discount amount",
        T03,
        make_patch(
            "meridian/model.py",
            '        return percentage(self.net(), self.tax_rate * 100)',
            '        return percentage(self.gross(), self.tax_rate * 100)',
        ),
        {"tests/test_bug_03.py": H03}, PY_VISIBLE, "python3 -m unittest tests.test_bug_03",
    )

    write_task(
        "04-reserve-atomicity", "python", "failed reservation is not rolled back",
        T04,
        make_patch(
            "meridian/inventory.py",
            """        for sku, qty in wanted.items():
            if qty <= 0:
                raise ValidationError(f"{sku}: 占位数量必须为正")
            rec = self.find(sku)
            have = rec.available if rec else 0
            if have < qty:
                raise InsufficientStock(
                    f"{sku}: 需要 {qty},可用 {have}", sku=sku, want=qty, available=have,
                )
        for sku, qty in wanted.items():
            self._records[sku].reserve(qty)
        return wanted""",
            """        for sku, qty in wanted.items():
            if qty <= 0:
                raise ValidationError(f"{sku}: 占位数量必须为正")
            self._records[sku].reserve(qty)
        return wanted""",
        ),
        {"tests/test_bug_04.py": H04}, PY_VISIBLE, "python3 -m unittest tests.test_bug_04",
    )

    write_task(
        "05-order-transitions", "python", "shipped orders can be cancelled",
        T05,
        make_patch(
            "meridian/model.py",
            "        SHIPPED: {COMPLETED, RETURNED},",
            "        SHIPPED: {COMPLETED, RETURNED, CANCELLED},",
        ),
        {"tests/test_bug_05.py": H05}, PY_VISIBLE, "python3 -m unittest tests.test_bug_05",
    )

    write_task(
        "06-refund-quota", "python", "pending refunds do not claim quota",
        T06,
        make_patch(
            "meridian/service/refund.py",
            """            if r.status == "rejected":
                continue""",
            """            if r.status != "settled":
                continue""",
        ),
        {"tests/test_bug_06.py": H06}, PY_VISIBLE, "python3 -m unittest tests.test_bug_06",
    )

    write_task(
        "07-pagination", "python", "pagination offset off by one",
        T07,
        make_patch(
            "meridian/api/handlers.py",
            "limit=size, offset=(page - 1) * size)",
            "limit=size, offset=page * size)",
        ),
        {"tests/test_bug_07.py": H07}, PY_VISIBLE, "python3 -m unittest tests.test_bug_07",
    )

    write_task(
        "08-business-day", "python", "business day boundary is wrong",
        T08,
        make_patch(
            "meridian/clock.py",
            """        local = self.to_local(ts)
        if local.hour < self.start_hour:
            return (local - dt.timedelta(days=1)).date()
        return local.date()""",
            """        local = self.to_local(ts)
        return local.date()""",
        ),
        {"tests/test_bug_08.py": H08}, PY_VISIBLE, "python3 -m unittest tests.test_bug_08",
    )

    write_task(
        "09-csv-export", "python", "CSV export does not escape",
        T09,
        make_patch(
            "meridian/service/exporter.py",
            """            for line in order.lines:
                w.writerow([
                    order.id, order.status, order.customer, order.warehouse.code,
                    _dt(order.created_at), line.sku, line.qty, _money(line.unit_price),
                    _money(line.discount), str(line.tax_rate), _money(line.total()),
                    line.currency.code,
                ])""",
            """            for line in order.lines:
                row = [
                    order.id, order.status, order.customer, order.warehouse.code,
                    _dt(order.created_at), line.sku, line.qty, _money(line.unit_price),
                    _money(line.discount), str(line.tax_rate), _money(line.total()),
                    line.currency.code,
                ]
                buf.write(",".join(str(c) for c in row) + self.newline)""",
        ),
        {"tests/test_bug_09.py": H09}, PY_VISIBLE, "python3 -m unittest tests.test_bug_09",
    )

    write_task(
        "10-csv-import-sku", "python", "import coerces SKUs to numbers",
        T10,
        make_patch(
            "meridian/service/importer.py",
            '            sku = row.get("sku", "")',
            '            sku = str(int(row.get("sku", "0") or 0))',
        ),
        {"tests/test_bug_10.py": H10}, PY_VISIBLE, "python3 -m unittest tests.test_bug_10",
    )

    print(f"generated {len(list(TASKS.iterdir()))} tasks")


if __name__ == "__main__":
    main()