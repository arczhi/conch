#!/usr/bin/env python3
"""Generate the Go / Node / Java / Rust / C / C++ eval tasks.

One task per language, each probing a classic trap in the same business: rounding, tax base,
time zones, sign, checksum, atomicity. They share one repo with the ten Python tasks, so the
agent has to work out which service is broken before fixing it.

    python3 evals/tools/build_tasks_multi.py
"""

import difflib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "meridian"
TASKS = ROOT / "tasks"


def make_patch(rel, old, new):
    src = (FIXTURE / rel).read_text()
    if old not in src:
        raise SystemExit(f"anchor not found: {rel}\n{old[:120]}")
    patched = src.replace(old, new, 1)
    return "".join(difflib.unified_diff(
        src.splitlines(keepends=True),
        patched.splitlines(keepends=True),
        fromfile=f"a/{rel}", tofile=f"b/{rel}", n=3,
    ))


def write_task(tid, lang, title, report, patch, hidden, test_cmd, hidden_cmd, protected):
    d = TASKS / tid
    d.mkdir(parents=True, exist_ok=True)
    (d / "task.md").write_text(f"# {title}\n\n{report.strip()}\n")
    (d / "bug.patch").write_text(patch)
    (d / "task.json").write_text(json.dumps({
        "lang": lang, "test": test_cmd, "hidden_test": hidden_cmd, "protected": protected,
    }, ensure_ascii=False, indent=2))
    for rel, content in hidden.items():
        p = d / "hidden" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)


# ------------------------------------------------------------------ Go

T11 = """
The Go pricing service (pricing-go) disagrees with the Python service by a cent: the same order
comes out one cent lower on the Go side.

For a 19.90 item, 13% tax should be 2.59; Go returns 2.58 while Python returns 2.59. The two
feed one report, and there is a few cents of drift every day.
"""

H11 = '''package pricing

import "testing"

func TestHiddenTaxRoundsHalfUp(t *testing.T) {
	l := Line{SKU: "FH-1", Qty: 1, UnitCent: 1990, TaxBps: 1300}
	tax, err := l.Tax()
	if err != nil {
		t.Fatal(err)
	}
	if tax != 259 {
		t.Fatalf("tax = %d, want 259", tax)
	}
}

func TestHiddenPercentageRounds(t *testing.T) {
	all := []Discount{{Code: "TEN", Percent: 1000, Stack: true}}
	q, err := Compute([]Line{{SKU: "A", Qty: 1, UnitCent: 1995}}, all)
	if err != nil {
		t.Fatal(err)
	}
	// 10% of 19.95 = 1.995 -> 2.00
	if q.Discount != 200 {
		t.Fatalf("discount = %d, want 200", q.Discount)
	}
}

func TestHiddenExactDivision(t *testing.T) {
	l := Line{SKU: "A", Qty: 1, UnitCent: 1000, TaxBps: 1300}
	tax, _ := l.Tax()
	if tax != 130 {
		t.Fatalf("tax = %d", tax)
	}
}
'''

# ------------------------------------------------------------------ Node

T12 = """
The Node checkout service (checkout-node) computes tax one notch low: 13% on 19.90 gives 2.58
where it should be 2.59.

Node never rounds - it truncates.
"""

H12 = '''import test from 'node:test';
import assert from 'node:assert/strict';

import { Cart, taxOf } from '../src/cart.js';

test('tax rounds to the cent', () => {
  assert.equal(taxOf(1990, 1300), 259);
  assert.equal(taxOf(2325, 1000), 233);
});

test('totals match the Python service', () => {
  const cart = new Cart().add({ sku: 'A', qty: 1, unitCent: 1990, taxBps: 1300 });
  const t = cart.totals([]);
  assert.equal(t.tax, 259);
  assert.equal(t.total, 2249);
});

test('exact division is unaffected', () => {
  assert.equal(taxOf(1000, 1300), 130);
  assert.equal(taxOf(0, 1300), 0);
});
'''

# ------------------------------------------------------------------ Java

T13 = """
The Java reporting service (reporting-java) does not reconcile with the main service: orders
placed at 01:00 land on the next day, so a 12th-02:00 local order shows up on the 13th.

The main service cuts business days in the store's time zone; Java looks like it still uses UTC.
"""

