// Shapes shared with the backend (see backend/server.py).

export type Role = "user" | "assistant" | "error";

export interface Message {
  role: Role;
  text: string;
}

/** A message in the chat window. Replies may carry a chart (hasChart), already loaded (vis) or saved on the server (turn). */
/** One finished step of an agent, shown in the chat while the rest still runs. */
export interface Step {
  agent: string;
  status: string;
  summary: string;
  seconds: number | null;
  tokens: number;
  issues?: Issue[];    // the Evaluator's review
}

export interface Issue {
  severity: "MUST" | "SHOULD";
  rule: string;
  owner: string;
  problem: string;
  fix: string;
}

export interface ChatMessage extends Message {
  turn?: number;
  hasChart?: boolean;
  vis?: Vis | null;
  steps?: Step[];      // what the agents have done so far (live replies only)
  pending?: boolean;   // the agents are still working on this reply
}

export interface SessionInfo {
  id: string;
  title: string;
  dataset: string;
  updated: string;
  turns: number;
}

export interface Vis {
  /** JS body of function (el, data, d3, width, height) */
  code: string;
  data: unknown;
}

export interface DatasetInfo {
  name: string;
  description: string;
  n_tables: number;
  n_rows: number | null;
  has_catalog: boolean;
}

export interface DatasetSummary {
  name: string;
  generated_at: string;
  n_rows: number;
  tables: {
    name: string;
    n_rows: number;
    size_mb: number | null;
    columns: { name: string; type: string; detail: string }[];
  }[];
}

/** One line of the streamed answer to a question. */
export type AskEvent =
  | { type: "step"; event: Step }
  | { type: "chart"; vis: Vis }
  | { type: "done"; reply: string; vis: Vis | null; action: string; events: Step[] };
