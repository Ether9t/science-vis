"""
Step 1: Download all OpenAlex works for one institution (one run, abstracts included).

Usage:
    export OPENALEX_API_KEY=your_key_here      (Windows: set OPENALEX_API_KEY=...)
    python scripts/download_works.py     (run from the project root; any cwd works)

Output:
    data/raw/works.jsonl.gz   one paper per line (nested JSON from OpenAlex)
    data/raw/state.json       where we stopped; rerun the script to resume
"""

import gzip
import json
import os
import time
from pathlib import Path

import requests

INSTITUTION_ID = "I130238516"  # University of Minnesota
API_KEY = os.environ["OPENALEX_API_KEY"]  # keep the key out of code / GitHub

ROOT = Path(__file__).resolve().parent.parent  # project root (this file lives in scripts/)
OUT_DIR = ROOT / "data" / "raw"
OUT_FILE = OUT_DIR / "works.jsonl.gz"
STATE_FILE = OUT_DIR / "state.json"

FIELDS = [
    "id", "doi", "title", "publication_year", "publication_date", "type",
    "cited_by_count", "authorships", "primary_topic", "topics",
    "primary_location", "referenced_works", "counts_by_year",
    "abstract_inverted_index",
]

PARAMS = {
    "filter": f"authorships.institutions.lineage:{INSTITUTION_ID}",
    "select": ",".join(FIELDS),
    "per_page": 200,
    "api_key": API_KEY,
}


def fetch_page(cursor, max_retries=6):
    """Get one page; retry on network errors, rate limits and server errors."""
    for attempt in range(max_retries):
        wait = 2 ** attempt
        try:
            r = requests.get("https://api.openalex.org/works",
                             params={**PARAMS, "cursor": cursor}, timeout=60)
        except requests.RequestException as e:
            print(f"  {type(e).__name__}, retrying in {wait}s...")
            time.sleep(wait)
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code in (429, 500, 502, 503, 504):
            print(f"  HTTP {r.status_code}, retrying in {wait}s...")
            time.sleep(wait)
            continue
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")  # bad key/filter
    raise RuntimeError("Too many retries")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    state = (json.loads(STATE_FILE.read_text()) if STATE_FILE.exists()
             else {"cursor": "*", "saved": 0})
    if state["saved"]:
        print(f"Resuming: {state['saved']:,} works already saved")

    with gzip.open(OUT_FILE, "at", encoding="utf-8") as f:
        while state["cursor"]:
            data = fetch_page(state["cursor"])
            for work in data["results"]:
                f.write(json.dumps(work) + "\n")
            f.flush()
            state["saved"] += len(data["results"])
            state["cursor"] = data["meta"].get("next_cursor")  # None = last page
            STATE_FILE.write_text(json.dumps(state))
            print(f"{state['saved']:,} / {data['meta']['count']:,}")

    print("Done.")


if __name__ == "__main__":
    main()