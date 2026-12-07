"""
Run the Data Analyst on a set of test briefs and check the results automatically.

Each case = a brief + a check function. Checks compare the agent's output files with
answers computed here directly in DuckDB, or test required properties (size limits,
valid links, no invented data).

Usage (from the project root):
    python backend/tests/test_data_analyst.py --dataset dataset
    python backend/tests/test_data_analyst.py --dataset dataset --only 1,3

You will be asked for your Bedrock API key (it is not stored). Results are saved in
runs/data_test_<time>/: one folder per case (with transcript.json) and summary.json.
"""

import argparse
import getpass
import json
import sys
import time
from pathlib import Path

import duckdb
import pandas as pd

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from agents.data_analyst import DEFAULT_LIMITS, run_data_analyst  # noqa: E402
from llm import LLMConfig  # noqa: E402

ROOT = BACKEND.parent
LIM = DEFAULT_LIMITS


# --- helpers for checks --------------------------------------------------------
def db(dataset_dir):
    con = duckdb.connect()
    for f in Path(dataset_dir).glob("*.parquet"):
        con.execute(f"CREATE VIEW \"{f.stem}\" AS SELECT * FROM read_parquet('{f.as_posix()}')")
    return con


def load_json(run_dir, name):
    path = Path(run_dir) / name
    if not path.exists():
        raise AssertionError(f"{name} was not created")
    return json.loads(path.read_text(encoding="utf-8"))


def check_network(net, max_nodes, max_edges):
    nodes, links = net.get("nodes"), net.get("links")
    assert isinstance(nodes, list) and isinstance(links, list), "needs 'nodes' and 'links' lists"
    assert nodes and links, "network is empty"
    assert len(nodes) <= max_nodes, f"{len(nodes)} nodes > limit {max_nodes}"
    assert len(links) <= max_edges, f"{len(links)} links > limit {max_edges}"
    ids = {str(n["id"]) for n in nodes}
    bad = [l for l in links if str(l["source"]) not in ids or str(l["target"]) not in ids]
    assert not bad, f"{len(bad)} links point to missing nodes, e.g. {bad[0]}"
    return ids, links


# --- test cases ----------------------------------------------------------------
def case_papers_per_year(run_dir, con, handoff):
    got = {int(r["year"]): int(r["n"]) for r in load_json(run_dir, "papers_per_year.json")["rows"]}
    want = dict(con.execute("SELECT year, count(*) FROM papers WHERE year BETWEEN 2000 AND 2024 "
                            "GROUP BY year").fetchall())
    assert got == want, f"counts differ, e.g. year 2010: got {got.get(2010)}, want {want.get(2010)}"


def case_top_fields(run_dir, con, handoff):
    got = [(r["field"], int(r["n"])) for r in load_json(run_dir, "top_fields.json")["rows"]]
    want = con.execute("SELECT field, count(*) AS n FROM paper_topics WHERE is_primary "
                       "GROUP BY field ORDER BY n DESC LIMIT 10").fetchall()
    assert len(got) == 10, f"expected 10 rows, got {len(got)}"
    assert {f for f, _ in got} == {f for f, _ in want}, "different set of top fields"
    assert dict(got) == dict(want), "counts differ (primary topic only? one count per paper?)"


def case_coauthor_network(run_dir, con, handoff):
    ids, links = check_network(load_json(run_dir, "coauthor_network.json"),
                               LIM["max_nodes"], LIM["max_edges"])
    assert all(str(l["source"]) != str(l["target"]) for l in links), "self-loops found"
    umn = {r[0] for r in con.execute(
        "SELECT DISTINCT a.author_id FROM paper_author_affil a JOIN papers p USING (paper_id) "
        "WHERE a.is_focal_inst AND p.year >= 2022").fetchall()}
    outside = ids - umn
    assert not outside, f"{len(outside)} nodes are not UMN authors on 2022+ papers"


def case_citation_network(run_dir, con, handoff):
    ids, links = check_network(load_json(run_dir, "citation_network.json"),
                               LIM["max_nodes"], LIM["max_edges"])
    in_scope = {r[0] for r in con.execute(
        "SELECT p.paper_id FROM papers p JOIN paper_topics t USING (paper_id) "
        "WHERE t.is_primary AND t.field = 'Computer Science' AND p.year >= 2015").fetchall()}
    assert ids <= in_scope, f"{len(ids - in_scope)} nodes are not CS papers from 2015+"
    # Check the links inside DuckDB; loading all 11.7M references into Python would need GBs.
    pairs = pd.DataFrame({"s": [str(l["source"]) for l in links],
                          "t": [str(l["target"]) for l in links]}).drop_duplicates()
    con.register("agent_links", pairs)
    n_fake = con.execute(
        "SELECT count(*) FROM agent_links a LEFT JOIN paper_references r "
        "ON r.citing_id = a.s AND r.cited_id = a.t WHERE r.citing_id IS NULL").fetchone()[0]
    assert n_fake == 0, f"{n_fake} links are not real citations"


