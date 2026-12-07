# Reviewer notes (not agent output): what the Evaluator should find

Force-directed network of 329 papers (159 links, 174 with no links), 4 render checks.
Good parts: title states the filter, hover highlights citing and cited papers.

Expected findings:
- **MUST (6. Dense data / 4. Layout) - nodes piled on the border.** About 150 nodes form lines
  along the bottom and right edges. v1 and v2 had nodes outside the area; v3 "fixed" this by
  clamping positions to the border, so isolated papers piled up there. Passes render_check,
  but the layout is broken.
- **MUST (4. Layout) - clipped marks.** Circles are cut off along the top edge of the plot.
- SHOULD (6. Dense data): isolated nodes are not handled deliberately (e.g. a separate area, or
  hidden with a note). Owner: partly the **Data Analyst** (a reduction that left half the nodes
  unlinked, see data_analyst/citation_network/notes.md).
- SHOULD (4. Layout): the color legend is laid out badly (gradient detached from its
  parentheses).
- SHOULD (6. Dense data): the layout is still moving after 3 seconds.

## Render checks added after this run
`final_check.json` is the report from the run (it passed the checks that existed then).
Re-running the current `render_check` on `chart.js` (no LLM) also finds: **nodes piled up at the edge** (45 of 329 at 960x600, 23 at 600x420). This chart would now be sent back before reaching the Evaluator.
