# conch

> An agent runtime that does two things: actually run the bash the model writes, and keep that bash inside a fence.

conch (the shell) has no memory system, no context compaction, and no tool schemas. It hands the model a `/work` directory and one `bash`; what to remember, where to put it, and how to reuse it is the model's problem. This repository is also a rig for watching whether a model grows its own memory once it has a shell.

Licensed under Apache 2.0.

## Quick start

```bash
# needs Linux + root (cgroup v2). For Docker, see below.
cargo build --release
export DEEPSEEK_API_KEY=sk-...
./target/release/conch --task "count the lines of every .log under /work and write summary.txt"
```

Each turn the model replies with one ```bash block, conch runs it in the sandbox and pastes the result back; a reply of `DONE` ends the run. A block is meant to carry a whole step - locate, edit, verify - so several commands per turn are normal, and every observation ends with a `[changed]` diffstat so a silent no-op edit cannot pass for a fix. `--max-steps` is also stated in the prompt as a hard budget: the model stops when it believes it is done, or when the budget runs out.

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

## What the sandbox does

One turn = one throwaway namespace + one cgroup.

- **cgroup v2**: `memory.max`, `pids.max`, `cpu.max`, `memory.oom.group=1`; a timeout kills the whole group in one shot via `cgroup.kill`, so `sleep 999 &` does not survive
- **namespaces**: mount / pid / net / uts / ipc all isolated; `pivot_root` swaps in a minimal root with `/bin /lib /usr /etc` bind-mounted read-only
- **no network**: the child sits in its own net ns with a single down `lo`
- **read-only root, `/work` the only writable place**: host paths, `/Users`, `/home` are all invisible

The cost, stated plainly: no seccomp (arbitrary shell semantics need syscalls), so the boundary is namespace + cgroup + no network. `--no-sandbox` is for debugging only and protects nothing.

**cgroup is best effort**: nested containers, non-delegated CI and Docker Desktop all refuse quota writes. conch then prints one warning and falls back to `RLIMIT_AS`/`RLIMIT_CPU` plus `kill(-pgid)` on the setsid'd group. Isolation (namespaces, read-only root, no network) is unaffected; only `pids.max` (fork bombs) and whole-group OOM reaping lose their hard guarantee. `tests/edge.sh` detects this and marks those cases skipped rather than faking a pass.

## Architecture

```
main.rs      loop: request → parse ```bash → run → paste back      ~270 lines
llm.rs       provider table + two wire formats + retry             ~150 lines
sandbox.rs   cgroup / namespace / pivot_root / timeout             ~370 lines
```

Execution path (debug along this chain):

```
task → LLM → parse(```bash | DONE) → sandbox.run
     → cgroup quotas → spawn conch __enter → unshare → pivot_root → sh -c
     → capture stdout/stderr → trace.jsonl → feed back → next turn
```

**Why the child is `conch __enter` and not a fork inside `Command::pre_exec`**: forking again inside `pre_exec` leaves Rust's `spawn` waiting forever for an exec handshake that never comes (the intermediate process never execs), so the parent hangs in `recvfrom`, the timeout never fires, and any output past the 64KB pipe buffer deadlocks outright. Re-execing ourselves means the parent gets an ordinary child, and `try_wait` + `kill(-pgid)` + draining both pipes all behave. The two edge cases "killed on timeout" and "long output truncated at 32KB" in `tests/edge.sh` catch this immediately.

Every step is appended to `trace.jsonl` (next to the work dir, unreachable from inside the sandbox).

## Running in Docker

Whether quotas work depends on the cgroup view the container gets:

```bash
# real quotas (pids.max / memory.max writable): the container sees the host cgroup tree
docker run --rm --privileged --cgroupns=host -v "$PWD":/app -w /app \
  alpine:latest sh -c 'apk add --no-cache bash procps libgcc; BIN=/app/target/release/conch bash /app/tests/edge.sh'

# with the default --cgroupns=private no controllers are delegated, so it degrades to rlimits
# and edge.sh marks the pids cases skipped
```

## Tests and CI

```bash
make ci      # = fmt + clippy + test + build + smoke + edge
```

On macOS `make ci` stops at `cargo clippy`: the sandbox is built on Linux-only libc symbols
(`unshare`, `mount`, `pivot_root`), so the whole gate only runs on Linux. Locally, run it inside
the build container instead:

```bash
docker run --rm -v "$PWD":/app -w /app \
  rust:1-alpine sh -c 'apk add --no-cache musl-dev gcc bash python3 && make ci'
```

- `cargo test`: unit tests for the parser, truncation and the itoa helper
- `tests/smoke.sh`: boots a mock OpenAI-compatible server and runs the whole loop, **no key needed** (falls back to `--no-sandbox` when not root, still exercising the loop)
- `tests/edge.sh`: 29 real sandbox edge cases (read-only root, invisible host, no NIC and no default route, PID 1, empty env, OOM, fork bomb, grandchild on timeout, 32KB truncation, concurrency, ...)

GitHub Actions runs three jobs: `check` (fmt/clippy/test/smoke), `sandbox` (edge under sudo) and `evals` (the task suite self-check). All three must be green before a merge. The `sandbox` job probes cgroup v2 availability first and warns when it is not writable — cases like `pids.max` only mean something on real Linux with delegatable cgroups.

## Head-to-head evals against pi

`evals/` is a reproducible experiment: one repo (~6800 lines, a Python service plus small services in Go/Node/Java/Rust/C/C++), one key, one model `deepseek-flash`, the same `reasoning_effort=medium`, and 16 tasks that each inject exactly one bug — handed to conch and to the local pi install.

```bash
make eval-check                                          # task self-check, no key
DEEPSEEK_API_KEY=sk-... make eval                        # 16 tasks per agent, 6 in parallel
python3 evals/tools/report.py                            # render the comparison table
```

Latest result (see `evals/REPORT.md`): conch costs about **half the tokens** of pi (1.76M vs 3.5M over 16 tasks) and loses on steps and wall clock (~20 vs ~12 steps, ~35s vs ~24s per task). At budget 12 it drops to ~41k tokens per task but starts failing the hardest JVM/C++ tasks. The step gap is not runtime overhead, it is tool granularity — with only bash, reading a single line costs a full round trip. That is the trade conch makes on purpose: it hands "which tools should exist" back to the model and bash, and pays in turns.

Intermediate runs (`evals/runs/`) stay out of the repo; `evals/tasks/` and the fixture are committed, and the `evals` CI job uses `check_tasks.py` to prove "patch applies, buggy code goes red, clean code goes green".