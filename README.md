# Science

Ask a question about a research dataset. 

## Multi-Agent Framework
Based on the [OpenAlex's data](https://openalex.org/).

```
user input
└── Planner                       plans the work
    ├── Data Analyst              generates data files
    ├── Visualization Designer    generates the chart
    ├── Evaluator                 reviews the chart
    └── Planner                   writes the answer
```

- **Agents work in turns:** each agent hands its result to the next one, and ordinary Python rules in `backend/agents/workflow.py` pick who runs next (LangGraph).
- **Computation:** the Data Analyst runs SQL and Python scripts, and every script and output file is kept in `runs/`.
- **Charts:** the Designer writes D3 code that the browser runs on the data.

Agents, tools, checks and tests: [backend/README.md](backend/README.md).

### Status

| Task | State |
|---|---|
| T1 Agentic workflow | done |
| T2 Web interface | done |
| T3 Standard chart | done |
| T3 Network, algorithmic layout | done |
| T3 Advanced layout | incomplete: asked to group fields by domain, the agents drew a force layout colored by domain |

## LLM and AI Agent for Scientific Discovery

Based on [the paper](https://www.nature.com/articles/s41586-019-0941-9)'s data.

```
user input
└── Research Planner                    plans several analyses
    ├── Data Analyst                    generates data files (reused)
    ├── Visualization Designer          generates the figures (reused)
    ├── Evaluator (without interaction) reviews the figures (reused)
    └── Report Writer                   writes the report
```

Agents, tools, checks and tests: [backend/README.md](backend/README.md).

### Status

| Task | State |
|---|---|
| T1 Paper reproduction: PDF report with written analysis and figures | done: 4 analyses, 4 figures (A3's figure has 2 open issues) |
| Scripts, intermediate data, reproduction instructions | done: every SQL step and script, data files, appendix commands; A1 replayed with identical output |
| Finding: larger teams are less disruptive | reproduced |
| Finding: the gap grows with impact | reproduced |
| Finding: large teams cite recent, popular work; small teams older, less popular work | direction matches, effects are small |
| Finding: citations and delayed attention by team size | not covered |
| Finding: also holds for patents and software; controls for topic and within people; trend over time | not possible: the data has papers only, with no year or field |

## Project structure

```
.
├── scripts/
│   ├── download_works.py  # 1. download papers from the OpenAlex API
│   ├── flatten.py         # 2. raw JSON to Parquet tables
│   └── build_catalog.py   # 3. profile the tables into catalog.json
├── data/
│   ├── raw/works.jsonl.gz
│   └── clean/
│       ├── dataset/       # Multi-Agent Framework: UMN papers; *.parquet, catalog.json, description.md
│       └── teamsize/      # Scientific Discovery: papers.parquet, disruption_all.parquet, catalog.json
├── backend/               # agents, web API, reproduce.py; see backend/README.md
├── frontend/              # React + TypeScript + Vite + D3
│   └── src/
│       ├── App.tsx            # sessions, chat, streaming
│       ├── api.ts             # backend calls
│       └── components/
│           ├── Chat.tsx       # messages, markdown, steps, chart runner
│           ├── Setup.tsx      # dataset picker, summary, API key
│           └── Sidebar.tsx    # new / open / rename / delete chats
├── runs/                  # agent runs and saved sessions
└── requirements.txt
```

---

## Setup

```bash
pip install -r requirements.txt
playwright install chromium
cd frontend && npm install && cd ..
```

### 1. Build the data

a. Multi-Agent Framework: download the papers and flatten them into tables.

```bash
# macOS/Linux:  export OPENALEX_API_KEY=your_key
# Windows:      set OPENALEX_API_KEY=your_key
python scripts/download_works.py
python scripts/flatten.py
```

b. LLM and AI Agent for Scientific Discovery: the tables are in `data/clean/teamsize/`.

### 2. Build the dataset catalog

```bash
python scripts/build_catalog.py dataset      # a. Multi-Agent Framework
python scripts/build_catalog.py teamsize     # b. LLM and AI Agent for Scientific Discovery
```

Writes `catalog.json` in the dataset folder: types, row counts, ranges and sample values measured from the data, which the agents read. `description.md` in the same folder is optional: hand-written notes on what the dataset covers and its pitfalls, added to the agents' prompts.

### 3. Run the whole workflow

You need an AWS Bedrock API key (Claude Haiku 4.5). The file you start decides which project runs:

| You run | Project | What happens |
|---|---|---|
| `backend/server.py` (+ the frontend) | Multi-Agent Framework | question to interactive chart, with follow-ups |
| `backend/reproduce.py` | Scientific Discovery | question to PDF report, no interface |
| `backend/replay_analysis.py` | Scientific Discovery | re-runs one saved analysis without an LLM |

a. Multi-Agent Framework (dataset `dataset`). Start two terminals:

```bash
python backend/server.py          # API on http://127.0.0.1:8000
```
```bash
cd frontend && npm run dev        # open http://localhost:5173
```

Pick the dataset, paste the key, and ask. The questions used:

1. How has the number of UMN publications changed over the years?
2. Make it a bar chart and only show 2010 onward.
3. Which year had the most papers?
4. Show the co-authorship network of the 50 most prolific UMN researchers.
5. How do UMN's research fields cite each other? Group them by domain and field so the connections are readable.

b. LLM and AI Agent for Scientific Discovery (dataset `teamsize`). One command, no interface:

```bash
python backend/reproduce.py --dataset teamsize --question "How does team size influence the balance between disruptive innovation and developmental research in science and technology?"
```

The Research Planner splits this question into four analyses:

- A1. What is the relationship between team size and disruption scores across all papers?
- A2. Does the team size–disruption relationship differ for high-impact versus low-impact research?
- A3. How does the age and popularity of referenced work vary with team size, and does this explain disruption patterns?
- A4. What is the distribution of team sizes across all papers, and what fraction of research is conducted by teams of each size?

Options:

```bash
python backend/reproduce.py --dataset teamsize --plan runs/reproduce_<time>/plan.json     # reuse a saved plan
python backend/reproduce.py --dataset teamsize --plan <plan.json> --only A1               # one analysis
python backend/reproduce.py --dataset teamsize --report-only runs/reproduce_<time>        # rewrite the report text
python backend/replay_analysis.py runs/reproduce_<time>/A1/analyst_r0 --dataset teamsize  # re-run one analysis without an LLM
```

---
 
### Sessions

Each conversation is saved in its own folder, so a server restart keeps follow-up context.
The agent folders inside a turn are the same ones the tests produce. The left panel lists the saved
chats (new, open, rename, delete); the main page shows the conversation with each chart under its reply.

```
runs/sessions/<session id>/
├── session.json    # dataset, turn count, what follow-up questions build on
├── chat.json       # every question and reply
└── turn_001/       # one folder per question
    ├── turn.json   # question, reply, steps, tokens, time, Evaluator's review
    ├── plan.json   # Planner: action, briefs, note, tokens
    ├── reply.json  # Planner: reply text, number check, tokens
    ├── final/      # the chart the user saw: chart.js, chart.png, preview.html, data file
    ├── analyst_r0/     # step_NN.py, .parquet, data files, transcript.json
    ├── designer_r0/    # chart_vN.js / .png / _check.json for every version, chart.png, preview.html
    └── evaluator_r0/   # eval_chart.png, evaluation.json   (r1, r2 = revision rounds)
```

---

## Data

The dataset is the OpenAlex works with at least one author at one chosen institution, including its sub-units (set `INSTITUTION_ID` in `scripts/download_works.py`). The example here is the University of Minnesota, downloaded December 2026. The tables are in `data/clean/dataset/` and link to `papers` by `paper_id` (`citing_id` in `paper_references`).

| Table | One row per | Rows (example) | What it has |
|---|---|---|---|
| `papers` | paper | 421,538 | title, year, type, journal, citation count, number of authors and references, abstract (missing for 36%) |
| `paper_author_affil` | paper, author, institution | 3,466,920 | author name and order, institution and country, `is_focal_inst` (true for the chosen institution) |
| `paper_references` | citation | 11,706,714 | `citing_id` (a paper in the dataset), `cited_id` (often outside the dataset) |
| `paper_topics` | paper, topic (up to 3 per paper) | 1,227,978 | topic, subfield, field, domain, score, `is_primary` |
| `paper_citations_by_year` | paper, year | 2,043,101 | citations received that year (last ~10 years only) |
4,174,022 | `team_size`, `citations`, `disruption`, `reference_age`, `reference_popularity` |
| `disruption_all` | paper | 25,988,101 | `disruption` only |
