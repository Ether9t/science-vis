// AWS Bedrock API key (the AWS_BEARER_TOKEN_BEDROCK value), entered by the user.
// Saved in this browser's localStorage only; sent to our own backend with each request.

export interface LLMSettings {
  bearerToken: string;
}

const STORAGE_KEY = "bedrock-key";

export function loadSettings(): LLMSettings {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    if (saved) return { bearerToken: JSON.parse(saved).bearerToken ?? "" };
  } catch {
    /* storage unavailable or corrupted: fall through to defaults */
  }
  return { bearerToken: "" };
}

export function saveSettings(s: LLMSettings) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(s));
  } catch {
    /* ignore */
  }
}

/** Header that carries the key to the backend. */
export function llmHeaders(s: LLMSettings): Record<string, string> {
  const t = s.bearerToken.trim();
  return t ? { "X-AWS-Bearer-Token": t } : {};
}
