import { useEffect, useRef, useState, type ReactNode } from "react";
import * as d3 from "d3";
import { getSessionChart } from "../api";
import type { ChatMessage, Step, Vis } from "../types";

// ---- Text: the small part of Markdown the agents write (paragraphs, "- " lists, **bold**, `code`)
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) return <code key={i}>{part.slice(1, -1)}</code>;
    return part;
  });
}

function Markdown({ text }: { text: string }) {
  return (
    <>
      {text.trim().split(/\n{2,}/).map((block, i) => {
        const lines = block.split("\n");
        if (lines.every((l) => /^\s*[-*] /.test(l))) {
          return <ul key={i}>{lines.map((l, j) => <li key={j}>{inline(l.replace(/^\s*[-*] /, ""))}</li>)}</ul>;
        }
        return <p key={i}>{lines.flatMap((l, j) => (j ? [<br key={`b${j}`} />, ...inline(l)] : inline(l)))}</p>;
      })}
    </>
  );
}

// ---- Chart: runs the visualization code sent by the backend. The code is the body of
// function (el, data, d3, width, height), so the frontend never needs to know the chart type.
function Chart({ vis }: { vis: Vis }) {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [error, setError] = useState<string | null>(null);

  // Track the size so the chart redraws when the window is resized.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const obs = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setSize({ width: Math.floor(width), height: Math.floor(height) });
    });
    obs.observe(el);
    return () => obs.disconnect();
  }, []);

  useEffect(() => {
    const el = ref.current;
    if (!el || size.width === 0) return;
    el.innerHTML = "";
    try {
      new Function("el", "data", "d3", "width", "height", vis.code)(el, vis.data, d3, size.width, size.height);
      setError(null);
    } catch (err) {
      setError((err as Error).message);
    }
  }, [vis, size]);

  return (
    <div className="chart-box">
      <div className="vis-canvas" ref={ref} />
      {error && <p className="vis-error">Chart failed to render: {error}</p>}
    </div>
  );
}

/** A chart inside the chat. A reply from a saved session loads its chart when it is shown. */
function ChartView({ sessionId, turn, vis }: { sessionId: string; turn?: number; vis?: Vis | null }) {
  const [loaded, setLoaded] = useState<Vis | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (vis || turn === undefined) return;
    getSessionChart(sessionId, turn).then(setLoaded).catch((e) => setError((e as Error).message));
  }, [sessionId, turn, vis]);

  if (error) return <p className="muted">Could not load the chart: {error}</p>;
  const shown = vis ?? loaded;
  return shown ? <Chart vis={shown} /> : <p className="muted">Loading chart...</p>;
}

// ---- Steps the agents have finished ---------------------------------------------------------
const AGENT_NAMES: Record<string, string> = {
  planner: "Planner:", data_analyst: "Data analysis:", vis_designer: "Chart:", evaluator: "Review:",
  workflow: "Error:",
};

function StepList({ steps }: { steps: Step[] }) {
  return (
    <ul className="steps">
      {steps.filter((s) => s.status !== "reply").map((s, j) => (
        <li key={j}>
          <strong>{AGENT_NAMES[s.agent] ?? s.agent}</strong>{s.summary && <> {s.summary}</>}
          {s.issues && s.issues.length > 0 && (
            <details className="issues">
              <summary className="muted">Show the issues</summary>
              <ul>
                {s.issues.map((it, k) => (
                  <li key={k}>
                    <span className={`tag ${it.severity === "MUST" ? "must" : "should"}`}>{it.severity === "MUST" ? "Must fix" : "Should fix"}</span>{" "}
                    {it.problem} <span className="muted">Fix: {it.fix}</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </li>
      ))}
    </ul>
  );
}

// ---- The conversation: questions, replies (with their charts), and a note while agents work --
export default function Chat({ sessionId, messages, loading }:
    { sessionId: string; messages: ChatMessage[]; loading: boolean }) {
  const endRef = useRef<HTMLDivElement>(null);
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, loading]);

  useEffect(() => {
    if (!loading) return;
    setSeconds(0);
    const t = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, [loading]);

  return (
    <div className="thread">
      <div className="thread-inner">
        {messages.map((m, i) => (
          <div key={i} className={`msg ${m.role}`}>
            {m.steps && m.steps.some((s) => s.status !== "reply") && (
              m.pending ? <StepList steps={m.steps} /> : (
                <details className="steps-box">
                  <summary className="muted">What the agents did</summary>
                  <StepList steps={m.steps} />
                </details>
              )
            )}
            {m.role === "assistant" ? m.text && <Markdown text={m.text} /> : m.text}
            {m.role === "assistant" && m.hasChart && (
              <>
                <ChartView sessionId={sessionId} turn={m.turn} vis={m.vis} />
                {m.pending && <p className="muted">Draft: still being reviewed.</p>}
              </>
            )}
            {m.pending && (
              <p className="working"><span className="spinner" />Working ({seconds}s).</p>
            )}
          </div>
        ))}
        <div ref={endRef} />
      </div>
    </div>
  );
}

// ---- The question box: Enter sends, Shift+Enter adds a new line ------------------------------
export function AskBox({ loading, onSend }: { loading: boolean; onSend: (question: string) => void }) {
  const [input, setInput] = useState("");

  function submit() {
    const q = input.trim();
    if (!q || loading) return;
    onSend(q);
    setInput("");
  }

  return (
    <form className="ask-box" onSubmit={(e) => { e.preventDefault(); submit(); }}>
      <textarea
        rows={2}
        value={input}
        placeholder="Ask a question about the data..."
        onChange={(e) => setInput(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); }
        }}
      />
      <button type="submit" disabled={loading || !input.trim()}>{loading ? "Working..." : "Ask"}</button>
    </form>
  );
}
