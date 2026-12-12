# conch vs pi

Model `deepseek-flash`, effort `medium`, same key, same repos, same tasks, one run per task.
The chat transcript is the same on both sides, so the numbers compare the runtimes, not the model.

## Run `20261212-180758` - policy sandbox + step-reduction pass

| task | lang | conch | steps | time | tokens | pi | steps | time | tokens |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 01-rounding | python | ✅ | 20 | 34.3s | 121804 | ✅ | 8 | 11.4s | 110812 |
| 02-discount-stacking | python | ✅ | 20 | 29.7s | 109737 | ✅ | 11 | 20.0s | 191456 |
| 03-tax-base | python | ✅ | 24 | 49.1s | 149205 | ✅ | 15 | 34.8s | 366329 |
| 04-reserve-atomicity | python | ✅ | 16 | 25.6s | 110292 | ✅ | 11 | 15.4s | 197869 |
| 05-order-transitions | python | ✅ | 24 | 46.8s | 161060 | ✅ | 20 | 42.6s | 741894 |
| 06-refund-quota | python | ✅ | 24 | 22.1s | 74238 | ✅ | 19 | 47.8s | 444185 |
| 07-pagination | python | ✅ | 18 | 38.3s | 158612 | ✅ | 14 | 17.5s | 193973 |
| 08-business-day | python | ✅ | 18 | 29.1s | 121703 | ✅ | 12 | 30.0s | 292534 |
| 09-csv-export | python | ✅ | 13 | 21.7s | 55928 | ✅ | 8 | 9.8s | 110361 |
| 10-csv-import-sku | python | ✅ | 18 | 19.8s | 99724 | ✅ | 8 | 9.2s | 109616 |
| 11-go-rounding | go | ✅ | 11 | 15.1s | 39713 | ✅ | 9 | 13.4s | 131866 |
| 12-node-tax | node | ✅ | 10 | 12.2s | 35112 | ✅ | 7 | 8.2s | 99128 |
| 13-java-business-day | java | ✅ | 24 | 39.6s | 155003 | ✅ | 12 | 33.7s | 183570 |
| 14-rust-ledger-sign | rust | ✅ | 8 | 8.7s | 19118 | ✅ | 11 | 26.3s | 144659 |
| 15-c-barcode-checksum | c | ✅ | 20 | 28.7s | 95876 | ✅ | 11 | 27.4s | 150558 |
| 16-cpp-stock-atomic | cpp | ❌ | 24 | 25.8s | 117368 | ✅ | 10 | 28.7s | 178195 |

- **conch**: 15/16 fixed, 447s, 1,624,493 tokens, 17.8 steps on average, 27.9s per task
- **pi**: 16/16 fixed, 376s, 3,647,005 tokens, 11.9 steps on average, 23.5s per task

What this run says: the sandbox rewrite cost nothing measurable (446s / 1.65M before, 447s / 1.62M
after, same 15/16), and the three step-reduction features - auto-expanding the line a traceback
names, collapsing a byte-identical observation, and flagging an edit that changed no file - did not
move the step count either (17.3 -> 17.8, inside the run-to-run spread of a single-sample suite).
Token cost per step is where conch still wins by a wide margin: ~5.7k tokens per step against pi's
~19k, because pi pastes tool schemas and file bodies into a growing transcript.

The honest gap: conch needs ~1.5x the turns and ~1.2x the wall clock, because a read is a round
trip when bash is the only tool. `16-cpp-stock-atomic` remains the one repeat failure.

## Run `20261212-164800` - runtime before the policy sandbox

| task | lang | conch | steps | time | tokens | pi | steps | time | tokens |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 01-rounding | python | ✅ | 18 | 31.2s | 106402 | ✅ | 13 | 39.5s | 285255 |
| 02-discount-stacking | python | ✅ | 22 | 34.2s | 148124 | ✅ | 12 | 30.8s | 306121 |
| 03-tax-base | python | ✅ | 18 | 27.6s | 93788 | ✅ | 11 | 31.4s | 244840 |
| 04-reserve-atomicity | python | ✅ | 16 | 34.0s | 101854 | ✅ | 9 | 11.4s | 143384 |
| 05-order-transitions | python | ✅ | 24 | 44.1s | 170529 | ✅ | 38 | 74.9s | 1299376 |
| 06-refund-quota | python | ✅ | 17 | 41.1s | 104802 | ✅ | 11 | 17.5s | 188275 |
| 07-pagination | python | ✅ | 24 | 25.4s | 115891 | ✅ | 14 | 19.3s | 220467 |
| 08-business-day | python | ✅ | 17 | 37.1s | 132856 | ✅ | 15 | 43.0s | 345861 |
| 09-csv-export | python | ✅ | 10 | 13.5s | 43650 | ✅ | 8 | 9.3s | 104281 |
| 10-csv-import-sku | python | ✅ | 12 | 17.6s | 56562 | ✅ | 8 | 11.4s | 122668 |
| 11-go-rounding | go | ✅ | 9 | 15.3s | 26478 | ✅ | 12 | 35.2s | 197663 |
| 12-node-tax | node | ✅ | 9 | 11.0s | 25006 | ✅ | 9 | 14.2s | 139776 |
| 13-java-business-day | java | ✅ | 11 | 13.0s | 38979 | ✅ | 10 | 15.3s | 173797 |
| 14-rust-ledger-sign | rust | ✅ | 23 | 36.2s | 108243 | ✅ | 9 | 27.4s | 122436 |
| 15-c-barcode-checksum | c | ✅ | 23 | 37.2s | 136124 | ✅ | 8 | 25.0s | 110217 |
| 16-cpp-stock-atomic | cpp | ❌ | 24 | 27.9s | 244142 | ✅ | 13 | 34.6s | 248134 |

