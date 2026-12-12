# amount rounding truncated

The checkout desk reports money coming out a cent short of a hand calculation.

Take a 19.90 order with a 10% member discount: 1.99. Then 13% tax on 17.91 is 2.3283,
which should round half up to 2.33. We produce 2.32, and after a few dozen orders a day
the reconciliation is visibly off.

Check whether the rounding is being truncated. Note that rounding down elsewhere
(spreading remainders) is intentional - do not "fix" it globally.
