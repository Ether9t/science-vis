# Fixtures: saved agent outputs

Each agent is developed and tested on **saved outputs of the agents before it**, so a test
only pays for the agent being tested. Fixtures are loaded and saved with `../fixtures.py`.

## Rules

- **Never edited.** `brief.txt`, `handoff.json` and all output files are exactly what the
  agent produced in a real run (Claude Haiku 4.5 via Bedrock). The only thing removed from a
  handoff is the two fields the harness adds afterwards (`reported_status`, `verified`).
- **Known problems go in `notes.md`**, written by a person. These notes are for developers
  and for testing the Evaluator (they list what it should find). No agent reads them.
- **`inputs.json`** records which fixture a run was built from.

## Layout

```
data_analyst/<name>/   brief.txt, handoff.json, the data files the handoff lists, notes.md?
vis_designer/<name>/   brief.txt, handoff.json, chart.js (delivered code), chart.png
                       (screenshot), final_check.json (render report from the run), the data
                       file, inputs.json, notes.md
```

## Current fixtures

### data_analyst (one test run)

| Fixture | Content | Notes |
|---|---|---|
| `papers_per_year` | 25 rows | counts correct; both caveats are unsupported guesses |
| `top_fields` | 10 rows | none |
| `coauthor_network` | 280 nodes, 2,859 weighted links | link weights likely inflated by duplicate author rows; large author lists not excluded |
| `citation_network` | 329 nodes, 159 links | 174 nodes have no links (weak reduction choice) |
| `impossible_gender` | handoff only, status `failed` | none (correct "not possible" answer) |

### vis_designer (built from the data_analyst fixture of the same name)

| Fixture | Chart | Main problems (see notes.md) |
|---|---|---|
| `papers_per_year` | line chart | subtitle repeats the analyst's unsupported caveat |
| `top_fields` | vertical bar chart | color repeats bar height; rotated labels |
| `coauthor_network` | force-directed network | hairball from heavy links; size and color both show degree; overlapping legend text |
| `citation_network` | force-directed network | nodes clamped into lines along the edges; clipped circles |

`final_check.json` is the render report from the run itself. `render_check` has since gained
checks for overlapping text and marks piled at the edge; tests re-run it on `chart.js` (no LLM
call) to get a current report and screenshot. Each `notes.md` says what the current checks add.

## Commands

```bash
python backend/tests/fixtures.py list
python backend/tests/fixtures.py save runs/data_test_<time>/case_3 data_analyst coauthor_network
python backend/tests/fixtures.py save runs/vis_test_<time>/case_3_coauthor_network vis_designer coauthor_network --input data_analyst/coauthor_network
```

Replacing a fixture deletes its `notes.md` (the notes described the old output).
