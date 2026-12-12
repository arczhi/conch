# Rust ledger flips the adjustment sign

The Rust ledger service (ledger-rust) is always one entry off at shift handover: recording a
+500 stock-count adjustment makes the ledger balance go *down* by 500.

Money in is positive, money out negative, and an adjustment is recorded as given - its sign is
being flipped.
