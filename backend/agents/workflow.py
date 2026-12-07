"""
The workflow: plain-code routing that connects the four agents for one chat turn (LangGraph).

    turn = run_turn(message, history, previous, dataset_dir, llm_cfg, turn_dir)
    turn["reply"]      # text for the chat
    turn["vis"]        # {"code", "data"} for the chart panel, or None (keep the current chart)
    turn["previous"]   # what the next turn's follow-ups build on
    turn["events"]     # one entry per step (agent, status, summary, seconds, tokens)

stream_turn(...) is the same turn as a generator, yielding each step and the first chart as soon
as they are ready, so a UI can show them before the reply is written.

Routing (no LLM decides it):

    plan ─┬─ new_analysis / revise_analysis ─> analyze ─> design ─> evaluate ─┐
          ├─ revise_chart ───────────────────────────────> design ─> evaluate ─┤
          └─ answer_from_previous / clarify / out_of_scope / error ───────────┤
                                                                              v
                                                                            reply
    evaluate ─ MUST issues and rounds left ─> back to analyze (if the Data Analyst owns an
               issue) or design, with the issues added to the brief.  Max MAX_ROUNDS.
    After the last review, the version with the fewest must-fix issues is delivered.
    analyze / design report "failed" ─> reply (the user is told why).

The agents are passed in (Agents), so tests can replace them with stubs.
"""

import json
import math
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from agents.data_analyst import run_data_analyst
from agents.evaluator import run_evaluator
from agents.planner import make_plan, write_reply
from agents.vis_designer import run_vis_designer

MAX_ROUNDS = 2  # revision rounds after the first review
ANALYSIS_ACTIONS = {"new_analysis", "revise_analysis"}
NO_AGENT_ACTIONS = {"clarify", "out_of_scope", "error"}  # reply = the plan's note, no LLM call


@dataclass
class Agents:
    """The functions the workflow calls. Defaults are the real agents."""
    plan: Callable = make_plan
    reply: Callable = write_reply
    analyst: Callable = run_data_analyst
    designer: Callable = run_vis_designer
    evaluator: Callable = run_evaluator


class TurnState(TypedDict, total=False):
    message: str
    history: list
    previous: dict | None
    plan: dict
    analyst_brief: str
    designer_brief: str
    analyst: dict | None      # {"handoff", "dir"}
    vis: dict | None          # {"handoff", "dir"}
    evaluation: dict | None
    round: int                # reviews done so far
    feedback: dict            # owner -> list of issue texts, for the next revision
    reviews: list             # every reviewed version: {musts, vis, analyst, evaluation}
    start_code: str | None    # revise_chart: the previous chart, for the designer to change
    reply: str
    reply_info: dict          # the Planner's reply stats and number check
    events: list


def _event(state, agent, status, summary, stats=None, issues=None):
    stats = stats or {}
    event = {"agent": agent, "status": status, "summary": summary,
             "seconds": stats.get("seconds"),
             "tokens": (stats.get("tokens_in") or 0) + (stats.get("tokens_out") or 0)}
    if issues:   # the Evaluator's review, listed under the step in the chat
        event["issues"] = [{k: i.get(k, "") for k in ("severity", "rule", "owner", "problem", "fix")}
                           for i in issues]
    return state.get("events", []) + [event]


def _revision_section(issues: list[str], previous_code: str | None = None) -> str:
    """Text appended to a brief when work is sent back (or a chart is revised on request)."""
    parts = ["\n\n## Revision"]
    if issues:
        parts.append("A review of the previous version found these problems. Fix all of them:\n"
                     + "\n".join(f"- {i}" for i in issues))
    if previous_code:
        parts.append("The previous chart code, to change rather than start over:\n"
                     f"```js\n{previous_code}\n```")
    return "\n\n".join(parts)


