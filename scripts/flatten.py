"""
Step 2: Flatten raw OpenAlex JSON into SciSciNet-style tables (Parquet).

Input:   data/raw/works.jsonl.gz
Output:  data/clean/dataset/<table>.parquet, one file per table in SCHEMAS below

Usage:
    pip install pyarrow pandas
    python scripts/flatten.py     (run from the project root; any cwd works)
"""

import gzip
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

INSTITUTION_ID = "I130238516"
ROOT = Path(__file__).resolve().parent.parent  # project root (this file lives in scripts/)
RAW_FILE = ROOT / "data" / "raw" / "works.jsonl.gz"
OUT = ROOT / "data" / "clean" / "dataset"
BATCH = 20_000  # write to disk every N papers, to keep memory low

S, I, F, B = pa.string(), pa.int64(), pa.float64(), pa.bool_()
SCHEMAS = {
    "papers": [("paper_id", S), ("doi", S), ("title", S), ("year", I),
               ("publication_date", S), ("type", S), ("cited_by_count", I),
               ("source_id", S), ("source_name", S), ("n_authors", I),
               ("n_references", I), ("abstract", S)],
    "paper_author_affil": [("paper_id", S), ("author_id", S), ("author_name", S),
                           ("author_order", I), ("author_position", S),
                           ("institution_id", S), ("institution_name", S),
                           ("country", S), ("is_focal_inst", B)],
    "paper_references": [("citing_id", S), ("cited_id", S)],
    "paper_topics": [("paper_id", S), ("topic_id", S), ("topic", S), ("subfield", S),
                     ("field", S), ("domain", S), ("score", F), ("is_primary", B)],
    "paper_citations_by_year": [("paper_id", S), ("year", I), ("cited_by_count", I)],
}


def short(url):
    """'https://openalex.org/W123' -> 'W123'."""
    return url.rsplit("/", 1)[-1] if url else None


def rebuild_abstract(inv):
    """OpenAlex stores abstracts as {word: [positions]}; put the words back in order."""
    if not inv:
        return None
    return " ".join(w for _, w in sorted((i, w) for w, idxs in inv.items() for i in idxs))


def rows_for(w):
    """Turn one nested paper record into rows for each table."""
    pid = short(w["id"])
    src = (w.get("primary_location") or {}).get("source") or {}
    prim_id = (w.get("primary_topic") or {}).get("id")
    auths = w.get("authorships") or []
    refs = w.get("referenced_works") or []
    out = {name: [] for name in SCHEMAS}

    out["papers"].append({
        "paper_id": pid, "doi": w.get("doi"), "title": w.get("title"),
        "year": w.get("publication_year"), "publication_date": w.get("publication_date"),
        "type": w.get("type"), "cited_by_count": w.get("cited_by_count"),
        "source_id": short(src.get("id")), "source_name": src.get("display_name"),
        "n_authors": len(auths), "n_references": len(refs),
        "abstract": rebuild_abstract(w.get("abstract_inverted_index")),
    })

    for order, a in enumerate(auths, 1):
        author = a.get("author") or {}
        for inst in (a.get("institutions") or [{}]):  # [{}] keeps unaffiliated authors
            out["paper_author_affil"].append({
                "paper_id": pid, "author_id": short(author.get("id")),
                "author_name": author.get("display_name"),
                "author_order": order, "author_position": a.get("author_position"),
                "institution_id": short(inst.get("id")),
                "institution_name": inst.get("display_name"),
                "country": inst.get("country_code"),
                "is_focal_inst": INSTITUTION_ID in [short(x) for x in inst.get("lineage") or []],
            })

    out["paper_references"] = [{"citing_id": pid, "cited_id": short(r)} for r in refs]

    for t in w.get("topics") or []:
        out["paper_topics"].append({
            "paper_id": pid, "topic_id": short(t.get("id")), "topic": t.get("display_name"),
            "subfield": (t.get("subfield") or {}).get("display_name"),
            "field": (t.get("field") or {}).get("display_name"),
            "domain": (t.get("domain") or {}).get("display_name"),
            "score": t.get("score"), "is_primary": t.get("id") == prim_id,
        })

    out["paper_citations_by_year"] = [
        {"paper_id": pid, "year": c.get("year"), "cited_by_count": c.get("cited_by_count")}
        for c in w.get("counts_by_year") or []]
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    schemas = {name: pa.schema(cols) for name, cols in SCHEMAS.items()}
    writers = {name: pq.ParquetWriter(OUT / f"{name}.parquet", schemas[name])
               for name in SCHEMAS}
    buffers = {name: [] for name in SCHEMAS}
    seen = set()

    def flush():
        for name, rows in buffers.items():
            if rows:
                writers[name].write_table(pa.Table.from_pylist(rows, schema=schemas[name]))
                rows.clear()

    with gzip.open(RAW_FILE, "rt", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            w = json.loads(line)
            if w["id"] in seen:  # skip duplicates (possible after a resumed download)
                continue
            seen.add(w["id"])
            for name, rows in rows_for(w).items():
                buffers[name].extend(rows)
            if len(seen) % BATCH == 0:
                flush()
                print(f"  {len(seen):,} papers")

    flush()
    for wr in writers.values():
        wr.close()

    # Quick report (worth copying into the README)
    papers = pq.read_table(OUT / "papers.parquet", columns=["abstract"])
    n = papers.num_rows
    n_abs = n - papers.column("abstract").null_count
    print(f"\nPapers: {n:,}   with abstract: {n_abs:,} ({n_abs / n:.1%})")
    for p in sorted(OUT.glob("*.parquet")):
        print(f"  {p.name:32s} {pq.read_metadata(p).num_rows:>12,} rows "
              f"{p.stat().st_size / 1e6:8.1f} MB")


if __name__ == "__main__":
    main()