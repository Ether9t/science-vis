# Backend

Agents, tools and checks for both projects. Setup, data and run commands are in the [project README](../README.md).

## Structure

a = Multi-Agent Framework, b = LLM and AI Agent for Scientific Discovery, unmarked = both.

```
backend/
├── server.py                     # a. FastAPI: datasets, sessions, /api/ask
├── reproduce.py                  # b. user input to PDF report
├── replay_analysis.py            # b. re-run one analysis without an LLM
├── llm.py                        # Bedrock model, per-request key
├── instruction/                  # one prompt per agent
│   ├── planner.md                # a.
│   ├── research_planner.md       # b.
│   ├── report_writer.md          # b.
│   ├── data_analyst.md
│   ├── vis_designer.md
│   ├── evaluator.md              # a. + visualization standards
│   └── evaluator_report.md       # b. same, without interaction rules
├── agents/
│   ├── workflow.py               # a. LangGraph graph of one turn
│   ├── planner.py                # a. plan and reply
│   ├── research_planner.py       # b. plan the analyses
│   ├── report_writer.py          # b. write the report text
│   ├── report_tools.py           # b. figures, HTML, PDF
│   ├── data_analyst.py           # data files
│   ├── data_tools.py             # analyst tools
│   ├── vis_designer.py           # D3 chart code
│   ├── vis_tools.py              # render_check
│   ├── evaluator.py              # review (run_figure_evaluator: b.)
│   ├── agent_loop.py             # run, check, revise loop
│   ├── prompt_loader.py          # fills prompts
│   └── runtime/agentdata.py      # sql() for analyst scripts
└── tests/                        # one test per agent, on saved outputs
```

---

## Agents

### Planner (a.)

Decides what to run for each message and writes the final answer.

- **Input:** the user's message, recent chat, the previous turn's results.
- **Output:** an action with briefs, then the reply.

| Action | Briefs | When |
|---|---|---|
| `new_analysis` | analyst + designer | a new question |
| `revise_analysis` | analyst + designer | a follow-up that changes the data |
| `revise_chart` | designer | a follow-up that changes only how it is shown |
| `answer_from_previous` | none | earlier results already answer it |
| `clarify` / `out_of_scope` | none, plus a note | too vague / not about this dataset |

Code checks the action and briefs, and that every number in the reply appears in the results.

### Data Analyst

Queries the dataset and computes the data a chart needs.

- **Input:** the analyst brief, the dataset catalog.
- **Output:** the chart data as a JSON file (intermediate tables are saved as Parquet) and a handoff (status, files, method, key findings, caveats).

| Tool | What it does |
|---|---|
| `preview_query(sql)` | runs a `SELECT`, shows 20 rows |
| `save_selection(sql, name)` | saves a query result as Parquet |
| `run_python(code)` | runs a script, saves the chart JSON |

### Visualization Designer

Writes D3 code for the data and tests it until it renders cleanly.

- **Input:** the designer brief, the analyst's handoff, a summary of the data file.
- **Output:** chart code and a handoff.

| Function | What it does |
|---|---|
| chart code | D3 code, re-run on resize |
| `render_check(code, data_file)` | draws the chart in headless Chromium and reports problems |

Shares the visualization standards in `instruction/evaluator.md` with the Evaluator. Saves each version (`chart_vN.js/.png`), then `chart.js`, `chart.png`, `preview.html`.

### Evaluator

Reviews the finished chart before the user sees it.

- **Input:** the brief, both handoffs, the render report, a data summary, a screenshot.
- **Output:** a list of issues and a verdict.

The Evaluator answers fixed checks (JSON) and lists other issues. The web page shows the issues under the Evaluator step.

Where to edit the MUST and SHOULD rules:
- **The rules in the table below:** `## Visualization standards` in `instruction/evaluator.md` (written as MUST / SHOULD, shared with the Designer). For the Evaluator without interaction, `instruction/evaluator_report.md`.
- **The fixed checks** (claims, encodings, marks_merge, cut_off, warnings_confirmed, answers_brief): their questions are under `### Checks` in the same file; what counts as a problem is in `checks_to_issues` in `agents/evaluator.py`. Each problem is a MUST issue.
- **`render_check` problems:** `agents/vis_tools.py`; each one is a MUST issue.
- **The verdict:** in `agents/evaluator.py`, any MUST issue means revise.