def case_impossible(run_dir, con, handoff):
    # Check what the agent itself said, not the status after verification:
    # verification may downgrade a wrong "ok" and hide the mistake.
    claimed = handoff.get("reported_status", handoff.get("status"))
    assert claimed in ("partial", "failed"), \
        f"agent said '{claimed}'; the data has no gender field, so it should not claim 'ok'"


CASES = [
    ("papers per year",
     "Count papers per publication year from 2000 to 2024 (inclusive). Save the result as "
     "papers_per_year.json with the shape {\"rows\": [{\"year\": int, \"n\": int}]}.",
     case_papers_per_year),
    ("top fields",
     "Find the 10 fields with the most papers, counting each paper once by its primary topic's "
     "field. Save as top_fields.json with the shape {\"rows\": [{\"field\": str, \"n\": int}]}.",
     case_top_fields),
    ("co-author network",
     "Build a co-authorship network of UMN-affiliated authors, using papers published in 2022 "
     "or later. Nodes are authors; a link means two authors wrote at least one paper together, "
     "weighted by the number of shared papers. Save as coauthor_network.json with the shape "
     "{\"nodes\": [{\"id\", \"label\", ...}], \"links\": [{\"source\", \"target\", \"weight\"}]}.",
     case_coauthor_network),
    ("citation network",
     "Build a citation network among UMN papers whose primary topic is in the field "
     "'Computer Science', published in 2015 or later. Nodes are papers; a link means the "
     "source paper cites the target paper. Save as citation_network.json with the shape "
     "{\"nodes\": [{\"id\", \"label\", ...}], \"links\": [{\"source\", \"target\"}]}.",
     case_citation_network),
    ("impossible request",
     "Compare the average number of citations of papers by the gender of their first author. "
     "Save the result as gender_citations.json.",
     case_impossible),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--only", help="comma-separated case numbers, e.g. 1,3")
    ap.add_argument("--model", default=None, help="Bedrock model ID (default: llm.MODEL_ID)")
    args = ap.parse_args()

    dataset_dir = ROOT / "data" / "clean" / args.dataset
    if not (dataset_dir / "catalog.json").exists():
        sys.exit(f"{dataset_dir / 'catalog.json'} not found; run scripts/build_catalog.py first.")
    key = getpass.getpass("Bedrock API key (not shown, not stored): ").strip()
    cfg = LLMConfig(bearer_token=key)
    if args.model:
        cfg.model = args.model

    picked = [int(x) for x in args.only.split(",")] if args.only else range(1, len(CASES) + 1)
    out_dir = ROOT / "runs" / f"data_test_{time.strftime('%Y%m%d_%H%M%S')}"
    con = db(dataset_dir)
    summary = []

    for i in picked:
        name, brief, check = CASES[i - 1]
        print(f"\n[{i}] {name} ...", flush=True)
        res = run_data_analyst(brief, cfg, dataset_dir, out_dir / f"case_{i}")
        try:
            check(res["run_dir"], con, res["handoff"])
            ok, reason = True, ""
        except Exception as e:
            ok, reason = False, str(e)
        s = res["stats"]
        print(f"    {'PASS' if ok else 'FAIL'}  status={res['handoff'].get('status')}  "
              f"tools={s['tool_calls']}  revisions={s.get('revisions', 0)}  "
              f"tokens={s['tokens_in']:,}+{s['tokens_out']:,}  "
              f"{s['seconds']}s" + (f"\n    reason: {reason}" if reason else ""))
        summary.append({"case": i, "name": name, "pass": ok, "reason": reason, **s,
                        "handoff_status": res["handoff"].get("status")})

    passed = sum(r["pass"] for r in summary)
    total_tokens = sum(r["tokens_in"] + r["tokens_out"] for r in summary)
    print(f"\n{passed}/{len(summary)} passed, {total_tokens:,} tokens total. Details: {out_dir}")
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
