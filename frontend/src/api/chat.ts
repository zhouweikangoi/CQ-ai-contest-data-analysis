import type { ChatRequest, ChatResponse } from "../types";

const API_BASE = "/api";

export async function sendQuestion(question: string, domain = "finance"): Promise<ChatResponse> {
  const body: ChatRequest = { question, domain };

  const resp = await fetch(`${API_BASE}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`请求失败 (${resp.status}): ${text}`);
  }

  return resp.json();
}
