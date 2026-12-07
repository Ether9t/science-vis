"""
Run the Evaluator on saved charts (vis_designer fixtures) and compare its issues with the
answer key: the problems a person found in each chart (see each fixture's notes.md).

Only the Evaluator costs tokens: charts and data come from fixtures, and render_check is
re-run in code (no LLM) so the review uses the current checks.

Matching is by keywords in an issue's `problem` text (not its rule name or fix, which caused
false matches). An expected MUST problem only counts as found if the issue is also MUST;
"found as SHOULD" is reported separately, because a SHOULD lets the chart pass. It is still a
rough measure: read the full issue list printed for each chart (also in evaluation.json).

Usage (from the project root):
    python backend/tests/test_evaluator.py --dataset dataset
    python backend/tests/test_evaluator.py --dataset dataset --only 3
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

from agents.evaluator import run_evaluator  # noqa: E402
from fixtures import load_fixture  # noqa: E402
from llm import LLMConfig  # noqa: E402

ROOT = BACKEND.parent

# Answer key, from each vis_designer fixture's notes.md: (what, severity, owner, keywords).
# owner None = either owner is acceptable.
EXPECTED = {
    "papers_per_year": [
        ("unsupported subtitle claim (delays, incomplete years)", "MUST", "data_analyst",
         ["subtitle", "delay", "incomplete", "unsupported", "speculat"]),
        ("y-axis ends at the data maximum", "SHOULD", "vis_designer",
         ["top of the", "maximum", "nice", "18,000", "headroom", "touches"]),
    ],
    "top_fields": [
        ("color repeats bar height (double encoding)", "MUST", "vis_designer",
         ["field `n`", "color and height", "height and color", "color repeats", "double"]),
        ("rotated labels; horizontal bars would be easier to read", "SHOULD", "vis_designer",
         ["rotat", "horizontal", "angle", "tilt", "diagonal"]),
    ],
    "coauthor_network": [
        ("hairball / heavy gray block of links", "MUST", None,
         ["hairball", "blob", "solid", "block of", "mass of", "dark gray", "indistinguishable"]),
        ("node size and color both show the same count", "MUST", "vis_designer",
         ["field `size`", "size and color", "size and node color", "color and size"]),
        ("legend text overlaps", "MUST", "vis_designer", ["overlap"]),
    ],
    "citation_network": [
        ("nodes piled into lines along the edges", "MUST", "vis_designer",
         ["piled", "pile-up", "pile up", "clamp", "along the bottom", "along the right",
          "along the edges", "row of nodes", "line of nodes", "band of"]),
        ("circles cut off at the top", "MUST", "vis_designer",
         ["clipped circle", "circles are cut", "nodes are cut", "cut off at the top",
          "cut off at an edge", "partially cut", "cut in half"]),
        ("isolated nodes not handled", "SHOULD", None,
         ["isolated", "unlinked", "unconnected", "disconnected", "no links", "without links"]),
    ],
}
CASES = list(EXPECTED)


def found(expected, issues):
    """The best issue matching an expected problem's keywords (a MUST if there is one), or None."""
    _, _, _, keywords = expected
    matches = [it for it in issues if any(k in it["problem"].lower() for k in keywords)]
    return next((it for it in matches if it["severity"] == "MUST"), matches[0] if matches else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True, help="folder name under data/clean/")
    ap.add_argument("--only", help="comma-separated case numbers, e.g. 1,3")
    ap.add_argument("--model", default=None, help="Bedrock model ID (default: llm.MODEL_ID)")
    args = ap.parse_args()

    dataset_dir = ROOT / "data" / "clean" / args.dataset
    key = getpass.getpass("Bedrock API key (not shown, not stored): ").strip()
    cfg = LLMConfig(bearer_token=key)
    if args.model:
        cfg.model = args.model

    picked = [int(x) for x in args.only.split(",")] if args.only else range(1, len(CASES) + 1)
    out_dir = ROOT / "runs" / f"eval_test_{time.strftime('%Y%m%d_%H%M%S')}"
    summary = []
    for i in picked:
        name = CASES[i - 1]
        vis = load_fixture("vis_designer", name)
        analyst = load_fixture("data_analyst", vis["inputs"]["data_analyst"])
        h = vis["handoff"]
        print(f"\n[{i}] {name} ...", flush=True)
        res = run_evaluator(vis["brief"], analyst["handoff"], h,
                            (vis["dir"] / "chart.js").read_text(encoding="utf-8"),
                            vis["dir"] / h["data_file"], dataset_dir, cfg, out_dir / f"case_{i}_{name}")
        s = res["stats"]
        print(f"    verdict={res['verdict']}  send_back_to={res['send_back_to']}  "
              f"tokens={s['tokens_in']:,}+{s['tokens_out']:,}  {s['seconds']}s")
        print(f"    summary: {res['summary']}")
        for it in res["issues"]:
            print(f"    - [{it['severity']}] ({it.get('source', '?')}) {it['rule']} -> {it['owner']}: "
                  f"{it['problem'][:150]}")
        hits = []
        for exp in EXPECTED[name]:
            what, sev, owner, _ = exp
            it = found(exp, res["issues"])
            right_sev = it is not None and (sev == "SHOULD" or it["severity"] == "MUST")
            ok_owner = right_sev and (owner is None or it["owner"] == owner)
            hits.append({"expected": what, "severity": sev, "found": right_sev,
                         "found_as_should": it is not None and not right_sev, "owner_ok": ok_owner,
                         "by": it.get("source") if it else None})
            mark = ("FOUND " if right_sev else "WEAK  " if it else "MISSED")
            extra = ""
            if it and not right_sev:
                extra = " (found only as SHOULD, so it would not send the chart back)"
            elif it and not ok_owner:
                extra = f" (owner {it['owner']}, expected {owner})"
            if it:
                extra += f" [by {it.get('source', '?')}]"
            print(f"    {mark} [{sev}] {what}{extra}")
        for w in res["warnings"]:
            print(f"    warning: {w}")
        summary.append({"case": i, "fixture": name, "verdict": res["verdict"], "hits": hits,
                        "n_issues": len(res["issues"]), **s})

    must = [h for r in summary for h in r["hits"] if h["severity"] == "MUST"]
    should = [h for r in summary for h in r["hits"] if h["severity"] == "SHOULD"]
    total = sum(r["tokens_in"] + r["tokens_out"] for r in summary)
    print(f"\nExpected MUST problems found as MUST: {sum(h['found'] for h in must)}/{len(must)} "
          f"(right owner: {sum(h['owner_ok'] for h in must)}, found only as SHOULD: "
          f"{sum(h['found_as_should'] for h in must)}, by code: "
          f"{sum(h['found'] and h['by'] == 'code' for h in must)})")
    print(f"Expected SHOULD problems found: {sum(h['found'] for h in should)}/{len(should)}")
    print(f"Charts sent back: {sum(r['verdict'] == 'revise' for r in summary)}/{len(summary)}. "
          f"{total:,} tokens total. Details: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
