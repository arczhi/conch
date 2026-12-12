#include "stock.hpp"

#include <cstdio>
#include <string>

static int failures = 0;

static void check(bool cond, const std::string& what) {
    if (!cond) {
        failures++;
        std::fprintf(stderr, "FAIL: %s\n", what.c_str());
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
        std::fprintf(stderr, "%d checks failed\n", failures);
        return 1;
    }
    std::printf("stock bug test passed\n");
    return 0;
}
