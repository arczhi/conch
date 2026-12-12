#!/usr/bin/env python3
"""conch vs pi: same bugs, same repo, same model, same reasoning effort.

    python3 evals/runner.py --agent both --tasks all --jobs 4
    python3 evals/runner.py --agent pi --tasks 01,07 --timeout 600

Per task: copy the fixture → apply the bug patch → hand it to the agent → run the repo's
own tests first (they must stay green) → then overlay the hidden tests to decide whether it
is actually fixed. Scoring happens on the host, so where the agent ran does not matter.

The repo is polyglot: a Python service plus small services in Go/Node/Java/Rust/C/C++.
Each task declares its own test commands in tasks/<id>/task.json.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
FIXTURE = ROOT / "fixtures" / "meridian"
TASKS = ROOT / "tasks"
PI_AGENT_DIR = ROOT / ".pi-agent"
RUNS = ROOT / "runs"

KEY = os.environ.get("DEEPSEEK_API_KEY", "")
MODEL = os.environ.get("EVAL_MODEL", "deepseek-flash")
EFFORT = os.environ.get("EVAL_EFFORT", "medium")
CONCH_BIN = os.environ.get("CONCH_BIN", "target-arm64/release/conch")
CONCH_IMAGE = os.environ.get("CONCH_IMAGE", "conch-eval:latest")
CONCH_STEPS = os.environ.get("CONCH_STEPS", "0")  # 0 = no cap, the same deal pi gets

# the host needs to find these toolchains (Homebrew's openjdk is not on the default PATH)
EXTRA_PATH = ["/opt/homebrew/opt/openjdk/bin", "/usr/local/go/bin", os.path.expanduser("~/.cargo/bin")]

PROMPT_TAIL = """

---
Fix one bug in this repository. Requirements:
- Reproduce it with the repo's own tests first, then run them again to prove you broke nothing.
- Do not modify test files and do not add dependencies.
- Change only what is necessary; do not refactor on the way. Say DONE when finished.
"""


def sh(cmd, cwd=None, timeout=600, env=None, shell=False):
    e = dict(env or os.environ)
    e["PATH"] = ":".join([p for p in EXTRA_PATH if os.path.isdir(p)] + [e.get("PATH", "")])
    # stdin must be /dev/null: under --print pi can sit on a trust prompt forever with nobody to answer
    return subprocess.run(cmd, cwd=cwd, timeout=timeout, env=e, text=True, stdin=subprocess.DEVNULL,
                          capture_output=True, shell=shell)


def task_ids(pattern):
    ids = sorted(p.name for p in TASKS.iterdir() if (p / "task.md").exists())
    if pattern in ("all", "", None):
        return ids
    want = [p.strip() for p in pattern.split(",") if p.strip()]
    picked = [i for i in ids if any(i.startswith(w) for w in want)]
    if not picked:
        sys.exit(f"no task matches: {pattern}")
    return picked


def task_config(tid):
    path = TASKS / tid / "task.json"
    return json.loads(path.read_text()) if path.exists() else {}


def prepare(tid, dest):
    """Copy the fixture and inject this task's bug."""
    shutil.copytree(FIXTURE, dest)
    patch = TASKS / tid / "bug.patch"
    if patch.exists():
        r = sh(["patch", "-p1", "-s", "-d", str(dest), "-i", str(patch)])
        if r.returncode != 0:
            sys.exit(f"{tid}: patch failed\n{r.stderr}")
    return (TASKS / tid / "task.md").read_text()


