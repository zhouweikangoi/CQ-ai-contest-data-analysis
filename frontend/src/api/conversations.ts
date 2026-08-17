import type { Conversation, HistoryMessage } from "../types";

const API_BASE = "/api";

export async function fetchConversations(
  token: string,
  limit = 50,
  offset = 0
): Promise<Conversation[]> {
  try {
    const resp = await fetch(
      `${API_BASE}/conversations?token=${encodeURIComponent(token)}&limit=${limit}&offset=${offset}`
    );
    if (!resp.ok) return [];
    const data = await resp.json();
    return Array.isArray(data) ? data : [];
  } catch {
    return [];
  }
}

export async function createConversation(token: string, domain: string): Promise<Conversation | null> {
  try {
    const resp = await fetch(`${API_BASE}/conversations?token=${encodeURIComponent(token)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domain, title: "新会话" }),
    });
    if (!resp.ok) return null;
    return resp.json();
  } catch {
    return null;
  }
}

export async function fetchConversationMessages(
  token: string,
  conversationId: number
): Promise<HistoryMessage[]> {
  try {
    const resp = await fetch(
      `${API_BASE}/conversations/${conversationId}?token=${encodeURIComponent(token)}`
    );
    if (!resp.ok) return [];
    const data = await resp.json();
    return data.messages || [];
  } catch {
    return [];
  }
}

export async function deleteConversation(token: string, conversationId: number): Promise<boolean> {
  try {
    const resp = await fetch(
      `${API_BASE}/conversations/${conversationId}?token=${encodeURIComponent(token)}`,
      { method: "DELETE" }
    );
    return resp.ok;
  } catch {
    return false;
  }
}
