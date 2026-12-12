# SWE-bench Verified, conch only

A pilot, not a leaderboard claim: 13 instances of `princeton-nlp/SWE-bench_Verified`, run by conch
with `deepseek-flash` at medium effort and no step cap.

**12 / 13 resolved (92%).** Median 13 steps, 85k tokens, 40 s of agent time per instance.

| instance | verdict | steps | tokens | agent s | diff lines |
|---|---|---|---|---|---|
| astropy__astropy-12907 | resolved | 6 | 72,979 | 54.4 | 13 |
| mwaskom__seaborn-3069 | resolved | 30 | 557,544 | 445.7 | 107 |
| pallets__flask-5014 | resolved | 10 | 69,382 | 14.8 | 30 |
| pylint-dev__pylint-7080 | resolved | 50 | 1,434,511 | 387.9 | 156 |
| pytest-dev__pytest-10051 | resolved | 6 | 38,274 | 41.2 | 50 |
| pytest-dev__pytest-10081 | resolved | 22 | 242,750 | 49.9 | 31 |
| pytest-dev__pytest-10356 | unresolved | 15 | 102,962 | 40.2 | 85 |
| pytest-dev__pytest-5262 | resolved | 10 | 46,130 | 19.7 | 15 |
| pytest-dev__pytest-5631 | resolved | 12 | 69,114 | 24.9 | 55 |
| pytest-dev__pytest-7432 | resolved | 13 | 84,647 | 39.7 | 67 |
| pytest-dev__pytest-7490 | resolved | 27 | 468,140 | 110.0 | 38 |
| pytest-dev__pytest-7571 | resolved | 23 | 137,351 | 32.6 | 55 |
| pytest-dev__pytest-8399 | resolved | 13 | 76,998 | 27.6 | 43 |

The one miss, `pytest-dev__pytest-10356`, is honest: the patch applied cleanly and kept every
`PASS_TO_PASS` test green, but `testing/test_mark.py::test_mark_mro` still failed. Nothing in the
grading hid it.

## How it is run

`run.py` drives one official SWE-bench image per instance. Those images are amd64 only, so on this
Apple Silicon machine every step runs under Rosetta; wall-clock numbers here are therefore a
pessimistic view of the same work on x86.

1. `git checkout -f <base_commit>` inside `/testbed`, then conch runs with `/testbed` as its work
   directory and the instance's `problem_statement` as the task. Its `git diff` becomes the patch.
2. A second container replays that patch on a clean checkout, applies the instance's `test_patch`
   (the harness resets every file the test patch touches first, so edits to test files are
   harmless), and runs the test files that contain the listed tests.
3. Resolved means: patch applied, every `FAIL_TO_PASS` test passed, no `PASS_TO_PASS` test broke.

Two deviations from the upstream harness, both forced by this machine:

- **Whole test files are run, not node ids.** Some `FAIL_TO_PASS` / `PASS_TO_PASS` ids in the
  dataset are truncated at the parametrization bracket (`test_skipif_reporting["hasattr(sys,`), so
  node-id selection cannot work. Running the file and matching tests by base name is the
  equivalent check, and it is stricter about collateral damage, not looser.
- **No `pip install swebench`.** The official harness wants to build images itself; the published
  images are enough, and grading is a `git apply` plus a pytest run.

## Reproduce

```bash
# amd64 binary, Apple Silicon host
docker run --rm --platform linux/amd64 -v "$PWD":/app -w /app \
  -v "$HOME/.conch-cargo-amd64":/tmp/cargo -e CARGO_HOME=/tmp/cargo \
  -e CARGO_TARGET_DIR=/app/target-amd64 \
  registry-1.docker.io/library/rust:1-alpine cargo build --release

DEEPSEEK_API_KEY=... python3 evals/swebench/run.py --instances pytest-dev__pytest-7432
DEEPSEEK_API_KEY=... python3 evals/swebench/summarize.py 20261213-pilot 20261213-pilot2
```

Run directories land in `evals/swebench/runs/<stamp>/<instance>/`: `task.md`, `agent.json`,
`model.patch`, `grade.log`. `--grade-only <stamp>` re-scores an existing run without spending
tokens.

## Caveats

- 13 of 500 instances, and they are the pytest-shaped ones (plus flask, seaborn, pylint, astropy).
  Django, sympy, scikit-learn and matplotlib need per-repo runners and were not attempted.
- 92% is not comparable to published numbers, which mix models and harnesses; the same model on the
  same subset is the only fair comparison, and that has not been run here.
- Images are per PR (3.8–4.7 GB each), which is what limits the size of a run on a laptop.