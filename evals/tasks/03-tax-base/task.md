# tax computed on the pre-discount amount

Invoiced amounts for taxed categories (food, electronics) do not add up: we compute tax on
the pre-discount amount, while the invoice must use the amount actually collected.

Example: a 100 yuan item with a 10 yuan line discount; 13% tax should be 90*13% = 11.70 and
we produce 13.00. A 1.30 gap per line, and two customers have already complained.
