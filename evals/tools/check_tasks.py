#!/usr/bin/env python3
"""Check that the eval tasks themselves hold up.

Three things per task:
  1. the patch applies cleanly to the fixture
  2. with the patch applied the hidden tests must fail (otherwise the task is free)
  3. without the patch the hidden tests must pass (otherwise the task is wrong)

We also note whether the repo's own tests go red once the bug is in: that decides
whether the task is "read the test output" or "you have to hunt for it". Both are
worth having, as long as you know which one you are measuring.

    python3 evals/tools/check_tasks.py [--tasks 01,02]
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "meridian"
TASKS = ROOT / "tasks"


def sh(cmd, cwd=None, shell=False, timeout=600):
    return subprocess.run(cmd, cwd=cwd, shell=shell, text=True, capture_output=True, timeout=timeout)


def copy_fixture(dest: Path):
    shutil.copytree(FIXTURE, dest)
    for junk in ("__pycache__", "target", "build", "node_modules"):
        for p in dest.rglob(junk):
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)


def apply_patch(dest: Path, patch: Path):
    r = sh(["patch", "-p1", "-s", "-d", str(dest), "-i", str(patch)])
    return r.returncode == 0, r.stderr


def overlay(dest: Path, hidden: Path):
    shutil.copytree(hidden, dest, dirs_exist_ok=True)


def run(dest: Path, cmd: str):
    r = sh(cmd, cwd=dest, shell=True)
    text = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
    return r.returncode == 0, "\n".join(text[-6:])


def main():
    want = sys.argv[sys.argv.index("--tasks") + 1].split(",") if "--tasks" in sys.argv else None
    ids = sorted(p.name for p in TASKS.iterdir() if p.is_dir())
    if want:
        ids = [i for i in ids if any(i.startswith(w) for w in want)]

    bad = 0
    for tid in ids:
        cfg = json.loads((TASKS / tid / "task.json").read_text())
        ok_patch, patch_err = True, ""
        tmp = Path(tempfile.mkdtemp())
        try:
            buggy = tmp / "buggy"
            copy_fixture(buggy)
            ok_patch, patch_err = apply_patch(buggy, TASKS / tid / "bug.patch")
            if not ok_patch:
                print(f"{tid:24} patch does not apply: {patch_err.strip()[:120]}")
                bad += 1
                continue

            # run the repo's own tests first (hidden tests not overlaid yet), then the hidden ones
            visible_buggy, _ = run(buggy, cfg["test"])
            overlay(buggy, TASKS / tid / "hidden")
            hidden_buggy, out1 = run(buggy, cfg["hidden_test"])

            clean = tmp / "clean"
            copy_fixture(clean)
            overlay(clean, TASKS / tid / "hidden")
            hidden_clean, out2 = run(clean, cfg["hidden_test"])
            visible_clean, _ = run(clean, cfg["test"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        problems = []
        if hidden_buggy:
            problems.append("hidden tests pass even with the bug")
        if not hidden_clean:
            problems.append(f"hidden tests fail on clean code: {out2.splitlines()[-1] if out2 else ''}")
        if not visible_clean:
            problems.append("the repo's own tests are already red on clean code")
        if problems:
            bad += 1
            print(f"{tid:24} ✗ " + "; ".join(problems))
        else:
            tag = "repo tests also red" if not visible_buggy else "repo tests still green"
            print(f"{tid:24} ✓ hidden tests catch the bug; {tag}")

    print(f"\n{len(ids) - bad}/{len(ids)} tasks usable")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())