def run_conch(dest, prompt, timeout):
    """Run conch in a plain container: the sandbox is a policy, so no privileges are needed.

    The repo is copied to /work *inside* the container instead of being bind-mounted: Docker
    Desktop's bind mounts live on a `fakeowner` filesystem where Landlock rules are accepted and
    then ignore everything, which conch now reports as a fatal sandbox error. On a Linux host a
    direct `-v dest:/work` works and is faster.
    """
    task_file = dest.parent / f"{dest.name}.task.md"
    task_file.write_text(prompt + PROMPT_TAIL)
    inner = (
        "cp -a /host/. /work/ && /conch --work /work --file /task.md "
        f"--provider deepseek --model {MODEL} --key {KEY} --effort {EFFORT} "
        f"--max-steps {CONCH_STEPS} --timeout 240 --mem 2048; rc=$?; cp -a /work/. /host/; exit $rc"
    )
    cmd = [
        "docker", "run", "--rm",
        "--platform", os.environ.get("CONCH_PLATFORM", "linux/arm64"),
        "-v", f"{dest}:/host",
        "-v", f"{task_file}:/task.md:ro",
        "-v", f"{REPO / CONCH_BIN}:/conch:ro",
        CONCH_IMAGE,
        "sh", "-c", inner,
    ]
    t0 = time.time()
    r = sh(cmd, timeout=timeout)
    out = r.stdout or ""
    summary = {}
    for line in reversed(out.strip().splitlines()):
        if line.startswith("{") and line.endswith("}"):
            try:
                summary = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    task_file.unlink(missing_ok=True)
    return {
        "seconds": round(time.time() - t0, 1),
        "steps": summary.get("steps"),
        "tokens": summary.get("tokens"),
        "done": summary.get("done"),
        "log": out[-6000:] + (r.stderr or "")[-2000:],
    }


def run_pi(dest, prompt, timeout):
    """Run pi on the host: it brings read/bash/edit/write."""
    env = dict(os.environ, DEEPSEEK_API_KEY=KEY)
    cmd = [
        "pi", "--agent-dir", str(PI_AGENT_DIR),
        "--provider", "deepseek", "--model", f"deepseek/{MODEL}",
        "--thinking", EFFORT,
        "--no-session", "--no-mcp", "--offline", "--no-approve",
        "--print", "--mode", "json",
        prompt + PROMPT_TAIL,
    ]
    t0 = time.time()
    r = sh(cmd, cwd=dest, timeout=timeout, env=env)
    out = (r.stdout or "") + (r.stderr or "")
    steps = tokens = 0  # summed per turn, the same accounting as conch's per-call total_tokens
    done = False
    for line in out.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "turn_end":
            steps += 1
            msg = ev.get("message") or {}
            tokens += (msg.get("usage") or {}).get("totalTokens") or 0
            text = "".join(b.get("text", "") for b in (msg.get("content") or []) if isinstance(b, dict))
            done = done or "DONE" in text
    return {
        "seconds": round(time.time() - t0, 1),
        "steps": steps,
        "tokens": tokens,
        "done": done,
        "log": out[-6000:],
    }


