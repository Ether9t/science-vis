import { useState } from "react";
import type { SessionInfo } from "../types";

interface Props {
  sessions: SessionInfo[];
  activeId: string;
  onNew: () => void;
  onOpen: (id: string) => void;
  onRename: (id: string, title: string) => void;
  onDelete: (id: string) => void;
  onOpenSetup: () => void;
}

/** Left side: create, open, rename and delete conversations; footer button for dataset / key. */
export default function Sidebar({ sessions, activeId, onNew, onOpen, onRename, onDelete, onOpenSetup }: Props) {
  const [editing, setEditing] = useState<string | null>(null);   // id of the chat being renamed
  const [draft, setDraft] = useState("");

  function startRename(s: SessionInfo) {
    setEditing(s.id);
    setDraft(s.title);
  }

  function finishRename(save: boolean) {
    if (save && editing) onRename(editing, draft);
    setEditing(null);
  }

  return (
    <aside className="sidebar">
      <button className="new-chat" onClick={onNew}>+ New chat</button>
      <div className="sessions">
        {sessions.map((s) => (
          <div key={s.id} className={`session${s.id === activeId ? " active" : ""}`}>
            {editing === s.id ? (
              <input className="session-rename" autoFocus value={draft} maxLength={80}
                     onChange={(e) => setDraft(e.target.value)}
                     onBlur={() => finishRename(true)}
                     onKeyDown={(e) => {
                       if (e.key === "Enter") finishRename(true);
                       if (e.key === "Escape") finishRename(false);
                     }} />
            ) : (
              <button className="session-open" title={s.title} onClick={() => onOpen(s.id)}
                      onDoubleClick={() => startRename(s)}>
                <span className="session-title">{s.title}</span>
                <span className="muted">{s.dataset} · {s.turns} {s.turns === 1 ? "question" : "questions"}</span>
              </button>
            )}
            <button className="session-action" title="Rename this chat" onClick={() => startRename(s)}>✎</button>
            <button className="session-action delete" title="Delete this chat" onClick={() => onDelete(s.id)}>×</button>
          </div>
        ))}
      </div>
      <div className="sidebar-footer">
        <button className="footer-button" onClick={onOpenSetup}>Change dataset / key</button>
      </div>
    </aside>
  );
}
