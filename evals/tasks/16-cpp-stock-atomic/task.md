# C++ stock reservation is not atomic

The C++ stock service (stock-cpp) oversells the same way the main service used to: one order
carries the same SKU on two lines, each within stock, together over it - and the reservation
still succeeds.

The reservation must merge the lines of one SKU first, judge the total, and be all-or-nothing.
