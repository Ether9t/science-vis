"""
The Evaluator: reviews a finished chart (screenshot + render report + both handoffs) against
the visualization standards and the evidence, and lists issues with an owner and a fix.

    result = run_evaluator(brief, analyst_handoff, vis_handoff, chart_code, data_file,
                           dataset_dir, llm_cfg, run_dir)
    result["verdict"]   # "pass" or "revise" (decided in code: any MUST issue -> revise)
    result["issues"]    # [{rule, severity, owner, problem, fix}, ...]
    result["send_back_to"]  # owners of the MUST issues, e.g. ["vis_designer"]

One LLM call, no tools. Before the call, the harness re-runs render_check (no LLM) so the
review always uses the current checks and a fresh screenshot.
Saved in run_dir: eval_chart.png, evaluation.json.
"""

import base64
import json
import re
import time
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage

from agents import vis_tools
from agents.agent_loop import parse_handoff, text_of
from agents.prompt_loader import load_prompt
from llm import LLMConfig, get_chat_model

OWNERS = ("vis_designer", "data_analyst")
SEVERITIES = ("MUST", "SHOULD")


def dataset_notes(dataset_dir: Path) -> str:
    """What the Evaluator may treat as known about the dataset: its description and date."""
    dataset_dir = Path(dataset_dir)
    parts = []
    catalog = dataset_dir / "catalog.json"
    if catalog.exists():
        date = json.loads(catalog.read_text(encoding="utf-8"))["generated_at"][:10]
        parts.append(f"- The data is current as of {date}. Years that ended before this date "
                     f"are complete unless the data shows otherwise.")
    description = dataset_dir / "description.md"
    if description.exists():
        parts.append(description.read_text(encoding="utf-8").strip())
    return "\n".join(parts) or "(no dataset notes available)"


def clean_issues(raw) -> tuple[list[dict], list[str]]:
    """Keep well-formed issues; normalize severity and owner. Returns (issues, warnings)."""
    issues, warnings = [], []
    for i, it in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(it, dict):
            warnings.append(f"issue {i + 1} is not an object; dropped")
            continue
        sev = str(it.get("severity", "")).upper()
        owner = str(it.get("owner", "")).lower()
        if sev not in SEVERITIES:
            warnings.append(f"issue {i + 1}: severity '{it.get('severity')}' -> SHOULD")
            sev = "SHOULD"
        if owner not in OWNERS:
            # Near-misses like "analyst" or "Data Analyst" -> data_analyst; anything else -> designer.
            fixed = "data_analyst" if ("data" in owner or "analyst" in owner) else "vis_designer"
            warnings.append(f"issue {i + 1}: owner '{it.get('owner')}' -> {fixed}")
            owner = fixed
        issues.append({"rule": str(it.get("rule", "")), "severity": sev, "owner": owner,
                       "problem": str(it.get("problem", "")), "fix": str(it.get("fix", ""))})
    return issues, warnings


# Channels that are not separate data encodings: text, and guides that repeat a position
# channel ("x axis" vs "x position" would otherwise look like a double encoding).
NON_DATA_CHANNELS = ("tooltip", "label", "text", "title", "annotation", "tick", "legend")
# Visual variables that can show a data field. A channel that fits none of them (a line's stroke,
# an area's fill) is not an encoding. All position-like channels count as ONE: a bar's height
# is its y position, and an axis only repeats it.
CHANNEL_GROUPS = (("position", r"[xy]|position|length|height|offset|angle|axis"),
                  ("color", r"colou?r|hue|saturation|lightness|palette|gradient|shade"),
                  ("size", r"size|radius|diameter"),
                  ("opacity", r"opacity|alpha|transparen"),
                  ("width", r"width|thickness"))


def channel_group(channel: str) -> str | None:
    c = channel.lower()
    if any(w in c for w in NON_DATA_CHANNELS):
        return None
    return next((name for name, pattern in CHANNEL_GROUPS if re.search(pattern, c)), None)


def data_fields(data_file: Path) -> set[str]:
    """Field names in a JSON data file: top-level keys and keys of objects in its lists."""
    try:
        data = json.loads(Path(data_file).read_text(encoding="utf-8"))
    except Exception:
        return set()
    fields = set()
    for value in (data.values() if isinstance(data, dict) else [data]):
        if isinstance(value, list):
            for item in value[:200]:
                if isinstance(item, dict):
                    fields.update(item.keys())
    if isinstance(data, dict):
        fields.update(k for k, v in data.items() if not isinstance(v, (list, dict)))
    return {f for f in fields if isinstance(f, str)}


