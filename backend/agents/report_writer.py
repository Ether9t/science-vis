"""
The Report Writer (LLM and AI Agent for Scientific Discovery): turns the plan and every analysis's results into the report
text. One LLM call, one prompt (instruction/report_writer.md). It returns JSON sections; code
(report_tools.build_html) lays them out with the figures and a code-written appendix.

    out = write_report(question, plan, analyses, dataset_dir, llm_cfg)
    out["report"]   # {"title", "summary", "data", "methods", "findings": [...], "discussion", "limitations"}

`analyses` is what reproduce.py collects per analysis (see results_for_writer).

Plain-code checks (one retry with the problems as feedback):
  - all sections present; exactly one findings entry per analysis, same ids;
  - every number in the text appears in the inputs (same check as the Planner's reply),
    so the report cannot invent or recompute figures.
Whatever still fails after the retry is returned in "problems" / "unsupported_numbers" and
shown in the report's appendix, not hidden.
"""

import json
import re
import time
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from agents.agent_loop import parse_handoff, text_of
from agents.prompt_loader import catalog_summary, load_prompt
from llm import LLMConfig, get_chat_model

SECTIONS = ("title", "summary", "data", "methods", "findings", "discussion", "limitations")

# --- number check -------------------------------------------------------------------------
NUM = r"(?<![\w.])[-−]?\d[\d,]*(?:\.\d+)?"
NUMBER = re.compile(rf"({NUM})(\s*%)?(?:\s*(million|thousand|billion)\b)?", re.I)
SCALE = {"thousand": 1e3, "million": 1e6, "billion": 1e9}
# A value stored under a name like percentage_of_total / share / fraction counts as a percentage.
PCT_FIELD = re.compile(rf"\w*(?:percent|pct|share|proportion|fraction|ratio)\w*[\\\"']*\s*[:=]\s*"
                       rf"(?:number,\s*)?({NUM})(?:\s*to\s*({NUM}))?", re.I)


def _value(text: str) -> float:
    return abs(float(text.rstrip(",").replace(",", "").replace("−", "-")))


def _matches(raw: str, v: float, known: list[float], tolerance: float) -> bool:
    """Within 1%, or equal after rounding to the decimals shown (-0.0006 for -0.000588)."""
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    half_step = 0.5 * 10 ** -decimals if decimals else 0
    return any(abs(v - k) <= max(tolerance * k, half_step) for k in known)


def unsupported_numbers(text: str, sources: str, tolerance: float = 0.01) -> list[str]:
    """Numbers in the report text that are not in the sources.
    - Every decimal and every percentage is checked, however small; only whole numbers
      below 10 without % are skipped ("6 groups", "Figure 2").
    - A percentage must match a source value written with %, or a value stored in a
      percentage/share/fraction field (fractions also count x100). So "51%" is not
      supported by "teams of 51+".
    - Years (1900-2100) must match exactly; other values may differ by 1% (rounding)."""
    plain, pcts = [], []
    for m in NUMBER.finditer(sources):
        (pcts if m.group(2) else plain).append(_value(m.group(1)))
    for m in PCT_FIELD.finditer(sources):
        for g in (m.group(1), m.group(2)):
            if g:
                v = _value(g)
                pcts += [v, v * 100] if v <= 1 else [v]
    plain_set = set(plain)
    bad = []
    for m in NUMBER.finditer(text):
        raw, is_pct = m.group(1).rstrip(","), bool(m.group(2))
        v = _value(raw)
        if m.group(3) and not is_pct:  # "6.16 million": compare the full value, within rounding
            v *= SCALE[m.group(3).lower()]
            known = plain + pcts
            step = 0.5 * 10 ** -(len(raw.split(".")[1]) if "." in raw else 0) * SCALE[m.group(3).lower()]
            if not any(abs(v - k) <= max(tolerance * k, step) for k in known):
                bad.append(f"{raw} {m.group(3)}")
            continue
        if not is_pct and "." not in raw and v < 10:
            continue
        if not is_pct and "." not in raw and 1900 <= v <= 2100:
            if v not in plain_set:
                bad.append(raw)
            continue
        known = pcts if is_pct else plain + pcts
        if not _matches(raw, v, known, tolerance):
            bad.append(raw + ("%" if is_pct else ""))
    return sorted(set(bad))


