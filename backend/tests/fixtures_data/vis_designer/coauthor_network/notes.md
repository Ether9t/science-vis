# Reviewer notes (not agent output): what the Evaluator should find

Force-directed network of 280 authors, 5 render checks. Good parts: title, subtitle, legend,
footer stating the reduction, hover highlights an author's collaborators, viridis colors.

Expected findings:
- **MUST (6. Dense data) - hairball.** A solid gray block on the left: link width encodes shared
  papers (up to 1,451), so the heaviest links merge into one shape. Owner: partly the **Data
  Analyst** (inflated weights, see data_analyst/coauthor_network/notes.md), partly the
  **Designer** (linear link width, no thinning or thresholding of links).
- **MUST (2. Integrity) - one variable encoded twice.** Node size and node color both show the
  number of collaborators.
- **MUST (4. Layout) - overlapping text.** The legend label "Node size = collaborators" is
  overlapped by its own legend circle.
- SHOULD (6. Dense data): the layout is still moving after 3 seconds.
- Minor: the footer's "originally 500 authors, 6,085 edges" is an intermediate step of the
  analyst's method, not the original network (about 16,000 authors); misleading as a baseline.

## Render checks added after this run
`final_check.json` is the report from the run (it passed the checks that existed then).
Re-running the current `render_check` on `chart.js` (no LLM) also finds: **overlapping text** (legend "Node size = collaborators" / "72"). This chart would now be sent back before reaching the Evaluator.
