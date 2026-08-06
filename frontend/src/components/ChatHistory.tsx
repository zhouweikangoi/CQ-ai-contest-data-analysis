import { useState } from "react";
import { Bot, ChevronDown, ChevronUp, User } from "lucide-react";
import type { Message } from "../types";
import SqlCode from "./SqlCode";

interface Props {
  messages: Message[];
}

export default function ChatHistory({ messages }: Props) {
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
        <div key={msg.id} className={`message ${msg.role}`}>
          <div className="message-avatar">
            {msg.role === "user" ? <User size={16} /> : <Bot size={16} />}
          </div>
          <div className="message-body">
            <div className="message-meta">
              {msg.role === "user" ? "你" : "AI 助手"}
              <span className="message-time">
                {new Date(msg.timestamp).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })}
              </span>
            </div>
            <div className="message-text">{msg.question}</div>
            {msg.sql && <InlineSql sql={msg.sql} />}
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
