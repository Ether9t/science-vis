"""
The Planner: the only agent that talks to the user. Two modes, one prompt (planner.md):

    plan = make_plan(message, history, previous, dataset_dir, llm_cfg)
        -> {"action", "analyst_brief", "designer_brief", "note", ...}
    reply = write_reply(message, plan, results, dataset_dir, llm_cfg)
        -> {"text", "unsupported_numbers", ...}

Plain-code checks:
  - make_plan: the action is known and has the briefs it needs (one retry with feedback);
  - write_reply: every number in the reply appears in the results (one retry with feedback).

Routing (which agents run, revision rounds) is not done here. It is plain code in the
workflow, which is not built yet.
"""

import json
import re
import time
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from agents.agent_loop import parse_handoff, text_of
from agents.prompt_loader import catalog_summary, load_prompt
from llm import LLMConfig, get_chat_model

ACTIONS = {
    # action: briefs it needs
    "new_analysis": ("analyst_brief", "designer_brief"),
    "revise_analysis": ("analyst_brief", "designer_brief"),
    "revise_chart": ("designer_brief",),
    "answer_from_previous": (),
    "clarify": (),
    "out_of_scope": (),
}
NEEDS_PREVIOUS = {"revise_analysis", "revise_chart", "answer_from_previous"}
HISTORY_TURNS = 6  # recent messages the Planner sees


def _model(llm_cfg, model):
    if model is None and llm_cfg is None:
        raise ValueError("No LLM configured: pass llm_cfg (with an API key), or a model for testing.")
    return model or get_chat_model(llm_cfg, max_tokens=2000)


def _system(dataset_dir: Path) -> SystemMessage:
    return SystemMessage(load_prompt("planner",
                                     catalog=catalog_summary(Path(dataset_dir) / "catalog.json")))


def _usage(replies) -> dict:
    u = [r.usage_metadata or {} for r in replies]
    return {"llm_calls": len(replies), "tokens_in": sum(x.get("input_tokens", 0) for x in u),
            "tokens_out": sum(x.get("output_tokens", 0) for x in u)}


def summarize_previous(previous: dict | None) -> dict | None:
    """The parts of the previous turn the Planner needs to plan a follow-up."""
    if not previous:
        return None
    keep_a = ("status", "artifacts", "method", "key_findings", "caveats")
    keep_v = ("status", "technique", "encodings", "interactions", "shown_on_chart", "caveats")
    a, v = previous.get("analyst_handoff") or {}, previous.get("vis_handoff") or {}
    return {"analyst_brief": previous.get("analyst_brief"),
            "designer_brief": previous.get("designer_brief"),
            "analyst_handoff": {k: a[k] for k in keep_a if k in a} or None,
            "vis_handoff": {k: v[k] for k in keep_v if k in v} or None}


def check_plan(plan: dict | None, has_previous: bool) -> list[str]:
    if not isinstance(plan, dict):
        return ["Reply with exactly one ```json block as described in Plan mode."]
    action = plan.get("action")
    if action not in ACTIONS:
        return [f"Unknown action '{action}'. Use one of: {', '.join(ACTIONS)}."]
    problems = [f"Action '{action}' needs a non-empty '{b}'." for b in ACTIONS[action]
                if not str(plan.get(b) or "").strip()]
    if action in NEEDS_PREVIOUS and not has_previous:
        problems.append(f"Action '{action}' needs a previous turn, but there is none.")
    if action in ("clarify", "out_of_scope") and not str(plan.get("note") or "").strip():
        problems.append(f"Action '{action}' needs a 'note' for the user.")
    return problems


