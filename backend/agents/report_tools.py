"""
Plain-code tools for the LLM and AI Agent for Scientific Discovery report (no LLM):

    render_figure(code, data_file, out_png)        chart code -> print-quality PNG (2x pixels)
    export_steps(analyst_dir)                      the Data Analyst's SQL + scripts, in order
    build_html(report, figures, appendix)          the report as one HTML page
    html_to_pdf(html_file, pdf_file)               print that page to PDF (Chromium)

Charts use the same contract and the same D3 file as everywhere else
(function (el, data, d3, width, height)), rendered by Playwright like render_check.
"""

import html
import json
import re
from pathlib import Path

from agents import vis_tools

FIGURE_SIZE = (960, 600)   # same as the main size the Designer and Evaluator saw
FIGURE_SCALE = 2           # 2x pixels, so the figure stays sharp in print

# Our own page and runner (same chart contract as vis_tools), so changes to vis_tools'
# page cannot break the report.
FIGURE_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<style>html,body{{margin:0;font-family:system-ui,sans-serif}}
#el{{position:relative;width:{w}px;height:{h}px;overflow:hidden}}</style></head>
<body><div id="el"></div></body></html>"""

RUN_CHART = """([code, data, w, h]) => {
  const el = document.getElementById('el');
  try { new Function('el', 'data', 'd3', 'width', 'height', code)(el, data, d3, w, h); return null; }
  catch (e) { return (e && e.name ? e.name + ': ' + e.message : String(e)); }
}"""


def render_figure(code: str, data_file: Path, out_png: Path) -> str | None:
    """Render the chart once at FIGURE_SIZE with 2x pixels. Returns an error text, or None."""
    from playwright.sync_api import sync_playwright
    data = vis_tools._load_data(Path(data_file))
    w, h = FIGURE_SIZE
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": w + 40, "height": h + 40},
                                    device_scale_factor=FIGURE_SCALE)
            page.route("**/*", lambda route: route.abort())  # no network, as in render_check
            page.set_content(FIGURE_PAGE.format(w=w, h=h))
            page.add_script_tag(path=str(vis_tools.D3_PATH))
            err = page.evaluate(RUN_CHART, [code, data, w, h])
            vis_tools._wait_until_still(page)
            if err:
                return str(err)
            page.locator("#el").screenshot(path=str(out_png))
        finally:
            browser.close()
    return None


def export_steps(analyst_dir: Path) -> list[dict]:
    """The Data Analyst's data steps in the order it ran them, from its transcript:
    [{"kind": "sql", "name", "sql"} | {"kind": "python", "file"}]. Also writes them as
    steps.sql + the step_XX.py files already in the folder, so a reader can follow them."""
    analyst_dir = Path(analyst_dir)
    t = json.loads((analyst_dir / "transcript.json").read_text(encoding="utf-8"))
    steps, n_py, sql_text = [], 0, []
    for m in t.get("messages", []):
        for call in m.get("tool_calls", []) or []:
            if call["name"] == "save_selection":
                a = call["args"]
                steps.append({"kind": "sql", "name": a.get("name"), "sql": a.get("sql")})
                sql_text.append(f"-- saved as {a.get('name')}.parquet\n{a.get('sql', '').strip()};\n")
            elif call["name"] == "run_python":
                n_py += 1
                steps.append({"kind": "python", "file": f"step_{n_py:02d}.py"})
    if sql_text:
        (analyst_dir / "steps.sql").write_text("\n".join(sql_text), encoding="utf-8")
    return steps


# --- HTML / PDF -----------------------------------------------------------------------
CSS = """
body { font-family: "Segoe UI", Arial, sans-serif; font-size: 10.5pt; line-height: 1.5;
       color: #1f2328; max-width: 7in; margin: 0 auto; }
h1 { font-size: 20pt; line-height: 1.25; margin: 0 0 4pt; }
h2 { font-size: 13.5pt; margin: 18pt 0 6pt; border-bottom: 1px solid #d0d7de; padding-bottom: 3pt; }
h3 { font-size: 11.5pt; margin: 14pt 0 4pt; }
.meta { color: #59636e; font-size: 9pt; margin-bottom: 14pt; }
.question { background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 6px; padding: 8pt 10pt; }
figure { margin: 10pt 0 14pt; break-inside: avoid; }
figure img { width: 100%; border: 1px solid #e5e7eb; }
figcaption { font-size: 9pt; color: #59636e; margin-top: 4pt; }
.missing { color: #9a3412; font-style: italic; }
table { border-collapse: collapse; width: 100%; font-size: 8.5pt; margin: 6pt 0; }
th, td { border: 1px solid #d0d7de; padding: 3pt 5pt; text-align: left; vertical-align: top; }
th { background: #f6f8fa; }
code, pre { font-family: Consolas, "Courier New", monospace; font-size: 8.5pt; }
pre { background: #f6f8fa; padding: 6pt; white-space: pre-wrap; }
.appendix { break-before: page; }
"""


def _paras(text) -> str:
    """Plain text with blank-line paragraphs -> escaped <p> elements."""
    if isinstance(text, list):
        return "<ul>" + "".join(f"<li>{html.escape(str(x))}</li>" for x in text) + "</ul>"
    parts = [p.strip() for p in str(text or "").split("\n\n") if p.strip()]
    return "".join(f"<p>{html.escape(p)}</p>" for p in parts)


def build_html(report: dict, question: str, figures: dict, appendix_html: str, meta: str) -> str:
    """report: the Report Writer's JSON. figures: analysis id -> (relative png path or None,
    figure number). The appendix is written by code, not by the LLM."""
    e = html.escape
    out = [f"<!doctype html><html><head><meta charset='utf-8'><title>{e(report.get('title') or '')}"
           f"</title><style>{CSS}</style></head><body>",
           f"<h1>{e(report.get('title') or 'Report')}</h1><div class='meta'>{e(meta)}</div>",
           f"<div class='question'><b>Research question.</b> {e(question)}</div>",
           "<h2>Summary</h2>" + _paras(report.get("summary")),
           "<h2>Data</h2>" + _paras(report.get("data")),
           "<h2>Methods</h2>" + _paras(report.get("methods")),
           "<h2>Findings</h2>"]
    for f in report.get("findings", []):
        out.append(f"<h3>{e(f.get('heading') or f.get('id') or '')}</h3>" + _paras(f.get("text")))
        png, num = figures.get(f.get("id"), (None, None))
        if png:
            # The code numbers figures; drop a "Figure 2:" the writer may have put in front.
            caption = re.sub(r"^\s*fig(ure)?\.?\s*\d+\s*[.:]\s*", "", str(f.get("caption") or ""), flags=re.I)
            out.append(f"<figure><img src='{e(png)}'><figcaption><b>Figure {num}.</b> "
                       f"{e(caption)}</figcaption></figure>")
        else:
            out.append("<p class='missing'>No figure: this analysis did not produce a chart.</p>")
    out += ["<h2>Discussion</h2>" + _paras(report.get("discussion")),
            "<h2>Limitations</h2>" + _paras(report.get("limitations")),
            appendix_html, "</body></html>"]
    return "\n".join(out)


def html_to_pdf(html_file: Path, pdf_file: Path):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(Path(html_file).resolve().as_uri())  # file:// so relative image paths work
            page.wait_for_load_state("load")
            page.pdf(path=str(pdf_file), format="Letter", print_background=True,
                     display_header_footer=True, header_template="<span></span>",
                     footer_template="<div style='font-size:8px;width:100%;text-align:center;"
                                     "color:#888'><span class='pageNumber'></span> / "
                                     "<span class='totalPages'></span></div>",
                     margin={"top": "0.8in", "bottom": "0.8in", "left": "0.8in", "right": "0.8in"})
        finally:
            browser.close()
