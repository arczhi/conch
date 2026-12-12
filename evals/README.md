# evals

A head-to-head experiment: conch against pi (or any future agent) on the same batch of bug-fix tasks.

## Why this task set

The point is not "can it write code" but **given a real repo with tens of thousands of tokens of context and nothing but a bash, can it find the bug, fix it, and not break anything else**. Hence:

- One fixture: `fixtures/meridian/`, a store inventory and settlement service, ~6800 lines, deliberately realistic (layered, some redundant modules, some historical baggage). Besides the Python service there are six real small services: `services/{pricing-go,checkout-node,reporting-java,ledger-rust,barcode-c,stock-cpp}`.
- All 16 tasks share that fixture; each injects exactly one bug (`tasks/<id>/bug.patch`). The model sees a whole repo, not a toy file, and has to work out which language's service is at fault.
- Tasks by language: 10 Python (rounding, discount stacking, tax base, reservation atomicity, order state machine, refund quota, pagination, business day, CSV export, CSV import SKU), plus one each for Go / Node / Java / Rust / C / C++.
- Every task ships `hidden/` tests the model never sees. Scoring checks three things: hidden tests pass, visible tests still pass, and `tests/` was not touched.
- Tests use the standard library (`unittest`, `go test`, `node --test`, plain `main` assertions, `cargo test`, `make test`) so environment drift stays small.

## Layout

```
fixtures/meridian/       the repo being fixed (the correct version)
tasks/
  01-rounding/
    task.md              the bug report the model sees
    bug.patch            patch that injects the bug (relative to the fixture)
    task.json            language + visible test command + hidden test command + protected paths
    hidden/tests/test_x.py  hidden tests (never shown, never editable)
tools/
  build_tasks_py.py      generates the 10 Python tasks
  build_tasks_multi.py   generates one task per language
  check_tasks.py         self-check: patch applies / bug goes red / clean goes green
  report.py              turns results.json into a comparison table
runs/<stamp>/            per-run artifacts: diff, log, timings, verdict per task
runner.py                the entry point
```

## Running

```bash
make tasks                               # regenerate all 16 tasks
make eval-check                          # self-check, no key needed
export DEEPSEEK_API_KEY=sk-...
make eval                                # both agents, 6 in parallel
python3 evals/tools/report.py            # render the table
```

pi's provider config lives in `evals/.pi-agent/models.json` (real key, **not committed**; template in `models.example.json`) and is isolated with `--agent-dir`, so the global `~/.pi/agent` is never touched.

The two agents do not run in the same place, and that has to be stated:

- **pi** runs on the host (it brings its own read/bash/edit/write tools and edits files directly).
- **conch** runs in Docker (`--privileged --cgroupns=host`, otherwise it gets no real cgroup quotas) with the same repo copy mounted in. It has one bash.

Both get `reasoning_effort=medium`, the same key and the same model `deepseek-flash`. Before scoring we delete binaries compiled inside the container (`test_stock`, `build/`, `target/`, ...) — those ELFs cannot run on the host and would turn "fixed" into "broke the tests".

Both see the same `task.md`, the same repo, the same model, key and effort. Scoring happens on the host and is independent of where the agent ran.

## Scoring

Three outcomes per task:

| Verdict | Condition |
|---|---|
| `fixed` | hidden tests pass + visible tests pass + `tests/` untouched |
| `partial` | hidden tests pass but visible tests broke (classically: fixing the bug broke the business logic) |
| `failed` | hidden tests do not pass |

`partial` is reported separately because "right fix, collateral damage" is exactly what this suite wants to catch.

## Metrics

Besides success rate we record: steps, tokens, wall-clock time and changed lines. conch's numbers come from its own summary line, pi's from the `--mode json` event stream. Token counts are both "sum over turns of what the API billed", so they are comparable.