- **conch**: 15/16 fixed, 446s, 1,653,430 tokens, 17.3 steps on average, 27.9s per task
- **pi**: 16/16 fixed, 440s, 4,252,551 tokens, 12.5 steps on average, 27.5s per task

## Where this came from

Same 16 tasks, same model, four runtimes of conch. Every row is a full suite except the last two.

| runtime | fixed | steps | time | tokens | what changed |
| --- | --- | --- | --- | --- | --- |
| baseline | 16/16 | 30.9 | 798s | 4.31M | one block per turn, 3k observation, no budget |
| + batch a step per turn, stated budget | 16/16 | 20.4 | 594s | 1.78M | multi-command blocks, `--max-steps` in the prompt |
| + plan blocks, `[changed]`, 6k observation | 16/16 | 16.8 | 381s | 1.58M | run `20261212-161228` |
| + second sample of the same runtime | 15/16 | 17.3 | 446s | 1.65M | run `20261212-164800` |
| + policy sandbox (landlock/seccomp), error-line expand, dedup, stale-edit warning | 15/16 | 17.8 | 447s | 1.62M | run `20261212-180758` |

Three things did the work: a turn now carries a whole step instead of one command, the step budget
is stated up front so the model stops instead of auditing, and the observation cap went from 3k to
6k characters so a 400-line file is read in one turn instead of three. Going further to 12k made
single turns slower without buying steps back - the transcript is re-sent every call, so characters
and seconds are the same currency here.

## The plan-block capability is in, but the model does not use it

A reply may now contain several ```bash blocks; they run in order, the plan stops at the first
failure, and all results come back in one observation. Across the last two full runs, 98% of turns
still contained exactly one block. The reason is structural, not stylistic: the second block would
have to be written before the first one's output is known, and most steps exist precisely to find
out what the next step should be. It stays because it costs nothing and it makes a speculative
"patch, then check" cycle safe - but it is not the lever.

## What is left

**Tokens: conch wins by 2.5x and it is structural.** pi re-sends a tool-shaped context every turn
(~20k tokens per step); conch sends a compact transcript (~5k). This lead does not depend on tuning.

**Wall clock: now a tie.** 446s vs 440s total, 27.9s vs 27.5s per task. conch spends more turns on
shorter turns; pi spends fewer turns on longer ones.

**Steps: pi still wins by 1.4x.** One bash tool means a read is a round trip. Batching, the budget
and the wider observation took conch from 30.9 to 17.3 steps; what is left is the granularity
itself, and the only knob that still moves it - a smaller budget - costs correctness first on the
hardest tasks (see the sweep below).

**Correctness: one task is genuinely harder for conch.** 16-cpp-stock-atomic is the only repeat
failure across runs. It needs a `std::atomic` fix inside a small C++ service, and conch spends its
turns on compiler/linker probing. 13-java was flaky in earlier runs and has been stable since the
observation cap went up.

## The budget sweep (conch only, earlier runtime)

| budget | tasks | fixed | tokens per task | time per task |
| --- | --- | --- | --- | --- |
| 12 | the eight hardest python/cpp tasks | 6/8 | 41k | 27s |
| 16 | 10, 16 | 1/2 | 62k | 27s |
| 18 | 10, 16 | 1/2 | 80k | 32s |
| 24 | all 16 | 15-16/16 | 104k | 28s |

## Reproducing

```
make eval-check                                    # 16/16 tasks must be usable
DEEPSEEK_API_KEY=... CONCH_STEPS=24 make eval
python3 evals/tools/report.py --run <stamp> --out evals/REPORT.md
```
