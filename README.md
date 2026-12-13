# conch

```
  ____   ___  _   _  ____ _   _
 / ___| / _ \| \ | |/ ___| | | |
| |    | | | |  \| | |   | |_| |
| |___ | |_| | |\  | |___|  _  |
 \____| \___/|_| \_|\____|_| |_|

 a shell, not an aircraft carrier
```

> An agent runtime that does two things: actually run the bash the model writes, and keep that bash inside a fence.

conch (the shell) has no memory system, no context compaction, and no tool schemas. It hands the model a `/work` directory and one `bash`; what to remember, where to put it, and how to reuse it is the model's problem. This repository is also a rig for watching whether a model grows its own memory once it has a shell.

Licensed under Apache 2.0.

## Results at a glance

- **SWE-bench Verified, 13-instance slice: 12/13 resolved.** Real issues in real repositories (pytest, flask, seaborn, pylint, astropy), official per-instance images, `deepseek-flash`, no step cap. Median **13 steps, 85k tokens, 40 seconds** per instance, on a laptop running amd64 images under emulation.
- **Same model, same tasks, head to head with pi: 141 steps to 192, 238s to 343s, 0.95M tokens to 3.81M** - 48/48 tasks fixed on both sides, medians of three rounds with no step cap.
- **The fixed cost of a step is the point.** ~590 tokens of system prompt and no tool schemas, against ~1.4k for mini-SWE-agent-class harnesses and double-digit thousands for the big product CLIs.

The SWE-bench slice is a pilot, not a leaderboard entry: 13 of 500 instances, pytest-shaped repos only, every step under Rosetta. Numbers, method and caveats are in `evals/swebench/REPORT.md`; the 16-task multi-language suite and its rounds are in `evals/REPORT.md`.

## Design philosophy

*As LLMs keep getting stronger, what we need is an extremely light, token-frugal and safe agent that lets memory stay where it naturally belongs - in the code repository, in files, in databases and in the rest of the infrastructure. The agent is a tool an LLM uses to reach a computer, not an aircraft carrier stacked with features. A frontier model needs one thing from us: a door into your machine.*

- **Small on purpose.** ~1,260 lines of runtime in three files (`main.rs` 650, `sandbox.rs` 400, `llm.rs` 210) plus ~130 lines of tests. No memory system, no compaction, no tool schemas, no planner, no subagents, no plugin API. Every line that is not the loop or the fence has to argue for itself.
- **One entrance, not ten conveniences.** A shell is the widest door a computer has: every language, every test runner, every file and every database client already works through it. Teaching the model a new tool is teaching it something the shell already does.
- **Tokens are the budget.** The runtime spends them like an engineer spends a review: read the repo once, say what changed, stop when the check goes green. Cheap context is not a feature, it is the difference between a usable agent and an expensive toy.
- **Memory belongs to the repository.** What the agent learned is in the diff, the commit, the test it left behind, the note it wrote to a file - readable by the next agent, by a human, and by the CI that gates the merge. The agent is disposable; the repository is not.
- **Safety is a policy, not a container.** Landlock plus seccomp on Linux, Seatbelt on macOS, applied to the child: no root, no image, no namespace setup. It starts in microseconds, runs unprivileged in CI, and says out loud what the machine refused to give it.
- **Fast on the machines people own.** A laptop, a $5 VM, a CI runner: the same binary, no daemon, no database, no orchestration layer in the loop.

## Quick start

```bash
# needs Rust. Linux fences with Landlock (kernel 5.13+), macOS with Seatbelt; no root either way.
cargo build --release
export DEEPSEEK_API_KEY=sk-...
./target/release/conch --task "count the lines of every .log under /work and write summary.txt"

# or no task at all: a prompt, one task per line, /exit to leave
./target/release/conch --work ~/coding/myrepo
› every test in tests/test_pricing.py fails; fix the code, not the tests
$ pytest -x -q
│ 3 failed, 41 passed
✓ done · 7 steps · 41.0k tokens (5.9k/step) · 38.2s
›
```

Run it inside a repo and the repo is the window: `--work` defaults to `.` when the directory you
are standing in looks like a project (`Cargo.toml`, `package.json`, `pyproject.toml`, `go.mod`,
`Makefile`, `CMakeLists.txt`, `.git`), and to `./work` otherwise, so a stray `conch` in `$HOME`
gets an empty scratch dir rather than your home directory to write into. An empty window prints
`note: the work dir is empty: <path>` before the first turn, because that is the one situation
where the model goes looking around the disk instead of working.