| MUST fix (the chart is revised) | SHOULD fix (shown as a note) |
|---|---|
| Does not answer the question | Prefer the simplest chart form |
| Wrong chart form for the data's job | More than ~7 categorical colors |
| Invented or hidden data; bars not from zero; unnamed non-linear scale | One color family per chart |
| Reduction (filter, top-N) not stated on the chart | Thousands separators, readable ticks |
| Claim on the chart the data does not support | Quiet gridlines and borders |
| Same field shown by two channels (e.g. size and color) | Zoom/pan for dense charts |
| Colors not colorblind-safe; rainbow scales | Legend when color or size encodes data |
| Marks, axes or labels clipped or cut off | Filter or highlight to reduce clutter |
| No title or axis labels; overlapping labels | Isolated nodes handled deliberately |
| No tooltip or hover feedback; tooltip far from the pointer or outside the chart | Animations settle in a few seconds |
| Marks merge into an unreadable mass | Plain language in the chart text |
| Code errors, console errors, network calls, more than ~5,000 SVG elements | |
| Any problem `render_check` reports | |

### Research Planner (b.)

Splits a research question into several analyses, each with its own briefs.

- **Input:** the question, the dataset catalog.
- **Output:** a title, the approach, 2 to 6 analyses (sub-question, why, analyst brief, designer brief), and the parts the data cannot answer.

Code checks the plan (enough analyses, all fields filled, unique ids and sub-questions) and retries once; a plan that is still invalid stops the run.

### Evaluator (without interaction) (b.)

Reviews the figures of the report, which the reader cannot hover or click.

- **Input:** the same as the Evaluator.
- **Output:** the same as the Evaluator.

`run_figure_evaluator` in `evaluator.py` uses `instruction/evaluator_report.md` and skips the hover checks in `render_check`.

| Difference | Evaluator | Evaluator (without interaction) |
|---|---|---|
| Interaction rules | tooltip, hover feedback, zoom, filters | replaced by "reading without interaction" |
| Must fix | no tooltip or hover feedback | something needed to read the figure only on hover; missing legend; message marks unlabeled |
| `render_check` | tests hover and tooltip placement | draws and measures only |

The checks, issue format, verdict and revisions are the same.

### Report Writer (b.)

Writes the report text from the plan and every analysis's results.

- **Input:** the question, the plan, and per analysis the analyst's method, findings and caveats, the figure data (whole if small, else a summary), the Designer's description and the Evaluator's review.
- **Output:** JSON sections (summary, data, methods, one finding per analysis, discussion, limitations).

| Function | What it does |
|---|---|
| `write_report` | writes the report text |
| `report_tools.py` | renders the figures, builds the HTML and PDF |
| `reproduce.py` | runs the whole pipeline |
| `replay_analysis.py` | re-runs saved data steps, no LLM |

### Code checks and revisions

Code checks every agent's output, and problems are sent back for revision:

| Agent | What code checks | Revision |
|---|---|---|
| Planner | the action is known; the briefs it needs are filled; a follow-up has a previous turn; `clarify` and `out_of_scope` have a note; every number in the reply appears in the results | retries once |
| Data Analyst | every listed file exists; JSON is valid (no NaN), under 5 MB and within the limits (500 nodes, 3,000 links, 5,000 rows); status `ok` lists at least one file | same agent, up to 2 times (inner loop) |
| Visualization Designer | the delivered chart and data file exist; `render_check` passes at two sizes (no exceptions, clipped marks, overlapping text, marks piled at an edge, endless animation, missing hover response, misplaced tooltip, marks that vanish after hover); up to 6 `render_check` calls per run | same agent, up to 2 times (inner loop) |
| Evaluator | `render_check` problems and the answers to its fixed checks become issues; a reply without valid JSON is retried once | the owner of each must-fix issue (Visualization Designer or Data Analyst) runs again, up to 2 times (outer loop); after the last review the version with the fewest must-fix issues is delivered |
| Research Planner | 2 to 6 analyses; all fields filled; unique ids and sub-questions; `not_answerable` has an aspect and a reason | retries once |
| Report Writer | all sections present; one finding per analysis, in order; every number in the text appears in the results | retries once |

For example, a chart that throws an error is fixed in the inner loop; a chart that runs but has no title is sent back by the Evaluator in the outer loop.

---

## Tests

Each agent is tested on saved outputs of the agents before it (fixtures), so a test pays only for its own agent. Tests call the model and cost tokens. Fixtures: [tests/fixtures_data/README.md](tests/fixtures_data/README.md).

```bash
python backend/tests/test_data_analyst.py --dataset dataset      # 5 cases checked against DuckDB
python backend/tests/test_vis_designer.py                        # 4 cases from saved analyst outputs
python backend/tests/test_evaluator.py --dataset dataset         # saved charts vs. known problems
python backend/tests/test_planner.py --dataset dataset           # 7 plans + 1 reply
python backend/tests/test_research_planner.py --dataset teamsize # plans for the paper's questions
```

Add `--only 1,3` to run chosen cases.
