import { useState, useCallback } from "react";
import type { Message } from "./types";
import { sendQuestion } from "./api/chat";
import ChatInput from "./components/ChatInput";
import ChatHistory from "./components/ChatHistory";
import SqlDisplay from "./components/SqlDisplay";
import ResultTable from "./components/ResultTable";
import ChartDisplay from "./components/ChartDisplay";
import "./App.css";

let msgId = 0;

function App() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const [latestResult, setLatestResult] = useState<{
    sql: string;
    columns: string[];
    rows: (string | number)[][];
    chart: import("./types").ChartConfig | null;
  } | null>(null);

  const handleSend = useCallback(async (question: string) => {
    const userMsg: Message = {
      id: `msg-${++msgId}`,
      role: "user",
      question,
      timestamp: Date.now(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);

    try {
      const resp = await sendQuestion(question);
      const assistantMsg: Message = {
        id: `msg-${++msgId}`,
        role: "assistant",
        question: resp.sql || "查询完成",
        sql: resp.sql,
        columns: resp.columns,
        rows: resp.rows,
        error: resp.error || undefined,
        timestamp: Date.now(),
      };
      setMessages((prev) => [...prev, assistantMsg]);

      if (!resp.error && resp.columns.length > 0) {
        setLatestResult({ sql: resp.sql, columns: resp.columns, rows: resp.rows, chart: resp.chart });
      }
    } catch (err: unknown) {
      const errorMsg = err instanceof Error ? err.message : "请求失败";
      const errMsg: Message = {
        id: `msg-${++msgId}`,
        role: "assistant",
        question: `错误: ${errorMsg}`,
        error: errorMsg,
        timestamp: Date.now(),
      };
      setMessages((prev) => [...prev, errMsg]);
    } finally {
      setLoading(false);
    }
  }, []);

  return (
    <div className="app">
      <header className="app-header">
        <h1>📊 智能数据分析系统</h1>
        <span className="app-subtitle">自然语言 → SQL → 结果</span>
      </header>

      <main className="app-main">
        <div className="chat-section">
          <ChatHistory messages={messages} />
          <ChatInput onSend={handleSend} loading={loading} />
        </div>

        <div className="result-section">
          {latestResult && (
            <>
              <SqlDisplay sql={latestResult.sql} />
              <ChartDisplay chart={latestResult.chart} columns={latestResult.columns} rows={latestResult.rows} />
              <ResultTable columns={latestResult.columns} rows={latestResult.rows} />
            </>
          )}
          {!latestResult && !loading && (
            <div className="empty-result">输入问题开始分析</div>
          )}
        </div>
      </main>
    </div>
  );
}

export default App;
