#include "stock.hpp"

#include <cstdio>
#include <string>

namespace {

int failures = 0;
int checks = 0;

void check(bool cond, const std::string& what) {
    checks++;
    if (!cond) {
        failures++;
        std::fprintf(stderr, "FAIL: %s\n", what.c_str());
    }
}

template <typename Fn>
void expect_throw(Fn fn, const std::string& what) {
    try {
        fn();
        failures++;
        checks++;
        std::fprintf(stderr, "FAIL: %s (no throw)\n", what.c_str());
    } catch (const std::exception&) {
        checks++;
    }
}

void test_basic() {
    meridian::Inventory inv;
    inv.register_sku("FH-1", 10);
    check(inv.available("FH-1") == 10, "initial available");
    inv.reserve({{"FH-1", 4}});
    check(inv.available("FH-1") == 6, "available after reserve");
}

void test_reserve_all_or_nothing() {
    meridian::Inventory inv;
    inv.register_sku("A", 10);
    inv.register_sku("B", 1);
    expect_throw([&] { inv.reserve({{"A", 5}, {"B", 5}}); }, "second sku short");
    check(inv.available("A") == 10, "first sku untouched");
}

void test_duplicate_sku_aggregated() {
    meridian::Inventory inv;
    inv.register_sku("A", 10);
    auto wanted = meridian::aggregate({{"A", 6}, {"A", 6}});
    check(wanted.at("A") == 12, "aggregate sums");
    expect_throw([&] { inv.reserve(wanted); }, "12 > 10");
    check(inv.available("A") == 10, "nothing reserved");
}

void test_commit() {
    meridian::Inventory inv;
    inv.register_sku("A", 5);
    inv.reserve({{"A", 2}});
    inv.commit({{"A", 2}});
    check(inv.get("A").on_hand() == 3, "on_hand after commit");
    check(inv.get("A").reserved() == 0, "reserved cleared");
}

void test_commit_without_reserve() {
    meridian::Inventory inv;
    inv.register_sku("A", 5);
    expect_throw([&] { inv.commit({{"A", 1}}); }, "commit without reserve");
}

void test_release_floor_zero() {
    meridian::Inventory inv;
    inv.register_sku("A", 5);
    inv.reserve({{"A", 1}});
    inv.release({{"A", 9}});
    check(inv.get("A").reserved() == 0, "reserved never negative");
}

void test_adjust() {
    meridian::Inventory inv;
    inv.register_sku("A", 3);
    inv.get("A").adjust(-1);
    check(inv.get("A").on_hand() == 2, "adjust down");
    expect_throw([&] { inv.get("A").adjust(-5); }, "adjust below zero");
}

void test_low() {
    meridian::Inventory inv;
    inv.register_sku("A", 2);
    inv.register_sku("B", 50);
    auto rows = inv.low(5);
    check(rows.size() == 1 && rows[0] == "A", "low stock list");
}

void test_unknown_sku() {
    meridian::Inventory inv;
    expect_throw([&] { inv.reserve({{"ZZ", 1}}); }, "unknown sku reserve");
    check(inv.available("ZZ") == 0, "unknown available is zero");
}

void test_negative_inputs() {
    meridian::Inventory inv;
    inv.register_sku("A", 1);
    expect_throw([&] { inv.get("A").receive(-1); }, "negative receive");
    expect_throw([&] { inv.get("A").reserve(0); }, "zero reserve");
}

}  // namespace

int main() {
    test_basic();
    test_reserve_all_or_nothing();
    test_duplicate_sku_aggregated();
    test_commit();
    test_commit_without_reserve();
    test_release_floor_zero();
    test_adjust();
    test_low();
    test_unknown_sku();
    test_negative_inputs();

    if (failures) {
        std::fprintf(stderr, "%d/%d checks failed\n", failures, checks);
        return 1;
    }
    std::printf("stock: %d checks passed\n", checks);
    return 0;
}