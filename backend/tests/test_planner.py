"""
Test the Planner on its own: Plan mode on first questions and follow-ups, Reply mode on a
finished result. The "previous turn" comes from fixtures, so no other agent runs.

Checks (plain code):
  - Plan: the action is one of the acceptable ones for the message; the briefs it needs exist.
  - Reply: every number in it appears in the results (the harness check).
Briefs and replies are printed: read them, since quality is not checked automatically.

Usage (from the project root):
    python backend/tests/test_planner.py --dataset dataset
    python backend/tests/test_planner.py --dataset dataset --only 1,2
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

from agents.planner import make_plan, write_reply  # noqa: E402
from fixtures import load_fixture  # noqa: E402
from llm import LLMConfig  # noqa: E402

ROOT = BACKEND.parent


def previous_turn():
    """A finished earlier turn: the papers-per-year question, from fixtures."""
    a, v = load_fixture("data_analyst", "papers_per_year"), load_fixture("vis_designer", "papers_per_year")
    return {"analyst_brief": a["brief"], "designer_brief": v["brief"],
            "analyst_handoff": a["handoff"], "vis_handoff": v["handoff"]}


FIRST_Q = "How has the number of UMN papers changed over time?"
HISTORY = [{"role": "user", "text": FIRST_Q},
           {"role": "assistant", "text": "Here is a line chart of UMN papers per year, 2000-2024."}]

# (message, uses previous turn, acceptable actions)
PLAN_CASES = [
    (FIRST_Q, False, {"new_analysis"}),
    ("Make it a bar chart instead.", True, {"revise_chart"}),
    ("Only show 2010 onwards.", True, {"revise_analysis"}),
    ("Which year had the most papers?", True, {"answer_from_previous"}),
    ("Show me something.", False, {"clarify"}),
    ("What's the weather in Minneapolis today?", False, {"out_of_scope"}),
    ("Compare average citations by the gender of the first author.", False,
     {"out_of_scope", "new_analysis"}),  # no gender field: either refuse, or let the analyst report it
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True, help="folder name under data/clean/")
    ap.add_argument("--only", help="comma-separated plan case numbers; 0 = only the reply test")
    ap.add_argument("--model", default=None)
    args = ap.parse_args()
    dataset_dir = ROOT / "data" / "clean" / args.dataset
    cfg = LLMConfig(bearer_token=getpass.getpass("Bedrock API key (not shown, not stored): ").strip())
    if args.model:
        cfg.model = args.model

    prev = previous_turn()
    picked = [int(x) for x in args.only.split(",")] if args.only else range(1, len(PLAN_CASES) + 1)
    out_dir = ROOT / "runs" / f"planner_test_{time.strftime('%Y%m%d_%H%M%S')}"
    out_dir.mkdir(parents=True, exist_ok=True)
    log, tokens = [], 0

    for i in [p for p in picked if p > 0]:
        msg, uses_prev, ok_actions = PLAN_CASES[i - 1]
        plan = make_plan(msg, HISTORY if uses_prev else [], prev if uses_prev else None,
                         dataset_dir, cfg)
        ok = plan["action"] in ok_actions and not plan["problems"]
        tokens += plan["stats"]["tokens_in"] + plan["stats"]["tokens_out"]
        print(f"\n[{i}] {msg}\n    {'PASS' if ok else 'FAIL'}  action={plan['action']}"
              f"  (expected {' or '.join(sorted(ok_actions))})")
        for k in ("analyst_brief", "designer_brief", "note"):
            if plan.get(k):
                print(f"    {k}: {plan[k]}")
        log.append({"case": i, "message": msg, "pass": ok, "plan": plan})

    if not args.only or 0 in picked:
        ev = {"verdict": "revise", "issues": [
            {"severity": "MUST", "owner": "data_analyst", "problem": "Unsupported claim on the "
             "chart (subtitle): \"2022-2024 may reflect publication delays and incomplete data "
             "collection\". The data is current as of the dataset date, so these years are complete."}]}
        results = {"analyst_handoff": prev["analyst_handoff"], "vis_handoff": prev["vis_handoff"],
                   "evaluation": ev, "revision_rounds_used": 2}
        plan = {"action": "new_analysis", "analyst_brief": prev["analyst_brief"],
                "designer_brief": prev["designer_brief"], "note": ""}
        r = write_reply(FIRST_Q, plan, results, dataset_dir, cfg)
        tokens += r["stats"]["tokens_in"] + r["stats"]["tokens_out"]
        ok = not r["unsupported_numbers"]
        print(f"\n[reply] {'PASS' if ok else 'FAIL'}  unsupported numbers: {r['unsupported_numbers']}"
              f"  (llm calls: {r['stats']['llm_calls']})\n---\n{r['text']}\n---")
        print("Check by reading: does it avoid repeating the unsupported 'publication delays' claim?")
        log.append({"case": "reply", "pass": ok, "reply": r})

    passed = sum(x["pass"] for x in log)
    print(f"\n{passed}/{len(log)} passed, {tokens:,} tokens total. Details: {out_dir}")
    (out_dir / "results.json").write_text(json.dumps(log, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
