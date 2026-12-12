# business day boundary is wrong

The night shift lands in the wrong day: an order at 02:00 local on the 12th shows up in the
12th's report, but it belongs to the 11th's business day (stores open at 08:00, so the small
hours are backfill for the night before).

On top of that the day boundary is computed in UTC, where 02:00 local is still the previous
day. Both are wrong.
