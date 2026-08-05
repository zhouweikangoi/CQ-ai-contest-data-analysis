import { useState, useCallback, useEffect } from "react";
import { BarChart3, Database, Table2, Upload, LogOut } from "lucide-react";
import type { Message, DomainInfo, User, Conversation, HistoryMessage } from "./types";
import { sendQuestion, fetchDomains, smartAsk } from "./api/chat";
import { getToken, getStoredUser, clearAuth, logout as apiLogout } from "./api/auth";
import {
  fetchConversations,
  fetchConversationMessages,
} from "./api/conversations";
import ChatInput from "./components/ChatInput";
import ChatHistory from "./components/ChatHistory";
import SqlDisplay from "./components/SqlDisplay";
import ResultTable from "./components/ResultTable";
import ChartDisplay from "./components/ChartDisplay";
import UploadPanel from "./components/UploadPanel";
import TableQaPanel from "./components/TableQaPanel";
import ReportDisplay from "./components/ReportDisplay";
import ModelDisplay from "./components/ModelDisplay";
import LoginPanel from "./components/LoginPanel";
import SessionList from "./components/SessionList";
import "./App.css";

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

const DOMAIN_ICONS: Record<string, string> = {
  finance: "💰",
  healthcare: "🏥",
  telecom: "📡",
};

let msgId = 0;

