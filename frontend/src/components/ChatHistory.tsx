import { useState } from "react";
import type { Message } from "../types";

interface Props {
  messages: Message[];
}

export default function ChatHistory({ messages }: Props) {
  return (
    <div className="chat-history">
      {messages.length === 0 && (
        <div className="empty-state">
          👋 你好！我是智能数据分析助手。
          <br />
          选择行业，输入自然语言问题，我会自动生成 SQL 并返回查询结果。
        </div>
      )}
      {messages.map((msg) => (
        <div key={msg.id} className={`message ${msg.role}`}>
          <div className="message-role">
            {msg.role === "user" ? "👤 你" : "🤖 助手"}
          </div>
          <div className="message-text">{msg.question}</div>
          {msg.sql && <InlineSql sql={msg.sql} />}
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
        📝 SQL {show ? "▲" : "▼"}
      </span>
      {show && <pre className="inline-sql-code">{sql}</pre>}
    </div>
  );
}
