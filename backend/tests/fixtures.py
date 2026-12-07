"""
Saved agent outputs ("fixtures"), so later agents can be built and tested without
re-running (and paying for) the agents before them.

    from fixtures import list_fixtures, load_fixture
    fx = load_fixture("data_analyst", "coauthor_network")
    fx["brief"]      # the brief the agent got
    fx["handoff"]    # its JSON handoff, exactly as the agent wrote it
    fx["notes"]      # reviewer notes on known issues (notes.md), or None
    fx["inputs"]     # which fixtures this one was built from (inputs.json), or {}
    fx["dir"]        # folder with its output files

What a fixture folder holds:
    data_analyst/<name>:  brief.txt, handoff.json, the data files the handoff lists
    vis_designer/<name>:  brief.txt, handoff.json, chart.js (the delivered code), its data
                          file, chart.png (screenshot), final_check.json (render report),
                          inputs.json (e.g. {"data_analyst": "coauthor_network"})

Fixtures are never edited: brief, handoff and output files are the agent's real output.
Known problems go in an optional notes.md next to them, written by a person.

Save a new fixture from a finished run (e.g. a test case):

    python backend/tests/fixtures.py save runs/data_test_.../case_3 data_analyst coauthor_network
    python backend/tests/fixtures.py save runs/vis_test_.../case_3_coauthor_network vis_designer coauthor_network --input data_analyst/coauthor_network
    python backend/tests/fixtures.py list
"""

import json
import shutil
import sys
from pathlib import Path

# Folder name differs from this module's name on purpose, so `import fixtures` is unambiguous.
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures_data"
# Fields the harness adds to a handoff; not part of what the agent produced.
HARNESS_FIELDS = ("reported_status", "verified")
# Files the Visualization Designer harness writes next to the delivered chart.
VIS_FILES = ("chart.js", "chart.png", "final_check.json")


def list_fixtures(agent: str | None = None) -> dict[str, list[str]]:
    agents = [FIXTURES_DIR / agent] if agent else sorted(p for p in FIXTURES_DIR.iterdir()
                                                         if p.is_dir())
    return {a.name: sorted(p.name for p in a.iterdir() if p.is_dir()) for a in agents}


def load_fixture(agent: str, name: str) -> dict:
    d = FIXTURES_DIR / agent / name
    if not d.is_dir():
        raise FileNotFoundError(f"No fixture {agent}/{name}. Available: {list_fixtures(agent)}")
    notes, inputs = d / "notes.md", d / "inputs.json"
    return {"brief": (d / "brief.txt").read_text(encoding="utf-8"),
            "handoff": json.loads((d / "handoff.json").read_text(encoding="utf-8")),
            "notes": notes.read_text(encoding="utf-8") if notes.exists() else None,
            "inputs": json.loads(inputs.read_text(encoding="utf-8")) if inputs.exists() else {},
            "dir": d}


def save_fixture(run_dir: Path, agent: str, name: str, inputs: dict | None = None) -> Path:
    """Copy a run's brief, handoff and output files into fixtures_data/<agent>/<name>.
    The harness-only fields (reported_status, verified) are dropped, so the handoff is what the
    agent wrote. Replacing a fixture deletes its notes.md too, since it described the old output.
    `inputs` records which fixtures the run was built from, e.g. {"data_analyst": "x"}."""
    run_dir = Path(run_dir)
    t = json.loads((run_dir / "transcript.json").read_text(encoding="utf-8"))
    d = FIXTURES_DIR / agent / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    (d / "brief.txt").write_text(t["brief"], encoding="utf-8")
    handoff = {k: v for k, v in t["handoff"].items() if k not in HARNESS_FIELDS}
    (d / "handoff.json").write_text(json.dumps(handoff, indent=2, ensure_ascii=False),
                                    encoding="utf-8")
    # Data Analyst: the files its handoff lists.
    files = [a["name"] for a in handoff.get("artifacts", [])]
    # Visualization Designer: the delivered chart, its data file and the harness's outputs.
    if handoff.get("data_file"):
        files += [handoff["data_file"]] + [f for f in VIS_FILES if (run_dir / f).exists()]
    for f in files:
        shutil.copy(run_dir / f, d / f)
    if inputs:
        (d / "inputs.json").write_text(json.dumps(inputs, indent=2), encoding="utf-8")
    return d


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["list"]:
        for agent, names in list_fixtures().items():
            print(f"{agent}: {', '.join(names)}")
    elif args[:1] == ["save"] and len(args) in (4, 6) and (len(args) == 4 or args[4] == "--input"):
        inputs = None
        if len(args) == 6:  # --input data_analyst/coauthor_network
            src_agent, src_name = args[5].split("/", 1)
            inputs = {src_agent: src_name}
        print("Saved", save_fixture(Path(args[1]), args[2], args[3], inputs))
    else:
        sys.exit(__doc__)
