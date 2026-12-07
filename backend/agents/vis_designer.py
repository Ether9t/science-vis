"""
The Visualization Designer agent: writes D3 code for the Data Analyst's output, tests it with
render_check, and hands off the version to deliver.

    result = run_vis_designer(brief, analyst_handoff, analyst_dir, llm_cfg, run_dir)
    result["handoff"]   # parsed JSON handoff (or a failure record)

Saved in run_dir: every code version (chart_v1.js, ...), the delivered chart.js, chart.png
(screenshot for the Evaluator), preview.html (open in a browser to try the chart),
final_check.json, and transcript.json.
"""

import json
import shutil
import time
from pathlib import Path

from langchain.agents import create_agent
from langchain.tools import tool

from agents import vis_tools
from agents.agent_loop import run_with_revisions, summarize_messages
from agents.prompt_loader import load_prompt, load_section
from llm import LLMConfig, get_chat_model

MAX_CHECKS = 6       # render_check calls the agent may make
MAX_REVISIONS = 2    # times the harness sends failed checks back
MAX_STEPS = 40


def build_tools(run_dir: Path, data_files: list[str], state: dict):
    """The tool the LLM can call. Its docstring is what the LLM reads."""

    @tool
    def render_check(code: str, data_file: str) -> str:
        """Run chart code (the body of function(el, data, d3, width, height)) in a headless
        browser with the real data file, at two sizes. Returns a text report of exceptions,
        elements drawn, clipping, hover response and settling. Saves the code as a new
        version file (chart_vN.js) and returns its name."""
        if data_file not in data_files:
            return f"ERROR: unknown data file '{data_file}'. Available: {', '.join(data_files)}"
        if state["checks"] >= MAX_CHECKS:
            return f"ERROR: check limit ({MAX_CHECKS}) reached. Hand off your best passing version."
        state["checks"] += 1
        name = f"chart_v{state['checks']}.js"
        (run_dir / name).write_text(code, encoding="utf-8")
        report = vis_tools.report_text(vis_tools.render_check(code, run_dir / data_file))
        return f"Saved as {name}.\n{report}"

    return [render_check]


def write_preview(run_dir: Path, code: str, data_file: str):
    """preview.html: the chart with its data, runnable by opening the file in a browser.
    Like VisPanel, it redraws on resize."""
    d3_uri = vis_tools.D3_PATH.resolve().as_uri()
    data = (run_dir / data_file).read_text(encoding="utf-8")
    html = f"""<!doctype html><html><head><meta charset="utf-8"><title>Chart preview</title>
<style>html,body{{margin:0;height:100%;font-family:system-ui,sans-serif}}
#el{{position:absolute;inset:0;overflow:hidden}}</style>
<script src="{d3_uri}"></script></head><body><div id="el"></div>
<script>
const data = {data};
const draw = new Function("el", "data", "d3", "width", "height", {json.dumps(code)});
const el = document.getElementById("el");
function render() {{ el.innerHTML = ""; draw(el, data, d3, el.clientWidth, el.clientHeight); }}
render(); let t; addEventListener("resize", () => {{ clearTimeout(t); t = setTimeout(render, 200); }});
</script></body></html>"""
    (run_dir / "preview.html").write_text(html, encoding="utf-8")


def run_vis_designer(brief: str, analyst_handoff: dict, analyst_dir: Path,
                     llm_cfg: LLMConfig | None, run_dir: Path, model=None) -> dict:
    """Run the agent on one brief. `model` can replace the real LLM (for testing)."""
    if model is None and llm_cfg is None:
        raise ValueError("No LLM configured: pass llm_cfg (with an API key), or a model for testing.")
    vis_tools.check_setup()  # fail now with install instructions, not inside the agent loop
    run_dir, analyst_dir = Path(run_dir), Path(analyst_dir)
    run_dir.mkdir(parents=True, exist_ok=True)

    # The analyst's JSON outputs become this agent's data files (copied, so the run is self-contained).
    data_files = []
    for a in analyst_handoff.get("artifacts", []):
        name = a.get("name", "")
        if name.endswith(".json") and (analyst_dir / name).is_file():
            shutil.copy(analyst_dir / name, run_dir / name)
            data_files.append(name)

    (w1, h1), (w2, h2) = vis_tools.SIZES
    prompt = load_prompt(
        "vis_designer",
        # The rules the Evaluator will judge the chart by, from evaluator.md.
        vis_standards=load_section("evaluator", "Visualization standards"),
        main_size=f"{w1}x{h1}", second_size=f"{w2}x{h2}", max_checks=MAX_CHECKS)
    first_message = "\n\n".join([
        f"## Brief\n{brief}",
        "## Data Analyst handoff\n```json\n" + json.dumps(analyst_handoff, indent=2) + "\n```",
        "## Data files\n" + ("\n\n".join(vis_tools.summarize_data(run_dir / f) for f in data_files)
                             or "(none: the analyst produced no data file)"),
    ])

    state = {"checks": 0}
    model = model or get_chat_model(llm_cfg, max_tokens=8000)
    agent = create_agent(model, build_tools(run_dir, data_files, state),
                         system_prompt=prompt, name="vis_designer")
    final = {}

    def check(handoff: dict) -> list[str]:
        """Plain-code checks: the delivered version exists and passes render_check again."""
        if handoff.get("status") == "failed":
            return []  # a stated failure is a valid answer; nothing to render
        chart, data_file = str(handoff.get("chart_file", "")), str(handoff.get("data_file", ""))
        path = (run_dir / chart).resolve()
        if not chart or run_dir.resolve() not in path.parents or not path.is_file():
            return [f"chart_file '{chart}' is not one of the saved versions in the run folder."]
        if data_file not in data_files:
            return [f"data_file '{data_file}' is not one of: {', '.join(data_files)}"]
        r = vis_tools.render_check(path.read_text(encoding="utf-8"), run_dir / data_file,
                                   screenshot=run_dir / "chart.png")
        final.update({"chart_file": chart, "data_file": data_file, "result": r})
        return [f"{chart}: {p}" for p in r["problems"]]

    start = time.time()
    out = run_with_revisions(agent, first_message, check, MAX_REVISIONS, MAX_STEPS)
    transcript, stats = summarize_messages(out["messages"])

    handoff, problems = out["handoff"], out["problems"]
    if handoff is None:
        handoff = {"status": "failed", "chart_file": None, "data_file": None,
                   "caveats": [out["error"] or "The agent did not end with a valid JSON handoff."]}
    handoff["reported_status"] = handoff.get("status")
    if problems and handoff.get("status") == "ok":
        handoff["status"] = "partial"
    if problems:
        handoff.setdefault("caveats", []).extend(f"Harness check: {p}" for p in problems)
    handoff["verified"] = not problems

    # Deliverables: the chosen version as chart.js, plus a browser preview.
    if final.get("chart_file") and handoff.get("status") != "failed":
        code = (run_dir / final["chart_file"]).read_text(encoding="utf-8")
        (run_dir / "chart.js").write_text(code, encoding="utf-8")
        write_preview(run_dir, code, final["data_file"])
        (run_dir / "final_check.json").write_text(json.dumps(final["result"], indent=2),
                                                  encoding="utf-8")

    stats.update({"seconds": round(time.time() - start, 1), "checks": state["checks"],
                  "revisions": out["revisions"], "error": out["error"]})
    (run_dir / "transcript.json").write_text(
        json.dumps({"brief": brief, "stats": stats, "handoff": handoff, "first_message": first_message,
                    "messages": transcript}, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"handoff": handoff, "stats": stats, "run_dir": str(run_dir)}
