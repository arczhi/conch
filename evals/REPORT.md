# conch vs pi (20261212-140329)

Model `deepseek-flash`, effort `medium`, same key, same repo, same tasks.

| task | lang | conch | steps | time | tokens | pi | steps | time | tokens |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 01-rounding | python | ✅ | 30 | 44.6s | 204544 | ✅ | 9 | 11.9s | 136274 |
| 02-discount-stacking | python | ✅ | 50 | 98.9s | 580387 | ✅ | 12 | 22.0s | 260849 |
| 03-tax-base | python | ✅ | 33 | 42.1s | 261999 | ✅ | 15 | 27.8s | 539030 |
| 04-reserve-atomicity | python | ✅ | 41 | 64.8s | 437431 | ✅ | 11 | 12.9s | 169821 |
| 05-order-transitions | python | ✅ | 50 | 97.6s | 618459 | ✅ | 15 | 26.0s | 382933 |
| 06-refund-quota | python | ✅ | 36 | 86.5s | 305341 | ✅ | 10 | 21.6s | 250777 |
| 07-pagination | python | ✅ | 20 | 24.5s | 104507 | ✅ | 14 | 17.9s | 206300 |
| 08-business-day | python | ✅ | 45 | 80.5s | 620644 | ✅ | 13 | 31.4s | 336338 |
| 09-csv-export | python | ✅ | 25 | 28.1s | 112471 | ✅ | 10 | 12.3s | 138257 |
| 10-csv-import-sku | python | ✅ | 35 | 49.7s | 264063 | ✅ | 8 | 11.6s | 141563 |
| 11-go-rounding | go | ✅ | 12 | 15.0s | 34876 | ✅ | 7 | 8.2s | 91047 |
| 12-node-tax | node | ✅ | 11 | 8.8s | 28324 | ✅ | 8 | 10.0s | 137528 |
| 13-java-business-day | java | ✅ | 20 | 25.3s | 114052 | ✅ | 12 | 14.0s | 223717 |
| 14-rust-ledger-sign | rust | ✅ | 34 | 63.6s | 259818 | ✅ | 6 | 12.6s | 74544 |
| 15-c-barcode-checksum | c | ✅ | 21 | 26.7s | 107041 | ✅ | 8 | 16.7s | 113989 |
| 16-cpp-stock-atomic | cpp | ✅ | 31 | 41.3s | 255893 | ✅ | 10 | 31.4s | 285074 |

## Summary

- **conch**: fixed 16/16, partial 0, failed 0, timeout 0; 798.0s total, 4,309,850 total tokens, 30.9 steps on average
- **pi**: fixed 16/16, partial 0, failed 0, timeout 0; 288.3s total, 3,488,041 total tokens, 10.5 steps on average

## What the numbers say

**The task set is saturated.** Both agents fix all 16 bugs, so success rate cannot separate them
any more. What is left to compare is the shape of the work: how many round trips, how long, how
many tokens.

**The gap is tool granularity, not model quality.** Both sides used the same key, the same
`deepseek-flash`, the same `medium` effort and the same repo. conch exposes exactly one tool -
bash - so reading a single line of code costs a full round trip: `cat -n`, then `sed -n`, then
the edit. pi ships read/bash/edit/write, so one turn does what conch needs three for. conch ends
up at ~3x the steps and ~2.8x the wall clock for the same fixes.

**Two tasks pinned at the step limit.** 02 and 05 hit `--max-steps 50` on the conch side and yet
still ended `fixed`, which means the loop budget - not the model - was the binding constraint.
A larger budget would have cost more tokens, not more correctness.

**Token accounting matches.** conch sums `total_tokens` over every call; the pi side sums
`message.usage.totalTokens` per turn. Same definition on both sides, so the totals are comparable.

## Why this is still a useful harness

The 16 tasks are a fixture pair - one bug injected into a working polyglot repo, one hidden test
that only the fix satisfies, plus the repo's own suite to prove nothing else broke. That makes the
harness reusable for the next model or the next runtime: drop in a binary, keep the tasks, and the
verdict is `fixed` / `partial` / `failed` with no human judgement in the loop.

conch's single-tool design is a deliberate trade: an order of magnitude less code than a
tool-rich agent, and it still fixes every bug here. The cost is visible in the table above, and
it is the honest answer to "is minimal enough?" - minimal works, but it pays per step.

## Reproducing

```
make eval-check          # 16/16 tasks must be usable
DEEPSEEK_API_KEY=... make eval
python3 evals/tools/report.py --run <stamp> --out evals/REPORT.md
```
