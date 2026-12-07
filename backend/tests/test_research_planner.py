"""
Test the Research Planner on its own: one question in, a plan of analyses out. No other agent
runs, so this is cheap (one or two LLM calls per case).

Checks (plain code): the plan passes the harness checks (enough analyses, all fields, unique
ids); for questions with a part the data cannot answer, that part is listed in not_answerable.
The plans are printed: read them, since whether the analyses are the RIGHT ones is not
checked automatically.

Usage (from the project root):
    python backend/tests/test_research_planner.py --dataset teamsize
    python backend/tests/test_research_planner.py --dataset teamsize --only 1
    python backend/tests/test_research_planner.py --dataset dataset --only 3     (UMN data)
"""

import argparse
import getpass
import json
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from agents.research_planner import make_research_plan  # noqa: E402
from llm import LLMConfig  # noqa: E402

ROOT = BACKEND.parent

# (question, dataset it is meant for, expects a not_answerable entry)
CASES = [
    ("How does team size influence the balance between disruptive innovation and developmental "
     "research in science and technology?", "teamsize", False),
    ("Do larger teams produce more cited work in patents and software as well as in papers?",
     "teamsize", True),   # no patents or software in this data
    ("How has the research output of the university changed across fields over time?",
     "dataset", False),   # a different dataset: the same agent, no changes
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True, help="folder name under data/clean/")
    ap.add_argument("--only", help="comma-separated case numbers (default: the cases for this dataset)")
    ap.add_argument("--model", default=None)
    args = ap.parse_args()
    dataset_dir = ROOT / "data" / "clean" / args.dataset
    cfg = LLMConfig(bearer_token=getpass.getpass("Bedrock API key (not shown, not stored): ").strip())
    if args.model:
        cfg.model = args.model

    picked = ([int(x) for x in args.only.split(",")] if args.only else
              [i for i, c in enumerate(CASES, 1) if c[1] == args.dataset])
    out_dir = ROOT / "runs" / f"research_planner_test_{time.strftime('%Y%m%d_%H%M%S')}"
    out_dir.mkdir(parents=True, exist_ok=True)
    log, tokens = [], 0

    for i in picked:
        q, _, expects_na = CASES[i - 1]
        plan = make_research_plan(q, dataset_dir, cfg)
        tokens += plan["stats"]["tokens_in"] + plan["stats"]["tokens_out"]
        ok = plan["ok"] and (bool(plan["not_answerable"]) or not expects_na)
        print(f"\n[{i}] {q}\n    {'PASS' if ok else 'FAIL'}  analyses={len(plan['analyses'])}"
              f"  not_answerable={len(plan['not_answerable'])}  llm calls={plan['stats']['llm_calls']}")
        if plan["problems"] or plan["error"]:
            print(f"    problems: {plan['problems']}  error: {plan['error']}")
        print(f"    title: {plan['title']}\n    approach: {plan['approach']}")
        for a in plan["analyses"]:
            print(f"\n    {a.get('id')}: {a.get('question')}\n      why: {a.get('why')}"
                  f"\n      analyst: {a.get('analyst_brief')}\n      designer: {a.get('designer_brief')}")
        for x in plan["not_answerable"]:
            print(f"\n    not answerable: {x.get('aspect')} ({x.get('reason')})")
        log.append({"case": i, "pass": ok, "plan": plan})
        (out_dir / f"plan_{i}.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False),
                                                encoding="utf-8")

    passed = sum(x["pass"] for x in log)
    print(f"\n{passed}/{len(log)} passed, {tokens:,} tokens total. Details: {out_dir}")


if __name__ == "__main__":
    main()