The prompt runs the same `drive()` as `--task`, on the same conversation, so a follow-up ("now add a case for the empty basket") still knows what the last one did. It prints each command when it starts (`$ ...`), the tail of its output behind a `│` bar when it ends, and a single `thinking 3.4s` line on the current line while it waits for the model — the round trip is the longest silence in the program, so it says so instead of looking dead. A block ends when its shell does: anything it left running in the background is killed with it, because a straggler holds the pipes open and would make a finished command look frozen. `--task` mode stays quiet, prints one JSON line, and logs the plan to stderr for scripts.

The input line edits like a shell: arrows, Home/End, Ctrl-A/E/U/K/W, Ctrl-C to drop the line, Ctrl-D or `/exit` to leave, and up/down through what you typed before. Colour and editing switch themselves off when stdin or stdout is not a terminal, so pipes, CI logs and the smoke test see plain text.

What the model says around its commands is printed too, dimmed above the `$` lines: that is where it explains a finding, or says why it stopped. A reply with no bash block gets one reminder and then ends the run, so a question answered in words costs one step instead of a loop.

The token count is the bill, not the size of the conversation: every step resends the whole history, so the sum is what a run costs and the per-step figure is what it grows from.

Each turn the model replies with bash - usually one ```bash block, but a reply may carry several, and they run in order as one plan that stops at the first failure, so a speculative patch-then-check cycle costs one turn. Every observation is capped at 12k for a failure and 6k otherwise, and ends with `[changed]` - the patch itself, `git diff -U2`, so a silent no-op edit cannot pass for a fix and the model never has to re-read what it just wrote. Before turn one the runtime hands over the file list, a symbol map and the result of the project's own check; after any edit it re-runs that check if it was failing, and ends the run when it goes green. `--max-steps` defaults to 0, no cap: the model stops when it believes it is done, exactly like pi, and the only bound is the per-command timeout and whatever the caller puts around the run.

No cap does not mean no brakes, but two brakes and no dashboard. Both are only visible from outside, and both count **consecutive** steps, resetting on an edit:

- **the same call, the same answer** — DeLoop's definition of a loop ([arXiv 2610.19376](https://arxiv.org/abs/2610.19376)): if a step repeats the previous command and is handed the previous observation, it added no information. Three in a row earn a line in the observation, eight end the run.
- **a tree that stopped changing** — counted only after the run has edited something, so a review task that reads forty files and writes none is never cut off. Twelve steps earn the same kind of line, thirty end the run with `■ stopped: 30 steps without touching the tree`.

That split is not taste. MAST, the failure taxonomy from *Why Do Multi-Agent LLM Systems Fail?* (NeurIPS 2025), puts step repetition at 15.7% of all agent failures — the single most common mode — and separates it from *unaware of termination conditions* (12.4%); the two need different counters. DeLoop measures what it costs: ~30% of runs on an uncompressed history loop at least once, and 59.5% of looping runs fail against 33.4% of loop-free ones.

What makes a counter wrong is **cumulative** counting. `cargo test` before and after every edit is the same command for the whole run, and a rule that adds up fingerprints across the run — the shape Gemini CLI and OpenHands use, with thresholds of 5 and 4 — stops a run that is doing exactly the right thing. Counting consecutive identical `(call, observation)` pairs instead needs no map, no normalisation and no tuning: a productive cycle resets it by itself, because the edit changes the answer.

Nobody in the literature gets a free lunch here: unsupervised cycle detection still struggles to tell a productive cycle from a bad one ([arXiv 2511.10650](https://arxiv.org/abs/2511.10650)), and the effective alternatives cost more than the loop — a process reward model on SWE-bench Verified buys +10.6 points but adds a model call per step ([SWE-PRM, arXiv 2509.02360](https://arxiv.org/abs/2509.02360)), and an LLM judge runs 10–15% overhead per step. Two integers and an edit check are the cheapest thing that works.

## Providers

One table covers two wire formats, and **almost every provider is one of them**:

| Format | Covered by |
|---|---|
| OpenAI-compatible `/chat/completions` | deepseek, openai, moonshot, zhipu, qwen, siliconflow, openrouter, groq, together, gemini (compat endpoint), ollama, vllm |
| Anthropic `/v1/messages` | anthropic |

```bash
conch --provider deepseek --model deepseek-chat --task "..."
conch --provider anthropic --model claude-sonnet-4-5 --task "..."
# any self-hosted gateway
conch --base-url https://your-gateway/v1 --key sk-xxx --model qwen3 --task "..."
```

Keys come from the environment (`DEEPSEEK_API_KEY` and friends) and **never enter the sandbox**: the child starts with `env_clear()`.

## Platforms

| host | fence | how conch runs |
|---|---|---|
| Linux x86_64 / arm64 | Landlock + seccomp + cgroup v2 | native binary; needs kernel 5.13+, no root |
| macOS (Apple Silicon / Intel) | Seatbelt | native binary; `make install-macos`, no Docker |
| Windows | — | WSL2, where conch is a normal Linux binary |

There is no native Windows build, and that is a deliberate omission rather than a missing port. A fence on Windows means AppContainer, restricted tokens and Job objects: a third policy language, and no `bash` for the loop to drive. The Windows equivalents — AppContainer, restricted tokens, Job objects — form a different sandbox with a different policy language, and Windows has no `bash` for the loop to drive. Adding them would mean a second `sandbox.rs` and a second command layer, which is exactly the kind of surface this project refuses to carry.

WSL2 is a real Linux kernel with Landlock in it, so `cargo build --release` inside WSL2 produces the same binary CI tests, with native speed and a normal path for `/work`.

## Install on macOS

macOS has its own kernel sandbox, so the Mac gets a native binary and nothing else: no Docker, no
VM, no daemon, and the work dir is your real directory rather than a copy.

```bash
make install-macos      # cargo build --release, installs ~/.local/bin/conch
export DEEPSEEK_API_KEY=sk-...
cd ~/coding/myrepo && conch
```

Needs Rust (`rustup`). `make macos` then checks the fence on the host: write inside the work dir,
write refused outside it, no network, `~/.ssh` unreadable.

## What the sandbox does

One turn = one policy installed in a forked child. No namespaces, no root, no image.

- **Seatbelt** (macOS): an SBPL profile applied in-process by `libSystem` before `exec`, so the
  policy covers the whole tree: default deny, read the machine, write the work dir and the temp
  dirs, and `(deny network*)` unless you ask for `--net`. `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.kube`, `~/.docker`, `~/.netrc`
  and the Keychain stay unreadable even though everything else is. There is no cgroup on macOS, so
  memory quotas are the `RLIMIT_CPU` and the process group.
- **Landlock**: `/usr /bin /sbin /lib /lib64 /etc /proc /sys /dev` are readable and executable, the work dir and `/tmp` are read-write, and everything else answers `EACCES`. The model can read the system it needs to build against, and cannot write a byte outside the work dir.
- **seccomp**: 21 syscalls are refused with `EPERM` — `mount`, `umount2`, `pivot_root`, `setns`, `unshare`, `bpf`, `ptrace`, `process_vm_readv/writev`, `keyctl`, `add_key`, `request_key`, `perf_event_open`, `userfaultfd`, `init_module`, `finit_module`, `delete_module`, `kexec_load`, `chroot`, `open_by_handle_at`, `reboot` — and `socket(AF_INET/AF_INET6/AF_PACKET)` returns `EACCES`. That socket rule is the whole network fence: no netns, no iptables, still no route out. `AF_UNIX` keeps working, so local IPC and `socketpair` are unaffected.
- **Network is off by default.** Both kernels enforce it in the policy — Landlock's `socket` rule on Linux, `(deny network*)` on macOS — so a build that tries to fetch a module fails instead of silently reaching out. When the task is *about* the network (`go mod download`, `npm install`, `curl` an API, start a local server and hit it end to end), say so on the command line: `conch --net`. Nothing else changes: the same file rules, the same syscall list, and the caps line says which fence you got (`net=on` / `net=off`) instead of leaving you to guess.
- **no_new_privs**, so nothing in the tree can gain a privilege by exec.
- **cgroup v2** when the machine lets us write it: `memory.max`, `pids.max`, `cpu.max`, `memory.oom.group=1`, and `cgroup.kill` on timeout so `sleep 999 &` does not survive. `RLIMIT_AS`/`RLIMIT_CPU` plus `setsid`/`kill(-pgid)` are the floor underneath.
- **no uid change**: the command runs as whoever started conch. The policy, not the uid, is the boundary. (Dropping to `nobody` sounds safer and is a trap: a bind-mounted repo is often world-writable with root-owned files, so the model could create files and not edit them.)

What it costs, stated plainly: a denied path answers `EACCES` instead of `ENOENT`, `ps` still sees host PIDs, and `/tmp` is shared scratch. What it buys: no root, no image, no namespace setup — it starts in microseconds instead of milliseconds, runs in unprivileged CI, and reports one honest line before the first command:

```
sandbox: landlock=abi8 seccomp=on cgroup=off (rlimits only) net=off
sandbox: seatbelt=on cgroup=off (rlimits only) net=off   # macOS
```

That line is the contract: whatever the machine refuses to give, it says so instead of pretending. Compare with Docker, which is namespace + cgroup + 12 capabilities + 44 blocked syscalls + AppArmor; conch keeps the policy layer and drops the container. It is not a boundary against a hostile root process. It is a boundary against a model's shell.

**cgroup is best effort**: nested containers, non-delegated CI and Docker Desktop refuse quota writes. conch then prints that fact in the line above and falls back to `RLIMIT_AS`/`RLIMIT_CPU` and process-group cleanup. Landlock and seccomp are unaffected; only `pids.max` (fork bombs) and whole-group OOM reaping lose their hard guarantee. `tests/edge.sh` marks those cases skipped rather than faking a pass.

**A work dir on a foreign filesystem cannot be confined.** Docker Desktop's bind mounts are a `fakeowner` filesystem that accepts Landlock rules and then ignores them, so the policy would look installed and deny the work dir itself. conch checks its own work dir right after applying the policy and exits `125` with a message instead of letting every command fail mysteriously. Copy the repo into the container (that is what `evals/runner.py` does) or use a bind mount on a Linux host.

Note for running conch *inside* a container: `seccomp` and `landlock` syscalls must be reachable, so the outer container may need `--security-opt seccomp=unconfined`. Docker's default profile blocks neither in practice, and `tests/edge.sh` asserts both are live before it tests anything else.

## Architecture

```
main.rs      loop: request → parse ```bash → run → paste back      ~370 lines (+100 tests)
             one Agent, drive(), and the prompt all in that one file
llm.rs       provider table + two wire formats + retry             ~150 lines
sandbox.rs   landlock + seccomp + cgroup (Linux), seatbelt (macOS) ~510 lines
```

