#!/usr/bin/env python3
"""Turn one or more SWE-bench run directories into a markdown table.

  python3 evals/swebench/summarize.py 20261213-pilot 20261213-pilot2
"""
import json
import os
import sys

RUNS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runs")


def main(stamps):
    rows = []
    for stamp in stamps:
        path = os.path.join(RUNS, stamp, "results.json")
        if os.path.exists(path):
            rows += json.load(open(path))["rows"]
    if not rows:
        sys.exit("no results")
    print("| instance | verdict | steps | tokens | agent s | diff lines |")
    print("|---|---|---|---|---|---|")
    for r in sorted(rows, key=lambda r: r["instance_id"]):
        a = r.get("agent") or {}
        print(f"| {r['instance_id']} | {r['verdict']} | {a.get('steps', '-')} | {a.get('tokens', '-')} | {r['seconds_agent']} | {r['diff_lines']} |")
    n = len(rows)
    ok = sum(1 for r in rows if r["verdict"] == "resolved")
    steps = [r["agent"]["steps"] for r in rows if r.get("agent")]
    toks = [r["agent"]["tokens"] for r in rows if r.get("agent")]
    secs = [r["seconds_agent"] for r in rows]
    print(f"\nresolved {ok}/{n} ({100 * ok / n:.0f}%)  median steps {sorted(steps)[len(steps) // 2]}  "
          f"median tokens {sorted(toks)[len(toks) // 2]:,}  median seconds {sorted(secs)[len(secs) // 2]}")


if __name__ == "__main__":
    main(sys.argv[1:] or ["20261213-pilot"])