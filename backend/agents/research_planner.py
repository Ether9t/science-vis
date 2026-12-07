"""
The Research Planner (LLM and AI Agent for Scientific Discovery): splits a research question into several analyses, each with
briefs for the Data Analyst and the Visualization Designer. One LLM call, one prompt
(instruction/research_planner.md).

    plan = make_research_plan(question, dataset_dir, llm_cfg)
    plan["analyses"]        # [{"id", "question", "why", "analyst_brief", "designer_brief"}]
    plan["not_answerable"]  # [{"aspect", "reason"}]

Plain-code checks (one retry with the problems as feedback):
  - between MIN_ANALYSES and MAX_ANALYSES analyses, each with all fields filled in;
  - ids are unique; no two analyses share the same sub-question;
  - not_answerable is a list of {"aspect", "reason"}.
If the plan is still invalid after the retry, it is returned with its problems listed and
"ok": False, so the workflow can stop instead of running agents on a broken plan.
"""

import time
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from agents.agent_loop import parse_handoff, text_of
from agents.prompt_loader import catalog_summary, load_prompt
from llm import LLMConfig, get_chat_model

MIN_ANALYSES, MAX_ANALYSES = 2, 6
ANALYSIS_FIELDS = ("id", "question", "why", "analyst_brief", "designer_brief")


def _usage(replies) -> dict:
    u = [r.usage_metadata or {} for r in replies]
    return {"llm_calls": len(replies), "tokens_in": sum(x.get("input_tokens", 0) for x in u),
            "tokens_out": sum(x.get("output_tokens", 0) for x in u)}


def _norm(text) -> str:
    return " ".join(str(text or "").lower().split())


def check_research_plan(plan, max_analyses: int = MAX_ANALYSES) -> list[str]:
    if not isinstance(plan, dict):
        return ["Reply with exactly one ```json block as described in the instructions."]
    problems = []
    for key in ("title", "approach"):
        if not str(plan.get(key) or "").strip():
            problems.append(f"'{key}' is missing or empty.")
    analyses = plan.get("analyses")
    if not isinstance(analyses, list):
        return problems + ["'analyses' must be a list."]
    if not MIN_ANALYSES <= len(analyses) <= max_analyses:
        problems.append(f"Plan {MIN_ANALYSES} to {max_analyses} analyses; you planned {len(analyses)}.")
    ids, questions = set(), set()
    for n, a in enumerate(analyses, 1):
        if not isinstance(a, dict):
            problems.append(f"Analysis {n} must be an object.")
            continue
        label = a.get("id") or f"#{n}"
        missing = [f for f in ANALYSIS_FIELDS if not str(a.get(f) or "").strip()]
        if missing:
            problems.append(f"Analysis {label} is missing: {', '.join(missing)}.")
        if a.get("id") in ids:
            problems.append(f"Analysis id {a.get('id')} is used twice.")
        ids.add(a.get("id"))
        q = _norm(a.get("question"))
        if q and q in questions:
            problems.append(f"Analysis {label} repeats the sub-question of another analysis.")
        questions.add(q)
    na = plan.get("not_answerable", [])
    if not isinstance(na, list) or any(not isinstance(x, dict) or not str(x.get("aspect") or "").strip()
                                       or not str(x.get("reason") or "").strip() for x in na):
        problems.append("'not_answerable' must be a list of {\"aspect\", \"reason\"} (it may be empty).")
    return problems


def make_research_plan(question: str, dataset_dir: Path, llm_cfg: LLMConfig | None, model=None,
                       max_analyses: int = MAX_ANALYSES) -> dict:
    if model is None and llm_cfg is None:
        raise ValueError("No LLM configured: pass llm_cfg (with an API key), or a model for testing.")
    llm, start = model or get_chat_model(llm_cfg, max_tokens=5000), time.time()
    system = SystemMessage(load_prompt("research_planner", max_analyses=str(max_analyses),
                                       catalog=catalog_summary(Path(dataset_dir) / "catalog.json")))
    messages = [system, HumanMessage(f"## Research question\n{question}")]
    replies, plan, problems, error = [], None, [], None
    for _ in range(2):
        try:
            reply = llm.invoke(messages)
        except Exception as e:  # wrong key, throttling, network
            error = f"{type(e).__name__}: {str(e)[:300]}"
            break
        replies.append(reply)
        plan = parse_handoff(text_of(reply))
        problems = check_research_plan(plan, max_analyses)
        if not problems:
            break
        messages += [reply, HumanMessage("Your plan has problems. Fix them and reply with the "
                                         "JSON block again:\n" + "\n".join(f"- {p}" for p in problems))]
    plan = plan if isinstance(plan, dict) else {}
    return {"question": question,
            "title": plan.get("title"), "approach": plan.get("approach"),
            "analyses": plan.get("analyses") or [], "not_answerable": plan.get("not_answerable") or [],
            "ok": not problems and not error, "problems": problems, "error": error,
            "stats": {**_usage(replies), "seconds": round(time.time() - start, 1)}}