def field_of(answer: str, fields: set[str]) -> str | None:
    """The data field an encoding answer refers to: the one field name that appears in it as a
    whole word (e.g. "ordinal rank (by n)" -> "n"). None if no field or several appear."""
    found = {f for f in fields if re.search(rf"(?<![\w-]){re.escape(f.lower())}(?![\w-])", answer.lower())}
    return found.pop() if len(found) == 1 else None


def checks_to_issues(checks, render_warnings: list[str],
                     fields: set[str] = frozenset()) -> tuple[list[dict], list[str]]:
    """Turn the Evaluator's answers to the fixed checks into issues, by plain rules.
    The LLM answers narrow questions; code decides what counts as a problem."""
    if not isinstance(checks, dict):
        return [], ["The reply has no 'checks' object; only free-form issues were used."]
    issues, notes = [], []

    def add(rule, owner, problem, fix):
        issues.append({"rule": rule, "severity": "MUST", "owner": owner, "problem": problem,
                       "fix": fix, "source": "check"})

    # 1. Unsupported text on the chart: the user would read it as fact.
    for c in checks.get("claims") or []:
        if isinstance(c, dict) and c.get("supported") is False:
            owner = "data_analyst" if c.get("from_analyst") else "vis_designer"
            add("2. Integrity", owner,
                f"Unsupported claim on the chart ({c.get('where', '?')}): \"{c.get('text', '')}\". "
                f"{c.get('evidence', '')}".strip(),
                "Remove the claim or state only what the data shows."
                + (" Correct the caveat in the analysis handoff." if owner == "data_analyst" else ""))

    # 2. Double encoding: two channels showing the same data field, compared in code. Each
    # answer is matched to the data file's real field names, so wording differences
    # ("size", "size (number of collaborators)") do not matter.
    by_field = {}
    for e in checks.get("encodings") or []:
        if not isinstance(e, dict):
            continue
        channel = str(e.get("channel", "")).strip()
        answer = str(e.get("field", "")).strip().strip("`'\"")
        field = field_of(answer, fields) if fields else answer.lower()
        group = channel_group(channel)
        if field and group:
            by_field.setdefault(field, {}).setdefault(group, channel)
    for field, groups in by_field.items():
        if len(groups) >= 2:
            add("2. Integrity", "vis_designer",
                f"Double encoding: {', '.join(groups.values())} all show the same field `{field}`.",
                "Keep the strongest channel for this field and remove the others (or use them "
                "for a different variable).")

    # 3-4. Visual answers from the screenshot.
    merge, cut = checks.get("marks_merge") or {}, checks.get("cut_off") or {}
    if isinstance(merge, dict) and merge.get("answer") is True:
        add("6. Dense data", "vis_designer",
            f"Marks merge into a solid area where individual marks cannot be told apart: "
            f"{merge.get('where', '')}",
            "Reduce overlap: thin, fade or filter the weaker marks, aggregate, or change the layout.")
    if isinstance(cut, dict) and cut.get("answer") is True:
        add("4. Layout and readability", "vis_designer",
            f"Marks or labels are cut off at an edge: {cut.get('where', '')}",
            "Keep every mark and label inside the plotting area (margins, scales or layout bounds).")

    # 5. Render warnings the Evaluator saw in the screenshot.
    for w in checks.get("warnings_confirmed") or []:
        if isinstance(w, dict) and w.get("visible") is True:
            said = str(w.get("warning", ""))
            full = next((rw for rw in render_warnings if said and said[:30].lower() in rw.lower()), said)
            add("Render check (confirmed)", "vis_designer", full, "Fix the problem the warning describes.")

    # 6. Fit.
    if checks.get("answers_brief") is False:
        add("1. Fit", "vis_designer", "The chart does not answer the brief.",
            "Re-read the brief and show the thing it asks about.")
    if not checks.get("claims"):
        notes.append("No claims listed (fine only if the chart has no title, subtitle or notes).")
    if not checks.get("encodings"):
        notes.append("No encodings listed; double encoding could not be checked.")
    return issues, notes


