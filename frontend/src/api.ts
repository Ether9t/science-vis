import type { AskEvent, DatasetInfo, DatasetSummary, Message, SessionInfo, Vis } from "./types";
import { llmHeaders, type LLMSettings } from "./settings";

async function errorText(res: Response): Promise<string> {
  try {
    const body = await res.json();
    return body.detail ?? `Server error ${res.status}`;
  } catch {
    return `Server error ${res.status}`;
  }
}

/** Ask a question. The backend answers with one JSON line per finished step; onEvent gets each as it arrives. */
export async function ask(question: string, history: Message[], llm: LLMSettings, dataset: string,
                          sessionId: string, onEvent: (e: AskEvent) => void): Promise<void> {
  const res = await fetch("/api/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...llmHeaders(llm) },
    // Only send real conversation turns, not error messages.
    body: JSON.stringify({
      question,
      dataset,
      history: history.filter((m) => m.role !== "error"),
      session_id: sessionId,
    }),
  });
  if (!res.ok || !res.body) throw new Error(await errorText(res));
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() ?? "";
    for (const line of lines) if (line.trim()) onEvent(JSON.parse(line));
  }
}

export async function listSessions(): Promise<SessionInfo[]> {
  const res = await fetch("/api/sessions");
  if (!res.ok) throw new Error(await errorText(res));
  return res.json();
}

export async function getSession(id: string): Promise<{ dataset: string; chat: { role: "user" | "assistant"; text: string; turn: number; has_chart?: boolean }[] }> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(id)}`);
  if (!res.ok) throw new Error(await errorText(res));
  return res.json();
}

export async function getSessionChart(id: string, turn: number): Promise<Vis> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(id)}/turns/${turn}/chart`);
  if (!res.ok) throw new Error(await errorText(res));
  return res.json();
}

export async function renameSession(id: string, title: string): Promise<void> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
  if (!res.ok) throw new Error(await errorText(res));
}

export async function deleteSession(id: string): Promise<void> {
  const res = await fetch(`/api/sessions/${encodeURIComponent(id)}`, { method: "DELETE" });
  if (!res.ok) throw new Error(await errorText(res));
}

export async function checkKey(llm: LLMSettings): Promise<{ model: string }> {
  const res = await fetch("/api/check-key", { method: "POST", headers: llmHeaders(llm) });
  if (!res.ok) throw new Error(await errorText(res));
  return res.json();
}

export async function getDatasetSummary(name: string): Promise<DatasetSummary> {
  const res = await fetch(`/api/datasets/${encodeURIComponent(name)}/summary`);
  if (!res.ok) throw new Error(await errorText(res));
  return res.json();
}

export async function listDatasets(): Promise<DatasetInfo[]> {
  const res = await fetch("/api/datasets");
  if (!res.ok) throw new Error(await errorText(res));
  return res.json();
}
