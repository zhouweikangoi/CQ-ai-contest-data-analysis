import { useState, useCallback, useEffect, lazy, Suspense } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { BarChart3, Database, Table2, Upload, LogOut, FileText, Moon, Sun, Download, Printer, Gauge, ChevronDown, FileCode2, PanelRightClose, PanelRightOpen, Maximize2, X, Bot } from "lucide-react";
import type { Message, DomainInfo, User, Conversation, HistoryMessage } from "./types";
import { fetchDomains, smartAskStream } from "./api/chat";
import { getToken, getStoredUser, clearAuth, logout as apiLogout } from "./api/auth";
import { fetchConversationMessages } from "./api/conversations";
import { downloadMarkdown, downloadHtml, downloadDocx } from "./lib/exportMarkdown";
import { toast } from "./lib/toast";
import ChatInput from "./components/ChatInput";
import ChatHistory from "./components/ChatHistory";
import Toast from "./components/Toast";
import SqlDisplay from "./components/SqlDisplay";
import ResultTable from "./components/ResultTable";
// 图表组件懒加载（ECharts ~1MB 仅在出现图表时按需加载）
const ChartDisplay = lazy(() => import("./components/ChartDisplay"));
// 性能监控面板懒加载（与图表共享 ECharts chunk）
const MetricsPanel = lazy(() => import("./components/MetricsPanel"));
// 管理后台懒加载
const AdminPanel = lazy(() => import("./components/AdminPanel"));
import UploadPanel from "./components/UploadPanel";
import ReportDisplay from "./components/ReportDisplay";
import ModelDisplay from "./components/ModelDisplay";
import LoginPanel from "./components/LoginPanel";
import SessionList from "./components/SessionList";
import FloatingAssistant from "./components/FloatingAssistant";
import TableQaPanel from "./components/TableQaPanel";
import WelcomeDashboard from "./components/WelcomeDashboard";
import ReasoningChain from "./components/ReasoningChain";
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
  // 桌面悬浮球模式（Electron 加载 ?desktop=1）
  const isDesktop = new URLSearchParams(window.location.search).get("desktop") === "1";
  const location = useLocation();
  const navigate = useNavigate();

  // 从 URL 路径同步 mode
  const pathToMode = (path: string): "sql" | "table" | "metrics" | "admin" => {
    if (path.startsWith("/table-qa")) return "table";
    if (path.startsWith("/metrics")) return "metrics";
    if (path.startsWith("/admin")) return "admin";
    return "sql";
  };
  const [mode, setMode] = useState<"sql" | "table" | "metrics" | "admin">(() => pathToMode(location.pathname));
  // 结果面板展开/收起
  const [resultOpen, setResultOpen] = useState(true);
  // 主题：localStorage 优先，其次跟随系统偏好
  const [theme, setTheme] = useState<"light" | "dark">(() => {
    const saved = localStorage.getItem("theme");
    if (saved === "dark" || saved === "light") return saved;
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  });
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
  const [reportError, setReportError] = useState("");
  const [modelError, setModelError] = useState("");
  const [qaError, setQaError] = useState("");
  const [lastQuestion, setLastQuestion] = useState("");
  const [askResult, setAskResult] = useState<import("./types").AskResponse | null>(null);
  const [sessionId, setSessionId] = useState(newSessionId());
  // 会话列表刷新信号（首次提问自动建会话后触发重载）
  const [sessionVersion, setSessionVersion] = useState(0);
  // 导出菜单开关
  const [exportOpen, setExportOpen] = useState(false);
  const [latestResult, setLatestResult] = useState<{
    sql: string;
    columns: string[];
    rows: (string | number)[][];
    chart: import("./types").ChartConfig | null;
  } | null>(null);
  const [fullscreen, setFullscreen] = useState(false);

  // 从 messages 中提取最后一个用户问题（比 lastQuestion 状态更可靠）
  const currentQuestion = lastQuestion || (() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === "user" && messages[i].question) return messages[i].question;
    }
    return "";
  })();

  // 追问建议（基于当前查询结果自动生成）
  const followUpSuggestions: string[] = (() => {
    if (!latestResult || !currentQuestion) return [];
    const suggestions: string[] = [];
    suggestions.push("按地区细分统计");
    suggestions.push("对比上月变化");
    suggestions.push("找出异常数据");
    return suggestions;
  })();

  // mode 变化时同步 URL
  const handleSetMode = useCallback((m: "sql" | "table" | "metrics" | "admin") => {
    setMode(m);
    const path = m === "metrics" ? "/metrics" : m === "admin" ? "/admin" : m === "table" ? "/table-qa" : "/";
    navigate(path);
  }, [navigate]);

  // URL 变化时同步 mode
  useEffect(() => {
    setMode(pathToMode(location.pathname));
  }, [location.pathname]);

  // 启动时从后端加载域列表
  useEffect(() => {
    fetchDomains()
      .then(setDomains)
      .catch(() => {}); // 失败时使用默认列表
  }, []);

  // 桌面模式：html 透明背景（Electron transparent 窗口）
  useEffect(() => {
    if (isDesktop) document.documentElement.classList.add("desktop-page");
  }, [isDesktop]);

  // 主题应用到 <html> 并持久化
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("theme", theme);
  }, [theme]);

  const refreshDomains = useCallback(async () => {
    try {
      const list = await fetchDomains();
      setDomains(list);
    } catch {
      // ignore
    }
  }, []);

  const handleSend = useCallback(async (question: string) => {
    // 预加载图表 chunk
    void import("./components/ChartDisplay");
    const userMsg: Message = {
      id: `msg-${++msgId}`,
      role: "user",
      question,
      timestamp: Date.now(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);
    setAskResult(null);
  
    // 创建流式 assistant 消息占位
    const assistantId = `msg-${++msgId}`;
    const streamingMsg: Message = {
      id: assistantId,
      role: "assistant",
      question: "正在分析您的问题…",
      streaming: true,
      sqlTokens: [],
      timestamp: Date.now(),
    };
    setMessages((prev) => [...prev, streamingMsg]);
  
    const updateAssistant = (patch: Partial<Message>) => {
      setMessages((prev) =>
        prev.map((m) => (m.id === assistantId ? { ...m, ...patch } : m))
      );
    };
  
    try {
      await smartAskStream(
        question,
        domain,
        {
          onIntent: (intent) => {
            const label =
              intent === "report" ? "正在生成决策报告…"
              : intent === "model" ? "正在建模分析…"
              : intent === "table_qa" ? "正在匹配题库…"
              : intent === "faq" ? "正在回答…"
              : "正在生成 SQL…";
            updateAssistant({ question: label, intent });
          },
          onSqlToken: (token) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === assistantId
                  ? { ...m, sqlTokens: [...(m.sqlTokens || []), token] }
                  : m
              )
            );
          },
          onSqlDone: (sql) => {
            updateAssistant({ question: "SQL 生成完成，正在执行查询…", sql });
          },
          onResult: (data) => {
            const intent = data.intent as string;
            const intentLabel =
              intent === "model" ? "建模分析"
              : intent === "report" ? "决策报告"
              : intent === "table_qa" ? "表格问答"
              : "SQL 查询";
  
            if (data.error) {
              updateAssistant({
                question: `❌ ${data.error}`,
                streaming: false,
                sqlTokens: [],
                error: data.error as string,
              });
              return;
            }
  
            const finalMsg: Partial<Message> = {
              streaming: false,
              sqlTokens: [],
              // faq/table_qa：直接展示文字回答（不再覆盖成"✅ 完成"状态文案）
              question: (data.answer as string) || `✅ ${intentLabel}完成`,
              sql: (data.sql as string) || undefined,
              columns: (data.columns as string[]) || undefined,
              rows: (data.rows as (string | number)[][]) || undefined,
              chart: (data.chart as import("./types").ChartConfig) || undefined,
              intent,
            };
            updateAssistant(finalMsg);
  
            // 更新右侧面板
            const askResp: import("./types").AskResponse = {
              intent: intent as import("./types").AskResponse["intent"],
              report: (data.report as string) || "",
              summary: (data.summary as string) || "",
              modeling: (data.modeling as import("./types").ModelResponse["modeling"]) || null,
              answer: (data.answer as string) || "",
              matched_question: (data.matched_question as string) || "",
              sql: (data.sql as string) || "",
              columns: (data.columns as string[]) || [],
              rows: (data.rows as (string | number)[][]) || [],
              chart: (data.chart as import("./types").ChartConfig) || null,
              conversation_id: (data.conversation_id as number) || null,
              error: null,
            };
            setAskResult(askResp);
            setLastQuestion(question);
            setLatestResult(
              intent === "chat" && askResp.rows.length > 0
                ? { sql: askResp.sql, columns: askResp.columns, rows: askResp.rows, chart: askResp.chart }
                : null
            );
  
            // 登录用户首次提问：后端自动建会话
            if (user && askResp.conversation_id && activeConversationId === null) {
              setActiveConversationId(askResp.conversation_id);
              setSessionVersion((v) => v + 1);
            }
          },
          onError: (message) => {
            updateAssistant({
              question: `❌ ${message}`,
              streaming: false,
              sqlTokens: [],
              error: message,
            });
          },
          onDone: () => {
            // 确保 streaming 标记清除
            updateAssistant({ streaming: false });
          },
        },
        sessionId,
        user ? token : undefined,
        user && activeConversationId ? activeConversationId : undefined
      );
    } catch (err: unknown) {
      const errorMsg = err instanceof Error ? err.message : "请求失败";
      updateAssistant({
        question: `❌ ${errorMsg}`,
        streaming: false,
        sqlTokens: [],
        error: errorMsg,
      });
    } finally {
      setLoading(false);
    }
  }, [domain, sessionId, token, user, activeConversationId]);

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
    try {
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
    } catch {
      setSessionError("加载会话失败");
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

  // ── 桌面悬浮球模式（Electron）：只渲染助手小窗 ──
  if (isDesktop) {
    return (
      <div className="desktop-app">
        <Toast />
        <FloatingAssistant
          desktop
          token={token}
          domains={domains}
          domain={domain}
          onDomainChange={setDomain}
          onUploadSuccess={async (d) => {
            await refreshDomains();
            setDomain(d);
          }}
        />
      </div>
    );
  }

  return (
    <div className="app">
      <Toast />
      {/* 悬浮球数据分析助手（主交互入口） */}
      <FloatingAssistant
        token={token}
        domains={domains}
        domain={domain}
        onDomainChange={setDomain}
        onUploadSuccess={async (d) => {
          await refreshDomains();
          setDomain(d);
        }}
      />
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
        <button
          className="theme-toggle-btn"
          title={theme === "dark" ? "切换为亮色模式" : "切换为暗色模式"}
          onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
        >
          <span style={{ display: "inline-flex" }} key={theme}>
            {theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
          </span>
        </button>
        <div className="mode-toggle">
          <button
            className={`mode-btn ${mode === "sql" ? "active" : ""}`}
            onClick={() => handleSetMode("sql")}
          >
            <Database size={14} /> 数据问答
          </button>
          <button
            className={`mode-btn ${mode === "table" ? "active" : ""}`}
            onClick={() => handleSetMode("table")}
          >
            <Table2 size={14} /> 表格题库
          </button>
          <button
            className={`mode-btn ${mode === "metrics" ? "active" : ""}`}
            onClick={() => handleSetMode("metrics")}
          >
            <Gauge size={14} /> 性能监控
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
            <SessionList
              token={token}
              currentDomain={domain}
              activeId={activeConversationId}
              refreshKey={sessionVersion}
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
            {messages.length === 0 && !latestResult && !askResult && !loading ? (
              <div className={`chat-section ${!resultOpen ? "chat-section-full" : ""}`}>
                <WelcomeDashboard domains={domains} onQuickAsk={handleSend} />
                <div className="welcome-input-wrap">
                  <ChatInput onSend={handleSend} loading={loading} domain={domain} />
                </div>
              </div>
            ) : (
            <>
            <div className={`chat-section ${!resultOpen ? "chat-section-full" : ""}`}>
              {sessionError && <div className="upload-error">❌ {sessionError}</div>}
              <div className="chat-toolbar">
                <div className="toolbar-dropdown">
                  <button
                    className="toolbar-btn"
                    disabled={messages.length === 0}
                    onClick={() => setExportOpen(!exportOpen)}
                    title="导出对话"
                  >
                    <Download size={13} /> 导出 <ChevronDown size={12} />
                  </button>
                  {exportOpen && (
                    <ul className="toolbar-menu">
                      <li
                        onClick={() => {
                          downloadMarkdown(messages);
                          setExportOpen(false);
                          toast("已导出 Markdown");
                        }}
                      >
                        <FileText size={13} /> Markdown（.md）
                      </li>
                      <li
                        onClick={() => {
                          downloadHtml(messages);
                          setExportOpen(false);
                          toast("已导出 HTML（可用 Word 打开）");
                        }}
                      >
                        <FileCode2 size={13} /> HTML 文档
                      </li>
                      <li
                        onClick={() => {
                          void downloadDocx(messages).then(() => toast("已导出 Word 文档"));
                          setExportOpen(false);
                        }}
                      >
                        <FileText size={13} /> Word 文档（.docx）
                      </li>
                    </ul>
                  )}
                </div>
                <button
                  className="toolbar-btn"
                  disabled={messages.length === 0}
                  onClick={() => window.print()}
                  title="打印 / 另存为 PDF"
                >
                  <Printer size={13} /> 打印
                </button>
              </div>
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
              <ChatInput onSend={handleSend} loading={loading} domain={domain} />
            </div>
            </>
            )}

            {/* 结果面板切换按钮 */}
            <button
              className="result-toggle-btn"
              onClick={() => setResultOpen(!resultOpen)}
              title={resultOpen ? "收起结果面板" : "展开结果面板"}
            >
              {resultOpen ? <PanelRightClose size={16} /> : <PanelRightOpen size={16} />}
            </button>

            {resultOpen && (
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
              {askResult && askResult.intent === "faq" && askResult.answer && (
                <div className="report-content smart-report">
                  <div className="report-header">
                    <span className="report-title"><Bot size={15} /> 系统功能说明</span>
                  </div>
                  <pre className="smart-report-text" style={{ whiteSpace: "pre-wrap" }}>
                    {askResult.answer}
                  </pre>
                </div>
              )}
              {askResult && askResult.intent === "table_qa" && (
                <div className="report-content smart-report">
                  <div className="report-header">
                    <span className="report-title"><FileText size={15} /> 表格题自动匹配</span>
                  </div>
                  {askResult.matched_question && (
                    <div className="report-subqueries">
                      <span className="report-subquery-label">
                        已匹配题库题目：
                      </span>
                      <p className="report-p" style={{ marginTop: 6 }}>
                        {askResult.matched_question}
                      </p>
                    </div>
                  )}
                  <div className="tableqa-result-answer">
                    <span className="tableqa-result-label">💡 答案</span>
                    <p className="tableqa-answer-text">{askResult.answer || "无答案"}</p>
                  </div>
                  {askResult.error && <div className="upload-error">❌ {askResult.error}</div>}
                </div>
              )}
              {askResult && askResult.report && (
                <div className="report-content smart-report">
                  <div className="report-header">
                    <span className="report-title"><FileText size={15} /> 决策分析报告</span>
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
                        {askResult.modeling.anomaly_count != null
                          ? (askResult.modeling.anomaly_count === 0 ? "无异常" : `${askResult.modeling.anomaly_count} 个`)
                          : "-"}
                      </span>
                    </div>
                    <div className="model-card">
                      <span className="model-label">整体趋势</span>
                      <span className="model-value">
                        {askResult.modeling.trend_direction || "-"}
                      </span>
                    </div>
                  </div>
                  {askResult.modeling.seasonality_text && (
                    <p className="report-p">🔄 {askResult.modeling.seasonality_text}</p>
                  )}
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
                  {askResult && (
                    <ReasoningChain
                      intent={askResult.intent}
                      sql={latestResult.sql}
                      hasSafetyCheck={true}
                      hasResult={latestResult.rows.length > 0}
                    />
                  )}
                  <ReportDisplay
                    question={currentQuestion}
                    domain={domain}
                    onError={setReportError}
                  />
                  <ModelDisplay
                    question={currentQuestion}
                    domain={domain}
                    onError={setModelError}
                  />
                  <SqlDisplay sql={latestResult.sql} />
                  <Suspense fallback={<div className="chart-loading">图表加载中…</div>}>
                    <ChartDisplay chart={latestResult.chart} rows={latestResult.rows} />
                  </Suspense>
                  <ResultTable columns={latestResult.columns} rows={latestResult.rows} />
                  {/* 追问建议 */}
                  {followUpSuggestions.length > 0 && (
                    <div className="followup-suggestions">
                      {followUpSuggestions.map((s, i) => (
                        <button key={i} className="followup-btn" onClick={() => handleSend(s)} disabled={loading}>
                          💡 {s}
                        </button>
                      ))}
                    </div>
                  )}
                  {/* 全屏查看按钮 */}
                  <button
                    className="toolbar-btn"
                    style={{ marginTop: 8 }}
                    onClick={() => setFullscreen(true)}
                    title="全屏查看结果"
                  >
                    <Maximize2 size={13} /> 全屏查看
                  </button>
                </>
              )}
              {!latestResult && !askResult && !loading && (
                <div className="empty-result">👆 选择行业，输入问题开始分析</div>
              )}
            </div>
            )}
          </>
        ) : mode === "table" ? (
          <div className="tableqa-section">
            {qaError && <div className="upload-error">❌ {qaError}</div>}
            <TableQaPanel onError={setQaError} />
          </div>
        ) : mode === "admin" ? (
          <Suspense fallback={<div className="empty-result">管理面板加载中…</div>}>
            <AdminPanel />
          </Suspense>
        ) : (
          <Suspense fallback={<div className="empty-result">监控面板加载中…</div>}>
            <MetricsPanel />
          </Suspense>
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

      {/* 全屏结果展示 */}
      {fullscreen && latestResult && (
        <div className="fullscreen-overlay" onClick={() => setFullscreen(false)}>
          <div className="fullscreen-content" onClick={(e) => e.stopPropagation()}>
            <button className="fullscreen-close" onClick={() => setFullscreen(false)}>
              <X size={16} />
            </button>
            <h3 style={{ margin: "0 0 16px", fontSize: 16 }}>📊 查询结果</h3>
            <Suspense fallback={<div className="chart-loading">图表加载中…</div>}>
              <ChartDisplay chart={latestResult.chart} rows={latestResult.rows} />
            </Suspense>
            <ResultTable columns={latestResult.columns} rows={latestResult.rows} />
          </div>
        </div>
      )}

      {/* 技术水印 */}
      {entered && (
        <div className="tech-watermark">
          Powered by <span>DeepSeek</span> | <span>RAG + ChromaDB</span> | <span>React 19</span> | <span>FastAPI</span>
        </div>
      )}
        </>
      )}
    </div>
  );
}

export default App;
