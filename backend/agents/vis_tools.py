"""
Tools for the Visualization Designer.

    render_check(code, data_file)  run chart code in a headless browser with the real data;
                                   return a text report (errors, elements drawn, clipping,
                                   hover response, redraw at a second size) and save a
                                   screenshot for the Evaluator.
    summarize_data(path)           a short description of a data file (keys, counts, fields,
                                   value ranges, sample items) so the agent never needs the
                                   whole file in its prompt.

The chart code follows the frontend's rendering contract (see frontend VisPanel.tsx):
it is the body of  function (el, data, d3, width, height) { ... }.

Requires: pip install playwright && playwright install chromium
D3 is loaded from the frontend's own copy, so the check uses the same version users get.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
D3_PATH = ROOT / "frontend" / "node_modules" / "d3" / "dist" / "d3.min.js"

SIZES = [(960, 600), (600, 420)]  # main size (screenshot) + a second size for the redraw check
SETTLE_MS = 3000                  # time for animations (simulations, transitions) to settle
MAX_ELEMENTS = 5000               # same limit as the Visualization standards (evaluator.md)
CLIP_TOLERANCE_PX = 2
EDGE_ZONE = 0.15       # outer 15% of the width/height counts as "near the edge" for pile-ups
PILE_MIN, PILE_SHARE = 8, 0.05  # a pile-up = at least 8 marks and 5% of small marks at one x or y
OVERLAP_SHARE = 0.3    # text overlaps if more than 30% of the smaller box is covered

# Page that mimics VisPanel: a fixed-size container, the chart code run as a function body.
# The container is NOT at the top-left corner, as in the real app (sidebar, chat above it).
# A tooltip placed with event.pageX/pageY then lands in the wrong place, as it would for users.
EL_OFFSET = (300, 120)
PAGE = """<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0;font-family:system-ui,sans-serif}
body{padding:%(y)dpx 0 0 %(x)dpx}
#el{position:relative;width:%(w)dpx;height:%(h)dpx;overflow:hidden}</style></head>
<body><div id="el"></div></body></html>"""

RUN_CODE = """([code, data, w, h]) => {
  const el = document.getElementById('el');
  el.style.width = w + 'px'; el.style.height = h + 'px'; el.innerHTML = '';
  try { new Function('el', 'data', 'd3', 'width', 'height', code)(el, data, d3, w, h); return null; }
  catch (e) {
    // new Function adds 2 header lines, so line N in the stack is line N-2 of the agent's code.
    const m = String(e && e.stack || '').match(/<anonymous>:(\\d+):(\\d+)/);
    const where = m ? 'line ' + (parseInt(m[1]) - 2) + ' of the code: ' : '';
    return where + (e && e.name ? e.name + ': ' + e.message : String(e));
  }
}"""

MEASURE = """([tol]) => {
  const el = document.getElementById('el'), box = el.getBoundingClientRect();
  const all = el.querySelectorAll('*');
  let clipped = 0, examples = [];
  for (const n of all) {
    if (!(n instanceof SVGGraphicsElement || n instanceof HTMLElement)) continue;
    const r = n.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;
    const s = getComputedStyle(n);
    if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') continue;
    if (n.tagName === 'svg' || n.tagName === 'g' || n.tagName === 'DIV') continue;  // containers
    if (r.left < box.left - tol || r.top < box.top - tol ||
        r.right > box.right + tol || r.bottom > box.bottom + tol) {
      clipped++;
      if (examples.length < 3) examples.push(n.tagName + (n.textContent ? ' "' + n.textContent.trim().slice(0, 30) + '"' : ''));
    }
  }
  // Data marks = elements D3 bound data to (it stores it in __data__).
  const marks = [...el.querySelectorAll('*')].filter(n => n.__data__ !== undefined &&
      !(n.tagName === 'svg' || n.tagName === 'g'));
  return {elements: all.length, svg: el.querySelectorAll('svg').length,
          canvas: el.querySelectorAll('canvas').length, marks: marks.length,
          text: el.innerText.trim().slice(0, 200), clipped, examples};
}"""

# Layout problems code can detect for any chart type:
#  - pile-up: many small marks at exactly the same x (or y) near an edge, the sign of positions
#    being clamped to the border instead of laid out. Marks can also share a position because
#    their data values are nearly equal; the warning says so when it finds such a field;
#  - overlapping text: text boxes overlapping each other, or covered by a filled shape drawn
#    after (on top of) them. Thin lines (links, axes) are ignored.
LAYOUT = """([edgeZone, overlapShare]) => {
  const el = document.getElementById('el'), box = el.getBoundingClientRect();
  const visible = n => { const s = getComputedStyle(n), r = n.getBoundingClientRect();
    return s.display !== 'none' && s.visibility !== 'hidden' && parseFloat(s.opacity) > 0.05 &&
           r.width > 0 && r.height > 0; };
  const area = r => Math.max(0, r.width) * Math.max(0, r.height);
  const inter = (a, b) => area({width: Math.min(a.right, b.right) - Math.max(a.left, b.left),
                                height: Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top)});
  const all = [...el.querySelectorAll('*')].filter(visible);

  // Pile-up of small data marks along an edge.
  const small = all.filter(n => n.__data__ !== undefined && !['svg', 'g', 'text', 'line'].includes(n.tagName))
    .map(n => ({n, r: n.getBoundingClientRect()})).filter(m => m.r.width < 40 && m.r.height < 40);
  let pile = {count: 0}, piled = [];
  for (const axis of ['x', 'y']) {
    const size = axis === 'x' ? box.width : box.height, groups = new Map();
    for (const m of small) {
      const c = Math.round(axis === 'x' ? m.r.left + m.r.width / 2 - box.left : m.r.top + m.r.height / 2 - box.top);
      if (c < size * edgeZone || c > size * (1 - edgeZone)) groups.set(c, [...(groups.get(c) || []), m.n]);
    }
    for (const [at, nodes] of groups) if (nodes.length > pile.count) { pile = {count: nodes.length, axis, at}; piled = nodes; }
  }
  pile.of = small.length;
  // Marks can share a position because their data values are nearly equal rather than because
  // they were clamped. Find a numeric field that varies by less than 2% of its overall range
  // across the piled marks (but varies across the chart), so the warning can say so. Position
  // fields that d3's layouts write onto the data (x, y, vx, ...) say nothing about the data.
  pile.tied_by = null;
  const layoutFields = ['x', 'y', 'vx', 'vy', 'fx', 'fy', 'index'];
  const spread = (nodes, k) => { const v = nodes.map(n => n.__data__ && n.__data__[k]).filter(Number.isFinite);
    return v.length === nodes.length ? Math.max(...v) - Math.min(...v) : Infinity; };
  const first = piled[0] && piled[0].__data__;
  const keys = first && typeof first === 'object' ? Object.keys(first).filter(k => typeof first[k] === 'number' && !layoutFields.includes(k)) : [];
  for (const k of keys) {
    const range = spread(small.map(m => m.n), k);
    if (range > 0 && range < Infinity && spread(piled, k) <= 0.02 * range) { pile.tied_by = k; break; }
  }

  // Overlapping text. Rotated text is skipped: its upright bounding box is much larger than the
  // letters, so neighboring rotated labels would look overlapping when they are not.
  const rotated = n => { const m = n.getScreenCTM ? n.getScreenCTM() : null;
    return m && (Math.abs(m.b) > 1e-3 || Math.abs(m.c) > 1e-3); };
  const texts = all.filter(n => (n.tagName === 'text' && !rotated(n)) ||
      (n instanceof HTMLElement && [...n.childNodes].some(c => c.nodeType === 3 && c.textContent.trim())));
  const tb = texts.map(n => n.getBoundingClientRect());
  const label = n => '"' + n.textContent.trim().slice(0, 25) + '"';
  let textText = 0, textCovered = 0; const examples = [];
  for (let i = 0; i < texts.length; i++) {
    for (let j = i + 1; j < texts.length; j++) {
      if (texts[i].contains(texts[j]) || texts[j].contains(texts[i])) continue;
      const smaller = Math.min(area(tb[i]), area(tb[j]));
      if (smaller && inter(tb[i], tb[j]) > overlapShare * smaller) {
        textText++; if (examples.length < 3) examples.push(label(texts[i]) + ' / ' + label(texts[j]));
      }
    }
  }
  const shapes = all.filter(n => ['circle', 'rect', 'ellipse', 'polygon', 'path'].includes(n.tagName) &&
      getComputedStyle(n).fill !== 'none' && parseFloat(getComputedStyle(n).fillOpacity) > 0.3);
  for (let i = 0; i < texts.length; i++) {
    for (const s of shapes) {
      // Only shapes drawn after the text (later in the document = painted on top).
      if (!(texts[i].compareDocumentPosition(s) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
      if (texts[i].contains(s) || s.contains(texts[i])) continue;
      if (inter(tb[i], s.getBoundingClientRect()) > overlapShare * area(tb[i])) {
        textCovered++; if (examples.length < 3) examples.push(label(texts[i]) + ' covered by a ' + s.tagName);
        break;
      }
    }
  }
  return {pile, textText, textCovered, examples};
}"""

# Snapshot of everything visible on the page, to detect what changed when hovering.
SNAPSHOT = """() => [...document.querySelectorAll('body *')].map(n => {
  const s = getComputedStyle(n);
  return [n.tagName, s.display, s.visibility, s.opacity, s.fill, s.stroke,
          n.getAttribute && n.getAttribute('r'), n.textContent.length].join('|');
}).join(';;') + document.body.innerText"""

MARK_CENTERS = """([k]) => {
  const el = document.getElementById('el'), box = el.getBoundingClientRect();
  const marks = [...el.querySelectorAll('*')].filter(n => n.__data__ !== undefined &&
      !(n.tagName === 'svg' || n.tagName === 'g'));
  // Prefer marks with D3 hover listeners (D3 keeps them in node.__on), so a chart where only
  // some marks react to hover (e.g. points, not the lines between them) is tested on those.
  const hoverable = marks.filter(n => (n.__on || []).some(l =>
      /^(mouse(over|move|enter)|pointer(over|move|enter))$/.test(l.type)));
  const pool = hoverable.length ? hoverable : marks;
  const step = Math.max(1, Math.floor(pool.length / k));
  const pts = [];
  for (let i = 0; i < pool.length && pts.length < k; i += step) {
    const r = pool[i].getBoundingClientRect();
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    if (r.width > 0 && x > box.left && x < box.right && y > box.top && y < box.bottom) pts.push([x, y]);
  }
  // Canvas charts have no inspectable marks: hover a grid of points over the largest canvas.
  const canvas = [...el.querySelectorAll('canvas')].sort((a, b) =>
      b.width * b.height - a.width * a.height)[0];
  if (!marks.length && canvas) {
    const r = canvas.getBoundingClientRect();
    for (const fx of [0.25, 0.5, 0.75]) for (const fy of [0.25, 0.5, 0.75])
      pts.push([r.left + r.width * fx, r.top + r.height * fy]);
  }
  return {pts, hoverable: hoverable.length,
          titles: el.querySelectorAll('title').length};
}"""

# After the pointer leaves a mark, the mark must still be drawn: a handler that sets an
# attribute to NaN (for example by reading the wrong argument) makes the mark vanish.
PROBE = """([x, y]) => { const n = document.elementFromPoint(x, y);
  window.__probe = n; if (!n) return null; const r = n.getBoundingClientRect();
  return [r.width, r.height]; }"""
PROBE_AFTER = """() => { const n = window.__probe; if (!n) return null;
  const r = n.getBoundingClientRect();
  return {size: [r.width, r.height], tag: n.tagName,
          nan: [...n.attributes].filter(a => /NaN|undefined/.test(a.value)).map(a => a.name)}; }"""

# Positions of all elements, to tell when animations have stopped moving.
POSITIONS = """() => [...document.querySelectorAll('#el *')].slice(0, 3000).map(n => {
  const r = n.getBoundingClientRect(); return Math.round(r.x) + ',' + Math.round(r.y);
}).join(';')"""

def _load_data(data_file: Path):
    return json.loads(Path(data_file).read_text(encoding="utf-8"))


class RenderSetupError(RuntimeError):
    """The machine is not set up to render charts. Not a problem with any chart."""


def _require_playwright():
    """Raise RenderSetupError with install instructions if D3 or Playwright is missing."""
    if not D3_PATH.exists():
        raise RenderSetupError(f"D3 not found at {D3_PATH}. Run `npm install` in frontend/.")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise RenderSetupError("Playwright is not installed. Run `pip install playwright` "
                               "and `playwright install chromium`.")
    return sync_playwright


def check_setup():
    """Also check that Chromium starts. Agents call this once before starting, so a missing
    browser is never reported as a chart problem."""
    sync_playwright = _require_playwright()
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as e:
        raise RenderSetupError(f"Chromium could not start ({str(e).splitlines()[0][:150]}). "
                               f"Run `playwright install chromium`.")


def render_check(code: str, data_file: Path, screenshot: Path | None = None, hover: bool = True) -> dict:
    """Run chart code in Chromium with the real data. Returns a dict of results;
    report_text(result) turns it into the short text the agent sees.
    hover=False skips the hover and tooltip checks (for figures that are printed, not used).
    Setup problems (no D3, Playwright or Chromium) raise RenderSetupError."""
    sync_playwright = _require_playwright()
    try:
        data = _load_data(data_file)
    except Exception as e:
        return {"ok": False, "fatal": f"Could not read data file {Path(data_file).name}: {e}"}

    result = {"sizes": [], "console_errors": [], "blocked_requests": []}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            w0, h0 = SIZES[0]
            page = browser.new_page(viewport={"width": w0 + EL_OFFSET[0] + 40,
                                              "height": h0 + EL_OFFSET[1] + 40})
            # No network: the chart must not fetch scripts or data.
            page.route("**/*", lambda route: (result["blocked_requests"].append(route.request.url),
                                              route.abort()))
            page.on("console", lambda m: m.type == "error" and result["console_errors"].append(m.text[:200]))
            page.on("pageerror", lambda e: result["console_errors"].append(str(e)[:200]))
            page.set_content(PAGE % {"w": w0, "h": h0, "x": EL_OFFSET[0], "y": EL_OFFSET[1]})
            page.add_script_tag(path=str(D3_PATH))

            for i, (w, h) in enumerate(SIZES):
                err = page.evaluate(RUN_CODE, [code, data, w, h])
                settled_ms = _wait_until_still(page)
                m = page.evaluate(MEASURE, [CLIP_TOLERANCE_PX])
                m["settled_ms"] = settled_ms
                m["layout"] = page.evaluate(LAYOUT, [EDGE_ZONE, OVERLAP_SHARE])
                m.update({"width": w, "height": h, "exception": err})
                if i == 0:
                    m["hover"] = _hover_check(page) if hover else {
                        "tested": 0, "responded": True, "responses": 0, "hoverable_marks": 0,
                        "native_titles": 0, "tooltip_problems": []}
                    if screenshot:
                        page.locator("#el").screenshot(path=str(screenshot))
                result["sizes"].append(m)
        finally:
            browser.close()

    main = result["sizes"][0]
    problems = []   # clear failures: block the handoff, MUST issues for the Evaluator
    warnings = []   # possible problems code cannot decide alone: the Evaluator confirms them
    for s in result["sizes"]:
        tag = f"at {s['width']}x{s['height']}"
        if s["exception"]:
            msg = f"Exception: {s['exception']}"
            if msg not in problems:  # same error at both sizes: report once
                problems.append(msg)
        elif s["elements"] == 0:
            problems.append(f"Nothing was drawn {tag}.")
        if s["clipped"]:
            problems.append(f"{s['clipped']} element(s) outside the drawing area {tag} "
                            f"(e.g. {', '.join(s['examples'])}).")
        lay = s.get("layout", {})
        pile = lay.get("pile", {})
        if pile.get("count", 0) >= max(PILE_MIN, PILE_SHARE * pile.get("of", 0)):
            # A warning, not a problem: a heatmap column or a strip plot looks the same to code.
            tied = (f" The piled marks have nearly the same `{pile['tied_by']}`, so the pile may "
                    f"simply reflect the data." if pile.get("tied_by") else "")
            warnings.append(f"{pile['count']} of {pile['of']} small marks share "
                            f"{pile['axis']}={pile['at']}px near the edge {tag}.{tied} Check whether "
                            f"this is intended (e.g. a grid column, equal values); if positions were "
                            f"clamped to the border, lay them out instead.")
        if lay.get("textText") or lay.get("textCovered"):
            msg = (f"Overlapping text {tag}: {lay['textText']} text pair(s) overlap, "
                   f"{lay['textCovered']} text(s) covered by a shape drawn on top "
                   f"(e.g. {'; '.join(lay['examples'])}).")
            if not any(p.startswith("Overlapping text") for p in problems):  # report once
                problems.append(msg)
    if main["elements"] > MAX_ELEMENTS:
        problems.append(f"{main['elements']:,} elements drawn (limit {MAX_ELEMENTS:,}).")
    if result["console_errors"]:
        problems.append("Console errors: " + " | ".join(result["console_errors"][:3]))
    if result["blocked_requests"]:
        problems.append("Tried to load from the network (blocked): "
                        + ", ".join(result["blocked_requests"][:3]))
    canvas_only = main["canvas"] and not main["marks"]
    problems += main["hover"]["tooltip_problems"]
    if main["marks"] and not main["hover"]["responded"]:
        problems.append("Hovering over data marks changed nothing on the page (no tooltip or "
                        "highlight).")
    elif canvas_only:
        # Canvas pixels cannot be inspected like SVG elements: the checks are weaker, so code
        # only warns and the Evaluator judges from the screenshot.
        warnings.append("Drawn on canvas: marks cannot be inspected, so mark-based checks "
                        "(overlaps, pile-ups) did not run."
                        + (f" Hovering a 3x3 grid over the canvas changed the page at "
                           f"{main['hover']['responses']}/{main['hover']['tested']} points."
                           if main["hover"]["tested"] else ""))
    if main["elements"] and not main["marks"] and not canvas_only:
        problems.append("No data-bound marks found (draw marks with D3 data joins, e.g. "
                        ".data(...).join(...), or draw on a canvas, so they can be inspected "
                        "and hovered).")
    result["problems"] = problems
    result["warnings"] = warnings
    result["ok"] = not problems
    return result


def _wait_until_still(page, step_ms: int = 250) -> int | None:
    """Wait until nothing moves for two checks in a row (max SETTLE_MS).
    Returns the time it took, or None if it was still moving at the limit."""
    waited, last, still = 0, None, 0
    while waited < SETTLE_MS:
        page.wait_for_timeout(step_ms)
        waited += step_ms
        now = page.evaluate(POSITIONS)
        still = still + 1 if now == last else 0
        if still >= 2:
            return waited
        last = now
    return None


# Tooltip-like boxes shown right now: visible, absolutely or fixed positioned, with their own
# text. Returns their position and their distance from the pointer, and whether they stick
# out of the chart area (where they would be clipped).
TOOLTIPS = """([mx, my]) => {
  const el = document.getElementById('el'), box = el.getBoundingClientRect();
  const out = [];
  for (const n of el.querySelectorAll('*')) {
    if (!(n instanceof HTMLElement) || n.tagName === 'CANVAS') continue;
    const s = getComputedStyle(n), r = n.getBoundingClientRect();
    if (!['absolute', 'fixed'].includes(s.position) || s.display === 'none' ||
        s.visibility === 'hidden' || parseFloat(s.opacity) < 0.05 || r.width < 2 || r.height < 2) continue;
    if (![...n.childNodes].some(c => c.nodeType === 1 || (c.nodeType === 3 && c.textContent.trim()))) continue;
    if (!n.innerText.trim()) continue;
    const dx = Math.max(r.left - mx, 0, mx - r.right), dy = Math.max(r.top - my, 0, my - r.bottom);
    out.push({left: Math.round(r.left), top: Math.round(r.top), dist: Math.round(Math.hypot(dx, dy)),
              outside: r.left < box.left - 2 || r.top < box.top - 2 || r.right > box.right + 2 ||
                       r.bottom > box.bottom + 2,
              text: n.innerText.trim().slice(0, 30)});
  }
  return out;
}"""
TOOLTIP_FAR_PX = 150  # a tooltip farther than this from the pointer is "not near the mark"


def tooltip_problems(seen: list) -> list[str]:
    """From the tooltips seen at each hovered point (a list of lists), the placement problems."""
    problems = []
    boxes = [t for tips in seen for t in tips]
    outside = [t for t in boxes if t["outside"]]
    if outside:
        problems.append(f"The tooltip (e.g. \"{outside[0]['text'].replace(chr(10), ' ')}\") was drawn partly or fully "
                        f"outside the chart area, so it is cut off or invisible.")
    # A tooltip that follows the pointer but sits far from it has an offset: the usual cause
    # is event.pageX/pageY used as left/top inside the chart (not relative to the chart).
    # A panel that stays in one place is fine (a fixed info box).
    per_point = [tips for tips in seen if tips]
    if len(per_point) >= 2:
        first = [min(tips, key=lambda t: t["dist"]) for tips in per_point]
        moves = max(abs(a["left"] - b["left"]) + abs(a["top"] - b["top"]) for a in first for b in first)
        if moves > 30 and all(t["dist"] > TOOLTIP_FAR_PX for t in first):
            problems.append(f"The tooltip follows the pointer but appears about "
                            f"{first[0]['dist']}px away from it. Position it from d3.pointer(event, el) "
                            f"(coordinates inside the chart), not event.pageX/pageY or clientX/clientY.")
    return problems


def _hover_check(page, samples: int = 3) -> dict:
    """Hover a few data marks; report whether the page visibly changed (tooltip, highlight)."""
    found = page.evaluate(MARK_CENTERS, [samples])
    points = found["pts"]
    responded, seen, vanished = 0, [], []
    for x, y in points:
        page.mouse.move(1, 1)
        page.wait_for_timeout(100)
        before = page.evaluate(SNAPSHOT)
        page.mouse.move(x, y)
        page.wait_for_timeout(300)
        if page.evaluate(SNAPSHOT) != before:
            responded += 1
        seen.append(page.evaluate(TOOLTIPS, [x, y]))
        size = page.evaluate(PROBE, [x, y])
        page.mouse.move(1, 1)
        page.wait_for_timeout(400)
        after = page.evaluate(PROBE_AFTER)
        if size and after and size[0] > 0 and (after["nan"] or after["size"][0] == 0):
            vanished.append(after["tag"] + (f" (invalid {', '.join(after['nan'])})" if after["nan"] else ""))
    page.mouse.move(1, 1)
    return {"tested": len(points), "responded": responded > 0, "responses": responded,
            "hoverable_marks": found["hoverable"], "native_titles": found["titles"],
            "tooltip_problems": tooltip_problems(seen) + (
                [f"a mark disappears or gets an invalid attribute after the pointer leaves it "
                 f"({vanished[0]}): check the mouseleave/mouseout handler. In d3 v6+ handlers "
                 f"receive (event, d); the datum is the second argument."] if vanished else [])}


def report_text(r: dict, include_text: bool = True) -> str:
    """The short text report the agent sees (no image). include_text=False leaves out the
    preview of the chart's visible text, which is cut at 120 characters and can be mistaken
    for text cut off in the chart itself (the Evaluator sees the screenshot instead)."""
    if r.get("fatal"):
        return f"RENDER CHECK FAILED: {r['fatal']}"
    lines = ["RENDER CHECK: " + ("PASS" if r["ok"] else "PROBLEMS FOUND")]
    for s in r["sizes"]:
        lines.append(f"- {s['width']}x{s['height']}: {s['elements']:,} elements "
                     f"({s['marks']:,} data marks, {s['svg']} svg, {s['canvas']} canvas), "
                     f"{s['clipped']} outside the area")
    hv = r["sizes"][0].get("hover", {})
    if hv.get("tested"):
        lines.append(f"- hover: {hv['responses']}/{hv['tested']} sampled marks changed the page "
                     f"({hv['hoverable_marks']:,} marks have hover handlers"
                     + (f", {hv['native_titles']:,} <title> tooltips" if hv["native_titles"] else "")
                     + ")")
    if r["sizes"][0].get("settled_ms") is None:
        lines.append(f"- still moving after {SETTLE_MS / 1000:.0f}s (animation did not settle)")
    text = r["sizes"][0].get("text")
    if text and include_text:
        lines.append(f"- visible text starts: {text[:120]!r}")
    for p in r["problems"]:
        lines.append(f"PROBLEM: {p}")
    for w in r.get("warnings", []):
        lines.append(f"WARNING (check the chart): {w}")
    return "\n".join(lines)


def _num(x) -> str:
    """Thousands separators only for large numbers, so years stay "2000", not "2,000"."""
    return f"{x:,}" if abs(x) >= 10000 else str(x)


def summarize_data(path: Path, samples: int = 3) -> str:
    """Describe a JSON data file compactly: structure, list lengths, fields and ranges."""
    data = _load_data(path)

    def describe_list(name, items):
        out = [f"- `{name}`: list of {len(items):,} items"]
        dicts = [x for x in items if isinstance(x, dict)]
        if dicts:
            fields = {}
            for d in dicts:
                for k, v in d.items():
                    fields.setdefault(k, []).append(v)
            for k, vals in fields.items():
                present = [v for v in vals if v is not None]
                nums = [v for v in present if isinstance(v, (int, float)) and not isinstance(v, bool)]
                if nums and len(nums) == len(present):
                    info = f"number, {_num(min(nums))} to {_num(max(nums))}"
                else:
                    distinct = len({json.dumps(v, sort_keys=True) for v in present})
                    info = f"{type(present[0]).__name__ if present else 'empty'}, {distinct:,} distinct"
                missing = len(vals) - len(present) + (len(dicts) - len(vals))
                if missing:
                    info += f", {missing:,} missing"
                out.append(f"    - {k}: {info}")
            for d in dicts[:samples]:
                out.append(f"    sample: {json.dumps(d, ensure_ascii=False)[:160]}")
        return out

    lines = [f"File `{Path(path).name}`:"]
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, list):
                lines += describe_list(k, v)
            else:
                lines.append(f"- `{k}`: {json.dumps(v, ensure_ascii=False)[:120]}")
    elif isinstance(data, list):
        lines += describe_list("(top level)", data)
    return "\n".join(lines)