Execution path (debug along this chain):

```
task → LLM → parse(```bash | DONE) → sandbox.run
     → cgroup quotas → spawn conch __enter → landlock + seccomp (or seatbelt) → sh -c
     → capture stdout/stderr → trace.jsonl → feed back → next turn
```

**Why the child is `conch __enter` and not a fork inside `Command::pre_exec`**: forking again inside `pre_exec` leaves Rust's `spawn` waiting forever for an exec handshake that never comes (the intermediate process never execs), so the parent hangs in `recvfrom`, the timeout never fires, and any output past the 64KB pipe buffer deadlocks outright. Re-execing ourselves means the parent gets an ordinary child, and `try_wait` + `kill(-pgid)` + draining both pipes all behave. The two edge cases "killed on timeout" and "long output truncated at 32KB" in `tests/edge.sh` catch this immediately.

Every step is appended to `trace.jsonl` (next to the work dir, unreachable from inside the sandbox).

## Running in Docker

Only Linux needs this, and only when you want a throwaway environment: the Mac runs natively (see above), and CI is the main user. No flags are needed to be *correct*; the flags only decide whether quota files are writable:

```bash
# plain container: landlock + seccomp + no_new_privs are all active, cgroup quotas are not
docker run --rm -v "$PWD":/app -w /app \
  alpine:latest sh -c 'apk add --no-cache bash procps libgcc; BIN=/app/target/release/conch bash /app/tests/edge.sh'

