# shipped orders can be cancelled

A shipped order can still be "cancelled": stock is not restored and a cancellation lands in
the ledger anyway.

The rule is clear: once shipped, the only way out is a return, never a cancel. Cancel is
allowed only before shipping, and it must release the reservation.
