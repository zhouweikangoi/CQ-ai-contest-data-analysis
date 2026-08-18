import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Bot, ChevronDown, CornerDownRight, Upload, User, X } from "lucide-react";
import type { ChartConfig, DomainInfo, Message } from "../types";
import { fetchDomains, smartAskStream } from "../api/chat";
import ChatInput from "./ChatInput";
import ResultTable from "./ResultTable";
import UploadPanel from "./UploadPanel";

// 图表懒加载（与主页面共享同一 chunk）
const ChartDisplay = lazy(() => import("./ChartDisplay"));

interface Props {
  /** 桌面悬浮球模式（Electron）：内部自行拉取域列表，球固定在窗口右侧中间 */
  desktop?: boolean;
  token: string;
  domains: DomainInfo[];
  domain: string;
  onDomainChange: (d: string) => void;
  onUploadSuccess: (domain: string) => void;
}

// 内置域默认值（desktop 模式先展示，随后由 fetchDomains 刷新）
const DEFAULT_DOMAINS: DomainInfo[] = [
  { key: "finance", label: "金融", is_custom: false, table_count: 0, total_rows: 0 },
  { key: "healthcare", label: "医疗", is_custom: false, table_count: 0, total_rows: 0 },
  { key: "telecom", label: "通信", is_custom: false, table_count: 0, total_rows: 0 },
];

let faMsgId = 0;

