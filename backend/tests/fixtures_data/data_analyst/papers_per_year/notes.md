# Known issues (reviewer notes, not agent output)

- **Both caveats are unsupported guesses.** They attribute the 2022-2024 decrease to
  "publication delays and lag in data collection" and say 2024 "may still be incomplete".
  The data does not show either: it is current to 2026-12-04, so 2024 is a complete year.
  The prompt rule against explaining causes did not prevent this (Claude Haiku 4.5).
- The data file itself (`papers_per_year.json`) is correct: the test check matched every
  count against direct SQL.
- Use: chart input for the Visualization agent; negative example for the Evaluator
  (it should flag the two caveats).
