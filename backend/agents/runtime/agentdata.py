"""
Helper for agent-written scripts (run_python). Lets scripts query tables by the same
names as the SQL tools:

    from agentdata import sql
    df = sql("SELECT year, count(*) AS n FROM papers GROUP BY year")   # pandas DataFrame

Available names: every dataset table (folder in DATASET_DIR) and every .parquet file
in the run folder (saved selections). Dataset tables win on a name clash, so a script
can never hide e.g. `papers` by writing its own papers.parquet.

The harness puts this folder on PYTHONPATH for every script.
"""

import os
from pathlib import Path

import duckdb

_con = duckdb.connect()


def _register():
    """(Re)create views each call, so files saved by earlier steps are picked up."""
    folders = [Path.cwd(), Path(os.environ["DATASET_DIR"])]  # dataset last = dataset wins
    for folder in folders:
        for f in sorted(folder.glob("*.parquet")):
            _con.execute(f"CREATE OR REPLACE VIEW \"{f.stem}\" AS "
                         f"SELECT * FROM read_parquet('{f.as_posix()}')")


def sql(query: str):
    """Run a DuckDB query and return a pandas DataFrame."""
    _register()
    return _con.sql(query).df()
