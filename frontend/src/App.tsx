import { useEffect, useState } from "react";
import { ask, deleteSession, getSession, listSessions, renameSession } from "./api";
import Chat, { AskBox } from "./components/Chat";
import Setup from "./components/Setup";
import Sidebar from "./components/Sidebar";
import { loadSettings, saveSettings, type LLMSettings } from "./settings";
import type { AskEvent, ChatMessage, SessionInfo } from "./types";

export default function App() {
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [sessionId, setSessionId] = useState<string>(() => crypto.randomUUID());
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState(false);
  const [settings, setSettings] = useState<LLMSettings>(loadSettings);
  const [dataset, setDataset] = useState<string | null>(null);
  const [editingSetup, setEditingSetup] = useState(false);

  const hasKey = settings.bearerToken.trim() !== "";
  const ready = hasKey && dataset !== null;
  const showSetup = !ready || editingSetup;

  function refreshSessions() {
    listSessions().then(setSessions).catch(() => { /* the list stays as it was */ });
  }
  useEffect(refreshSessions, []);

  function updateSettings(s: LLMSettings) {
    setSettings(s);
    saveSettings(s);
  }

  function newChat() {
    setSessionId(crypto.randomUUID());
    setMessages([]);
  }

  async function openSession(id: string) {
    try {
      const s = await getSession(id);
      setSessionId(id);
      setDataset(s.dataset);
      setMessages(s.chat.map((m) => ({ role: m.role, text: m.text, turn: m.turn, hasChart: m.has_chart })));
    } catch (err) {
      setMessages((m) => [...m, { role: "error", text: `Could not open that chat: ${(err as Error).message}` }]);
    }
  }

  async function renameChat(id: string, title: string) {
    try {
      await renameSession(id, title);
      refreshSessions();
    } catch (err) {
      setMessages((m) => [...m, { role: "error", text: `Could not rename: ${(err as Error).message}` }]);
    }
  }

  async function removeSession(id: string) {
    if (!window.confirm("Delete this chat and everything saved for it (charts, agent logs)?")) return;
    try {
      await deleteSession(id);
      if (id === sessionId) newChat();
      refreshSessions();
    } catch (err) {
      setMessages((m) => [...m, { role: "error", text: `Could not delete: ${(err as Error).message}` }]);
    }
  }

  async function handleSend(question: string) {
    if (!dataset) return;
    // Only real conversation turns go to the backend, not error messages.
    const history = messages.filter((m) => m.role !== "error").map(({ role, text }) => ({ role, text }));
    // The reply appears at once and fills in as the agents finish their steps.
    setMessages((m) => [...m, { role: "user", text: question },
                        { role: "assistant", text: "", steps: [], pending: true }]);
    const updateReply = (change: (r: ChatMessage) => ChatMessage) =>
      setMessages((m) => m.map((x, i) => (i === m.length - 1 && x.pending ? change(x) : x)));
    setLoading(true);
    try {
      await ask(question, history, settings, dataset, sessionId, (e: AskEvent) => {
        if (e.type === "step") updateReply((r) => ({ ...r, steps: [...(r.steps ?? []), e.event] }));
        else if (e.type === "chart") updateReply((r) => ({ ...r, vis: e.vis, hasChart: true }));
        else updateReply((r) => ({ ...r, text: e.reply, vis: e.vis, hasChart: !!e.vis, pending: false }));
      });
    } catch (err) {
      setMessages((m) => [...m.filter((x) => !x.pending),
                          { role: "error", text: `Something went wrong: ${(err as Error).message}` }]);
    } finally {
      setMessages((m) => m.map((x) => (x.pending ? { ...x, pending: false } : x)));
      setLoading(false);
      refreshSessions();
    }
  }

  const empty = messages.length === 0;

  return (
    <div className="app">
      <Sidebar sessions={sessions} activeId={sessionId} onNew={newChat} onOpen={openSession}
               onRename={renameChat} onDelete={removeSession} onOpenSetup={() => setEditingSetup((open) => !open)} />
      <div className="main">
        <div className="stage">
          <Chat sessionId={sessionId} messages={messages} loading={loading} />
          {showSetup && (
            <div className="overlay">
              <Setup dataset={dataset} onSelectDataset={setDataset}
                       settings={settings} onSettingsChange={updateSettings}
                       onDone={ready ? () => setEditingSetup(false) : undefined} />
            </div>
          )}
          {!showSetup && empty && (
            <div className="overlay"><AskBox loading={loading} onSend={handleSend} /></div>
          )}
        </div>
        {!showSetup && !empty && (
          <div className="dock"><AskBox loading={loading} onSend={handleSend} /></div>
        )}
      </div>
    </div>
  );
}
