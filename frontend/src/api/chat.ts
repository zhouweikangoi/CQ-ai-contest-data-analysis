import type { ChatRequest, ChatResponse } from "../types";

const API_BASE = "/api";

/**
 * 发送对话请求
 */
export async function sendQuestion(question: string): Promise<ChatResponse> {
  const body: ChatRequest = {
    question,
    session_id: "default",
  };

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