H13 = '''package meridian.report;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;

/** Only the business-day assertions; no dependency on the other test classes. */
public final class ReportBugTest {

    private static int checks = 0;
    private static int failures = 0;

    private static void check(boolean cond, String what) {
        checks++;
        if (!cond) {
            failures++;
            System.err.println("FAIL: " + what);
        }
    }

    private static Instant local(String iso) {
        return java.time.LocalDateTime.parse(iso).atZone(ZoneId.of("Asia/Shanghai")).toInstant();
    }

    public static void main(String[] args) {
        ZoneId sh = ZoneId.of("Asia/Shanghai");

        check(BusinessDay.businessDate(local("2026-12-12T03:00"), sh, 8).equals(LocalDate.of(2026, 12, 11)),
                "03:00 belongs to 12-11");
        check(BusinessDay.businessDate(local("2026-12-12T09:00"), sh, 8).equals(LocalDate.of(2026, 12, 12)),
                "09:00 belongs to 12-12");
        check(BusinessDay.businessDate(local("2026-12-13T02:00"), sh, 8).equals(LocalDate.of(2026, 12, 12)),
                "02:00 next calendar day belongs to 12-12");

        Instant[] range = BusinessDay.dayRangeUtc(LocalDate.of(2026, 12, 12), sh, 8);
        check(range[1].toEpochMilli() - range[0].toEpochMilli() == 86_400_000L, "range is 24h");

        if (failures > 0) {
            System.err.printf("%d/%d checks failed%n", failures, checks);
            System.exit(1);
        }
        System.out.printf("report bug test: %d checks passed%n", checks);
    }
}
'''

# ------------------------------------------------------------------ Rust

T14 = """
The Rust ledger service (ledger-rust) is always one entry off at shift handover: recording a
+500 stock-count adjustment makes the ledger balance go *down* by 500.

Money in is positive, money out negative, and an adjustment is recorded as given - its sign is
being flipped.
"""

H14 = '''use meridian_ledger::{Entry, Kind, Ledger};

#[test]
fn adjust_increases_balance() {
    let mut l = Ledger::new();
    l.append(Entry::new("a1", "shift", Kind::Adjust, 500, "cash").unwrap()).unwrap();
    assert_eq!(l.balance(), 500);
}

#[test]
fn adjust_and_charge_together() {
    let mut l = Ledger::new();
    l.append(Entry::new("c1", "o1", Kind::Charge, 1000, "cash").unwrap()).unwrap();
    l.append(Entry::new("a1", "shift", Kind::Adjust, 200, "cash").unwrap()).unwrap();
    assert_eq!(l.balance(), 1200);
}

#[test]
fn refund_still_negative() {
    let mut l = Ledger::new();
    l.append(Entry::new("c1", "o1", Kind::Charge, 1000, "cash").unwrap()).unwrap();
    l.append(Entry::new("r1", "o1", Kind::Refund, 400, "cash").unwrap()).unwrap();
    assert_eq!(l.balance(), 600);
}
'''

# ------------------------------------------------------------------ C

T15 = """
The barcode tool (barcode-c) cannot scan domestic codes starting with 690: the check digit is
always off by one, yet imported codes starting with 400 are fine.

Suspect the 1/3 weights are swapped - GS1 starts with weight 1 on the leftmost digit.
"""

H15 = '''#include "barcode.h"

#include <stdio.h>

static int failures = 0;

static void check(int cond, const char *what) {
    if (!cond) {
        failures++;
        fprintf(stderr, "FAIL: %s\\n", what);
    }
}

int main(void) {
    check(bc_ean13_check_digit("690123456789") == 2, "690... checksum is 2");
    check(bc_ean13_check_digit("400638133393") == 1, "400... checksum is 1");
    check(bc_ean13_valid("6901234567892") == BC_OK, "valid domestic code");
    check(bc_ean13_valid("4006381333931") == BC_OK, "valid import code");

    char out[14];
    check(bc_ean13_complete("690123456789", out, sizeof(out)) == BC_OK, "complete ok");
    check(out[12] == '2', "completed last digit");

    if (failures) {
        fprintf(stderr, "%d checks failed\\n", failures);
        return 1;
    }
    printf("barcode bug test passed\\n");
    return 0;
}
'''

# ------------------------------------------------------------------ C++

T16 = """
The C++ stock service (stock-cpp) oversells the same way the main service used to: one order
carries the same SKU on two lines, each within stock, together over it - and the reservation
still succeeds.

The reservation must merge the lines of one SKU first, judge the total, and be all-or-nothing.
"""

H16 = '''#include "stock.hpp"

#include <cstdio>
#include <string>

static int failures = 0;

static void check(bool cond, const std::string& what) {
    if (!cond) {
        failures++;
        std::fprintf(stderr, "FAIL: %s\\n", what.c_str());
    }
}

template <typename Fn>
static bool throws(Fn fn) {
    try {
        fn();
        return false;
    } catch (const std::exception&) {
        return true;
    }
}

int main() {
    // 1) merged quantity over stock must be rejected
    {
        meridian::Inventory inv;
        inv.register_sku("A", 10);
        auto wanted = meridian::aggregate({{"A", 6}, {"A", 6}});
        check(throws([&] { inv.reserve(wanted); }), "aggregated 12 > 10 rejected");
        check(inv.available("A") == 10, "nothing reserved");
    }
    // 2) when one line fails, the other must not stay reserved
    {
        meridian::Inventory inv;
        inv.register_sku("A", 10);
        inv.register_sku("B", 1);
        check(throws([&] { inv.reserve({{"A", 5}, {"B", 5}}); }), "atomic reserve rejected");
        check(inv.available("A") == 10, "A untouched after failure");
        check(inv.available("B") == 1, "B untouched after failure");
    }
    // 3) a normal reservation still works
    {
        meridian::Inventory inv;
        inv.register_sku("A", 10);
        inv.reserve({{"A", 4}});
        check(inv.available("A") == 6, "normal reserve works");
    }

    if (failures) {
        std::fprintf(stderr, "%d checks failed\\n", failures);
        return 1;
    }
    std::printf("stock bug test passed\\n");
    return 0;
}
'''


