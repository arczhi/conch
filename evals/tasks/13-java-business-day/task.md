# Java reporting uses the wrong time zone

The Java reporting service (reporting-java) does not reconcile with the main service: orders
placed at 01:00 land on the next day, so a 12th-02:00 local order shows up on the 13th.

The main service cuts business days in the store's time zone; Java looks like it still uses UTC.