def build_workflow(agents: Agents, dataset_dir: Path, llm_cfg, turn_dir: Path):
    turn_dir = Path(turn_dir)

    # --- nodes ------------------------------------------------------------------------
    def plan(state: TurnState) -> dict:
        p = agents.plan(state["message"], state.get("history", []), state.get("previous"),
                        dataset_dir, llm_cfg)
        prev = state.get("previous") or {}
        update = {"plan": p, "round": 0, "feedback": {},
                  "events": _event(state, "planner", p["action"], p.get("note") or "", p.get("stats"))}
        if p["action"] in ANALYSIS_ACTIONS:
            update.update(analyst_brief=p["analyst_brief"], designer_brief=p["designer_brief"])
        elif p["action"] == "revise_chart":
            code_file = Path(prev["vis_dir"]) / "chart.js" if prev.get("vis_dir") else None
            if not (prev.get("analyst_dir") and code_file and code_file.exists()):
                # Nothing to revise (e.g. the last chart failed): ask instead of crashing.
                update["plan"] = {**p, "action": "clarify",
                                  "note": "There is no chart yet to change. What would you like to see?"}
                return update
            # Reuse the previous data; the designer gets the previous chart to change.
            update.update(designer_brief=p["designer_brief"],
                          analyst_brief=prev.get("analyst_brief") or "",
                          start_code=code_file.read_text(encoding="utf-8"),
                          analyst={"handoff": prev.get("analyst_handoff"), "dir": prev.get("analyst_dir")})
        return update

    def analyze(state: TurnState) -> dict:
        n = state.get("round", 0)
        brief = state["analyst_brief"]
        if state.get("feedback", {}).get("data_analyst"):
            brief += _revision_section(state["feedback"]["data_analyst"])
        run_dir = turn_dir / f"analyst_r{n}"
        res = agents.analyst(brief, llm_cfg, dataset_dir, run_dir)
        h = res["handoff"]
        return {"analyst": {"handoff": h, "dir": str(run_dir)},
                "events": _event(state, "data_analyst", h.get("status"),
                                 "; ".join(h.get("key_findings", [])[:2]) or
                                 "; ".join(h.get("caveats", [])[:1]), res.get("stats"))}

    def design(state: TurnState) -> dict:
        n = state.get("round", 0)
        brief = state["designer_brief"]
        fb = state.get("feedback", {}).get("vis_designer")
        prev_vis = state.get("vis")
        code = state.get("start_code")  # revise_chart, first round
        if prev_vis and (Path(prev_vis["dir"]) / "chart.js").exists():
            # A later round: start from this turn's last chart. If only the data changed
            # (analyst revision), the old chart is still a useful start.
            code = (Path(prev_vis["dir"]) / "chart.js").read_text(encoding="utf-8")
        if fb or code:
            brief += _revision_section(fb or [], code)
        run_dir = turn_dir / f"designer_r{n}"
        a = state["analyst"]
        res = agents.designer(brief, a["handoff"], Path(a["dir"]), llm_cfg, run_dir)
        h = res["handoff"]
        return {"vis": {"handoff": h, "dir": str(run_dir)},
                "events": _event(state, "vis_designer", h.get("status"),
                                 h.get("technique") or "; ".join(h.get("caveats", [])[:1]),
                                 res.get("stats"))}

    def evaluate(state: TurnState) -> dict:
        n = state.get("round", 0)
        v, a = state["vis"], state["analyst"]
        vh = v["handoff"]
        res = agents.evaluator(state["designer_brief"], a["handoff"], vh,
                               (Path(v["dir"]) / "chart.js").read_text(encoding="utf-8"),
                               Path(v["dir"]) / vh["data_file"], dataset_dir, llm_cfg,
                               turn_dir / f"evaluator_r{n}")
        feedback = {}
        for it in res.get("issues", []):
            if it["severity"] == "MUST":
                feedback.setdefault(it["owner"], []).append(f"{it['problem']} Fix: {it['fix']}")
        musts = sum(len(x) for x in feedback.values())
        shoulds = sum(1 for it in res.get("issues", []) if it["severity"] == "SHOULD")
        summary = f"{res['verdict']}: {musts} must-fix, {shoulds} should-fix" + (
            f", sent back to {', '.join(res['send_back_to'])}" if res["verdict"] == "revise"
            and n < MAX_ROUNDS else "")
        return {"evaluation": res, "feedback": feedback, "round": n + 1,
                "reviews": state.get("reviews", []) + [
                    {"musts": musts, "vis": v, "analyst": a, "evaluation": res}],
                "events": _event(state, "evaluator", res["verdict"], summary, res.get("stats"),
                                 res.get("issues"))}

    def pick_best(state: TurnState) -> dict:
        """After the last review, deliver the version with the fewest must-fix issues (the latest
        among equals), not simply the last one: a revision can make a chart worse."""
        history = state.get("reviews", [])
        best = min(range(len(history)), key=lambda i: (history[i]["musts"], -i))
        if best == len(history) - 1:
            return {}
        h = history[best]
        return {"vis": h["vis"], "analyst": h["analyst"], "evaluation": h["evaluation"],
                "events": _event(state, "evaluator", "kept",
                                 f"delivering version {best + 1} of {len(history)}: it had the "
                                 f"fewest must-fix issues ({h['musts']})")}

    def reply(state: TurnState) -> dict:
        p = state["plan"]
        if p["action"] in NO_AGENT_ACTIONS:
            return {"reply": p.get("note") or "",
                    "events": _event(state, "planner", "reply", "answered from the plan")}
        results = _results_for_reply(state)
        r = agents.reply(state["message"], p, results, dataset_dir, llm_cfg)
        return {"reply": r["text"],
                "reply_info": {k: r.get(k) for k in ("unsupported_numbers", "error", "stats")},
                "events": _event(state, "planner", "reply",
                                 "unsupported numbers: " + ", ".join(r["unsupported_numbers"])
                                 if r.get("unsupported_numbers") else "reply written",
                                 r.get("stats"))}

    # --- routing (plain code) ---------------------------------------------------------
    def after_plan(state):
        action = state["plan"]["action"]
        if action in ANALYSIS_ACTIONS:
            return "analyze"
        if action == "revise_chart":
            return "design"
        return "reply"

    def after_analyze(state):
        return "reply" if state["analyst"]["handoff"].get("status") == "failed" else "design"

    def after_design(state):
        return "reply" if state["vis"]["handoff"].get("status") == "failed" else "evaluate"

    def after_evaluate(state):
        ev = state["evaluation"]
        if ev["verdict"] != "revise" or state["round"] > MAX_ROUNDS:
            return "pick_best"
        return "analyze" if "data_analyst" in state["feedback"] else "design"

    g = StateGraph(TurnState)
    for name, fn in [("plan", plan), ("analyze", analyze), ("design", design),
                     ("evaluate", evaluate), ("pick_best", pick_best), ("reply", reply)]:
        g.add_node(name, fn)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", after_plan, ["analyze", "design", "reply"])
    g.add_conditional_edges("analyze", after_analyze, ["design", "reply"])
    g.add_conditional_edges("design", after_design, ["evaluate", "reply"])
    g.add_conditional_edges("evaluate", after_evaluate, ["analyze", "design", "pick_best"])
    g.add_edge("pick_best", "reply")
    g.add_edge("reply", END)
    return g.compile()