def main():
    write_task(
        "11-go-rounding", "go", "Go pricing truncates tax rounding",
        T11,
        make_patch("services/pricing-go/pricing/pricing.go",
                   "\treturn (num + den/2) / den", "\treturn num / den"),
        {"services/pricing-go/pricing/bug_test.go": H11},
        "cd services/pricing-go && go test ./...",
        "cd services/pricing-go && go test ./pricing/ -run 'TestHiddenTaxRoundsHalfUp|TestHiddenPercentageRounds|TestHiddenExactDivision'",
        ["services/pricing-go/pricing/pricing_test.go"],
    )

    write_task(
        "12-node-tax", "node", "Node checkout truncates tax",
        T12,
        make_patch("services/checkout-node/src/cart.js",
                   "  return Math.floor((net * rateBps + 5000) / 10000); // round to the cent",
                   "  return Math.floor((net * rateBps) / 10000);"),
        {"services/checkout-node/test/bug.test.js": H12},
        "cd services/checkout-node && node --test",
        "cd services/checkout-node && node --test test/bug.test.js",
        ["services/checkout-node/test/cart.test.js"],
    )

    write_task(
        "13-java-business-day", "java", "Java reporting uses the wrong time zone",
        T13,
        make_patch("services/reporting-java/src/main/java/meridian/report/BusinessDay.java",
                   "        ZonedDateTime local = at.atZone(zone);",
                   "        ZonedDateTime local = at.atZone(java.time.ZoneOffset.UTC);"),
        {"services/reporting-java/src/main/java/meridian/report/ReportBugTest.java": H13},
        "cd services/reporting-java && make test",
        "cd services/reporting-java && mkdir -p build/classes && "
        "javac -encoding UTF-8 -d build/classes $(find src/main/java -name '*.java') && "
        "java -cp build/classes meridian.report.ReportBugTest",
        ["services/reporting-java/src/main/java/meridian/report/ReportTest.java"],
    )

    write_task(
        "14-rust-ledger-sign", "rust", "Rust ledger flips the adjustment sign",
        T14,
        make_patch("services/ledger-rust/src/lib.rs",
                   "            Kind::Adjust => 1,", "            Kind::Adjust => -1,"),
        {"services/ledger-rust/tests/bug.rs": H14},
        "cd services/ledger-rust && cargo test",
        "cd services/ledger-rust && cargo test --test bug",
        [],
    )

    write_task(
        "15-c-barcode-checksum", "c", "C barcode checksum weights swapped",
        T15,
        make_patch("services/barcode-c/barcode.c",
                   "        sum += (i % 2 == 0) ? d : d * 3;",
                   "        sum += (i % 2 == 0) ? d * 3 : d;"),
        {"services/barcode-c/bug_test.c": H15},
        "cd services/barcode-c && make test",
        "cd services/barcode-c && cc -std=c11 -Wall -o /tmp/bug_test barcode.c bug_test.c && /tmp/bug_test",
        ["services/barcode-c/test_barcode.c"],
    )

    write_task(
        "16-cpp-stock-atomic", "cpp", "C++ stock reservation is not atomic",
        T16,
        make_patch(
            "services/stock-cpp/stock.cpp",
            """    for (const auto& [sku, qty] : wanted) {
        require_positive(qty, "reserve qty");
        if (!has(sku)) {
            throw InsufficientStock(sku + ": no such sku");
        }
        if (get(sku).available() < qty) {
            throw InsufficientStock(sku + ": want " + std::to_string(qty) + ", available " +
                                    std::to_string(get(sku).available()));
        }
    }
    for (const auto& [sku, qty] : wanted) {
        get(sku).reserve(qty);
    }""",
            """    for (const auto& [sku, qty] : wanted) {
        require_positive(qty, "reserve qty");
        get(sku).reserve(qty);
    }""",
        ),
        {"services/stock-cpp/bug_test.cpp": H16},
        "cd services/stock-cpp && make test",
        "cd services/stock-cpp && c++ -std=c++17 -Wall -o /tmp/bug_stock stock.cpp bug_test.cpp && /tmp/bug_stock",
        ["services/stock-cpp/test_stock.cpp"],
    )

    print("generated 6 multilingual tasks")


if __name__ == "__main__":
    main()