/** 生成会话 ID（多轮对话用） */
function newSessionId(): string {
  return `sess-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function App() {
  const [mode, setMode] = useState<"sql" | "table">("sql");
  // 认证状态：从 localStorage 恢复
  const [user, setUser] = useState<User | null>(() => getStoredUser());
  const [token, setToken] = useState<string>(() => getToken());
  // 是否已进入系统（登录用户 或 游客）
  const [entered, setEntered] = useState<boolean>(() => !!getStoredUser());
  const [activeConversationId, setActiveConversationId] = useState<number | null>(null);
  const [sessionError, setSessionError] = useState("");
  const [domains, setDomains] = useState<DomainInfo[]>([
    { key: "finance", label: "金融", is_custom: false, table_count: 0, total_rows: 0 },
    { key: "healthcare", label: "医疗", is_custom: false, table_count: 0, total_rows: 0 },
    { key: "telecom", label: "通信", is_custom: false, table_count: 0, total_rows: 0 },
  ]);
  const [domain, setDomain] = useState("finance");
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const [showUpload, setShowUpload] = useState(false);
  const [qaError, setQaError] = useState("");
  const [reportError, setReportError] = useState("");
  const [modelError, setModelError] = useState("");
  const [lastQuestion, setLastQuestion] = useState("");
  const [smartMode, setSmartMode] = useState(false);
  const [askResult, setAskResult] = useState<import("./types").AskResponse | null>(null);
  const [sessionId, setSessionId] = useState(newSessionId());
  const [latestResult, setLatestResult] = useState<{
    sql: string;
    columns: string[];
    rows: (string | number)[][];
    chart: import("./types").ChartConfig | null;
  } | null>(null);

  // 启动时从后端加载域列表
  useEffect(() => {
    fetchDomains()
      .then(setDomains)
      .catch(() => {}); // 失败时使用默认列表
  }, []);

  const refreshDomains = useCallback(async () => {
    try {
      const list = await fetchDomains();
      setDomains(list);
    } catch {
      // ignore
    }
  }, []);

  const handleSend = useCallback(async (question: string) => {
    const userMsg: Message = {
      id: `msg-${++msgId}`,
      role: "user",
      question,
      timestamp: Date.now(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);
    setAskResult(null);

    try {
      if (smartMode) {
        // 智能路由模式
        const resp = await smartAsk(question, domain);
        const intentLabel = resp.intent === "model" ? "建模分析" : resp.intent === "report" ? "决策报告" : "SQL 查询";
        const assistantMsg: Message = {
          id: `msg-${++msgId}`,
          role: "assistant",
          question: resp.error ? `❌ ${resp.error}` : `✅ ${intentLabel}完成`,
          sql: resp.sql,
          columns: resp.columns,
          rows: resp.rows,
          chart: resp.chart,
          error: resp.error || undefined,
          timestamp: Date.now(),
        };
        setMessages((prev) => [...prev, assistantMsg]);

        if (!resp.error) {
          setAskResult(resp);
          setLastQuestion(question);
          setLatestResult(resp.intent === "chat" && resp.rows.length > 0
            ? { sql: resp.sql, columns: resp.columns, rows: resp.rows, chart: resp.chart }
            : null);
        }
      } else {
        // 普通 SQL 模式
        const resp = await sendQuestion(question, domain, sessionId, token, activeConversationId ?? undefined);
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
          setLastQuestion(question);
          // 登录态：记录会话 ID（首次提问后端自动创建会话）
          if (resp.conversation_id) {
            setActiveConversationId(resp.conversation_id);
          }
        }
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
  }, [domain, smartMode, sessionId, token, activeConversationId]);

  // ── 登录/登出 ──
  const handleLogin = useCallback((u: User, t: string) => {
    setUser(u);
    setToken(t);
    setEntered(true);
    setMessages([]);
    setLatestResult(null);
    setAskResult(null);
    setSessionId(newSessionId());
  }, []);

  const handleGuest = useCallback(() => {
    setUser(null);
    setToken("");
    setEntered(true);
    setMessages([]);
    setLatestResult(null);
    setAskResult(null);
    setSessionId(newSessionId());
  }, []);

  const handleLogout = useCallback(async () => {
    if (token) await apiLogout(token);
    clearAuth();
    setUser(null);
    setToken("");
    setEntered(false);
    setMessages([]);
    setLatestResult(null);
    setAskResult(null);
    setActiveConversationId(null);
    setSessionId(newSessionId());
  }, [token]);

  // ── 历史会话 ──
  const handleSelectConversation = useCallback(async (conv: Conversation) => {
    if (!token) return;
    setSessionError("");
    const history = await fetchConversationMessages(token, conv.id);
    // 转为 Message 列表
    const loaded: Message[] = [];
    history.forEach((h: HistoryMessage) => {
      loaded.push({
        id: `hist-${h.id}`,
        role: h.role,
        question: h.question || "",
        sql: h.sql || undefined,
        columns: h.columns || undefined,
        rows: h.rows || undefined,
        chart: h.chart,
        error: h.error || undefined,
        timestamp: new Date(h.created_at.replace(" ", "T")).getTime(),
      });
    });
    setMessages(loaded);
    setActiveConversationId(conv.id);
    setDomain(conv.domain);
    setSessionId(newSessionId());
    setLatestResult(null);
    setAskResult(null);
    // 恢复最后一个成功结果到右侧面板
    const lastAssistant = [...loaded].reverse().find((m) => m.role === "assistant" && m.sql && m.rows);
    if (lastAssistant) {
      setLatestResult({
        sql: lastAssistant.sql || "",
        columns: lastAssistant.columns || [],
        rows: lastAssistant.rows || [],
        chart: lastAssistant.chart || null,
      });
      setLastQuestion(lastAssistant.question);
    }
  }, [token]);

  const handleNewConversation = useCallback((conv: Conversation) => {
    setActiveConversationId(conv.id);
    setMessages([]);
    setLatestResult(null);
    setAskResult(null);
    setDomain(conv.domain);
    setSessionId(newSessionId());
  }, []);

  const handleSessionDeleted = useCallback(() => {
    // 当前会话被删除 → 清空
    setActiveConversationId(null);
    setMessages([]);
    setLatestResult(null);
    setAskResult(null);
    setSessionId(newSessionId());
  }, []);

  const handleUploadSuccess = useCallback(async (uploadedDomain: string) => {
    await refreshDomains();
    // 自动切到上传的域
    if (uploadedDomain !== domain) {
      setDomain(uploadedDomain);
      setMessages([]);
      setLatestResult(null);
      setAskResult(null);
      setSessionId(newSessionId());
    }
  }, [domain, refreshDomains]);

  // 当前域的示例问题（自定义域无示例）
  const examples = EXAMPLES[domain] || [];
  const domainLabel = (d: DomainInfo) =>
    `${DOMAIN_ICONS[d.key] || "📂"} ${d.label}`;
  const currentDomain = domains.find((d) => d.key === domain) || {
    key: domain, label: domain, is_custom: true, table_count: 0, total_rows: 0,
  };

  /** 格式化大数字（1.34M） */
  const formatRows = (n: number): string => {
    if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
    if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
    return String(n);
  };

  return (
    <div className="app">
      {!entered && (
        <LoginPanel onLogin={handleLogin} onGuest={handleGuest} />
      )}

      {entered && (
        <>
      <header className="app-header">
        <div className="app-logo">
          <div className="app-logo-mark">
            <BarChart3 size={17} />
          </div>
          <div>
            <h1>智能数据分析系统</h1>
            <div className="app-subtitle">自然语言 → SQL → 结果</div>
          </div>
        </div>
        <div className="header-spacer" />
        <div className="mode-toggle">
          <button
            className={`mode-btn ${mode === "sql" ? "active" : ""}`}
            onClick={() => setMode("sql")}
          >
            <Database size={14} /> 结构化问答
          </button>
          <button
            className={`mode-btn ${mode === "table" ? "active" : ""}`}
            onClick={() => setMode("table")}
          >
            <Table2 size={14} /> 非结构化表格
          </button>
        </div>
        {mode === "sql" && (
          <>
            <select
              className="domain-select"
              value={domain}
              onChange={(e) => {
                setDomain(e.target.value);
                setMessages([]);
                setLatestResult(null);
                setAskResult(null);
                setSessionId(newSessionId()); // 切换域 = 新会话
              }}
            >
              {domains.map((d) => (
                <option key={d.key} value={d.key}>{domainLabel(d)}</option>
              ))}
            </select>
            <button className="upload-btn-header" onClick={() => setShowUpload(true)}>
              <Upload size={14} /> 上传数据
            </button>
          </>
        )}
        <div className="user-bar">
          <div className="user-avatar">
            {user ? user.username.slice(0, 1).toUpperCase() : "客"}
          </div>
          <span className="user-name">{user ? user.username : "游客"}</span>
          <button className="logout-btn" onClick={handleLogout}>
            <LogOut size={13} />
            {user ? "退出" : "切换"}
          </button>
        </div>
      </header>

      <main className="app-main">
        {user && (
          <aside className="session-sidebar">
            <div className="sidebar-brand">
              <div className="sidebar-brand-mark">
                <BarChart3 size={17} />
              </div>
              <div>
                <div className="sidebar-brand-name">智能数据分析</div>
                <div className="sidebar-brand-sub">对话式 BI 平台</div>
              </div>
            </div>
            <SessionList
              token={token}
              currentDomain={domain}
              activeId={activeConversationId}
              onSelect={handleSelectConversation}
              onNew={handleNewConversation}
              onDeleted={handleSessionDeleted}
              onError={setSessionError}
            />
            <div className="sidebar-user">
              <div className="user-avatar">
                {user.username.slice(0, 1).toUpperCase()}
              </div>
              <span className="user-name">{user.username}</span>
            </div>
          </aside>
        )}
        {mode === "sql" ? (
          <>
            <div className="chat-section">
              {sessionError && <div className="upload-error">❌ {sessionError}</div>}
              <ChatHistory messages={messages} />
              {examples.length > 0 && (
                <div className="examples-bar">
                  {examples.map((q, i) => (
                    <button key={i} className="example-btn" onClick={() => handleSend(q)} disabled={loading}>
                      {q}
                    </button>
                  ))}
                </div>
              )}
              {examples.length === 0 && (
                <div className="examples-bar">
                  <span className="custom-domain-hint">
                    💡 自定义域 — 直接输入问题即可分析已上传的数据
                  </span>
                </div>
              )}
              <div className="smart-toggle-bar">
                <label className={`smart-toggle ${smartMode ? "on" : ""}`}>
                  <input
                    type="checkbox"
                    checked={smartMode}
                    onChange={(e) => {
                      setSmartMode(e.target.checked);
                      setAskResult(null);
                    }}
                  />
                  <span className="smart-toggle-label">🧠 智能路由</span>
                  <span className="smart-toggle-hint">
                    {smartMode ? "已开启：自动识别 查询/报告/建模" : "开启后自动判断问题类型"}
                  </span>
                </label>
              </div>
              <ChatInput onSend={handleSend} loading={loading} />
            </div>

            <div className="result-section">
              {reportError && <div className="upload-error">❌ {reportError}</div>}
              {modelError && <div className="upload-error">❌ {modelError}</div>}

              {/* 数据域概览卡片 */}
              <div className="overview-cards">
                <div className="overview-card overview-main">
                  <span className="overview-label">当前数据域</span>
                  <span className="overview-value">{currentDomain.label}</span>
                </div>
                <div className="overview-card">
                  <span className="overview-label">数据表</span>
                  <span className="overview-value">{currentDomain.table_count} 张</span>
                </div>
                <div className="overview-card">
                  <span className="overview-label">数据总量</span>
                  <span className="overview-value">{formatRows(currentDomain.total_rows)} 行</span>
                </div>
                <div className="overview-card">
                  <span className="overview-label">分析能力</span>
                  <span className="overview-value">SQL + 报告 + 建模</span>
                </div>
              </div>

              {/* 查询结果统计卡片 */}
              {latestResult && (
                <div className="result-stat-cards">
                  <div className="stat-card">
                    <span className="stat-icon">📊</span>
                    <div className="stat-body">
                      <span className="stat-label">结果行数</span>
                      <span className="stat-value">{latestResult.rows.length.toLocaleString()}</span>
                    </div>
                  </div>
                  <div className="stat-card">
                    <span className="stat-icon">📋</span>
                    <div className="stat-body">
                      <span className="stat-label">字段数</span>
                      <span className="stat-value">{latestResult.columns.length}</span>
                    </div>
                  </div>
                  <div className="stat-card">
                    <span className="stat-icon">📈</span>
                    <div className="stat-body">
                      <span className="stat-label">图表</span>
                      <span className="stat-value">{latestResult.chart ? "已生成" : "无"}</span>
                    </div>
                  </div>
                  <div className="stat-card">
                    <span className="stat-icon">✅</span>
                    <div className="stat-body">
                      <span className="stat-label">状态</span>
                      <span className="stat-value">查询成功</span>
                    </div>
                  </div>
                </div>
              )}
              {askResult && askResult.report && (
                <div className="report-content smart-report">
                  <div className="report-header">
                    <span className="report-title">📄 决策分析报告（智能路由）</span>
                  </div>
                  <pre className="smart-report-text">{askResult.report}</pre>
                </div>
              )}
              {askResult && askResult.modeling && (
                <div className="report-content smart-model">
                  <div className="report-header">
                    <span className="report-title">🔬 数据建模分析（智能路由）</span>
                  </div>
                  {askResult.summary && <p className="report-p">📝 {askResult.summary}</p>}
                  <div className="model-grid">
                    <div className="model-card">
                      <span className="model-label">数据列</span>
                      <span className="model-value">{askResult.modeling.column || "-"}</span>
                    </div>
                    <div className="model-card">
                      <span className="model-label">数据点</span>
                      <span className="model-value">{askResult.modeling.data_points ?? "-"}</span>
                    </div>
                    <div className="model-card">
                      <span className="model-label">异常点</span>
                      <span className="model-value">
                        {Array.isArray(askResult.modeling.anomalies) ? askResult.modeling.anomalies.length : "-"}
                      </span>
                    </div>
                    <div className="model-card">
                      <span className="model-label">趋势</span>
                      <span className="model-value">
                        {askResult.modeling.trend ? (askResult.modeling.trend.slope > 0 ? "上升 ↗" : "下降 ↘") : "-"}
                      </span>
                    </div>
                  </div>
                  {askResult.modeling.trend && askResult.modeling.trend.forecast.length > 0 && (
                    <p className="report-p">
                      🔮 未来预测：{askResult.modeling.trend.forecast.map((v) =>
                        Number(v).toLocaleString(undefined, { maximumFractionDigits: 0 })
                      ).join(" → ")}
                    </p>
                  )}
                </div>
              )}
              {latestResult && (
                <>
                  <ReportDisplay
                    question={lastQuestion}
                    domain={domain}
                    onError={setReportError}
                  />
                  <ModelDisplay
                    question={lastQuestion}
                    domain={domain}
                    onError={setModelError}
                  />
                  <SqlDisplay sql={latestResult.sql} />
                  <ChartDisplay chart={latestResult.chart} columns={latestResult.columns} rows={latestResult.rows} />
                  <ResultTable columns={latestResult.columns} rows={latestResult.rows} />
                </>
              )}
              {!latestResult && !askResult && !loading && (
                <div className="empty-result">👆 选择行业，输入问题开始分析</div>
              )}
            </div>
          </>
        ) : (
          <div className="tableqa-section">
            {qaError && <div className="upload-error">❌ {qaError}</div>}
            <TableQaPanel onError={setQaError} />
          </div>
        )}
      </main>

      {showUpload && (
        <UploadPanel
          domains={domains}
          currentDomain={domain}
          onClose={() => setShowUpload(false)}
          onSuccess={handleUploadSuccess}
        />
      )}
        </>
      )}
    </div>
  );
}

export default App;
