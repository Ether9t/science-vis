# Reviewer notes (not agent output): what the Evaluator should find

Line chart, 1 render check. Technically clean: title, axis labels with units, zero baseline,
thousands separators, colorblind-safe blue, tooltips on every point.

Expected findings:
- **MUST (2. Integrity) - unsupported claim on the chart.** The subtitle says "2022-2024 may
  reflect publication delays and incomplete data collection". This comes from the Data Analyst's
  unsupported caveat (see data_analyst/papers_per_year/notes.md): the data is current to
  2026-12-04, so these years are complete. Owner: **Data Analyst** (caveat), and the Designer
  printed it unchecked.
- SHOULD (4. Layout): the y-axis ends at the maximum (17,907) instead of a rounded value, so the
  2021 point touches the top of the plot and the top of the axis has no label.
- Minor (4. Layout): year labels every 2 years are slightly crowded; every 5 would be calmer.

## Render checks added after this run
`final_check.json` is the report from the run (it passed the checks that existed then).
Re-running the current `render_check` on `chart.js` (no LLM) also finds: nothing new. The problems above need the Evaluator.
