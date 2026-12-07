import { useEffect, useState } from "react";
import * as api from "../api";
import type { LLMSettings } from "../settings";
import type { DatasetInfo, DatasetSummary } from "../types";

// ---- Dataset summary: what is in the selected dataset, scanned from the data ----------------
function Summary({ name }: { name: string }) {
  const [summary, setSummary] = useState<DatasetSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setSummary(null);
    setError(null);
    api.getDatasetSummary(name).then(setSummary).catch((e) => setError((e as Error).message));
  }, [name]);

  if (error) return <p className="settings-error">Could not load the summary: {error}</p>;
  if (!summary) return <p className="muted">Loading summary...</p>;

  return (
    <div className="summary">
      <p>
        <strong>{summary.tables.length} tables, {summary.n_rows.toLocaleString()} rows</strong>
        {summary.generated_at && <span className="muted"> · scanned {summary.generated_at}</span>}
      </p>
      {summary.tables.map((t) => (
        <details key={t.name}>
          <summary>
            <strong>{t.name}</strong>
            <span className="muted">{t.n_rows.toLocaleString()} rows · {t.columns.length} columns</span>
          </summary>
          <table className="summary-columns">
            <tbody>
              {t.columns.map((c) => (
                <tr key={c.name}>
                  <td>{c.name} <span className="muted">{c.type.toLowerCase()}</span></td>
                  <td className="muted">{c.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      ))}
    </div>
  );
}

// ---- API key: "Set" checks with AWS that the key works, then saves it -------------------------
type Status = { kind: "idle" } | { kind: "checking" } | { kind: "ok"; text: string } | { kind: "error"; text: string };

function KeyBox({ settings, onChange }: { settings: LLMSettings; onChange: (s: LLMSettings) => void }) {
  const [token, setToken] = useState(settings.bearerToken);
  const [status, setStatus] = useState<Status>({ kind: "idle" });

  async function set() {
    const s = { bearerToken: token };
    setStatus({ kind: "checking" });
    try {
      await api.checkKey(s);
      onChange(s);   // only a key that works is kept
      setStatus({ kind: "ok", text: "Key is set and works." });
    } catch (err) {
      setStatus({ kind: "error", text: (err as Error).message });
    }
  }

  function forget() {
    setToken("");
    onChange({ bearerToken: "" });
    setStatus({ kind: "idle" });
  }

  return (
    <div className="settings">
      <input type="password" value={token} name="bedrock-api-key" autoComplete="new-password"
             placeholder="Bedrock API key"
             onChange={(e) => { setToken(e.target.value); setStatus({ kind: "idle" }); }}
             onKeyDown={(e) => { if (e.key === "Enter" && token.trim()) set(); }} />

      <div className="settings-actions">
        <button onClick={set} disabled={!token.trim() || status.kind === "checking"}>
          {status.kind === "checking" ? "Setting..." : "Set"}
        </button>
        <button className="link" onClick={forget}>Forget key</button>
      </div>

      {status.kind === "ok" && <p className="settings-ok">{status.text}</p>}
      {status.kind === "error" && <p className="settings-error">{status.text}</p>}

      <p className="settings-note">Your key is stored only in this browser.</p>
    </div>
  );
}

// ---- The setup screen: pick a dataset (with its summary) and set the API key -------------------
interface Props {
  dataset: string | null;
  onSelectDataset: (name: string) => void;
  settings: LLMSettings;
  onSettingsChange: (s: LLMSettings) => void;
  onDone?: () => void;   // shown only when dataset and key are already set
}

export default function Setup({ dataset, onSelectDataset, settings, onSettingsChange, onDone }: Props) {
  const [datasets, setDatasets] = useState<DatasetInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    api.listDatasets()
      .then((list) => {
        setDatasets(list);
        if (list.length === 1) onSelectDataset(list[0].name); // only one choice
      })
      .catch((e) => setError((e as Error).message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const current = datasets.find((d) => d.name === dataset);

  return (
    <div className="landing">
      <div className="landing-section">
        <span className="landing-label">Dataset</span>
        <div className="dropdown">
          <button className="dropdown-button" onClick={() => setOpen((o) => !o)}>
            <span>{current ? current.name : "Select a dataset"}</span>
            <span className="caret">{open ? "▴" : "▾"}</span>
          </button>
          {open && (
            <div className="dropdown-menu">
              {datasets.map((d) => (
                <button key={d.name} className={`dropdown-item${d.name === dataset ? " selected" : ""}`}
                        onClick={() => { onSelectDataset(d.name); setOpen(false); }}>
                  <strong>{d.name}</strong>
                  <span className="muted">
                    {d.n_tables} tables{d.n_rows != null && ` · ${d.n_rows.toLocaleString()} rows`}
                  </span>
                  {d.description && <span className="muted">{d.description}</span>}
                </button>
              ))}
              {datasets.length === 0 && !error && <span className="muted dropdown-empty">No datasets in data/clean/</span>}
            </div>
          )}
        </div>
        {error && <p className="settings-error">Could not load datasets: {error}</p>}
        {current && current.has_catalog && <Summary name={current.name} />}
        {current && !current.has_catalog && (
          <p className="muted">No catalog yet. Run: python scripts/build_catalog.py {current.name}</p>
        )}
      </div>

      <div className="landing-section">
        <span className="landing-label">AWS Bedrock key</span>
        <KeyBox settings={settings} onChange={onSettingsChange} />
      </div>

      {onDone && <button className="done-button" onClick={onDone}>Done</button>}
    </div>
  );
}