def _results_for_reply(state: TurnState) -> dict:
    """What the Planner sees in Reply mode: the handoffs and the review, without file paths."""
    p, prev = state["plan"], state.get("previous") or {}
    if p["action"] == "answer_from_previous":
        return {"previous_analyst_handoff": prev.get("analyst_handoff"),
                "previous_vis_handoff": prev.get("vis_handoff")}
    ev = state.get("evaluation")
    return {
        "analyst_handoff": (state.get("analyst") or {}).get("handoff"),
        "vis_handoff": (state.get("vis") or {}).get("handoff"),
        "evaluation": None if not ev else {
            "verdict": ev["verdict"],
            "remaining_issues": [{k: it[k] for k in ("severity", "owner", "problem")}
                                 for it in ev.get("issues", [])]},
        "review_rounds": state.get("round", 0),
        "revisions_exhausted": bool(ev and ev["verdict"] == "revise"),
    }


def json_safe(obj):
    """The same data with NaN and Infinity replaced by None. They are valid in Python but not in
    JSON, so a browser cannot read a response that contains them."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [json_safe(v) for v in obj]
    return obj


def _load_vis(v: dict | None) -> dict | None:
    """The chart a Visualization Designer run delivered, as {"code", "data"}; None if it failed."""
    if not v or v["handoff"].get("status") == "failed" or not (Path(v["dir"]) / "chart.js").exists():
        return None
    return {"code": (Path(v["dir"]) / "chart.js").read_text(encoding="utf-8"),
            "data": json_safe(json.loads((Path(v["dir"]) / v["handoff"]["data_file"]).read_text(encoding="utf-8")))}


def stream_turn(message: str, history: list, previous: dict | None, dataset_dir: Path, llm_cfg,
                turn_dir: Path, agents: Agents | None = None):
    """Run one chat turn and report progress as it happens. Yields (kind, payload):
        ("step", event)   an agent finished a step (the plan, the data, a review, ...)
        ("chart", vis)    a chart is ready ({"code", "data"}); it may still be revised
        ("done", out)     the turn is over: reply, final chart (or None), action, events, and
                          `previous`, the state the next turn builds on
    Files saved in turn_dir: see _save_turn."""
    turn_dir = Path(turn_dir)
    turn_dir.mkdir(parents=True, exist_ok=True)
    start = time.time()
    wf = build_workflow(agents or Agents(), Path(dataset_dir), llm_cfg, turn_dir)
    seen, shown_dir, s = 0, None, {}
    try:
        # Each pass through the loop is a few graph steps; the limit bounds the whole turn.
        for s in wf.stream({"message": message, "history": history or [], "previous": previous,
                            "events": []}, config={"recursion_limit": 30}, stream_mode="values"):
            events = s.get("events", [])
            for e in events[seen:]:
                yield "step", e
            seen = len(events)
            v = s.get("vis")
            if v and v["dir"] != shown_dir and _load_vis(v):
                shown_dir = v["dir"]
                yield "chart", _load_vis(v)
    except Exception as e:  # an agent crashed (network, key expired mid-turn, bug)
        out = {"reply": f"Something went wrong while answering ({type(e).__name__}: {str(e)[:300]}). "
                        "Please try again.",
               "vis": None, "action": "error", "previous": previous,
               "events": s.get("events", []) + [{"agent": "workflow", "status": "error",
                                                 "summary": repr(e)[:500], "seconds": None, "tokens": 0}],
               "seconds": round(time.time() - start, 1)}
        _save_turn(turn_dir, message, {"plan": s.get("plan") or {}}, out)
        yield "done", out
        return

    vis, new_previous = _load_vis(s.get("vis")), previous
    if vis:
        v, a = s["vis"], s.get("analyst") or {}
        new_previous = {"analyst_brief": s.get("analyst_brief") or (previous or {}).get("analyst_brief"),
                        "designer_brief": s.get("designer_brief"),
                        "analyst_handoff": a.get("handoff"), "analyst_dir": a.get("dir"),
                        "vis_handoff": v["handoff"], "vis_dir": v["dir"]}
    out = {"reply": s.get("reply", ""), "vis": vis, "action": s["plan"]["action"],
           "previous": new_previous, "events": s.get("events", []),
           "seconds": round(time.time() - start, 1)}
    _save_turn(turn_dir, message, s, out)
    yield "done", out


def run_turn(*args, **kwargs) -> dict:
    """Run one chat turn and return the final result (see stream_turn), without progress."""
    for kind, payload in stream_turn(*args, **kwargs):
        if kind == "done":
            return payload


def _save_turn(turn_dir: Path, message: str, s: dict, out: dict):
    """Write the turn's own files next to the agents' run folders (analyst_r0/, designer_r0/, ...):
        turn.json    question, reply, action, steps, totals, review
        plan.json    the Planner's plan (action, briefs, note, tokens)
        reply.json   the Planner's reply (text, number check, tokens)
        final/       the chart the user saw: chart.js, chart.png, preview.html, its data file
    """
    def dump(name, obj):
        (turn_dir / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False, default=str),
                                     encoding="utf-8")

    dump("turn.json", {"message": message, "reply": out["reply"], "action": out["action"],
                       "seconds": out["seconds"],
                       "tokens": sum(e.get("tokens") or 0 for e in out["events"]),
                       "events": out["events"], "evaluation": s.get("evaluation"),
                       "has_chart": out["vis"] is not None})
    dump("plan.json", s["plan"])
    if s.get("reply_info"):
        dump("reply.json", {"text": out["reply"], **s["reply_info"]})
    v = s.get("vis")
    if out["vis"] and v:
        final = turn_dir / "final"
        final.mkdir(exist_ok=True)
        for name in ("chart.js", "chart.png", "preview.html", "final_check.json",
                     v["handoff"]["data_file"]):
            if (Path(v["dir"]) / name).exists():
                shutil.copy(Path(v["dir"]) / name, final / name)
