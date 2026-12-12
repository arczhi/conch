#!/usr/bin/env python3
"""Run conch on SWE-bench Verified instances and grade the patch the way the official harness does.

One instance = one official image (repo at /testbed, env `testbed`), conch edits /testbed, its
`git diff` becomes the model patch, and a second container replays that patch on a clean checkout
and runs the instance's FAIL_TO_PASS and PASS_TO_PASS tests.

  python3 evals/swebench/run.py --limit 5                # first five, cheapest first
  python3 evals/swebench/run.py --instances pytest-dev__pytest-7432,psf__requests-3362
  python3 evals/swebench/run.py --grade-only <stamp>     # re-grade without spending tokens
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RUNS = os.path.join(ROOT, "evals", "swebench", "runs")
BIN = os.path.join(ROOT, "target-amd64", "release", "conch")
PLATFORM = "linux/amd64"
DATASET = "princeton-nlp/SWE-bench_Verified"


def rows(total=500, page=100):
    out = []
    for offset in range(0, total, page):
        url = f"https://datasets-server.huggingface.co/rows?dataset={DATASET}&config=default&split=test&offset={offset}&length={page}"
        with urllib.request.urlopen(url, timeout=60) as r:
            out += [x["row"] for x in json.load(r)["rows"]]
    return out


CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "images.json")


def image_for(instance_id):
    """Docker Hub lists these as sweb.eval.x86_64.<owner>_<repo-id>_<repo>-<pr>; ask for the id."""
    cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    if instance_id in cache:
        return cache[instance_id]
    owner, rest = instance_id.split("__", 1)
    repo, pr = rest.rsplit("-", 1)
    q = urllib.parse.quote(f"sweb.eval.x86_64.{owner}")
    found = None
    for page in range(1, 11):
        url = f"https://hub.docker.com/v2/search/repositories/?query={q}&page_size=100&page={page}"
        with urllib.request.urlopen(url, timeout=60) as r:
            hits = json.load(r).get("results", [])
        if not hits:
            break
        for h in hits:
            name = h.get("repo_name", "")
            if name.startswith(f"swebench/sweb.eval.x86_64.{owner}_") and name.endswith(f"_{repo}-{pr}"):
                found = f"registry-1.docker.io/{name}"
                break
        if found:
            break
    cache[instance_id] = found
    json.dump(cache, open(CACHE, "w"), indent=1)
    return found


def pull(image):
    if subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode == 0:
        return
    print(f"  pulling {image.rsplit('/', 1)[-1]}", flush=True)
    subprocess.run(["docker", "pull", "--platform", PLATFORM, image], check=True, stdout=subprocess.DEVNULL)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def agent(inst, out, timeout):
    """conch inside the instance image; the patch and its own JSON go to the host."""
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "task.md"), "w") as f:
        f.write(inst["problem_statement"].strip() + "\n")
    script = (
        'cd /testbed && git checkout -q {base} && conch --work /testbed --task "$(cat /out/task.md)" '
        '--model deepseek-flash --effort medium --timeout 180 > /out/agent.json 2> /out/agent.err; '
        "git -C /testbed diff > /out/model.patch; git -C /testbed status --porcelain > /out/status.txt; true"
    ).format(base=inst["base_commit"])
    cmd = [
        "docker", "run", "--rm", "--platform", PLATFORM,
        "-v", f"{BIN}:/usr/local/bin/conch:ro", "-v", f"{out}:/out",
        "-e", "DEEPSEEK_API_KEY", "-e", "HOME=/tmp", "-e", "TMPDIR=/tmp",
        inst["image"], "sh", "-c", script,
    ]
    t = time.time()
    r = run(cmd, timeout=timeout, env=dict(os.environ))
    return time.time() - t, r


def as_list(v):
    return json.loads(v) if isinstance(v, str) else list(v)


def base(t):
    """Some recorded ids are truncated at the parametrization bracket (a harness quirk), so any
    test with the same base name counts as a match."""
    return t.split("[", 1)[0]


def grade(inst, out, timeout=1800):
    """Clean checkout, model patch, then the instance's own test patch; report which tests pass.

    The tests live in the test patch, not in the repo at base commit, so both have to be applied:
    every file the test patch touches is reset first, which is also what makes edits to test files
    harmless. Whole test files are run instead of the recorded node ids, because some of those ids
    are truncated in the dataset.
    """
    f2p, p2p = as_list(inst["FAIL_TO_PASS"]), as_list(inst["PASS_TO_PASS"])
    patch = os.path.join(out, "model.patch")
    empty = {"applied": False, "verdict": "empty-patch", "f2p_missing": f2p[:10], "p2p_broken": [], "passed": 0, "failed": 0}
    if not os.path.exists(patch) or os.path.getsize(patch) == 0:
        return empty
    files = sorted({t.split("::")[0] for t in f2p + p2p if "::" in t})
    with open(os.path.join(out, "test.patch"), "w") as f:
        f.write(inst["test_patch"])
    with open(os.path.join(out, "targets.json"), "w") as f:
        json.dump({"files": files, "f2p": f2p, "p2p": p2p}, f)
    touched = " ".join(f"'{p}'" for p in sorted(set(re.findall(r"^diff --git a/(\S+) ", inst["test_patch"], re.M))))
    cmd = [
        "docker", "run", "--rm", "--platform", PLATFORM,
        "-v", f"{out}:/out:ro", inst["image"], "bash", "-lc",
        (
            "cd /testbed && git checkout -q -f {base} && git clean -qfd && "
            "git apply --whitespace=nowarn /out/model.patch && git checkout -q -f {base} -- {touched} && "
            "git apply --whitespace=nowarn /out/test.patch && echo APPLIED && "
            "source /opt/miniconda3/bin/activate testbed && python - <<'EOF'\n"
            "import json, subprocess, sys\n"
            "t = json.load(open('/out/targets.json'))\n"
            "sys.exit(subprocess.call([sys.executable, '-m', 'pytest', '-rA', '-q', '-p', 'no:cacheprovider', *t['files']]))\n"
            "EOF"
        ).format(base=inst["base_commit"], touched=touched),
    ]
    t0 = time.time()
    r = run(cmd, timeout=timeout, env=dict(os.environ))
    log = (r.stdout or "") + (r.stderr or "")
    applied = "APPLIED" in log
    passed = {base(x) for x in re.findall(r"^PASSED (\S+)", log, re.M)}
    failed = {base(x) for x in re.findall(r"^FAILED (\S+)", log, re.M)}
    with open(os.path.join(out, "grade.log"), "w") as f:
        f.write(log)
    miss = [x for x in f2p if base(x) not in passed]
    broke = [x for x in p2p if base(x) in failed]
    verdict = "resolved" if applied and not miss and not broke else ("not-applied" if not applied else "unresolved")
    return {
        "applied": applied,
        "seconds": round(time.time() - t0, 1),
        "verdict": verdict,
        "f2p_missing": miss[:10],
        "p2p_broken": broke[:10],
        "passed": len(passed),
        "failed": len(failed),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instances", default="")
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--timeout", type=int, default=1800, help="seconds for the agent phase")
    ap.add_argument("--stamp", default=time.strftime("%Y%m%d-%H%M%S"))
    ap.add_argument("--grade-only", default="", help="re-grade an existing run stamp, no agent calls")
    args = ap.parse_args()

    if "DEEPSEEK_API_KEY" not in os.environ and not args.grade_only:
        sys.exit("set DEEPSEEK_API_KEY")
    if not args.grade_only and not os.access(BIN, os.X_OK):
        sys.exit(f"missing {BIN}: build it with --platform linux/amd64 first")

    stamp = args.grade_only or args.stamp
    out_root = os.path.join(RUNS, stamp)
    picked = [s for s in args.instances.split(",") if s]
    allrows = {r["instance_id"]: r for r in rows()}
    ids = picked or list(allrows)[: args.limit]
    if args.grade_only:
        ids = sorted(d for d in os.listdir(out_root) if "__" in d)
    todo = [allrows[i] for i in ids]
    os.makedirs(out_root, exist_ok=True)
    print(f"{len(todo)} instances -> {out_root}")

    summary = []
    for inst in todo:
        iid = inst["instance_id"]
        out = os.path.join(out_root, iid)
        print(f"[{iid}]", flush=True)
        img = image_for(iid)
        if not img:
            print("  no image on docker hub, skipping")
            continue
        inst = dict(inst, image=img + ":latest")
        if not args.grade_only:
            pull(inst["image"])
            secs, r = agent(inst, out, args.timeout)
            if r.returncode != 0:
                print(f"  agent container failed: {(r.stderr or '')[-300:]}")
        else:
            secs = 0.0
        g = grade(inst, out)
        row = {
            "instance_id": iid,
            "repo": inst["repo"],
            "seconds_agent": round(secs, 1),
            "verdict": g.get("verdict"),
            "applied": g.get("applied"),
            "f2p_missing": g.get("f2p_missing"),
            "p2p_broken": g.get("p2p_broken"),
            "diff_lines": sum(1 for _ in open(os.path.join(out, "model.patch"))) if os.path.exists(os.path.join(out, "model.patch")) else 0,
        }
        try:
            row["agent"] = json.load(open(os.path.join(out, "agent.json")))
        except Exception:
            row["agent"] = None
        summary.append(row)
        print(f"  {row['verdict']}  {row['seconds_agent']}s  {row['diff_lines']} diff lines", flush=True)
        with open(os.path.join(out_root, "results.json"), "w") as f:
            json.dump({"stamp": args.stamp, "rows": summary}, f, indent=1)

    resolved = sum(1 for r in summary if r["verdict"] == "resolved")
    print(f"\nresolved {resolved}/{len(summary)}")


if __name__ == "__main__":
    main()