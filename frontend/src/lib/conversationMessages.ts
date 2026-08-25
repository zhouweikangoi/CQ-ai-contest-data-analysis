import type { HistoryMessage, Message } from "../types";
import { fetchConversationMessages } from "../api/conversations";

/**
 * 加载历史会话消息并转为前端 Message 列表
 * 主页面与悬浮球共用（原 App.tsx handleSelectConversation 内联逻辑抽取）
 *
 * @returns { messages, error } error 非空表示加载失败
 */
export async function loadConversationMessages(
  token: string,
  conversationId: number
): Promise<{ messages: Message[]; error: string | null }> {
  try {
    const history = await fetchConversationMessages(token, conversationId);
    if (!Array.isArray(history)) {
      return { messages: [], error: "加载会话失败" };
    }
    const loaded: Message[] = history.map((h: HistoryMessage) => ({
      id: `hist-${h.id}`,
      role: h.role,
      question: h.question || "",
      sql: h.sql || undefined,
      columns: h.columns || undefined,
      rows: h.rows || undefined,
      chart: h.chart,
      error: h.error || undefined,
      // 摘要模式：恢复摘要与追问选项（后端 messages 表落库）
      summary: h.summary || undefined,
      options: h.options || undefined,
      row_count: h.row_count || undefined,
      timestamp: new Date(h.created_at.replace(" ", "T")).getTime(),
    }));
    return { messages: loaded, error: null };
  } catch {
    return { messages: [], error: "加载会话失败" };
  }
}
