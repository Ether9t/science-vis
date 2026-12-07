"""
Load agent prompts from backend/instruction/*.md and fill in their placeholders.

Placeholders are a single lowercase name in braces: {catalog}, {max_nodes}.
Other braces in the prompt (JSON examples like {"status": ...} or {id, label}) don't match
that pattern and are left alone.

load_prompt checks both directions, so mistakes fail loudly instead of silently:
  - a placeholder in the file with no value passed  -> error
  - a value passed that the file never uses          -> error (usually a typo)
"""

import json
import re
from pathlib import Path

PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")

# backend/agents/prompt_loader.py -> backend/instruction/
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "instruction"


def load_prompt(name: str, **values) -> str:
    """load_prompt("data_analyst", catalog=..., max_nodes=500) -> filled prompt text."""
    text = (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
    needed = set(PLACEHOLDER.findall(text))
    missing = needed - values.keys()
    unused = values.keys() - needed
    if missing or unused:
        problems = []
        if missing:
            problems.append(f"no value for {sorted(missing)}")
        if unused:
            problems.append(f"not in the prompt: {sorted(unused)}")
        raise ValueError(f"Prompt '{name}.md': " + "; ".join(problems))
    # Fill in one pass, so a value that itself contains "{...}" (e.g. the catalog text)
    # is never treated as a placeholder.
    return PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), text)


def load_section(name: str, heading: str) -> str:
    """One "## heading" section of a prompt file (up to the next "## " heading), without the
    heading line. Lets one agent be shown part of another agent's prompt, e.g. the
    Visualization Designer sees the Evaluator's "Visualization standards"."""
    lines = (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8").splitlines()
    try:
        start = lines.index(f"## {heading}") + 1
    except ValueError:
        raise ValueError(f"Prompt '{name}.md' has no section '## {heading}'.")
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n".join(lines[start:end]).strip()


SAMPLE_ROWS = 2      # sample rows per table in the summary
SAMPLE_VALUE_LEN = 40


def _short(value) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= SAMPLE_VALUE_LEN else text[:SAMPLE_VALUE_LEN] + '..."'


def catalog_summary(catalog_path: Path) -> str:
    """A compact text version of catalog.json, short enough to send on every call.
    Includes a few sample rows per table so the agent sees real ID formats and values."""
    cat = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
    lines = [f"Dataset: {cat['dataset']}", ""]
    # Optional hand-written notes next to the catalog: what the dataset is, what key
    # columns mean. Things the measured statistics cannot tell.
    notes = Path(catalog_path).with_name("description.md")
    if notes.exists():
        lines += [notes.read_text(encoding="utf-8").strip(), ""]
    for tname, t in cat["tables"].items():
        lines.append(f"### {tname} ({t['n_rows']:,} rows)")
        for cname, c in t["columns"].items():
            parts = [c["type"]]
            if c.get("null_pct"):
                parts.append(f"{c['null_pct']:.0f}% missing")
            if "min" in c:
                parts.append(f"range {c['min']}-{c['max']}, median {c['median']}")
            if "top_values" in c:
                top = ", ".join(f"{v['value']} ({v['count']:,})" for v in c["top_values"][:5])
                parts.append(f"common: {top}")
            elif c.get("approx_distinct"):
                parts.append(f"~{c['approx_distinct']:,} distinct")
            lines.append(f"- {cname}: " + "; ".join(parts))
        samples = t.get("sample_rows", [])[:SAMPLE_ROWS]
        if samples:
            lines.append("Sample rows:")
            for row in samples:
                lines.append("  {" + ", ".join(f"{k}: {_short(v)}" for k, v in row.items()) + "}")
        lines.append("")
    shared = cat.get("columns_in_multiple_tables", {})
    if shared:
        lines.append("Columns in several tables (possible join keys): "
                     + ", ".join(f"{c} ({', '.join(ts)})" for c, ts in shared.items()))
    return "\n".join(lines)
