# No step cap, both sides (20261213-001910 / -002112 / -002247)

`CONCH_STEPS` unset: conch gets no step budget at all, exactly like pi. Three rounds, 16 tasks each.

| round | conch steps | conch s | conch tokens | fixed | pi steps | pi s | pi tokens | fixed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 20261213-001910 | 148 | 275.8 | 0.99M | 16/16 | 194 | 406.3 | 3.81M | 16/16 |
| 20261213-002112 | 141 | 215.3 | 0.81M | 16/16 | 192 | 342.8 | 3.98M | 16/16 |
| 20261213-002247 | 140 | 238.3 | 0.95M | 16/16 | 170 | 294.3 | 3.35M | 16/16 |
| **median** | **141** | **238** | **0.95M** | **48/48** | **192** | **343** | **3.81M** | **48/48** |

Steps −27%, wall clock −31%, tokens −75%, correctness tied at the ceiling (16/16 per side, every
round). The three features that buy this are the ones in "What moved the numbers" below: the cold
start, one reply carrying several blocks that run as a plan, and the runtime stopping the run when
the check it saw red at step 0 goes green. No per-task rule, no task-specific hint, no cap that a
task is allowed to hit.

# Same budget on both sides (20261213-000103 / -000309)

`CONCH_STEPS=50`, which no task came close to using (the worst was 20), so the budget is a runaway
guard and nothing else. pi never had one. Two rounds:

| | conch | pi |
| --- | --- | --- |
| tasks fixed | 32/32 | 32/32 |
| steps per round | 179, 156 | 181, 178 |
| wall clock per round | 313s, 275s | 382s, 320s |
| tokens per round | 1.16M, 1.10M | 3.49M, 3.35M |

Medians: **167.5 steps vs 179.5 (−7%), 294s vs 351s (−16%), 1.13M vs 3.42M (−3.0x)**, correctness
tied at 16/16 in both rounds. The 24-step table above still shows one failure because that budget
was conch's alone; with a non-binding budget the gap disappears, which is the more honest headline.

# conch vs pi (three rounds, 20261212-225146 / -225346 / -225533)

Model `deepseek-flash`, effort `medium`, same key, same repo, same 16 tasks, `CONCH_STEPS=24`.
Three back-to-back rounds per agent; the numbers below are medians, because one round swings by
±25% on this model (temperature 0 is not determinism on a MoE).

| | conch | pi | |
| --- | --- | --- | --- |
| tasks fixed | 47/48 | 48/48 | pi +1 |
| steps (median of round totals) | **163** | 178 | conch −8% |
| wall clock (median) | **290s** | 349s | conch −17% |
| tokens (median) | **1.03M** | 3.66M | conch −3.5x |

Per round:

| round | conch steps / s / tokens | pi steps / s / tokens |
| --- | --- | --- |
| 1 | 183 / 382 / 1.31M | 171 / 321 / 3.28M |
| 2 | 163 / 274 / 1.03M | 178 / 389 / 3.66M |
| 3 | 150 / 290 / 1.01M | 193 / 349 / 3.88M |

Best round in full (round 3): every task fixed, 150 steps to pi's 193, 1.01M tokens to 3.88M,
290s to 349s.

