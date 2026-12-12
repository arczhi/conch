#include "stock.hpp"

#include <algorithm>
#include <utility>

namespace meridian {

namespace {
void require_positive(std::int64_t qty, const char* what) {
    if (qty <= 0) {
        throw InvalidQuantity(std::string(what) + " must be positive");
    }
}
}  // namespace

StockRecord::StockRecord(std::string sku, std::int64_t on_hand)
    : sku_(std::move(sku)), on_hand_(on_hand), reserved_(0) {
    if (on_hand_ < 0) {
        throw InvalidQuantity("initial on_hand must not be negative");
    }
}

void StockRecord::receive(std::int64_t qty) {
    require_positive(qty, "receive qty");
    on_hand_ += qty;
}

void StockRecord::reserve(std::int64_t qty) {
    require_positive(qty, "reserve qty");
    if (qty > available()) {
        throw InsufficientStock(sku_ + ": want " + std::to_string(qty) + ", available " +
                                std::to_string(available()));
    }
    reserved_ += qty;
}

void StockRecord::release(std::int64_t qty) {
    require_positive(qty, "release qty");
    reserved_ = std::max<std::int64_t>(0, reserved_ - qty);
}

void StockRecord::commit(std::int64_t qty) {
    require_positive(qty, "commit qty");
    if (qty > reserved_) {
        throw InsufficientStock(sku_ + ": reserved " + std::to_string(reserved_) + ", commit " +
                                std::to_string(qty));
    }
    reserved_ -= qty;
    on_hand_ -= qty;
}

void StockRecord::adjust(std::int64_t delta) {
    if (on_hand_ + delta < 0) {
        throw InvalidQuantity(sku_ + ": adjust makes on_hand negative");
    }
    on_hand_ += delta;
}

StockRecord& Inventory::register_sku(const std::string& sku, std::int64_t on_hand) {
    auto it = records_.find(sku);
    if (it == records_.end()) {
        it = records_.emplace(sku, StockRecord(sku, on_hand)).first;
    } else if (on_hand) {
        it->second.receive(on_hand);
    }
    return it->second;
}

StockRecord& Inventory::get(const std::string& sku) {
    auto it = records_.find(sku);
    if (it == records_.end()) {
        throw std::out_of_range("no stock record for " + sku);
    }
    return it->second;
}

bool Inventory::has(const std::string& sku) const {
    return records_.find(sku) != records_.end();
}

void Inventory::reserve(const std::map<std::string, std::int64_t>& wanted) {
    for (const auto& [sku, qty] : wanted) {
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
    }
}

void Inventory::release(const std::map<std::string, std::int64_t>& wanted) {
    for (const auto& [sku, qty] : wanted) {
        if (has(sku)) {
            get(sku).release(qty);
        }
    }
}

void Inventory::commit(const std::map<std::string, std::int64_t>& wanted) {
    for (const auto& [sku, qty] : wanted) {
        get(sku).commit(qty);
    }
}

std::int64_t Inventory::available(const std::string& sku) const {
    auto it = records_.find(sku);
    return it == records_.end() ? 0 : it->second.available();
}

std::vector<std::string> Inventory::low(std::int64_t threshold) const {
    std::vector<std::string> out;
    for (const auto& [sku, rec] : records_) {
        if (rec.available() <= threshold) {
            out.push_back(sku);
        }
    }
    return out;
}

std::map<std::string, std::int64_t> aggregate(
    const std::vector<std::pair<std::string, std::int64_t>>& lines) {
    std::map<std::string, std::int64_t> out;
    for (const auto& [sku, qty] : lines) {
        if (qty <= 0) {
            throw InvalidQuantity(sku + ": qty must be positive");
        }
        out[sku] += qty;
    }
    return out;
}

}  // namespace meridian