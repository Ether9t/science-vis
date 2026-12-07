"""
Tools for the Data Analyst agent.

    preview_query(sql)         look at a query: first 20 rows + total row count
    save_selection(sql, name)  run a query on the FULL data, save <name>.parquet
    run_python(code)           run Python in the run folder; returns output and errors

Every run of the pipeline gets its own folder (runs/<run_id>/). Saved selections,
Python scripts and their outputs all go there, so each answer can be traced and replayed.

Note: run_python is NOT a security sandbox. It runs with your user's permissions, with a
timeout and in the run folder. That is fine for a local prototype; a public deployment would
need real isolation (a container).
"""

import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import duckdb

PREVIEW_ROWS = 20
QUERY_TIMEOUT_S = 60
PYTHON_TIMEOUT_S = 120
MAX_OUTPUT_CHARS = 4000
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
RUNTIME_DIR = Path(__file__).resolve().parent / "runtime"  # helper modules for scripts

# Environment variables a Python script may see. Everything else (API keys, cloud
# credentials, tokens) is left out, so agent-written code can't read or leak them.
SAFE_ENV_VARS = {
    "PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT",  # needed on Windows
    "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LANG", "LC_ALL",
    "CONDA_PREFIX", "VIRTUAL_ENV",  # so conda/venv libraries are found
}


def _script_env(dataset_dir: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if k.upper() in SAFE_ENV_VARS}
    env["PYTHONIOENCODING"] = "utf-8"  # avoid Windows console encoding errors in output
    # Used by the agentdata helper (agents/runtime/agentdata.py) to find dataset tables.
    env["DATASET_DIR"] = str(dataset_dir.resolve())
    # Makes `from agentdata import sql` work in every script.
    env["PYTHONPATH"] = str(RUNTIME_DIR)
    # Scripts may not install packages: pip finds no package index and fails.
    env["PIP_NO_INDEX"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    return env


def _clip(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    """Keep tool output short; the end of an error message is usually the useful part."""
    return text if len(text) <= limit else "...(cut)...\n" + text[-limit:]


class DataTools:
    def __init__(self, dataset_dir: Path, run_dir: Path):
        self.dataset_dir = Path(dataset_dir)
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.con = duckdb.connect()  # in memory; the Parquet files are only read
        self.dataset_tables = set()
        for f in sorted(self.dataset_dir.glob("*.parquet")):
            self.con.execute(
                f"CREATE VIEW \"{f.stem}\" AS SELECT * FROM read_parquet('{f.as_posix()}')")
            self.dataset_tables.add(f.stem.lower())
        self.n_scripts = 0

    # --- helpers ---------------------------------------------------------------
    @staticmethod
    def _check_sql(sql: str) -> str:
        """Allow a single SELECT/WITH query only, so the agent can read but not change data."""
        # Drop leading comments ("-- note" lines, /* blocks */) before checking the statement.
        sql = re.sub(r"^\s*(?:--[^\n]*(?:\n|$)|/\*.*?\*/\s*)*", "", sql, flags=re.DOTALL)
        sql = sql.strip().rstrip(";").strip()
        if ";" in sql:
            raise ValueError("Only one SQL statement per call.")
        if not re.match(r"^(SELECT|WITH)\b", sql, re.IGNORECASE):
            raise ValueError("Only SELECT (or WITH ... SELECT) queries are allowed.")
        return sql

    def _run(self, sql: str, fetch: str = "all"):
        """Run SQL with a timeout (DuckDB has no built-in one, so interrupt it).
        fetch: "all" -> list of rows, "df" -> DataFrame, "none" -> nothing."""
        timer = threading.Timer(QUERY_TIMEOUT_S, self.con.interrupt)
        timer.start()
        try:
            cur = self.con.execute(sql)
            return cur.fetchdf() if fetch == "df" else cur.fetchall() if fetch == "all" else None
        except duckdb.InterruptException:
            raise TimeoutError(
                f"Query stopped after {QUERY_TIMEOUT_S}s. Make it cheaper: filter rows before "
                "joining, join on fewer rows, or aggregate instead of returning every row.")
        finally:
            timer.cancel()

    # --- tools -----------------------------------------------------------------
    def preview_query(self, sql: str) -> str:
        try:
            q = self._check_sql(sql)
            df = self._run(f"SELECT * FROM ({q}) LIMIT {PREVIEW_ROWS}", fetch="df")
            # Fewer rows than the limit means we already have them all: no count query needed.
            total = (len(df) if len(df) < PREVIEW_ROWS
                     else self._run(f"SELECT count(*) FROM ({q})")[0][0])
        except Exception as e:
            return f"ERROR: {type(e).__name__}: {_clip(str(e), 1500)}"
        table = df.to_string(max_colwidth=60, index=False) if len(df) else "(no rows)"
        return f"Total rows: {total:,} (showing up to {PREVIEW_ROWS})\n{table}"

    def save_selection(self, sql: str, name: str) -> str:
        if not NAME_RE.match(name):
            return "ERROR: name must use only letters, digits, _ or - (max 64 characters)."
        # A selection named like a dataset table would replace that table in later queries,
        # so "papers" would silently mean the subset. Refuse it.
        if name.lower() in self.dataset_tables:
            return (f"ERROR: '{name}' is a dataset table name. Choose another name, "
                    f"e.g. '{name}_selection'.")
        path = self.run_dir / f"{name}.parquet"
        try:
            q = self._check_sql(sql)
            self._run(f"COPY ({q}) TO '{path.as_posix()}' (FORMAT parquet)", fetch="none")
            # Make the saved table queryable by name in later preview_query calls.
            self.con.execute(
                f"CREATE OR REPLACE VIEW \"{name}\" AS SELECT * FROM read_parquet('{path.as_posix()}')")
            n = self.con.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            cols = self.con.execute(f'DESCRIBE "{name}"').fetchall()
        except Exception as e:
            return f"ERROR: {type(e).__name__}: {_clip(str(e), 1500)}"
        col_text = ", ".join(f"{c[0]} ({c[1]})" for c in cols)
        return f"Saved {path.name}: {n:,} rows. Columns: {col_text}"

    def run_python(self, code: str) -> str:
        self.n_scripts += 1
        script = self.run_dir / f"step_{self.n_scripts:02d}.py"
        script.write_text(code, encoding="utf-8")  # kept for provenance
        before = {p.name for p in self.run_dir.iterdir()}
        try:
            r = subprocess.run([sys.executable, script.name], cwd=self.run_dir,
                               env=_script_env(self.dataset_dir),
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=PYTHON_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return f"ERROR: script took longer than {PYTHON_TIMEOUT_S}s and was stopped."
        new_files = sorted({p.name for p in self.run_dir.iterdir()} - before)
        out = [f"Exit code: {r.returncode}"]
        if r.stdout.strip():
            out.append("STDOUT:\n" + _clip(r.stdout))
        if r.stderr.strip():
            # Tracebacks are long; the last lines name the actual error.
            out.append("STDERR:\n" + _clip(r.stderr, 1500))
        if new_files:
            out.append("New files: " + ", ".join(new_files))
        return "\n".join(out)
