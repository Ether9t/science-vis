"""
The Data Analyst agent: an LLM with three data tools, looping until it writes its handoff.

    result = run_data_analyst(brief, llm_cfg, dataset_dir, run_dir)
    result["handoff"]   # the parsed JSON handoff (or a failure record)

Everything the agent did is saved in run_dir: SQL results, scripts, outputs, and
transcript.json (every message and tool call, with token counts).
"""

import json
import time
from pathlib import Path

from langchain.agents import create_agent
from langchain.tools import tool

from agents.agent_loop import run_with_revisions, summarize_messages
from agents.data_tools import DataTools
from agents.prompt_loader import catalog_summary, load_prompt
from llm import LLMConfig, get_chat_model

DEFAULT_LIMITS = {"max_nodes": 500, "max_edges": 3000, "max_rows": 5000}
MAX_STEPS = 40      # LangGraph steps per round (one tool call is about two steps)
MAX_REVISIONS = 2   # times the harness sends failed checks back to the agent


def build_tools(dt: DataTools):
    """Wrap the DataTools methods as LangChain tools. The docstrings are what the LLM reads."""

    @tool
    def preview_query(sql: str) -> str:
        """Run one DuckDB SELECT query and return the total row count plus the first 20 rows.
        Use it to explore data and check logic. Dataset tables and saved selections can be
        queried by name."""
        return dt.preview_query(sql)

    @tool
    def save_selection(sql: str, name: str) -> str:
        """Run one DuckDB SELECT query on the FULL data and save the result as <name>.parquet
        in the working folder. Returns the row count and columns. Never use LIMIT here unless
        the task asks for a top N."""
        return dt.save_selection(sql, name)

    @tool
    def run_python(code: str) -> str:
        """Run a Python script in the working folder (pandas, numpy, scipy, networkx available).
        Read data with `from agentdata import sql; df = sql("SELECT ... FROM papers")`, which
        knows the same table names as the SQL tools. Save results as files. Returns exit code,
        stdout, the end of any error, and the names of new files."""
        return dt.run_python(code)

    return [preview_query, save_selection, run_python]


MAX_JSON_MB = 5  # visualization data larger than this is too big for the browser


def _check_json(path: Path, limits: dict) -> list[str]:
    """Generic size checks on a JSON artifact (works for any chart, not one chart type)."""
    mb = path.stat().st_size / 1e6
    if mb > MAX_JSON_MB:
        return [f"{path.name} is {mb:.1f} MB (limit {MAX_JSON_MB} MB)."]
    def reject(constant):   # Python reads NaN / Infinity, but browsers do not
        raise ValueError(constant)
    try:
        data = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject)
    except ValueError as e:
        if str(e) in ("NaN", "Infinity", "-Infinity"):
            return [f"{path.name} contains {e}, which is not valid JSON. Replace missing values with "
                    f"null, or drop those rows, before saving (e.g. df.where(df.notna(), None))."]
        return [f"{path.name} is not valid JSON ({type(e).__name__})."]
    except Exception as e:
        return [f"{path.name} is not valid JSON ({type(e).__name__})."]
    problems = []
    counted = {"nodes": "max_nodes", "links": "max_edges", "edges": "max_edges",
               "rows": "max_rows"}
    lists = {k: v for k, v in data.items() if isinstance(v, list)} if isinstance(data, dict) \
        else {"rows": data} if isinstance(data, list) else {}
    for key, items in lists.items():
        limit_name = counted.get(key)
        if limit_name and len(items) > limits[limit_name]:
            problems.append(f"{path.name}: {len(items):,} {key} > limit {limits[limit_name]:,} "
                            f"({limit_name}). Reduce it and state how in 'method'.")
    return problems


def check_handoff(handoff: dict, run_dir: Path, limits: dict) -> list[str]:
    """Plain-code checks of the agent's claims. Returns a list of problems (empty = fine)."""
    problems = []
    artifacts = handoff.get("artifacts") or []
    for a in artifacts:
        name = str(a.get("name", "")) if isinstance(a, dict) else str(a)
        path = (run_dir / name).resolve()
        # A name pointing outside run_dir (e.g. "../x") counts as missing.
        if not name or run_dir.resolve() not in path.parents or not path.is_file():
            problems.append(f"Listed artifact not found in the run folder: {name or '(no name)'}")
        elif path.suffix == ".json":
            problems += _check_json(path, limits)
    if handoff.get("status") == "ok" and not artifacts:
        problems.append("Status is 'ok' but no artifacts are listed.")
    return problems


def run_data_analyst(brief: str, llm_cfg: LLMConfig | None, dataset_dir: Path, run_dir: Path,
                     limits: dict | None = None, model=None) -> dict:
    """Run the agent on one brief. `model` can replace the real LLM (for testing)."""
    if model is None and llm_cfg is None:
        raise ValueError("No LLM configured: pass llm_cfg (with an API key), or a model for testing.")
    dataset_dir, run_dir = Path(dataset_dir), Path(run_dir)
    dt = DataTools(dataset_dir, run_dir)
    limits = limits or DEFAULT_LIMITS
    catalog_path = dataset_dir / "catalog.json"
    # The catalog's build date is when the data was last refreshed (close enough for
    # telling which years are complete).
    data_date = json.loads(catalog_path.read_text(encoding="utf-8"))["generated_at"][:10]
    prompt = load_prompt("data_analyst",
                         catalog=catalog_summary(catalog_path),
                         data_date=data_date,
                         **limits)
    model = model or get_chat_model(llm_cfg, max_tokens=8000)
    agent = create_agent(model, build_tools(dt), system_prompt=prompt, name="data_analyst")

    start = time.time()
    out = run_with_revisions(
        agent, brief, lambda h: check_handoff(h, run_dir, limits), MAX_REVISIONS, MAX_STEPS,
        feedback_hint="If a listed file should not exist (the task cannot be done), correct "
                      "the handoff instead of creating a file.")
    transcript, counts = summarize_messages(out["messages"])
    handoff, problems, error = out["handoff"], out["problems"], out["error"]

    if handoff is None:
        handoff = {"status": "failed", "artifacts": [], "method": [], "key_findings": [],
                   "caveats": [error or "The agent did not end with a valid JSON handoff."]}
    handoff["reported_status"] = handoff.get("status")  # what the agent itself claimed
    if problems and handoff.get("status") == "ok":
        handoff["status"] = "partial"  # checks still failing after all revision rounds
    if problems:
        handoff.setdefault("caveats", []).extend(f"Harness check: {p}" for p in problems)
    if error:
        handoff.setdefault("caveats", []).append(f"Run stopped early: {error}")
    handoff["verified"] = not problems

    stats = {"seconds": round(time.time() - start, 1), **counts,
             "revisions": out["revisions"], "error": error}
    (run_dir / "transcript.json").write_text(
        json.dumps({"brief": brief, "stats": stats, "handoff": handoff,
                    "messages": transcript}, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"handoff": handoff, "stats": stats, "run_dir": str(run_dir)}
