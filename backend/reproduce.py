"""
LLM and AI Agent for Scientific Discovery: answer a research question with the dataset and write the answer up as a PDF report.
Command line only; separate from the web app (server.py / workflow.py).

    research question
      -> Research Planner      plan.json: 2-6 analyses, each with briefs
      -> per analysis:  Data Analyst -> Visualization Designer -> Evaluator
                        (Evaluator MUST issues go back to their owner, at most --max-rounds times)
      -> Report Writer         report text (JSON)
      -> code                  report.html + report.pdf, figures, appendix, reproduction notes

Usage (from the project root):
    python backend/reproduce.py --dataset teamsize --question "How does team size ...?"
    python backend/reproduce.py --dataset teamsize --plan runs/research_planner_test_X/plan_1.json
    python backend/reproduce.py --dataset teamsize --plan <plan.json> --only A1      (one analysis)
    python backend/reproduce.py --dataset teamsize --report-only runs/reproduce_<time>  (rewrite the report)

Everything is saved in a new folder, runs/reproduce_<timestamp>/:
    plan.json, results.json, run.json (tokens, time)
    A1/analyst_r0/  designer_r0/  evaluator_r0/  (r1, r2 if revised)
    report/report.html, report/report.pdf, report/report.json, report/figures/A1.png
Re-run one analysis's data steps without the LLM:  python backend/replay_analysis.py <A1/analyst_rN>
"""

import argparse
import getpass
import html
import json
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from agents import report_tools, vis_tools
from agents.data_analyst import run_data_analyst
from agents.evaluator import run_figure_evaluator
from agents.report_writer import write_report
from agents.research_planner import make_research_plan
from agents.vis_designer import run_vis_designer
from llm import LLMConfig

BACKEND = Path(__file__).resolve().parent
ROOT = BACKEND.parent
MAX_ROUNDS = 2                       # revision rounds after the first review
FULL_DATA_BYTES = 15_000            # figure data up to this size goes to the Report Writer in full
PRICE_IN, PRICE_OUT = 1.0, 5.0       # USD per million tokens (Claude Haiku 4.5 on Bedrock)


@dataclass
class Agents:
    """The functions the workflow calls. Defaults are the real agents; tests pass stubs."""
    plan: Callable = make_research_plan
    analyst: Callable = run_data_analyst
    designer: Callable = run_vis_designer
    evaluator: Callable = run_figure_evaluator   # static figures: no hover rules
    writer: Callable = write_report


def _tokens(stats) -> tuple[int, int]:
    stats = stats or {}
    return stats.get("tokens_in") or 0, stats.get("tokens_out") or 0


def _revision_section(issues: list[str], previous_code: str | None = None) -> str:
    parts = ["\n\n## Revision"]
    if issues:
        parts.append("A review of the previous version found these problems. Fix all of them:\n"
                     + "\n".join(f"- {i}" for i in issues))
    if previous_code:
        parts.append(f"The previous chart code, to change rather than start over:\n```js\n{previous_code}\n```")
    return "\n\n".join(parts)