def make_plan(message: str, history: list[dict], previous: dict | None, dataset_dir: Path,
              llm_cfg: LLMConfig | None, model=None) -> dict:
    """Decide the action and write the briefs. Returns the plan plus 'problems' and 'stats'."""
    llm, start = _model(llm_cfg, model), time.time()
    prev = summarize_previous(previous)
    hist = [f"{m.get('role')}: {m.get('text')}" for m in (history or [])[-HISTORY_TURNS:]]
    content = "\n\n".join([
        "Mode: **Plan**",
        f"## User message\n{message}",
        "## Recent conversation\n" + ("\n".join(hist) if hist else "(none)"),
        "## Previous turn\n" + ("```json\n" + json.dumps(prev, indent=2) + "\n```" if prev
                                else "(none: this is the first question)"),
    ])
    messages, replies = [_system(dataset_dir), HumanMessage(content)], []
    plan, problems, error = None, [], None
    for _ in range(2):
        try:
            reply = llm.invoke(messages)
        except Exception as e:  # wrong key, throttling, network: a clean error for the caller
            error = f"{type(e).__name__}: {str(e)[:300]}"
            break
        replies.append(reply)
        plan = parse_handoff(text_of(reply))
        problems = check_plan(plan, prev is not None)
        if not problems:
            break
        messages += [reply, HumanMessage("Your plan has problems. Fix them and reply with the "
                                         "JSON block again:\n" + "\n".join(f"- {p}" for p in problems))]
    if error:  # the model could not be reached: report it, do not guess a plan
        plan = {"action": "error", "analyst_brief": None, "designer_brief": None,
                "note": "The language model could not be reached. Check the API key and try again."}
    elif problems:  # still invalid: ask the user rather than guess
        plan = {"action": "clarify", "analyst_brief": None, "designer_brief": None,
                "note": "Sorry, I could not work out how to answer that. Could you rephrase it?"}
    plan = {k: plan.get(k) for k in ("action", "analyst_brief", "designer_brief", "note")}
    plan.update({"problems": problems, "error": error,
                 "stats": {**_usage(replies), "seconds": round(time.time() - start, 1)}})
    return plan


# --- Reply -------------------------------------------------------------------
NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(\s*[kK]\b|%)?")


def _numbers(text: str) -> list[tuple[str, float]]:
    out = []
    for m in NUMBER.finditer(text):
        value = float(m.group(1).replace(",", ""))
        if (m.group(2) or "").strip().lower() == "k":
            value *= 1000
        out.append((m.group(0).strip(), value))
    return out


def _is_year(text: str, value: float) -> bool:
    """A plain whole number from 1900 to 2100 (no %, no k, no thousands separator)."""
    return text.isdigit() and 1900 <= value <= 2100


def unsupported_numbers(reply: str, sources: str, min_value: float = 10,
                        tolerance: float = 0.01) -> list[str]:
    """Numbers in the reply that do not appear in the sources. Other numbers may differ by 1%
    (rounding, e.g. "about 18,000"); years must match exactly (1% of 2022 is about 20 years).
    Numbers below `min_value` are ignored (counts like "two charts", list numbering)."""
    known = _numbers(sources)
    known_years = {v for t, v in known if _is_year(t, v)}
    known_values = [v for _, v in known]
    bad = []
    for text, v in _numbers(reply):
        if v < min_value:
            continue
        if _is_year(text, v):
            if v not in known_years:
                bad.append(text)
        elif not any(abs(v - k) <= tolerance * max(abs(k), 1) for k in known_values):
            bad.append(text)
    return sorted(set(bad))


def write_reply(message: str, plan: dict, results: dict, dataset_dir: Path,
                llm_cfg: LLMConfig | None, model=None) -> dict:
    """Write the chat reply. `results`: whatever the turn produced (handoffs, evaluation, errors)."""
    llm, start = _model(llm_cfg, model), time.time()
    plan_view = {k: plan.get(k) for k in ("action", "analyst_brief", "designer_brief", "note")}
    content = "\n\n".join([
        "Mode: **Reply**",
        f"## User message\n{message}",
        "## Plan\n```json\n" + json.dumps(plan_view, indent=2) + "\n```",
        "## Results\n```json\n" + json.dumps(results, indent=2, ensure_ascii=False) + "\n```",
    ])
    sources = message + "\n" + json.dumps(plan_view) + "\n" + json.dumps(results, ensure_ascii=False)
    messages, replies = [_system(dataset_dir), HumanMessage(content)], []
    text, bad, error = "", [], None
    for _ in range(2):
        try:
            reply = llm.invoke(messages)
        except Exception as e:
            error = f"{type(e).__name__}: {str(e)[:300]}"
            break
        replies.append(reply)
        text = text_of(reply).strip()
        bad = unsupported_numbers(text, sources)
        if not bad:
            break
        messages += [reply, HumanMessage(
            "These numbers in your reply do not appear in the results: " + ", ".join(bad)
            + ". Rewrite the reply using only numbers from the results.")]
    if error and not text:
        text = "The language model could not be reached, so no answer could be written."
    return {"text": text, "unsupported_numbers": bad, "error": error,
            "stats": {**_usage(replies), "seconds": round(time.time() - start, 1)}}