function newSessionId(): string {
  return `fa-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

const INTENT_LABEL: Record<string, string> = {
  model: "建模分析",
  report: "决策报告",
  table_qa: "表格问答",
  chat: "SQL 查询",
};

/**
 * 悬浮球数据分析助手：右下角呼出的小窗交互界面
 * - 自绘消息流（摘要 + 追问选项 + 表格/图表结果）
 * - 复用 ChatInput（补全）/ ResultTable / UploadPanel / 懒加载图表
 */
export default function FloatingAssistant({
  desktop = false, token, domains: domainsProp, domain: domainProp,
  onDomainChange, onUploadSuccess,
}: Props) {
  // desktop 模式：域列表/当前域由组件内部维护（Electron 窗口无主界面）
  const [domains, setDomains] = useState<DomainInfo[]>(desktop ? DEFAULT_DOMAINS : domainsProp);
  const [domain, setDomain] = useState(desktop ? "finance" : domainProp);

  useEffect(() => {
    if (desktop) {
      fetchDomains().then(setDomains).catch(() => {});
    }
  }, [desktop]);
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const [showUpload, setShowUpload] = useState(false);
  // 摘要模式下已本地展开完整数据的消息 id
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());
  const sessionIdRef = useRef(newSessionId());

  const handleSend = useCallback(async (question: string) => {
    const userMsg: Message = {
      id: `fa-${++faMsgId}`, role: "user", question, timestamp: Date.now(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);

    const assistantId = `fa-${++faMsgId}`;
    const streamingMsg: Message = {
      id: assistantId, role: "assistant", question: "正在分析…",
      streaming: true, sqlTokens: [], timestamp: Date.now(),
    };
    setMessages((prev) => [...prev, streamingMsg]);

    const update = (patch: Partial<Message>) =>
      setMessages((prev) => prev.map((m) => (m.id === assistantId ? { ...m, ...patch } : m)));

    try {
      await smartAskStream(
        question,
        domain,
        {
          onIntent: (intent) =>
            update({
              question: intent === "report" ? "正在生成决策报告…"
                : intent === "model" ? "正在建模分析…"
                : intent === "table_qa" ? "正在匹配题库…"
                : "正在生成 SQL…",
              intent,
            }),
          onSqlToken: (token) =>
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? { ...m, sqlTokens: [...(m.sqlTokens || []), token] }
                  : m
              )
            ),
          onSqlDone: (sql) => update({ question: "SQL 生成完成，正在执行查询…", sql }),
          onResult: (data) => {
            const intent = (data.intent as string) || "chat";
            if (data.error) {
              update({
                question: `❌ ${data.error}`, streaming: false, sqlTokens: [], error: data.error as string,
              });
              return;
            }
            update({
              streaming: false,
              sqlTokens: [],
              question: `✅ ${INTENT_LABEL[intent] || "分析"}完成`,
              intent,
              sql: (data.sql as string) || undefined,
              columns: (data.columns as string[]) || undefined,
              rows: (data.rows as (string | number)[][]) || undefined,
              chart: (data.chart as ChartConfig) || undefined,
              summary: (data.summary as string) || undefined,
              options: (data.options as string[]) || undefined,
              row_count: (data.row_count as number) || undefined,
            });
          },
          onError: (message) =>
            update({ question: `❌ ${message}`, streaming: false, sqlTokens: [], error: message }),
          onDone: () => {},
        },
        sessionIdRef.current,
        token || undefined
      );
    } catch (e) {
      update({
        question: `❌ ${e instanceof Error ? e.message : "请求失败"}`,
        streaming: false, sqlTokens: [], error: "请求失败",
      });
    } finally {
      setLoading(false);
    }
  }, [domain, token]);

  // 追问选项：查看完整数据 → 本地展开；其余 → 作为新问题发送
  const handleOption = useCallback((msgId: string, opt: string) => {
    if (opt === "查看完整数据") {
      setExpandedIds((prev) => new Set(prev).add(msgId));
      return;
    }
    handleSend(opt);
  }, [handleSend]);

  const handleDomainChange = (d: string) => {
    setDomain(d);
    if (!desktop) onDomainChange(d);
    setMessages([]);
    setExpandedIds(new Set());
    sessionIdRef.current = newSessionId();
  };

  return (
    <div className={`floating-root${desktop ? " desktop-app" : ""}`}>
      {/* 展开面板 */}
      {open && (
        <div className="floating-panel">
          <div className="floating-header">
            <span className="floating-title"><Bot size={15} /> 数据分析助手</span>
            <select
              className="floating-domain"
              value={domain}
              onChange={(e) => handleDomainChange(e.target.value)}
            >
              {domains.map((d) => (
                <option key={d.key} value={d.key}>{d.label}</option>
              ))}
            </select>
            <button className="floating-icon-btn" title="上传数据" onClick={() => setShowUpload(true)}>
              <Upload size={14} />
            </button>
            <button className="floating-icon-btn" title="收起" onClick={() => setOpen(false)}>
              <ChevronDown size={14} />
            </button>
            {desktop && (
              <button className="floating-icon-btn" title="退出桌面助手" onClick={() => window.close()}>
                <X size={14} />
              </button>
            )}
          </div>

          <div className="floating-messages">
            {messages.length === 0 && (
              <div className="empty-state">
                <div className="empty-state-icon"><Bot size={32} strokeWidth={1.5} /></div>
                输入问题开始分析，或点击右上角上传数据
              </div>
            )}
            {messages.map((m) => {
              const expanded = expandedIds.has(m.id);
              return (
                <div key={m.id} className={`message ${m.role}${m.streaming ? " streaming" : ""}`}>
                  <div className="message-avatar">
                    {m.role === "user" ? <User size={15} /> : <Bot size={15} />}
                  </div>
                  <div className="message-body">
                    <div className="message-text">{m.question}</div>
                    {m.streaming && m.sqlTokens && m.sqlTokens.length > 0 && (
                      <div className="streaming-sql">
                        <code className="streaming-sql-code">{m.sqlTokens.join("")}</code>
                        <span className="typing-cursor">▊</span>
                      </div>
                    )}
                    {/* 层次化回答：摘要 + 追问选项 */}
                    {m.summary && !m.streaming && (
                      <div className="qa-summary">
                        <div className="qa-summary-title">📊 简要概括</div>
                        <div className="qa-summary-text">{m.summary}</div>
                        {typeof m.row_count === "number" && (
                          <div className="qa-summary-meta">共 {m.row_count} 行数据</div>
                        )}
                      </div>
                    )}
                    {m.options && m.options.length > 0 && !m.streaming && (
                      <div className="qa-options">
                        {m.options.map((opt) => (
                          <button
                            key={opt}
                            className={`qa-option ${opt === "查看完整数据" ? "qa-option-link" : ""}`}
                            onClick={() => handleOption(m.id, opt)}
                          >
                            {opt === "查看完整数据"
                              ? (expanded ? "完整数据已展开" : "查看完整数据 →")
                              : <><CornerDownRight size={12} /> {opt}</>}
                          </button>
                        ))}
                      </div>
                    )}
                    {/* 结果：默认预览 5 行，展开后全量（ResultTable 内分页） */}
                    {m.rows && m.rows.length > 0 && !m.streaming && (
                      <ResultTable
                        columns={m.columns || []}
                        rows={expanded ? m.rows : m.rows.slice(0, 5)}
                      />
                    )}
                    {m.chart && !m.streaming && (
                      <Suspense fallback={<div className="chart-loading">图表加载中…</div>}>
                        <ChartDisplay chart={m.chart} rows={m.rows || []} />
                      </Suspense>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          <ChatInput onSend={handleSend} loading={loading} domain={domain} />
        </div>
      )}

      {/* 悬浮球 */}
      {!open && (
        <button className="floating-ball" onClick={() => setOpen(true)} title="打开数据分析助手">
          <Bot size={22} />
        </button>
      )}

      {/* 上传面板（全屏 overlay，复用现有组件） */}
      {showUpload && (
        <UploadPanel
          domains={domains}
          currentDomain={domain}
          onClose={() => setShowUpload(false)}
          onSuccess={(d) => {
            setShowUpload(false);
            onUploadSuccess(d);
          }}
        />
      )}
    </div>
  );
}