# add these two if you also want pids.max / memory.max to be enforced
docker run --rm --privileged --cgroupns=host -v "$PWD":/app -w /app ...
```

## Tests and CI

```bash
make ci      # = fmt + clippy + test + build + smoke + edge
```

On macOS, `make macos` runs the half of the gate that makes sense there — the same tests, the same
smoke, plus the Seatbelt checks in `tests/macos.sh`. `make edge` is Linux-only by nature (it
asserts `Seccomp: 2`, no `AF_INET`, no `chroot`), so the full gate runs on Linux:

```bash
docker run --rm -v "$PWD":/app -w /app \
  rust:1-alpine sh -c 'apk add --no-cache musl-dev gcc bash python3 && make ci'
```

- `cargo test`: 16 unit tests — parser, truncation, prose, error-location reader, wide-char width, seccomp program shape
- `tests/smoke.sh`: boots a mock OpenAI-compatible server and runs the whole loop, **no key needed**, sandbox on
- `tests/edge.sh`: 33 sandbox edge cases (write denied outside work, `Seccomp: 2`, no `AF_INET` unless `--net`, no `chroot`, empty env, OOM, fork bomb, grandchild on timeout, 32KB truncation, concurrency, ...), all of them passing **without root**
- `tests/macos.sh`: the same promises on the Mac — Seatbelt on, write inside the work dir, write refused outside it, no network (and loopback opens only under `--net`), `~/.ssh` unreadable
- `tests/loop.sh`: the guard in four directions — a run that edits once and then reads forever is stopped after 30 steps, a run that re-asks the same question is stopped after 8 identical `(call, answer)` pairs, and neither a chunked read of a big file nor a check run on both sides of an edit is cut off

GitHub Actions runs four jobs: `check` (fmt/clippy/test/smoke/loop on Linux), `macos` (the same gate plus `tests/macos.sh`, on a macOS runner), `sandbox` (edge, unprivileged) and `evals` (the task suite self-check). All four must be green before a merge. The `sandbox` job probes `landlock` and `cgroup` availability first and prints what it found — cases like `pids.max` only mean something on real Linux with delegatable cgroups.

## Head-to-head evals against pi

`evals/` is a reproducible experiment: one repo (~6800 lines, a Python service plus small services in Go/Node/Java/Rust/C/C++), one key, one model `deepseek-flash`, the same `reasoning_effort=medium`, and 16 tasks that each inject exactly one bug — handed to conch and to the local pi install.

```bash
make eval-check                                          # task self-check, no key
DEEPSEEK_API_KEY=sk-... make eval                        # 16 tasks per agent, 6 in parallel
python3 evals/tools/report.py                            # render the comparison table
```

Latest result (three rounds, no step cap, medians of the 16-task totals, see `evals/REPORT.md`): **141 steps to pi's 192, 238s to 343s, 0.95M tokens to 3.81M, 48/48 tasks fixed against 48/48**.

| | conch | pi | |
|---|---|---|---|
| tasks fixed | 48/48 | 48/48 | tie |
| steps (median of 3 rounds) | **141** | 192 | −27% |
| wall clock | **238s** | 343s | −31% |
| tokens | **0.95M** | 3.81M | −75% |

The token margin is the honest headline: conch reads the repo once (tree, symbol map, the project's own check) and never re-reads it, while pi's read tool hands back whole files turn after turn. The step margin is the second one: a reply may carry several blocks that run as one plan, so a patch-then-check cycle is one turn instead of three, and the runtime stops the run itself when the check that was red goes green. A fourth round (`20261213-004804`), run after the system prompt stopped hardcoding `/work` so the prompt works in any directory, kept the same shape: 171 steps / 268s / 1.08M against 183 / 336 / 3.53M, 16/16 each.

Accuracy is capped at 16/16 per side, so the tie on correctness is the ceiling, not a gap: nothing here trades a task for a cheaper one - no per-task hints, no task-specific rules, and every task borrows its bug from the real code.

Against the first version of this runtime - one command per turn, 3k observation, no stated budget, no cold start - conch went from 30.9 steps per task, 798s and 4.31M tokens for the suite to 8.8, 238s and 0.95M.

Intermediate runs (`evals/runs/`) stay out of the repo; `evals/tasks/` and the fixture are committed, and the `evals` CI job uses `check_tasks.py` to prove "patch applies, buggy code goes red, clean code goes green".

## SWE-bench Verified

The same agent, on real issues instead of the fixture: 13 instances of `princeton-nlp/SWE-bench_Verified`, official per-instance images, `deepseek-flash` at medium effort, no step cap.

**12 / 13 resolved (92%).** Median 13 steps, 85k tokens, 40s of agent time per instance. The single miss (`pytest-dev__pytest-10356`) applied cleanly and broke nothing, but its `FAIL_TO_PASS` test still failed.

```bash
DEEPSEEK_API_KEY=sk-... python3 evals/swebench/run.py --instances pytest-dev__pytest-7432
python3 evals/swebench/summarize.py 20261213-pilot 20261213-pilot2
```

`evals/swebench/run.py` runs conch inside each instance's image, takes its `git diff` as the patch, then replays that patch on a clean checkout together with the instance's own test patch and runs the listed tests. `evals/swebench/REPORT.md` has the table, the grading rules and the caveats — 13 of 500 instances, pytest-shaped repos only, and every step under amd64 emulation, which makes the wall-clock numbers pessimistic rather than flattering.