def _usage(replies) -> dict:
    u = [r.usage_metadata or {} for r in replies]
    return {"llm_calls": len(replies), "tokens_in": sum(x.get("input_tokens", 0) for x in u),
            "tokens_out": sum(x.get("output_tokens", 0) for x in u)}


def check_report(report, ids: list[str]) -> list[str]:
    if not isinstance(report, dict):
        return ["Reply with exactly one ```json block as described in the instructions."]
    problems = [f"Section '{s}' is missing or empty." for s in SECTIONS if not report.get(s)]
    findings = report.get("findings")
    if isinstance(findings, list):
        got = [f.get("id") if isinstance(f, dict) else None for f in findings]
        if got != ids:
            problems.append(f"'findings' must have one entry per analysis, in this order: "
                            f"{', '.join(ids)}. You gave: {', '.join(map(str, got))}.")
        for f in findings:
            if isinstance(f, dict) and not str(f.get("text") or "").strip():
                problems.append(f"Finding {f.get('id')} has no text.")
    elif findings is not None:
        problems.append("'findings' must be a list.")
    return problems


def _report_text(report: dict) -> str:
    """All prose in the report, for the number check (title and ids excluded)."""
    parts = [str(report.get(k) or "") for k in ("summary", "data", "methods", "discussion")]
    lim = report.get("limitations")
    parts += [str(x) for x in lim] if isinstance(lim, list) else [str(lim or "")]
    for f in report.get("findings") or []:
        if isinstance(f, dict):
            parts += [str(f.get("heading") or ""), str(f.get("text") or ""), str(f.get("caption") or "")]
    return "\n".join(parts)


def write_report(question: str, plan: dict, analyses: list[dict], dataset_dir: Path,
                 llm_cfg: LLMConfig | None, model=None) -> dict:
    if model is None and llm_cfg is None:
        raise ValueError("No LLM configured: pass llm_cfg (with an API key), or a model for testing.")
    llm, start = model or get_chat_model(llm_cfg, max_tokens=8000), time.time()
    catalog = catalog_summary(Path(dataset_dir) / "catalog.json")
    plan_view = {k: plan.get(k) for k in ("title", "approach", "not_answerable")}
    content = "\n\n".join([
        f"## Research question\n{question}",
        "## Plan\n```json\n" + json.dumps(plan_view, indent=2, ensure_ascii=False) + "\n```",
        "## Analyses\n```json\n" + json.dumps(analyses, indent=2, ensure_ascii=False) + "\n```",
    ])
    # Numbers may come from anything the writer was given, including the dataset catalog.
    sources = "\n".join([question, catalog, content])
    ids = [a["id"] for a in analyses]
    messages = [SystemMessage(load_prompt("report_writer", catalog=catalog)), HumanMessage(content)]
    replies, report, problems, bad, error = [], None, [], [], None
    for _ in range(2):
        try:
            reply = llm.invoke(messages)
        except Exception as e:
            error = f"{type(e).__name__}: {str(e)[:300]}"
            break
        replies.append(reply)
        report = parse_handoff(text_of(reply))
        problems = check_report(report, ids)
        bad = unsupported_numbers(_report_text(report), sources) if isinstance(report, dict) else []
        if not problems and not bad:
            break
        feedback = list(problems)
        if bad:
            feedback.append("These numbers do not appear in the results you were given: "
                            + ", ".join(bad) + ". Use only numbers from the results.")
        messages += [reply, HumanMessage("Your report has problems. Fix them and reply with the "
                                         "JSON block again:\n" + "\n".join(f"- {p}" for p in feedback))]
    return {"report": report if isinstance(report, dict) else None,
            "ok": report is not None and not problems and not error,
            "problems": problems, "unsupported_numbers": bad, "error": error,
            "stats": {**_usage(replies), "seconds": round(time.time() - start, 1)}}
