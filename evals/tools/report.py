#!/usr/bin/env python3
"""Turn one run's results.json into a comparison table a human can read.

    python3 evals/tools/report.py                      # latest run
    python3 evals/tools/report.py --run 20261212-135813 --out evals/REPORT.md
"""

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"

VERDICT = {"fixed": "✅", "partial": "🟡", "failed": "❌", "timeout": "⌛"}


def latest_run():
    runs = sorted(p for p in RUNS.iterdir() if (p / "results.json").exists())
    return runs[-1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    run = RUNS / args.run if args.run else latest_run()
    data = json.loads((run / "results.json").read_text())
    rows = data["rows"]
    s = data["summary"]

    tasks = sorted({r["task"] for r in rows})
    agents = [a for a in ("conch", "pi") if a in s]
    by = {(r["task"], r["agent"]): r for r in rows}

    def cell(tid, agent):
        r = by.get((tid, agent))
        if not r:
            return "–"
        mark = VERDICT.get(r["verdict"], r["verdict"])
        if r["verdict"] != "fixed":
            return mark
        return mark

    lines = [
        f"# conch vs pi ({run.name})",
        "",
        f"Model `{data.get('model')}`, effort `{data.get('effort')}`, same key, same repo, same tasks.",
        "",
        "| task | lang | conch | steps | time | tokens | pi | steps | time | tokens |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for tid in tasks:
        c = by.get((tid, "conch"), {})
        p = by.get((tid, "pi"), {})
        lang = (c or p).get("lang", "")
        lines.append(
            f"| {tid} | {lang} | {cell(tid, 'conch')} | {c.get('steps', '–')} | "
            f"{c.get('seconds', '–')}s | {c.get('tokens') or '–'} | {cell(tid, 'pi')} | "
            f"{p.get('steps', '–')} | {p.get('seconds', '–')}s | {p.get('tokens') or '–'} |"
        )

    lines += ["", "## Summary", ""]
    for a in agents:
        v = s[a]
        total = v["tasks"]
        lines.append(
            f"- **{a}**: fixed {v['fixed']}/{total}, partial {v['partial']}, failed {v['failed']}, "
            f"timeout {v['timeout']}; {v['seconds']}s total, {v['tokens']} total tokens"
        )

    text = "\n".join(lines) + "\n"
    if args.out:
        Path(args.out).write_text(text)
        print(f"wrote {args.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()