import { useState } from "react";
import { Bot, ChevronDown, ChevronUp, CornerDownRight, Loader2, User } from "lucide-react";
import type { Message } from "../types";
import { INTENT_ICON_LABEL } from "../lib/intents";
import SqlCode from "./SqlCode";
import ResultTable from "./ResultTable";

interface Props {
  messages: Message[];
  /** 点击追问选项（摘要模式）时回调，参数为选项文本 */
  onOptionClick?: (option: string) => void;
}

export default function ChatHistory({ messages, onOptionClick }: Props) {
  // "查看完整数据"：就地展开该条消息的完整结果（与悬浮球行为一致，避免死按钮）
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());

  const toggleFullData = (msgId: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(msgId)) next.delete(msgId);
      else next.add(msgId);
      return next;
    });
  };

  return (
    <div className="chat-history">
      {messages.length === 0 && (
        <div className="empty-state">
          <div className="empty-state-icon">
            <Bot size={40} strokeWidth={1.5} />
          </div>
          👋 你好！我是智能数据分析助手。
          <br />
          选择行业，输入自然语言问题，我会自动生成 SQL 并返回查询结果。
        </div>
      )}
      {messages.map((msg) => (
        <div key={msg.id} className={`message ${msg.role}${msg.streaming ? " streaming" : ""}`}>
          <div className="message-avatar">
            {msg.role === "user" ? <User size={16} /> : <Bot size={16} />}
          </div>
          <div className="message-body">
            <div className="message-meta">
              {msg.role === "user" ? "你" : "AI 助手"}
              <span className="message-time">
                {new Date(msg.timestamp).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })}
              </span>
              {msg.streaming && <span className="streaming-badge"><Loader2 size={12} className="spin" /> 生成中…</span>}
              {msg.intent && !msg.streaming && (
                <span className="intent-tag">
                  {INTENT_ICON_LABEL[msg.intent] || "💬 智能问答"}
                </span>
              )}
            </div>
            {msg.error ? (
              <div className="message-text message-error">⚠️ {msg.error}</div>
            ) : msg.question ? (
              <div className={`message-text${msg.intent === "meta" ? " qa-meta-text" : ""}`}>
                {msg.question}
              </div>
            ) : null}
            {msg.streaming && msg.thinking && !msg.error && (
              <div className="message-text thinking-text">{msg.thinking}</div>
            )}
            {msg.notice && !msg.error && (
              <div className="qa-note">💡 {msg.notice}</div>
            )}
            {msg.streaming && msg.sqlTokens && msg.sqlTokens.length > 0 && (
              <div className="streaming-sql">
                <code className="streaming-sql-code">{msg.sqlTokens.join("")}</code>
                <span className="typing-cursor">▊</span>
              </div>
            )}
            {msg.sql && !msg.streaming && <InlineSql sql={msg.sql} />}
            {/* 层次化回答：摘要卡片 + 追问选项 */}
            {msg.summary && !msg.streaming && (
              <div className="qa-summary">
                <div className="qa-summary-title">📊 简要概括</div>
                <div className="qa-summary-text">{msg.summary}</div>
                {typeof msg.row_count === "number" && (
                  <div className="qa-summary-meta">共 {msg.row_count} 行数据</div>
                )}
              </div>
            )}
            {msg.options && msg.options.length > 0 && !msg.streaming && onOptionClick && (
              <div className="qa-options">
                {msg.options.map((opt) => (
                  <button
                    key={opt}
                    className={`qa-option ${opt === "查看完整数据" ? "qa-option-link" : ""}`}
                    onClick={() =>
                      opt === "查看完整数据"
                        ? toggleFullData(msg.id)
                        : onOptionClick(opt)
                    }
                  >
                    {opt === "查看完整数据"
                      ? (expandedIds.has(msg.id) ? "收起完整数据 ↑" : "查看完整数据 →")
                      : <><CornerDownRight size={12} /> {opt}</>}
                  </button>
                ))}
              </div>
            )}
            {/* 就地展开的完整数据（分页表格；数据来自该条消息自带的结果） */}
            {expandedIds.has(msg.id) && (msg.rows?.length ?? 0) > 0 && (
              <div className="message-full-data">
                <ResultTable columns={msg.columns || []} rows={msg.rows || []} />
              </div>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

function InlineSql({ sql }: { sql: string }) {
  const [show, setShow] = useState(false);

  if (!sql) return null;

  return (
    <div className="inline-sql">
      <span className="inline-sql-toggle" onClick={() => setShow(!show)}>
        SQL
        {show ? <ChevronUp size={12} /> : <ChevronDown size={12} />}
      </span>
      {show && <SqlCode sql={sql} className="inline-sql-code" showCopy={false} />}
    </div>
  );
}
