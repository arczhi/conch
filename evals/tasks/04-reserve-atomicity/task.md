# failed reservation is not rolled back

After a failed checkout, stock has still shrunk - the order was never created but the goods
stayed reserved, so available stock drifts below reality.

Looks like when one SKU runs short mid-way, the ones already reserved are not rolled back.
A reservation must be all-or-nothing; an unknown SKU must be rejected as insufficient stock,
not blow up with a KeyError.