| task | lang | conch | steps | time | tokens | pi | steps | time | tokens |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 01-rounding | python | ✅ | 9 | 17.2s | 49826 | ✅ | 7 | 11.0s | 107065 |
| 02-discount-stacking | python | ✅ | 12 | 32.5s | 105892 | ✅ | 18 | 22.6s | 405174 |
| 03-tax-base | python | ✅ | 7 | 12.0s | 47093 | ✅ | 15 | 22.3s | 311697 |
| 04-reserve-atomicity | python | ✅ | 6 | 12.8s | 35884 | ✅ | 12 | 16.7s | 205177 |
| 05-order-transitions | python | ✅ | 18 | 46.6s | 150563 | ✅ | 17 | 43.2s | 778789 |
| 06-refund-quota | python | ✅ | 14 | 22.3s | 113437 | ✅ | 14 | 22.3s | 253789 |
| 07-pagination | python | ✅ | 12 | 21.1s | 45008 | ✅ | 10 | 17.3s | 173268 |
| 08-business-day | python | ✅ | 18 | 28.5s | 178113 | ✅ | 11 | 24.2s | 266523 |
| 09-csv-export | python | ✅ | 7 | 9.1s | 41747 | ✅ | 8 | 10.2s | 107032 |
| 10-csv-import-sku | python | ✅ | 13 | 17.9s | 78038 | ✅ | 12 | 14.2s | 183495 |
| 11-go-rounding | go | ✅ | 8 | 13.3s | 30965 | ✅ | 7 | 10.8s | 103917 |
| 12-node-tax | node | ✅ | 5 | 5.4s | 14878 | ✅ | 10 | 11.2s | 151772 |
| 13-java-business-day | java | ✅ | 7 | 15.6s | 50647 | ✅ | 12 | 12.9s | 174782 |
| 14-rust-ledger-sign | rust | ✅ | 4 | 5.5s | 15746 | ✅ | 12 | 31.9s | 210571 |
| 15-c-barcode-checksum | c | ✅ | 3 | 4.0s | 11145 | ✅ | 11 | 30.8s | 168944 |
| 16-cpp-stock-atomic | cpp | ✅ | 7 | 25.9s | 42801 | ✅ | 17 | 47.7s | 281680 |

The single failure in the three rounds was 05-order-transitions in round 1, where conch hit its own
24-step budget; pi has no budget and finished. The cap is the one place where the comparison is not
like for like.

## What moved the numbers

Nothing here is test-specific; each item is a general rule about how a shell agent should spend a
turn.

1. **The sandbox passes the environment through.** It used `env_clear()`, so the sandboxed shell had
   no `PATH`, `HOME` or `TMPDIR`. `rustc` could not find `cc`, `cargo` and `npm` wrote caches into a
   read-only `$HOME`, and the model spent its turns probing the toolchain instead of the bug. Task 14
   went from 24 steps and a failure to 8 steps and a pass. The child now gets the parent env minus
   anything that looks like a credential, with `HOME`/`TMPDIR` pinned to `/tmp`.
2. **A cold start that already knows the repo.** Before turn one the runtime lists the files, greps
   every definition (`def`/`fn`/`func`/`class`/`impl`/...), and runs the project's own check once
   (`pyproject`/`go.mod`/`Cargo.toml`/`package.json`/`pom.xml`/`Makefile`). The first turn is then
   the failing test, not the fourth look around: steps dropped from 203 to 156 in one run.
3. **A failing check is re-run after an edit, and ends the run when it goes green.** The runtime only
   does this for a check that was red at the start, so a green root suite in a polyglot repo cannot
   end a run early.
4. **A pipe can hide the exit status.** `pytest | tail -40` exits 0 no matter what the tests said, so
   the failure digest and the traceback window never fired. The runtime now reads the output for
   failure markers as well as the status, and says that the pipe hid it.
5. **The `[changed]` section is the patch, not a diffstat.** `git diff -U2`, capped at 1200 chars:
   the model sees what it actually wrote, which is the turn pi's `edit` tool saves.
6. **A reply cut at the token cap still runs.** An unterminated block used to be dropped, so the
   model paid twice for one command.

Earlier result, kept for the record (single round, 20261212-180758): conch 15/16, 447s, 1.62M, 17.8
steps against pi 16/16, 376s, 3.65M, 11.9 steps.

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
DEEPSEEK_API_KEY=... make eval                        # no cap, the same deal pi gets
DEEPSEEK_API_KEY=... CONCH_STEPS=24 make eval          # or a hard budget for both-ways comparison
python3 evals/tools/report.py --run <stamp> --out evals/REPORT.md
```
