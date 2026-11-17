import { useState, useCallback, useEffect, useMemo, lazy, Suspense } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { BarChart3, Database, Table2, Upload, LogOut, FileText, Moon, Sun, Download, Printer, ChevronDown, FileCode2, PanelRightClose, PanelRightOpen, Maximize2, X, Bot } from "lucide-react";
import type { Message, DomainInfo, User, Conversation } from "./types";
import { fetchDomains, smartAsk, smartAskStream, getModelInfo } from "./api/chat";
import type { ModelInfo } from "./api/chat";
import { getToken, getStoredUser, clearAuth, logout as apiLogout } from "./api/auth";
import { loadConversationMessages } from "./lib/conversationMessages";
import { downloadMarkdown, downloadHtml, downloadDocx } from "./lib/exportMarkdown";
import { toast } from "./lib/toast";
import { EXAMPLES, domainLabel } from "./lib/examples";
import { clearDomainTablesCache, fetchDomainTables, type DomainTableInfo } from "./lib/domainTables";
import { extractSqlNote } from "./lib/sqlNote";
import { INTENT_LABEL, INTENT_PENDING_LABEL } from "./lib/intents";
import { formatNum } from "./lib/format";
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
import MarkdownReport from "./components/MarkdownReport";
import ModelDisplay from "./components/ModelDisplay";
import SessionList from "./components/SessionList";
import FloatingAssistant from "./components/FloatingAssistant";
import TableQaPanel from "./components/TableQaPanel";
import WelcomeDashboard from "./components/WelcomeDashboard";
import ReasoningChain from "./components/ReasoningChain";
import "./App.css";
import "./beautify.css";

let msgId = 0;

