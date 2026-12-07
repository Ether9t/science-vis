# Reviewer notes (not agent output): what the Evaluator should find

Vertical bar chart, sorted, 2 render checks (v1 had labels outside the area; fixed).
Title, subtitle explaining the counting rule, tooltips with thousands separators.

Expected findings:
- **MUST (2. Integrity) - one variable encoded twice.** Bar color runs light-to-dark by rank,
  which repeats bar height. Use one color.
- SHOULD (4. Layout): long field names are rotated 45 degrees. A horizontal bar chart would keep
  them horizontal and readable.
- SHOULD (4. Layout): the Medicine bar reaches the top of the axis (110,998 vs. top tick 110,000).

## Render checks added after this run
`final_check.json` is the report from the run (it passed the checks that existed then).
Re-running the current `render_check` on `chart.js` (no LLM) also finds: nothing new (its rotated labels are skipped by the overlap check). The problems above need the Evaluator.
