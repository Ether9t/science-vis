"""
Build a machine-readable catalog for one dataset folder.

Usage:
    python scripts/build_catalog.py dataset

Reads:   data/clean/<name>/*.parquet           (one file = one table)
         data/clean/<name>/annotations.json    (optional, written by hand: meanings,
                                              join keys, caveats)
Writes:  data/clean/<name>/catalog.json

The catalog = facts measured from the data (types, row counts, ranges, % missing,
common values) + human annotations. Agents read it to decide which tables,
columns and rows a question needs. Re-run it whenever the data changes.

Requires: pip install duckdb
"""

import json
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent  # project root (this file lives in scripts/)
DATASETS_DIR = ROOT / "data" / "clean"
TOP_K = 10             # how many most-common values to list for categorical columns
CATEGORICAL_MAX = 50   # a string column with at most this many distinct values is "categorical"
SAMPLE_ROWS = 3
TEXT_PREVIEW = 80      # long strings are cut to this many characters in the catalog


def clean(value):
    """Make a value JSON-friendly and short."""
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, float):
        return round(value, 4)
    if isinstance(value, str) and len(value) > TEXT_PREVIEW:
        return value[:TEXT_PREVIEW] + "..."
    return value


def to_number(value):
    """SUMMARIZE returns min/max/quartiles as text; turn them back into numbers."""
    if value is None:
        return None
    try:
        f = float(value)
        return int(f) if f.is_integer() else round(f, 4)
    except (TypeError, ValueError):
        return clean(value)


def profile_table(con, path):
    """Measure one Parquet file: row count, per-column stats, sample rows."""
    src = f"read_parquet('{path.as_posix()}')"
    n_rows = con.execute(f"SELECT count(*) FROM {src}").fetchone()[0]

    # DuckDB's SUMMARIZE gives type, min, max, approx distinct, % null, mean, quartiles.
    summary = con.execute(f"SUMMARIZE SELECT * FROM {src}").fetchdf()

    columns = {}
    for _, s in summary.iterrows():
        name, dtype = s["column_name"], s["column_type"]
        is_numeric = any(t in dtype for t in ("INT", "DOUBLE", "FLOAT", "DECIMAL"))
        col = {
            "type": dtype,
            "null_pct": clean(float(s["null_percentage"])),
            "approx_distinct": int(s["approx_unique"]),
        }
        if is_numeric:
            col.update({"min": to_number(s["min"]), "max": to_number(s["max"]),
                        "mean": to_number(s["avg"]), "median": to_number(s["q50"])})
        elif dtype == "VARCHAR":
            avg_len = con.execute(
                f'SELECT avg(length("{name}")) FROM {src}').fetchone()[0]
            col["avg_length"] = clean(avg_len)

        # List the most common values for low-cardinality columns (types, fields, flags...).
        if col["approx_distinct"] <= CATEGORICAL_MAX and dtype in ("VARCHAR", "BOOLEAN"):
            top = con.execute(
                f'SELECT "{name}" AS v, count(*) AS n FROM {src} '
                f'GROUP BY 1 ORDER BY n DESC LIMIT {TOP_K}').fetchall()
            col["top_values"] = [{"value": clean(v), "count": n} for v, n in top]

        columns[name] = col

    sample = con.execute(f"SELECT * FROM {src} LIMIT {SAMPLE_ROWS}").fetchdf()
    sample_rows = [{k: clean(v) for k, v in row.items()}
                   for row in sample.astype(object).where(sample.notna(), None)
                                    .to_dict("records")]

    return {
        "file": path.name,
        "n_rows": n_rows,
        "size_mb": round(path.stat().st_size / 1e6, 1),
        "columns": columns,
        "sample_rows": sample_rows,
    }


def merge_annotations(catalog, ann):
    """Add hand-written descriptions on top of the measured facts."""
    catalog["description"] = ann.get("description", "")
    catalog["joins"] = ann.get("joins", [])
    catalog["caveats"] = ann.get("caveats", [])
    for tname, tann in ann.get("tables", {}).items():
        table = catalog["tables"].get(tname)
        if table is None:
            print(f"  warning: annotations mention table '{tname}', which has no .parquet file")
            continue
        table["description"] = tann.get("description", "")
        for cname, cdesc in tann.get("columns", {}).items():
            if cname in table["columns"]:
                table["columns"][cname]["description"] = cdesc
            else:
                print(f"  warning: annotations mention column '{tname}.{cname}', not found")


def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: python scripts/build_catalog.py <dataset name>")
    name = sys.argv[1]
    folder = DATASETS_DIR / name
    files = sorted(folder.glob("*.parquet"))
    if not files:
        sys.exit(f"No .parquet files found in {folder}/")

    con = duckdb.connect()
    catalog = {
        "dataset": name,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "tables": {},
    }
    for path in files:
        print(f"Profiling {path.name} ...")
        catalog["tables"][path.stem] = profile_table(con, path)

    # Coldataset names used in more than one table: a hint for joins, not a guarantee
    # (e.g. "year" can mean publication year in one table and citation year in another).
    # The real join keys are listed under "joins" in annotations.json.
    seen = {}
    for tname, t in catalog["tables"].items():
        for cname in t["columns"]:
            seen.setdefault(cname, []).append(tname)
    catalog["columns_in_multiple_tables"] = {c: ts for c, ts in seen.items() if len(ts) > 1}

    ann_path = folder / "annotations.json"
    if ann_path.exists():
        merge_annotations(catalog, json.loads(ann_path.read_text(encoding="utf-8")))
    else:
        print(f"  note: no {ann_path} found; catalog has measured facts only")

    out = folder / "catalog.json"
    out.write_text(json.dumps(catalog, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nWrote {out}  ({len(files)} tables)")


if __name__ == "__main__":
    main()