def tree_hash(path: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(path.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(str(p.relative_to(path)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def run_tests(dest, command, timeout=300):
    r = sh(command, cwd=dest, timeout=timeout, shell=True)
    text = (r.stdout or "") + (r.stderr or "")
    return r.returncode == 0, "\n".join(text.strip().splitlines()[-12:])


# binaries built in the container are useless on the host; drop them before scoring, for both agents
ARTIFACTS = ["services/reporting-java/build", "services/ledger-rust/target",
             "services/barcode-c/test_barcode", "services/stock-cpp/test_stock",
             ".gocache", ".gopath", ".cache"]


def clean_artifacts(dest):
    for rel in ARTIFACTS:
        p = dest / rel
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists():
            p.unlink(missing_ok=True)
    for pat in ("*.o", "*.class", "*.pyc"):
        for p in dest.rglob(pat):
            p.unlink(missing_ok=True)


def score(dest, tid, cfg):
    """Hidden tests pass + visible tests still green + protected test files untouched."""
    protected = cfg.get("protected", ["tests"])
    tampered = any((dest / p).exists() and tree_hash(dest / p) != tree_hash(FIXTURE / p)
                   for p in protected)

    clean_artifacts(dest)
    test_cmd = cfg.get("test", "python3 -m unittest discover -s tests -t .")
    visible_ok, visible_tail = run_tests(dest, test_cmd)

    hidden_dir = TASKS / tid / "hidden"
    hidden_ok, hidden_tail = True, ""
    if hidden_dir.exists():
        before = {p for p in dest.rglob("*") if p.is_file()}
        shutil.copytree(hidden_dir, dest, dirs_exist_ok=True)
        try:
            hidden_ok, hidden_tail = run_tests(dest, cfg.get("hidden_test", test_cmd))
        finally:
            for p in [p for p in dest.rglob("*") if p.is_file() and p not in before]:
                p.unlink(missing_ok=True)

    if tampered or not hidden_ok:
        verdict = "failed"
    elif visible_ok:
        verdict = "fixed"
    else:
        verdict = "partial"
    return {
        "verdict": verdict,
        "hidden_ok": hidden_ok,
        "visible_ok": visible_ok,
        "tests_tampered": tampered,
        "hidden_tail": hidden_tail,
        "visible_tail": visible_tail,
    }


def changed_lines(dest):
    r = sh(["diff", "-ruN", "-x", "*.pyc", "-x", "__pycache__", "-x", "target", "-x", "build",
            "-x", "node_modules", "-x", "test_barcode", "-x", "test_stock",
            "-x", ".gocache", "-x", ".gopath", "-x", ".cache", "-x", "*.o", "-x", "*.class",
            str(FIXTURE), str(dest)])
    added = sum(1 for l in r.stdout.splitlines() if l.startswith("+") and not l.startswith("+++"))
    removed = sum(1 for l in r.stdout.splitlines() if l.startswith("-") and not l.startswith("---"))
    return added, removed, r.stdout[-6000:]


def run_one(tid, agent, cfg, timeout):
    dest = Path(tempfile.mkdtemp(prefix=f"meridian-{tid}-"))
    work = dest / "repo"
    try:
        prompt = prepare(tid, work)
        run = run_conch(work, prompt, timeout) if agent == "conch" else run_pi(work, prompt, timeout)
        res = score(work, tid, cfg)
        added, removed, diff = changed_lines(work)
        row = {"task": tid, "agent": agent, "lang": cfg.get("lang", "python"),
               **res, **run, "added": added, "removed": removed}
        return row, diff
    finally:
        shutil.rmtree(dest, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent", choices=["conch", "pi", "both"], default="both")
    ap.add_argument("--tasks", default="all")
    ap.add_argument("--timeout", type=int, default=1200)
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()

    if not KEY:
        sys.exit("DEEPSEEK_API_KEY is required")

    agents = ["conch", "pi"] if args.agent == "both" else [args.agent]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out_dir = RUNS / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    matrix = [(tid, agent, task_config(tid)) for tid in task_ids(args.tasks) for agent in agents]
    print(f"{len(matrix)} combinations, {args.jobs} in parallel, model {MODEL}/{EFFORT} → {out_dir}", flush=True)

    def work_one(item):
        tid, agent, cfg = item
        print(f"  → {tid} · {agent}", flush=True)
        try:
            row, diff = run_one(tid, agent, cfg, args.timeout)
        except subprocess.TimeoutExpired:
            row, diff = {"task": tid, "agent": agent, "verdict": "timeout", "seconds": args.timeout}, ""
        d = out_dir / agent / tid
        d.mkdir(parents=True, exist_ok=True)
        (d / "result.json").write_text(json.dumps(row, ensure_ascii=False, indent=2))
        (d / "changes.diff").write_text(diff)
        (d / "agent.log").write_text(row.get("log", ""))
        print(f"  ✓ {tid:24} {agent:5} {row['verdict']:8} hidden={row.get('hidden_ok')} "
              f"visible={row.get('visible_ok')} +{row.get('added')}/-{row.get('removed')} "
              f"{row.get('seconds')}s {row.get('tokens') or 0} tok", flush=True)
        return row

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(work_one, matrix))

    summary = {}
    for agent in agents:
        rows = [r for r in results if r["agent"] == agent]
        summary[agent] = {
            "tasks": len(rows),
            "fixed": sum(1 for r in rows if r["verdict"] == "fixed"),
            "partial": sum(1 for r in rows if r["verdict"] == "partial"),
            "failed": sum(1 for r in rows if r["verdict"] == "failed"),
            "timeout": sum(1 for r in rows if r["verdict"] == "timeout"),
            "seconds": round(sum(r.get("seconds") or 0 for r in rows), 1),
            "tokens": sum(r.get("tokens") or 0 for r in rows),
        }
    payload = {"model": MODEL, "effort": EFFORT, "summary": summary, "rows": results}
    (out_dir / "results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2))
    print("\n" + json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\nresults: {out_dir}")


if __name__ == "__main__":
    main()