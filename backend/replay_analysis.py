"""
Re-run one analysis without any LLM: replay the Data Analyst's data steps (saved SQL
selections and Python scripts, in the order it ran them) from its transcript, in a fresh
folder, then compare the JSON outputs with the originals.

    python backend/replay_analysis.py <analyst run folder> --dataset teamsize
    e.g. python backend/replay_analysis.py runs/reproduce_20261205_220000/A1/analyst_r0 --dataset teamsize

Saved in a new folder, runs/replay_<timestamp>/ (replay.json and the reproduced files).

Steps run exactly as they did for the agent (same DataTools: read-only SQL, scripts in the run
folder with `from agentdata import sql`, no package installs). Exploratory queries
(preview_query) are skipped: they do not create files.
"""

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parent
sys.path.insert(0, str(BACKEND))

from agents.data_tools import DataTools  # noqa: E402
from agents.report_tools import export_steps  # noqa: E402

ROOT = BACKEND.parent


def replay(analyst_dir: Path, dataset_dir: Path, out_dir: Path) -> dict:
    steps = export_steps(analyst_dir)
    if out_dir.exists():
        # Only clear a folder that is empty or an earlier replay, never anything else.
        if any(out_dir.iterdir()) and not (out_dir / "replay.json").exists():
            sys.exit(f"{out_dir} is not empty and is not an earlier replay. Choose another --out.")
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    dt = DataTools(dataset_dir, out_dir)
    log = []
    for s in steps:
        if s["kind"] == "sql":
            r = dt.save_selection(s["sql"], s["name"])
        else:
            code = (analyst_dir / s["file"]).read_text(encoding="utf-8")
            r = dt.run_python(code)
        ok = not r.startswith("ERROR") and "Exit code: 1" not in r
        log.append({"step": s.get("name") or s.get("file"), "ok": ok, "output": r[:500]})
        print(f"  {'ok  ' if ok else 'FAIL'} {s['kind']:6s} {s.get('name') or s.get('file')}")

    # Compare every JSON output the analyst handed off.
    handoff = json.loads((analyst_dir / "transcript.json").read_text(encoding="utf-8"))["handoff"]
    compare = []
    for a in handoff.get("artifacts", []):
        name = a.get("name", "")
        if not name.endswith(".json"):
            continue
        orig, new = analyst_dir / name, out_dir / name
        same = (new.exists() and orig.exists() and
                json.loads(orig.read_text(encoding="utf-8")) == json.loads(new.read_text(encoding="utf-8")))
        compare.append({"file": name, "reproduced": new.exists(), "identical": same})
        print(f"  {name}: {'identical' if same else 'DIFFERENT' if new.exists() else 'MISSING'}")
    result = {"steps": log, "outputs": compare}
    (out_dir / "replay.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("analyst_dir")
    ap.add_argument("--dataset", required=True, help="folder name under data/clean/")
    ap.add_argument("--out", help="default: a new folder runs/replay_<time>")
    args = ap.parse_args()
    analyst_dir = Path(args.analyst_dir).resolve()
    out = Path(args.out).resolve() if args.out else ROOT / "runs" / f"replay_{time.strftime('%Y%m%d_%H%M%S')}"
    print(f"Replaying {analyst_dir}")
    r = replay(analyst_dir, ROOT / "data" / "clean" / args.dataset, out)
    ok = r["outputs"] and all(o["identical"] for o in r["outputs"])
    print(f"\n{'All outputs identical.' if ok else 'Some outputs differ or are missing.'} Details: {out}")


if __name__ == "__main__":
    main()
