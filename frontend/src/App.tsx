import { useState, useCallback } from "react";
import type { Message } from "./types";
import { sendQuestion } from "./api/chat";
import ChatInput from "./components/ChatInput";
import ChatHistory from "./components/ChatHistory";
import SqlDisplay from "./components/SqlDisplay";
import ResultTable from "./components/ResultTable";
import ChartDisplay from "./components/ChartDisplay";
import "./App.css";

const DOMAINS = [
  { key: "finance", label: "💰 金融" },
  { key: "healthcare", label: "🏥 医疗" },
  { key: "telecom", label: "📡 通信" },
];

const EXAMPLES: Record<string, string[]> = {
  finance: [
    "统计不同类型的客户数量",
    "列出所有姓王的客户信息",
    "找出总资产超过1000万的客户",
    "显示每个客户经理管理的客户数量",
  ],
  healthcare: [
    "查下咱医院有多少个科室",
    "列出所有姓张的患者名字和手机号",
    "统计各科室的就诊人数",
    "查出库存不足的药品",
  ],
  telecom: [
    "找出所有在北京的用户",
    "列出所有欠费的用户",
    "统计各类产品的订购数量",
    "显示本月通话时长前10的用户",
  ],
};

let msgId = 0;

function App() {
  const [domain, setDomain] = useState("finance");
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
      const resp = await sendQuestion(question, domain);
      const assistantMsg: Message = {
        id: `msg-${++msgId}`,
        role: "assistant",
        question: resp.error ? `❌ ${resp.error}` : `✅ 查询完成 (${resp.rows.length} 条)`,
        sql: resp.sql,
        columns: resp.columns,
        rows: resp.rows,
        chart: resp.chart,
        error: resp.error || undefined,
        timestamp: Date.now(),
      };
      setMessages((prev) => [...prev, assistantMsg]);

      if (!resp.error) {
        setLatestResult({ sql: resp.sql, columns: resp.columns, rows: resp.rows, chart: resp.chart });
      }
    } catch (err: unknown) {
      const errorMsg = err instanceof Error ? err.message : "请求失败";
      const errMsg: Message = {
        id: `msg-${++msgId}`,
        role: "assistant",
        question: `❌ ${errorMsg}`,
        error: errorMsg,
        timestamp: Date.now(),
      };
      setMessages((prev) => [...prev, errMsg]);
    } finally {
      setLoading(false);
    }
  }, [domain]);

  return (
    <div className="app">
      <header className="app-header">
        <h1>📊 智能数据分析系统</h1>
        <span className="app-subtitle">自然语言 → SQL → 结果</span>
        <div className="header-spacer" />
        <select
          className="domain-select"
          value={domain}
          onChange={(e) => {
            setDomain(e.target.value);
            setMessages([]);
            setLatestResult(null);
          }}
        >
          {DOMAINS.map((d) => (
            <option key={d.key} value={d.key}>{d.label}</option>
          ))}
        </select>
      </header>

      <main className="app-main">
        <div className="chat-section">
          <ChatHistory messages={messages} />
          <div className="examples-bar">
            {EXAMPLES[domain].map((q, i) => (
              <button key={i} className="example-btn" onClick={() => handleSend(q)} disabled={loading}>
                {q}
              </button>
            ))}
          </div>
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
            <div className="empty-result">👆 选择行业，输入问题开始分析</div>
          )}
        </div>
      </main>
    </div>
  );
}

export default App;