# --- one analysis -------------------------------------------------------------------------
def run_analysis(a: dict, dataset_dir: Path, cfg, out_dir: Path, agents: Agents,
                 max_rounds: int = MAX_ROUNDS) -> dict:
    """Data Analyst -> Designer -> Evaluator, with the revision loop. Never raises."""
    adir = out_dir / a["id"]
    rec = {"id": a["id"], "question": a.get("question"), "status": "failed", "rounds": 0,
           "analyst_dir": None, "designer_dir": None, "evaluator_dir": None, "verdict": None,
           "events": [], "error": None}

    def event(agent, status, stats, note=""):
        t_in, t_out = _tokens(stats)
        rec["events"].append({"agent": agent, "status": status, "note": note, "tokens_in": t_in,
                              "tokens_out": t_out, "seconds": (stats or {}).get("seconds")})
        print(f"    {agent:13s} {str(status):8s} {note}", flush=True)

    try:
        feedback, analyst, vis, n, need_analyst, reviews = {}, None, None, 0, True, []
        while True:
            if need_analyst:
                brief = a["analyst_brief"] + (_revision_section(feedback["data_analyst"])
                                              if feedback.get("data_analyst") else "")
                d = adir / f"analyst_r{n}"
                res = agents.analyst(brief, cfg, dataset_dir, d)
                analyst = {"handoff": res["handoff"], "dir": d}
                rec["analyst_dir"] = str(d)
                event("data_analyst", res["handoff"].get("status"), res.get("stats"),
                      "; ".join(res["handoff"].get("key_findings", [])[:1])[:100])
                if res["handoff"].get("status") == "failed":
                    return rec
            code = None
            if vis and (vis["dir"] / "chart.js").exists():
                code = (vis["dir"] / "chart.js").read_text(encoding="utf-8")
            fb = feedback.get("vis_designer")
            brief = a["designer_brief"] + (_revision_section(fb or [], code) if (fb or code) else "")
            d = adir / f"designer_r{n}"
            res = agents.designer(brief, analyst["handoff"], analyst["dir"], cfg, d)
            vis = {"handoff": res["handoff"], "dir": d}
            rec["designer_dir"] = str(d)
            event("vis_designer", res["handoff"].get("status"), res.get("stats"),
                  str(res["handoff"].get("technique") or "")[:100])
            if res["handoff"].get("status") == "failed" or not (d / "chart.js").exists():
                return rec

            vh = vis["handoff"]
            d = adir / f"evaluator_r{n}"
            ev = agents.evaluator(a["designer_brief"], analyst["handoff"], vh,
                                  (vis["dir"] / "chart.js").read_text(encoding="utf-8"),
                                  vis["dir"] / vh["data_file"], dataset_dir, cfg, d)
            rec.update(evaluator_dir=str(d), verdict=ev["verdict"])
            n += 1
            rec["rounds"] = n
            feedback = {}
            for it in ev.get("issues", []):
                if it["severity"] == "MUST":
                    feedback.setdefault(it["owner"], []).append(f"{it['problem']} Fix: {it['fix']}")
            musts = sum(map(len, feedback.values()))
            event("evaluator", ev["verdict"], ev.get("stats"), f"{musts} must-fix")
            reviews.append({"musts": musts, "verdict": ev["verdict"], "analyst": analyst, "vis": vis,
                            "evaluator_dir": str(d)})
            if ev["verdict"] != "revise" or n > max_rounds:
                break
            need_analyst = "data_analyst" in feedback
        # Deliver the reviewed version with the fewest must-fix issues (the latest among equals),
        # not simply the last one: a revision can make a figure worse.
        best = min(range(len(reviews)), key=lambda i: (reviews[i]["musts"], -i))
        b = reviews[best]
        if best != len(reviews) - 1:
            event("evaluator", "kept", None, f"delivering version {best + 1} of {len(reviews)}: "
                  f"it had the fewest must-fix issues ({b['musts']})")
        rec.update(analyst_dir=str(b["analyst"]["dir"]), designer_dir=str(b["vis"]["dir"]),
                   evaluator_dir=b["evaluator_dir"], verdict=b["verdict"])
        ok = (b["verdict"] == "pass" and b["analyst"]["handoff"].get("status") == "ok"
              and b["vis"]["handoff"].get("status") == "ok")
        rec["status"] = "ok" if ok else "partial"
    except Exception as e:  # an agent crashed (network, expired key, bug): record and go on
        rec.update(status="error", error=f"{type(e).__name__}: {str(e)[:300]}")
        (adir / "error.txt").parent.mkdir(parents=True, exist_ok=True)
        (adir / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        print(f"    ERROR {rec['error']}", flush=True)
    return rec


# --- report -------------------------------------------------------------------------------
DIR_KEYS = ("analyst_dir", "designer_dir", "evaluator_dir")


def _dirs(records: list[dict], run_dir: Path, relative: bool) -> list[dict]:
    """The agent folders of each analysis, as paths relative to the run folder (how results.json
    is saved, so a run folder can be moved or renamed) or as absolute paths (how the code uses
    them). Each folder is <id>/<agent>_rN, so an old absolute path from another place also works."""
    out = []
    for r in records:
        r = dict(r)
        for k in DIR_KEYS:
            if r.get(k):
                parts = Path(r[k]).parts
                sub = Path(*parts[parts.index(r["id"]):]) if r["id"] in parts else Path(r[k])
                r[k] = sub.as_posix() if relative else str(run_dir / sub)
        out.append(r)
    return out


def _load(path) -> dict:
    p = Path(path) if path else None
    return json.loads(p.read_text(encoding="utf-8")) if p and p.exists() else {}


def results_for_writer(rec: dict, figure_number: int | None) -> dict:
    """What the Report Writer sees about one analysis (no file paths, no code)."""
    a = _load(Path(rec["analyst_dir"]) / "transcript.json").get("handoff", {}) if rec["analyst_dir"] else {}
    v = _load(Path(rec["designer_dir"]) / "transcript.json").get("handoff", {}) if rec["designer_dir"] else {}
    ev = _load(Path(rec["evaluator_dir"]) / "evaluation.json") if rec["evaluator_dir"] else {}
    data_summary = None
    if v.get("data_file") and (Path(rec["designer_dir"]) / v["data_file"]).exists():
        f = Path(rec["designer_dir"]) / v["data_file"]
        # Small results go in whole, so the writer never has to guess values it cannot see;
        # large ones as a summary.
        data_summary = (f.read_text(encoding="utf-8") if f.stat().st_size <= FULL_DATA_BYTES
                        else vis_tools.summarize_data(f)[:3000])
    return {
        "id": rec["id"], "question": rec["question"], "status": rec["status"],
        "error": rec.get("error"),
        "figure": f"Figure {figure_number}" if figure_number else None,
        "analysis": {k: a.get(k) for k in ("method", "key_findings", "caveats")},
        "figure_data": data_summary,
        "figure_description": {k: v.get(k) for k in ("technique", "encodings", "shown_on_chart", "caveats")},
        "review": {"verdict": ev.get("verdict"), "summary": ev.get("summary"),
                   "remaining_issues": [{"severity": i["severity"], "problem": i["problem"]}
                                        for i in ev.get("issues", [])] if ev.get("verdict") != "pass" else []},
    }


def _appendix(run_dir: Path, plan: dict, records: list[dict], figures: dict, writer: dict,
              dataset: str) -> str:
    e, rel = html.escape, (lambda p: Path(p).relative_to(run_dir).as_posix() if p else "")
    out = ["<div class='appendix'><h2>Appendix</h2>", "<h3>A. Analyses and review</h3>",
           "<table><tr><th>ID</th><th>Sub-question</th><th>Status</th><th>Review</th>"
           "<th>Rounds</th><th>Tokens</th></tr>"]
    for r in records:
        tok = sum(x["tokens_in"] + x["tokens_out"] for x in r["events"])
        out.append(f"<tr><td>{e(r['id'])}</td><td>{e(r['question'] or '')}</td><td>{e(r['status'])}"
                   f"{'<br>' + e(r['error']) if r.get('error') else ''}</td><td>{e(str(r['verdict']))}</td>"
                   f"<td>{r['rounds']}</td><td>{tok:,}</td></tr>")
    out.append("</table>")
    na = plan.get("not_answerable") or []
    out.append("<h3>B. Parts of the question the data cannot answer</h3>" +
               ("<ul>" + "".join(f"<li><b>{e(x.get('aspect', ''))}</b>: {e(x.get('reason', ''))}</li>"
                                 for x in na) + "</ul>" if na else "<p>None listed by the planner.</p>"))
    out.append("<h3>C. Files (paths relative to the run folder)</h3><table>"
               "<tr><th>ID</th><th>Data steps</th><th>Figure data and code</th><th>Review</th></tr>")
    for r in records:
        ad = Path(r["analyst_dir"]) if r["analyst_dir"] else None
        steps = sorted(p.name for p in ad.glob("step_*.py")) if ad else []
        if ad and (ad / "steps.sql").exists():
            steps.insert(0, "steps.sql")
        dd = Path(r["designer_dir"]) if r["designer_dir"] else None
        fig = [rel(dd / "chart.js")] if dd and (dd / "chart.js").exists() else []
        fig += [rel(p) for p in sorted(dd.glob("*.json")) if p.name not in ("transcript.json", "final_check.json")
                and not p.name.startswith("_")] if dd else []
        review = (f"<code>{e(rel(r['evaluator_dir']))}/evaluation.json</code>"
                  if r["evaluator_dir"] else "-")
        files = "<br>".join(f"<code>{e(x)}</code>" for x in fig) or "-"
        data_steps = f"<code>{e(rel(ad))}/</code><br>{e(', '.join(steps))}" if ad else "-"
        out.append(f"<tr><td>{e(r['id'])}</td><td>{data_steps}</td><td>{files}</td><td>{review}</td></tr>")
    out.append("</table>")
    out.append(f"""<h3>D. Reproducing this report</h3>
<p>The full pipeline (agents run again, so wording and choices can differ between runs):</p>
<pre>python backend/reproduce.py --dataset {e(dataset)} --plan {e((run_dir / 'plan.json').relative_to(ROOT).as_posix())}</pre>
<p>The data steps of one analysis, without any language model (re-runs the saved SQL and
scripts in order and checks that the outputs are identical):</p>
<pre>python backend/replay_analysis.py &lt;run folder&gt;/A1/analyst_r0 --dataset {e(dataset)}</pre>
<p>Only the report text, from the saved results:</p>
<pre>python backend/reproduce.py --dataset {e(dataset)} --report-only &lt;run folder&gt;</pre>""")
    checks = []
    if writer.get("unsupported_numbers"):
        checks.append("Numbers in the text not found in the analysis results: "
                      + ", ".join(writer["unsupported_numbers"]))
    checks += [f"Report structure: {p}" for p in writer.get("problems") or []]
    if writer.get("error"):
        checks.append(f"Report Writer error: {writer['error']}")
    out.append("<h3>E. Automatic checks on this report</h3>" +
               ("<ul>" + "".join(f"<li>{e(c)}</li>" for c in checks) + "</ul>" if checks
                else "<p>All numbers in the text appear in the analysis results; all sections present.</p>"))
    out.append("</div>")
    return "\n".join(out)


def build_report(run_dir: Path, plan: dict, records: list[dict], dataset_dir: Path, cfg,
                 agents: Agents) -> dict:
    rep = run_dir / "report"
    (rep / "figures").mkdir(parents=True, exist_ok=True)
    figures, n = {}, 0
    for r in records:
        if r["analyst_dir"]:
            report_tools.export_steps(Path(r["analyst_dir"]))
        dd = Path(r["designer_dir"]) if r["designer_dir"] else None
        vh = _load(dd / "transcript.json").get("handoff", {}) if dd else {}
        if dd and (dd / "chart.js").exists() and vh.get("data_file"):
            png = rep / "figures" / f"{r['id']}.png"
            err = report_tools.render_figure((dd / "chart.js").read_text(encoding="utf-8"),
                                             dd / vh["data_file"], png)
            if not err:
                n += 1
                figures[r["id"]] = (f"figures/{png.name}", n)
    analyses = [results_for_writer(r, figures.get(r["id"], (None, None))[1]) for r in records]
    print("  report_writer ...", flush=True)
    w = agents.writer(plan["question"], plan, analyses, dataset_dir, cfg)
    (rep / "report.json").write_text(json.dumps(w, indent=2, ensure_ascii=False), encoding="utf-8")
    report = w["report"] or {"title": plan.get("title"), "summary": "The Report Writer failed: "
                             + str(w.get("error") or w.get("problems")), "findings": []}
    meta = (f"Generated {time.strftime('%Y-%m-%d')} by a multi-agent pipeline · dataset: "
            f"{dataset_dir.name} · model: {getattr(cfg, 'model', 'test')}")
    page = report_tools.build_html(report, plan["question"], figures,
                                   _appendix(run_dir, plan, records, figures, w, dataset_dir.name), meta)
    (rep / "report.html").write_text(page, encoding="utf-8")
    report_tools.html_to_pdf(rep / "report.html", rep / "report.pdf")
    return w


# --- main -----------------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", required=True, help="folder name under data/clean/")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--question")
    src.add_argument("--plan", help="a saved plan JSON (skips the Research Planner)")
    src.add_argument("--report-only", help="an earlier run folder: rewrite only the report")
    ap.add_argument("--only", help="comma-separated analysis ids, e.g. A1,A3")
    ap.add_argument("--max-rounds", type=int, default=MAX_ROUNDS)
    ap.add_argument("--model", default=None)
    args = ap.parse_args()

    dataset_dir = ROOT / "data" / "clean" / args.dataset
    cfg = LLMConfig(bearer_token=getpass.getpass("Bedrock API key (not shown, not stored): ").strip())
    if args.model:
        cfg.model = args.model
    vis_tools.check_setup()  # fail now if Chromium/D3 are missing, not after paying for analyses
    run(args, dataset_dir, cfg, Agents())


def run(args, dataset_dir: Path, cfg, agents: Agents) -> Path:
    start = time.time()
    if args.report_only:
        run_dir = Path(args.report_only).resolve()
        if not (run_dir / "plan.json").exists() or not (run_dir / "results.json").exists():
            runs = sorted(p.name for p in (ROOT / "runs").glob("reproduce_*")
                          if (p / "results.json").exists())
            sys.exit(f"{run_dir} has no plan.json and results.json: give the run folder itself, "
                     f"e.g. runs/{runs[-1] if runs else 'reproduce_<time>'}")
        plan = _load(run_dir / "plan.json")
        records = _dirs(_load(run_dir / "results.json")["analyses"], run_dir, relative=False)
        missing = [r[k] for r in records for k in DIR_KEYS if r.get(k) and not Path(r[k]).exists()]
        if missing:
            sys.exit(f"Missing analysis folders in {run_dir}: {', '.join(missing[:3])}")
        w = build_report(run_dir, plan, records, dataset_dir, cfg, agents)
        print(f"\nReport: {run_dir / 'report' / 'report.pdf'}")
        return run_dir

    run_dir = ROOT / "runs" / f"reproduce_{time.strftime('%Y%m%d_%H%M%S')}"
    run_dir.mkdir(parents=True, exist_ok=True)
    if args.plan:
        plan = _load(args.plan)
        print(f"Plan: {args.plan}")
    else:
        print("research_planner ...", flush=True)
        plan = agents.plan(args.question, dataset_dir, cfg)
    (run_dir / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    if not plan.get("analyses") or plan.get("ok") is False:
        print(f"The plan is not usable: {plan.get('problems') or plan.get('error')}. Stopping.")
        return run_dir
    print(f"{plan.get('title')}\n{len(plan['analyses'])} analyses, "
          f"{len(plan.get('not_answerable') or [])} parts not answerable with this data")

    wanted = set(args.only.split(",")) if args.only else None
    records = []
    for a in plan["analyses"]:
        if wanted and a["id"] not in wanted:
            continue
        print(f"\n[{a['id']}] {a['question']}", flush=True)
        records.append(run_analysis(a, dataset_dir, cfg, run_dir, agents, args.max_rounds))
        (run_dir / "results.json").write_text(
            json.dumps({"analyses": _dirs(records, run_dir, relative=True)}, indent=2,
                       ensure_ascii=False), encoding="utf-8")
    print()
    w = build_report(run_dir, plan, records, dataset_dir, cfg, agents)

    t_in = sum(x["tokens_in"] for r in records for x in r["events"]) \
        + sum(_tokens(s)[0] for s in [plan.get("stats"), w.get("stats")])
    t_out = sum(x["tokens_out"] for r in records for x in r["events"]) \
        + sum(_tokens(s)[1] for s in [plan.get("stats"), w.get("stats")])
    cost = (t_in * PRICE_IN + t_out * PRICE_OUT) / 1e6
    summary = {"seconds": round(time.time() - start, 1), "tokens_in": t_in, "tokens_out": t_out,
               "estimated_cost_usd": round(cost, 3),
               "analyses": {r["id"]: r["status"] for r in records}}
    (run_dir / "run.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"\n{', '.join(f'{k}: {v}' for k, v in summary['analyses'].items())}")
    print(f"{t_in + t_out:,} tokens (about ${cost:.2f}), {summary['seconds']:.0f}s")
    print(f"Report: {run_dir / 'report' / 'report.pdf'}")
    return run_dir


if __name__ == "__main__":
    main()
