# conch vs pi

Model `deepseek-flash`, effort `medium`, same key, same repos, same tasks, one run per task.
Two runs are kept below because they disagree on two tasks: the variance is part of the finding.

## Run `20261212-152809` - current protocol (per-turn batching, hard step budget 24)

| task | lang | conch | steps | time | tokens | pi | steps | time | tokens |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 01-rounding | python | ✅ | 19 | 53.6s | 87411 | ✅ | 10 | 14.8s | 162647 |
| 02-discount-stacking | python | ✅ | 24 | 43.1s | 139667 | ✅ | 15 | 41.3s | 290471 |
| 03-tax-base | python | ✅ | 17 | 23.2s | 61712 | ✅ | 12 | 30.9s | 283637 |
| 04-reserve-atomicity | python | ✅ | 24 | 33.7s | 142149 | ✅ | 9 | 14.3s | 153540 |
| 05-order-transitions | python | ✅ | 24 | 52.6s | 156395 | ✅ | 17 | 40.9s | 661992 |
| 06-refund-quota | python | ✅ | 22 | 48.2s | 175265 | ✅ | 13 | 26.6s | 230722 |
| 07-pagination | python | ✅ | 23 | 35.6s | 127847 | ✅ | 15 | 19.2s | 231832 |
| 08-business-day | python | ✅ | 19 | 23.4s | 103892 | ✅ | 13 | 22.9s | 256307 |
| 09-csv-export | python | ✅ | 22 | 24.1s | 78703 | ✅ | 10 | 9.0s | 136645 |
| 10-csv-import-sku | python | ✅ | 24 | 91.6s | 270004 | ✅ | 10 | 14.6s | 152017 |
| 11-go-rounding | go | ✅ | 22 | 36.8s | 114409 | ✅ | 11 | 14.6s | 160838 |
| 12-node-tax | node | ✅ | 10 | 10.3s | 27627 | ✅ | 12 | 11.8s | 172815 |
| 13-java-business-day | java | ❌ | 24 | 20.1s | 53265 | ✅ | 13 | 13.5s | 199119 |
| 14-rust-ledger-sign | rust | ✅ | 12 | 14.9s | 35829 | ✅ | 6 | 22.4s | 76613 |
| 15-c-barcode-checksum | c | ✅ | 15 | 17.9s | 45233 | ✅ | 8 | 27.1s | 109623 |
| 16-cpp-stock-atomic | cpp | ❌ | 24 | 36.8s | 137885 | ✅ | 13 | 56.1s | 227150 |

- **conch**: 14/16 fixed, 566s, 1,757,293 tokens, 20.3 steps on average, 35.4s per task
- **pi**: 16/16 fixed, 380s, 3,505,968 tokens, 11.7 steps on average, 23.8s per task

## Run `20261212-151745` - same code, earlier sample

| metric | conch | pi | ratio |
| --- | --- | --- | --- |
| fixed | 16/16 | 16/16 | - |
| total time | 594.1s | 419.0s | 1.42x slower |
| total tokens | 1,783,236 | 3,701,819 | **2.08x cheaper** |
| mean steps | 20.4 | 11.6 | 1.76x more |
| tokens per task | 111,452 | 231,364 | 2.08x cheaper |

13 and 16 passed here and both failed in the run above, at identical settings. Two samples are not
enough to call either of them solved on the conch side; they are the two tasks where a single-tool
loop has to reason about a JVM or a C++ build it cannot inspect cheaply.

## The budget sweep (conch only)

`--max-steps` is written into the system prompt as a hard budget, and the model spends it. That
makes the budget the strongest cost knob in the whole design:

| budget | tasks | fixed | tokens per task | time per task |
| --- | --- | --- | --- | --- |
| 12 | the eight hardest python/cpp tasks | 6/8 | 41k | 27s |
| 16 | 10, 16 | 1/2 | 62k | 27s |
| 18 | 10, 16 | 1/2 | 80k | 32s |
| 24 | all 16 | 14/16 - 16/16 | 110k | 35s |

At 12 steps conch costs 41k tokens per task, roughly five times cheaper than pi, and it starts
dropping hard tasks. At 24 it matches pi's correctness in one run and loses two tasks in another.

## What the numbers say

**Correctness is saturated for pi, not for conch.** pi fixes every task in every run. conch fixes
every task in the good run and 14/16 in the bad one, so its weakness is concentrated on the JVM and
C++ tasks, where it burns turns on toolchain probing (`javac` flags, `g++ -pthread`).

**Token efficiency is conch's decisive win and it is structural.** pi re-sends a large, tool-shaped
context every turn (~20k tokens per step); conch sends a compact transcript (~5k per step). Even at
1.75x the steps, conch spends half the tokens. Nothing in this design is going to lose that lead.

**Steps and wall clock are pi's win and it is also structural.** One bash tool means a read is a
round trip, and a round trip is where both steps and seconds come from. Batching many commands into
one block recovered part of it (mean 30.9 -> 20.4 steps) but cannot close a 2x gap that comes from
tool granularity.

**The model does not know when to stop.** On 9 of 16 tasks conch ends at the budget ceiling while
the fix is already correct - it keeps re-running the repo's suite and auditing neighbouring
services. Telling it "the budget is a ceiling, not a target, aim for 8 steps" changed nothing
measurably, so this is not an instruction-following problem that a better sentence would fix.

## Honest conclusion

At equal correctness, conch wins tokens by ~2x and loses steps and wall clock by ~1.7x and ~1.4x.
Winning all four at once is not reachable from here by prompt tuning: steps and seconds are
dominated by tool granularity, and the only lever that cuts them - a smaller budget - costs
correctness on the hardest tasks first.

What would actually move it, in order of expected value:

1. Let one turn carry a plan of several steps and stream their compact results back, so a
   read-fix-verify triple costs one round trip instead of three. This is a runtime change, not a
   prompt change, and it keeps the one-tool philosophy.
2. Keep the machine-level summary of what changed (the `[changed]` diffstat already appended to
   every observation removed a whole class of silent no-op `sed` turns).
3. Derive a per-task budget from a cheap probe of repo size instead of one global ceiling.

## Reproducing

```
make eval-check                                    # 16/16 tasks must be usable
DEEPSEEK_API_KEY=... CONCH_STEPS=24 make eval
python3 evals/tools/report.py --run <stamp> --out evals/REPORT.md
```