// Stock reservation.
//
// Same rules as the Python side, but here we own memory and exception safety ourselves:
// reserve either takes effect entirely or not at all, and neither release nor commit may push a

#pragma once

#include <cstdint>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

namespace meridian {

struct InsufficientStock : std::runtime_error {
    explicit InsufficientStock(const std::string& msg) : std::runtime_error(msg) {}
};

struct InvalidQuantity : std::runtime_error {
    explicit InvalidQuantity(const std::string& msg) : std::runtime_error(msg) {}
};

class StockRecord {
public:
    explicit StockRecord(std::string sku, std::int64_t on_hand = 0);

    const std::string& sku() const { return sku_; }
    std::int64_t on_hand() const { return on_hand_; }
    std::int64_t reserved() const { return reserved_; }
    std::int64_t available() const { return on_hand_ - reserved_; }

    void receive(std::int64_t qty);
    void reserve(std::int64_t qty);
    void release(std::int64_t qty);
    void commit(std::int64_t qty);
    void adjust(std::int64_t delta);

private:
    std::string sku_;
    std::int64_t on_hand_;
    std::int64_t reserved_;
};

class Inventory {
public:
    StockRecord& register_sku(const std::string& sku, std::int64_t on_hand = 0);
    StockRecord& get(const std::string& sku);
    bool has(const std::string& sku) const;

    // Reserve {sku: qty}. Validate everything first, then commit.
    void reserve(const std::map<std::string, std::int64_t>& wanted);
    void release(const std::map<std::string, std::int64_t>& wanted);
    void commit(const std::map<std::string, std::int64_t>& wanted);

    std::int64_t available(const std::string& sku) const;
    std::vector<std::string> low(std::int64_t threshold) const;
    std::size_t size() const { return records_.size(); }

private:
    std::map<std::string, StockRecord> records_;
};

// Merge the lines of one SKU into a single quantity. Must happen before reserving.
std::map<std::string, std::int64_t> aggregate(const std::vector<std::pair<std::string, std::int64_t>>& lines);

}  // namespace meridian