/** 生成会话 ID（多轮对话用） */
function newSessionId(): string {
  return `sess-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

/** 从 URL 路径解析当前模式 */
function pathToMode(path: string): "sql" | "table" | "metrics" | "admin" {
  if (path.startsWith("/table-qa")) return "table";
  if (path.startsWith("/metrics")) return "metrics";
  if (path.startsWith("/admin")) return "admin";
  return "sql";
}

function App() {
  // 桌面悬浮球模式（Electron 加载 ?desktop=1）
  const isDesktop = new URLSearchParams(window.location.search).get("desktop") === "1";
  const location = useLocation();
  const navigate = useNavigate();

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
  // 是否已进入系统：网页版精简后默认直入（游客/已登录用户都不再经过登录界面）
  const [entered, setEntered] = useState<boolean>(true);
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
  // 当前推理模型（顶栏展示「跑在哪个模型上」，支持切到九天平台）
  const [modelInfo, setModelInfo] = useState<ModelInfo | null>(null);
  // 当前域的表列表（概览卡展示"域内有哪些表/上传了什么文件"）
  const [currentTables, setCurrentTables] = useState<DomainTableInfo[]>([]);
  // 顶栏域下拉（手风琴）：各域表列表 + 展开状态
  const [appDomainOpen, setAppDomainOpen] = useState(false);
  const [appExpandedDomain, setAppExpandedDomain] = useState<string | null>(null);
  const [appTablesByDomain, setAppTablesByDomain] = useState<Record<string, DomainTableInfo[]>>({});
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
    notice?: string;
  } | null>(null);
  const [fullscreen, setFullscreen] = useState(false);

  // 从 messages 中提取最后一个用户问题（比 lastQuestion 状态更可靠）
  const currentQuestion = useMemo(() => {
    if (lastQuestion) return lastQuestion;
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === "user" && messages[i].question) return messages[i].question;
    }
    return "";
  }, [lastQuestion, messages]);

  // 追问建议（基于当前查询结果的列动态生成，与结果内容相关）
  const followUpSuggestions: string[] = useMemo(() => {
    if (!latestResult || !currentQuestion) return [];
    const cols = latestResult.columns;
    const suggestions: string[] = [];
    // 结果含分类维度列（地区/类型/产品…）→ 按维度细分
    const dimCol = cols.find((c) =>
      /(region|city|province|area|type|category|dept|department|product|customer|client|status|地区|城市|省|区域|类型|类别|部门|产品|客户|状态)/i.test(c)
    );
    if (dimCol) suggestions.push(`按${dimCol.replace(/_/g, " ")}细分统计`);
    // 结果含时间列 → 时间趋势 + 环比（无时间列时"对比上月"无法作答，不展示）
    const hasTimeCol = cols.some((c) => /(date|time|month|year|月|日|年|季度|时间)/i.test(c));
    if (hasTimeCol) {
      suggestions.push("按时间趋势分析");
      suggestions.push("对比上月变化");
    }
    suggestions.push("找出异常数据");
    return suggestions.slice(0, 3);
  }, [latestResult, currentQuestion]);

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

  // 当前推理模型（不阻塞渲染；失败则不显示标识）
  useEffect(() => {
    getModelInfo()
      .then(setModelInfo)
      .catch(() => {});
  }, []);

  // 桌面模式：html 透明背景（Electron transparent 窗口）
  useEffect(() => {
    if (isDesktop) document.documentElement.classList.add("desktop-page");
  }, [isDesktop]);

  // 主题应用到 <html> 并持久化（派发事件供悬浮球等组件同步图标）
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("theme", theme);
    window.dispatchEvent(new CustomEvent("app-theme-change", { detail: theme }));
  }, [theme]);

  
  // 数据域主题色应用到 <html>（供 beautify.css 按域着色）
  useEffect(() => {
    document.documentElement.dataset.domain = domain;
  }, [domain]);

  // 当前域的表列表（概览卡"本域数据表"）
  useEffect(() => {
    let alive = true;
    fetchDomainTables(domain).then((tables) => {
      if (alive) setCurrentTables(tables);
    });
    return () => { alive = false; };
  }, [domain]);

  // 顶栏域下拉展开时拉取各域表列表（手风琴展示）
  useEffect(() => {
    if (!appDomainOpen || domains.length === 0) return;
    let alive = true;
    domains.forEach((d) => {
      fetchDomainTables(d.key).then((tables) => {
        if (alive) setAppTablesByDomain((prev) => ({ ...prev, [d.key]: tables }));
      });
    });
    return () => { alive = false; };
  }, [appDomainOpen, domains]);

  // 悬浮球内切主题（派发 app-theme-change）→ 反向同步顶栏图标
  useEffect(() => {
    const onThemeChange = (e: Event) => {
      const next = (e as CustomEvent<string>).detail;
      if (next === "dark" || next === "light") setTheme(next);
    };
    window.addEventListener("app-theme-change", onThemeChange);
    return () => window.removeEventListener("app-theme-change", onThemeChange);
  }, []);

  const refreshDomains = useCallback(async () => {
    try {
      clearDomainTablesCache();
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
      question: "",
      thinking: "正在分析您的问题…",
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

    // 流式 SQL token 批量刷新：rAF 合并累积的 token 一次性写入，避免每 token 一次重渲染
    let sqlBuf: string[] = [];
    let sqlFlushTimer: number | null = null;
    const flushSql = () => {
      if (sqlFlushTimer !== null) { cancelAnimationFrame(sqlFlushTimer); sqlFlushTimer = null; }
      if (sqlBuf.length === 0) return;
      const tokens = sqlBuf;
      sqlBuf = [];
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantId
            ? { ...m, sqlTokens: [...(m.sqlTokens || []), ...tokens] }
            : m
        )
      );
    };
  
    // 结果渲染：流式 onResult 与非流式降级共用同一套逻辑
    const applyAskResponse = (data: Record<string, unknown>) => {
      const intent = data.intent as string;
      const intentLabel = INTENT_LABEL[intent] || "SQL 查询";

      if (data.error) {
        updateAssistant({
          question: "",
          streaming: false,
          sqlTokens: [],
          error: data.error as string,
        });
        return;
      }

      const finalMsg: Partial<Message> = {
        streaming: false,
        sqlTokens: [],
        // 完成后收起状态文案：有回答显示正文；纯分析结果收起（摘要/表格承载）；
        // 无回答无摘要时轻量标题兜底
        question: (data.answer as string)
          || ((data.summary as string) ? "" : `📊 ${intentLabel}结果`),
        notice: (data.notice as string) || undefined,
        sql: (data.sql as string) || undefined,
        columns: (data.columns as string[]) || undefined,
        rows: (data.rows as (string | number)[][]) || undefined,
        chart: (data.chart as import("./types").ChartConfig) || undefined,
        intent,
        // 层次化回答：摘要 + 追问选项 + 总行数（会话历史消息内展示）
        summary: (data.summary as string) || undefined,
        options: (data.options as string[]) || undefined,
        row_count: (data.row_count as number) || undefined,
        matched_question: (data.matched_question as string) || undefined,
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
        options: (data.options as string[]) || [],
        row_count: (data.row_count as number) || 0,
        conversation_id: (data.conversation_id as number) || null,
        notice: (data.notice as string) || "",
        error: null,
      };
      setAskResult(askResp);
      setLastQuestion(question);
      setLatestResult(
        intent === "chat" && askResp.rows.length > 0
          ? { sql: askResp.sql, columns: askResp.columns, rows: askResp.rows,
              chart: askResp.chart, notice: askResp.notice || undefined }
          : null
      );

      // 登录用户首次提问：后端自动建会话
      if (user && askResp.conversation_id && activeConversationId === null) {
        setActiveConversationId(askResp.conversation_id);
        setSessionVersion((v) => v + 1);
      }
    };

    try {
      await smartAskStream(
        question,
        domain,
        {
          onIntent: (intent) => {
            updateAssistant({ thinking: INTENT_PENDING_LABEL[intent] || "正在生成 SQL…", intent });
          },
          onSqlToken: (token) => {
            sqlBuf.push(token);
            if (sqlFlushTimer === null) sqlFlushTimer = requestAnimationFrame(flushSql);
          },
          onSqlDone: (sql) => {
            flushSql();
            updateAssistant({ thinking: "正在执行查询…", sql });
          },
          onResult: applyAskResponse,
          onError: (message) => {
            updateAssistant({
              question: "",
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
      // 流式中断（网络抖动/SSE 被掐断）→ 自动降级为非流式接口重试一次
      try {
        const data = await smartAsk(
          question,
          domain,
          sessionId,
          user ? token : undefined,
          user && activeConversationId ? activeConversationId : undefined
        );
        applyAskResponse(data as unknown as Record<string, unknown>);
      } catch {
        const errorMsg = err instanceof Error ? err.message : "请求失败";
        updateAssistant({
          question: "",
          streaming: false,
          sqlTokens: [],
          error: errorMsg,
        });
      }
    } finally {
      setLoading(false);
    }
  }, [domain, sessionId, token, user, activeConversationId]);

  // ── 登录/登出 ──
  // 重置会话（清空消息/结果并换新 sessionId，登录、登出、切换域等共用）
  const resetConversation = useCallback(() => {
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
    // 精简后不再弹登录界面：退出 = 回到游客态继续使用
    setEntered(true);
    setActiveConversationId(null);
    resetConversation();
  }, [token, resetConversation]);

  // ── 历史会话 ──
  const handleSelectConversation = useCallback(async (conv: Conversation) => {
    if (!token) return;
    setSessionError("");
    const { messages: loaded, error } = await loadConversationMessages(token, conv.id);
    if (error) {
      setSessionError(error);
      return;
    }
    // 先重置（清空旧消息/结果），再载入历史会话
    resetConversation();
    setMessages(loaded);
    setActiveConversationId(conv.id);
    setDomain(conv.domain);
    // 恢复最后一个成功结果到右侧面板
    const lastAssistant = [...loaded].reverse().find((m) => m.role === "assistant" && m.sql && m.rows);
    if (lastAssistant) {
      setLatestResult({
        sql: lastAssistant.sql || "",
        columns: lastAssistant.columns || [],
        rows: lastAssistant.rows || [],
        chart: lastAssistant.chart || null,
        notice: lastAssistant.notice || undefined,
      });
      setLastQuestion(lastAssistant.question);
    }
  }, [token, resetConversation]);

  const handleNewConversation = useCallback((conv: Conversation) => {
    setActiveConversationId(conv.id);
    resetConversation();
    setDomain(conv.domain);
  }, [resetConversation]);

  const handleSessionDeleted = useCallback(() => {
    // 当前会话被删除 → 清空
    setActiveConversationId(null);
    resetConversation();
  }, [resetConversation]);

  const handleUploadSuccess = useCallback(async (uploadedDomain: string) => {
    await refreshDomains();
    // 自动切到上传的域
    if (uploadedDomain !== domain) {
      setDomain(uploadedDomain);
      resetConversation();
    }
  }, [domain, refreshDomains, resetConversation]);

  // 当前域的示例问题（自定义域无示例）
  const examples = EXAMPLES[domain] || [];
  const currentDomain = domains.find((d) => d.key === domain) || {
    key: domain, label: domain, is_custom: true, table_count: 0, total_rows: 0,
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
          <span className="theme-toggle-icon" key={theme}>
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
        </div>
        {mode === "sql" && (
          <>
            {/* 域选择器（手风琴：点域名切换、点箭头展开看域内表/上传文件） */}
            <div className="app-domain-wrap">
              <button className="app-domain-trigger" onClick={() => setAppDomainOpen((v) => !v)}>
                <span className="app-domain-trigger-label">{domainLabel(currentDomain)}</span>
                <ChevronDown size={13} className={`app-domain-arrow${appDomainOpen ? " open" : ""}`} />
              </button>
              {appDomainOpen && (
                <>
                  <div className="app-domain-mask" onClick={() => setAppDomainOpen(false)} />
                  <div className="app-domain-dropdown">
                    {domains.map((d) => {
                      const tables = appTablesByDomain[d.key];
                      const expanded = appExpandedDomain === d.key;
                      const tableCount = tables?.length ?? d.table_count;
                      return (
                        <div key={d.key} className={`app-domain-item${d.key === domain ? " active" : ""}`}>
                          <div className="app-domain-row">
                            <span
                              className="app-domain-name"
                              onClick={() => {
                                setDomain(d.key);
                                resetConversation(); // 切换域 = 新会话
                                setAppDomainOpen(false);
                              }}
                            >
                              {domainLabel(d)}
                              {d.key === domain && <span className="app-domain-check">✓</span>}
                            </span>
                            <span className="app-domain-count">{tableCount} 张表</span>
                            <button
                              className={`app-domain-expand${expanded ? " open" : ""}`}
                              title={expanded ? "收起表列表" : "查看域内表（上传文件）"}
                              onClick={() => setAppExpandedDomain(expanded ? null : d.key)}
                            >
                              <ChevronDown size={12} />
                            </button>
                          </div>
                          {expanded && (
                            <div className="app-domain-tables">
                              {tables && tables.length > 0 ? (
                                tables.map((t) => {
                                  const display = t.file_name
                                    ? t.file_name
                                    : t.cn
                                      ? `${t.cn}(${t.name})`
                                      : t.name;
                                  return (
                                    <div key={t.name} className="app-domain-table" title={`${t.name} · ${t.row_count.toLocaleString()} 行`}>
                                      <span className="app-domain-table-name">📄 {display}</span>
                                      <span className="app-domain-table-rows">{t.row_count.toLocaleString()} 行</span>
                                    </div>
                                  );
                                })
                              ) : (
                                <div className="app-domain-table dim">{tables ? "（暂无表）" : "加载中…"}</div>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </>
              )}
            </div>
            {modelInfo && (
              <div
                className="model-chip"
                title={`provider=${modelInfo.provider} · model=${modelInfo.model}${modelInfo.endpoint_host ? ` · endpoint=${modelInfo.endpoint_host}` : ""}${modelInfo.fallback ? ` · fallback=${modelInfo.fallback}` : ""}`}
              >
                <Bot size={13} />
                <span className="model-chip-name">{modelInfo.model}</span>
                <span className="model-chip-src">{modelInfo.label}</span>
                {/* 请求实际发往的主机：换供应商时这里必然变化，模型名可以写死，主机名不行 */}
                {modelInfo.endpoint_host && (
                  <span className="model-chip-host">{modelInfo.endpoint_host}</span>
                )}
              </div>
            )}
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
          {/* 精简后无登录界面：游客态不显示切换按钮，登录态保留退出 */}
          {user && (
            <button className="logout-btn" onClick={handleLogout}>
              <LogOut size={13} /> 退出
            </button>
          )}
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
              <ChatHistory
                messages={messages}
                onOptionClick={(opt) => {
                  // "查看完整数据"由 ChatHistory 内部就地展开（与悬浮球一致），
                  // 不会回调到这里；保留兜底防误发
                  if (opt === "查看完整数据") return;
                  handleSend(opt);
                }}
              />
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
              {(latestResult?.notice || extractSqlNote(latestResult?.sql)) && (
                <div className="qa-note">💡 {latestResult?.notice || extractSqlNote(latestResult?.sql)}</div>
              )}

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
                  <span className="overview-value">{formatNum(currentDomain.total_rows)} 行</span>
                </div>
                <div className="overview-card">
                  <span className="overview-label">分析能力</span>
                  <span className="overview-value">SQL + 报告 + 建模</span>
                </div>
              </div>

              {/* 本域数据表（上传的文件）列表 */}
              <div className="overview-tables">
                <span className="overview-tables-title">📋 本域数据表</span>
                <div className="overview-tables-body">
                  {currentTables.length === 0 ? (
                    <span className="overview-tables-empty">暂无表数据</span>
                  ) : (
                    currentTables.map((t) => (
                      <span key={t.name} className="overview-table-chip" title={`${t.name} · ${t.row_count.toLocaleString()} 行`}>
                        {t.file_name || t.cn || t.name}
                        <span className="overview-table-rows">{t.row_count.toLocaleString()} 行</span>
                      </span>
                    ))
                  )}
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
              {askResult && askResult.intent === "meta" && askResult.answer && (
                <div className="report-content smart-report">
                  <div className="report-header">
                    <span className="report-title"><Database size={15} /> 数据结构说明</span>
                  </div>
                  <pre className="smart-report-text">{askResult.answer}</pre>
                  <div className="qa-meta-source">
                    由表结构与行数直接统计生成，未经大模型改写
                  </div>
                </div>
              )}
              {askResult && askResult.intent === "faq" && askResult.answer && (
                <div className="report-content smart-report">
                  <div className="report-header">
                    <span className="report-title"><Bot size={15} /> 系统功能说明</span>
                  </div>
                  <pre className="smart-report-text">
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
                      <p className="report-p report-p-matched">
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
                  <MarkdownReport content={askResult.report} />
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
                    className="toolbar-btn fullscreen-btn"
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
          onDomainsChanged={refreshDomains}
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
            <h3 className="fullscreen-title">📊 查询结果</h3>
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
          Powered by <span>{modelInfo ? `${modelInfo.model} · ${modelInfo.label}` : "DeepSeek"}</span> | <span>RAG + ChromaDB</span> | <span>React 19</span> | <span>FastAPI</span>
        </div>
      )}
        </>
      )}
    </div>
  );
}

export default App;