def run_evaluator(brief: str, analyst_handoff: dict, vis_handoff: dict, chart_code: str,
                  data_file: Path, dataset_dir: Path, llm_cfg: LLMConfig | None, run_dir: Path,
                  model=None, prompt: str = "evaluator", hover: bool = True) -> dict:
    """Review one chart. `model` can replace the real LLM (for testing). `prompt` and `hover`
    select the kind of review: see run_figure_evaluator."""
    if model is None and llm_cfg is None:
        raise ValueError("No LLM configured: pass llm_cfg (with an API key), or a model for testing.")
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    start = time.time()

    vis_tools.check_setup()  # a missing browser must not be reported as a chart problem

    # Fresh render report and screenshot (plain code, no LLM).
    shot = run_dir / "eval_chart.png"
    render = vis_tools.render_check(chart_code, Path(data_file), screenshot=shot, hover=hover)
    report = vis_tools.report_text(render, include_text=False)
    # Problems found by code are MUST issues by definition; the LLM does not re-judge them.
    code_issues = [{"rule": "Render check", "severity": "MUST", "owner": "vis_designer",
                    "problem": p, "fix": "Fix this so render_check passes.", "source": "code"}
                   for p in render.get("problems", [])]
    if render.get("fatal"):  # unreadable data file (setup errors raise instead)
        code_issues.append({"rule": "Render check", "severity": "MUST", "owner": "data_analyst",
                            "problem": render["fatal"], "fix": "Provide a valid JSON data file.",
                            "source": "code"})

    prompt = load_prompt(prompt, dataset_notes=dataset_notes(dataset_dir))
    text = "\n\n".join([
        f"## Brief\n{brief}",
        "## Data Analyst handoff\n```json\n" + json.dumps(analyst_handoff, indent=2) + "\n```",
        "## Visualization Designer handoff\n```json\n" + json.dumps(vis_handoff, indent=2) + "\n```",
        f"## Render report\n{report}",
        "## Data file\n" + vis_tools.summarize_data(Path(data_file)),
        "## Screenshot\nThe image below is the chart at its main size.",
    ])
    content = [{"type": "text", "text": text}]
    if shot.exists():
        content.append({"type": "image", "mime_type": "image/png",
                        "base64": base64.b64encode(shot.read_bytes()).decode()})

    model = model or get_chat_model(llm_cfg, max_tokens=6000)  # the checks JSON can be long
    messages = [SystemMessage(prompt), HumanMessage(content=content)]
    replies, parsed, error = [], None, None
    for _ in range(2):  # one retry if the reply has no valid JSON block
        try:
            reply = model.invoke(messages)
        except Exception as e:  # API error
            error = f"{type(e).__name__}: {str(e)[:500]}"
            break
        replies.append(reply)
        parsed = parse_handoff(text_of(reply))
        if parsed is not None:
            break
        messages += [reply, HumanMessage("Reply with only the JSON block described in your "
                                         "instructions.")]

    llm_issues, warnings = clean_issues((parsed or {}).get("issues"))
    for it in llm_issues:
        it["source"] = "llm"
    checks = (parsed or {}).get("checks")
    check_issues, check_notes = (checks_to_issues(checks, render.get("warnings", []),
                                                  data_fields(Path(data_file)))
                                 if parsed is not None else ([], []))
    warnings += check_notes
    # Order: problems found by code, then by the fixed checks, then the LLM's other issues.
    issues = code_issues + check_issues + llm_issues
    if parsed is None:
        verdict = "error"  # no usable review: the caller decides (e.g. deliver with a caveat)
        warnings.append(error or "The Evaluator did not return a valid JSON block.")
    else:
        verdict = "revise" if any(i["severity"] == "MUST" for i in issues) else "pass"
    if parsed is None and code_issues:
        verdict = "revise"  # code found problems even though the LLM review failed
    send_back_to = sorted({i["owner"] for i in issues if i["severity"] == "MUST"})

    usage = [r.usage_metadata or {} for r in replies]
    stats = {"seconds": round(time.time() - start, 1), "llm_calls": len(replies),
             "tokens_in": sum(u.get("input_tokens", 0) for u in usage),
             "tokens_out": sum(u.get("output_tokens", 0) for u in usage), "error": error}
    result = {"verdict": verdict, "send_back_to": send_back_to,
              "summary": (parsed or {}).get("summary"),
              "answers_brief": (checks or {}).get("answers_brief") if isinstance(checks, dict) else None,
              "checks": checks,
              "issues": issues, "warnings": warnings, "render_report": report, "stats": stats}
    (run_dir / "evaluation.json").write_text(json.dumps(result, indent=2, ensure_ascii=False),
                                             encoding="utf-8")
    return result


def run_figure_evaluator(*args, **kwargs) -> dict:
    """The Evaluator for figures that go into a printed report (LLM and AI Agent for Scientific Discovery). Same checks, issues
    and verdict, but the standards (instruction/evaluator_report.md) have no hover or
    interaction rules, and render_check does not test hover. Same arguments as run_evaluator."""
    return run_evaluator(*args, prompt="evaluator_report", hover=False, **kwargs)
