"""
Run the Visualization Designer on saved Data Analyst outputs (fixtures) and check the results.

Each case = a fixture + a brief (what the user wants to see). No Data Analyst call is made, so
only the Visualization Designer costs tokens.

Automatic checks (plain code): the agent reports ok, and its delivered chart passes the
harness's own render_check (no errors, nothing clipped, hover works, within element limits).
How good the chart LOOKS is not checked here: open each case's chart.png or preview.html.
That judgment is the Evaluator's job later.

Usage (from the project root):
    python backend/tests/test_vis_designer.py
    python backend/tests/test_vis_designer.py --only 1,3

You will be asked for your Bedrock API key (it is not stored). Results go to
runs/vis_test_<time>/<case>/: chart.js, chart.png, preview.html, transcript.json, ...
"""

import argparse
import getpass
import json
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND / "tests"))

from agents.vis_designer import run_vis_designer  # noqa: E402
from fixtures import load_fixture  # noqa: E402
from llm import LLMConfig  # noqa: E402

ROOT = BACKEND.parent

CASES = [
    ("papers_per_year",
     "Show how the number of UMN papers changed per year from 2000 to 2024."),
    ("top_fields",
     "Compare the 10 largest research fields at UMN by number of papers."),
    ("coauthor_network",
     "Show the co-authorship network of UMN authors since 2022. Make groups of authors who "
     "work together and the most connected authors easy to see."),
    ("citation_network",
     "Show how highly cited UMN Computer Science papers (2015 or later) cite each other."),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated case numbers, e.g. 1,3")
    ap.add_argument("--model", default=None, help="Bedrock model ID (default: llm.MODEL_ID)")
    args = ap.parse_args()

    key = getpass.getpass("Bedrock API key (not shown, not stored): ").strip()
    cfg = LLMConfig(bearer_token=key)
    if args.model:
        cfg.model = args.model

    picked = [int(x) for x in args.only.split(",")] if args.only else range(1, len(CASES) + 1)
    out_dir = ROOT / "runs" / f"vis_test_{time.strftime('%Y%m%d_%H%M%S')}"
    summary = []

    for i in picked:
        fixture, brief = CASES[i - 1]
        fx = load_fixture("data_analyst", fixture)
        print(f"\n[{i}] {fixture} ...", flush=True)
        res = run_vis_designer(brief, fx["handoff"], fx["dir"], cfg, out_dir / f"case_{i}_{fixture}")
        h, s = res["handoff"], res["stats"]
        reasons = []
        if h.get("reported_status") != "ok":
            reasons.append(f"agent reported '{h.get('reported_status')}'")
        if not h.get("verified"):
            reasons.append("harness render_check failed: "
                           + "; ".join(c for c in h.get("caveats", []) if c.startswith("Harness")))
        ok = not reasons
        print(f"    {'PASS' if ok else 'FAIL'}  technique={h.get('technique')!r}\n"
              f"    checks={s['checks']}  revisions={s['revisions']}  tools={s['tool_calls']}  "
              f"tokens={s['tokens_in']:,}+{s['tokens_out']:,}  {s['seconds']}s"
              + (f"\n    reason: {' | '.join(reasons)}" if reasons else "")
              + f"\n    look at: {Path(res['run_dir']) / 'chart.png'}")
        summary.append({"case": i, "fixture": fixture, "pass": ok, "reasons": reasons,
                        "technique": h.get("technique"), **s})

    passed = sum(r["pass"] for r in summary)
    total = sum(r["tokens_in"] + r["tokens_out"] for r in summary)
    print(f"\n{passed}/{len(summary)} passed, {total:,} tokens total. Details: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
