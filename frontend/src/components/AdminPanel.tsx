import { useState, useEffect, useCallback } from "react";
import { Search, Users, MessageSquare, BarChart3, Loader2, ChevronLeft, ShieldAlert } from "lucide-react";
import {
  AdminAuthError,
  adminConversations,
  adminMessages,
  adminStats,
  getAdminToken,
  setAdminToken,
} from "../api/admin";

interface Conversation {
  id: number;
  user_id: number;
  username: string;
  title: string;
  domain: string;
  created_at: string;
  updated_at: string;
  message_count: number;
}

interface AdminMessage {
  id: number;
  role: string;
  question: string;
  sql: string | null;
  error: string | null;
  created_at: string;
}

interface Stats {
  total_users: number;
  total_conversations: number;
  total_messages: number;
}

const DOMAIN_LABELS: Record<string, string> = {
  finance: "💰 金融",
  healthcare: "🏥 医疗",
  telecom: "📡 通信",
};

export default function AdminPanel() {
  const [tab, setTab] = useState<"overview" | "conversations" | "messages">("overview");
  const [stats, setStats] = useState<Stats | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(false);

  // 消息详情
  const [selectedConv, setSelectedConv] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<AdminMessage[]>([]);

  // 鉴权：403 时提示填写管理员令牌（本机访问不会走到这里）
  const [authError, setAuthError] = useState("");
  const [tokenInput, setTokenInput] = useState(getAdminToken());

  const handleAuthError = useCallback((e: unknown) => {
    if (e instanceof AdminAuthError) setAuthError(e.message);
    else setAuthError("管理接口请求失败");
  }, []);

  // 加载统计
  useEffect(() => {
    adminStats<Stats>()
      .then(setStats)
      .catch(handleAuthError);
  }, [handleAuthError]);

  // 加载会话列表
  const loadConversations = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams({ limit: "100" });
      if (search) params.set("search", search);
      const data = await adminConversations<Conversation[]>(params);
      setConversations(Array.isArray(data) ? data : []);
      setAuthError("");
    } catch (e) {
      handleAuthError(e);
      setConversations([]);
    } finally {
      setLoading(false);
    }
  }, [search, handleAuthError]);

  useEffect(() => {
    loadConversations();
  }, [loadConversations]);

  // 查看会话消息
  const handleViewMessages = useCallback(async (conv: Conversation) => {
    setSelectedConv(conv);
    setTab("messages");
    try {
      const data = await adminMessages<{ messages?: AdminMessage[] }>(conv.id);
      setMessages(data.messages || []);
    } catch (e) {
      handleAuthError(e);
      setMessages([]);
    }
  }, [handleAuthError]);

  return (
    <div className="tableqa-section">
      <div className="tqa3" style={{ maxWidth: 960 }}>
        {/* 标题 */}
        <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 20 }}>
          <BarChart3 size={20} style={{ color: "var(--brand-600)" }} />
          <h2 style={{ fontSize: 18, fontWeight: 700 }}>管理后台</h2>
        </div>

        {/* 非本机访问：需管理员令牌（本机回环访问不会出现此条） */}
        {authError && (
          <div
            className="tqa3-group-card"
            style={{ borderLeft: "3px solid var(--danger)", marginBottom: 16, padding: 14 }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
              <ShieldAlert size={16} style={{ color: "var(--danger)" }} />
              <span style={{ fontSize: 13, fontWeight: 600 }}>需要管理员令牌</span>
            </div>
            <p style={{ fontSize: 12, lineHeight: 1.6, color: "var(--text-3)", marginBottom: 10 }}>
              {authError}
            </p>
            <div style={{ display: "flex", gap: 8 }}>
              <input
                className="tqa3-search-input"
                style={{ maxWidth: 320 }}
                type="password"
                placeholder="X-Admin-Token（.env 中的 ADMIN_TOKEN）"
                value={tokenInput}
                onChange={(e) => setTokenInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    setAdminToken(tokenInput.trim());
                    setAuthError("");
                    loadConversations();
                  }
                }}
              />
              <button
                className="tqa3-crumb active"
                onClick={() => {
                  setAdminToken(tokenInput.trim());
                  setAuthError("");
                  loadConversations();
                }}
              >
                保存并重试
              </button>
            </div>
          </div>
        )}

        {/* Tab 切换 */}
        <div className="tqa3-breadcrumb" style={{ marginBottom: 16 }}>
          <button
            className={`tqa3-crumb ${tab === "overview" ? "active" : ""}`}
            onClick={() => { setTab("overview"); setSelectedConv(null); }}
          >
            概览
          </button>
          <span style={{ color: "var(--text-3)", margin: "0 2px" }}>/</span>
          <button
            className={`tqa3-crumb ${tab === "conversations" ? "active" : ""}`}
            onClick={() => { setTab("conversations"); setSelectedConv(null); }}
          >
            会话记录
          </button>
          {tab === "messages" && selectedConv && (
            <>
              <span style={{ color: "var(--text-3)", margin: "0 2px" }}>/</span>
              <span className="tqa3-crumb active">
                {selectedConv.title} ({selectedConv.username})
              </span>
            </>
          )}
        </div>

        {/* ── 概览 ── */}
        {tab === "overview" && stats && (
          <div className="tqa3-task-grid" style={{ gridTemplateColumns: "repeat(3, 1fr)" }}>
            <div className="tqa3-group-card" style={{ textAlign: "center", padding: 24 }}>
              <Users size={28} style={{ color: "var(--brand-600)", marginBottom: 8 }} />
              <div style={{ fontSize: 24, fontWeight: 700, color: "var(--brand-600)" }}>
                {stats.total_users}
              </div>
              <div style={{ fontSize: 13, color: "var(--text-3)" }}>注册用户</div>
            </div>
            <div className="tqa3-group-card" style={{ textAlign: "center", padding: 24 }}>
              <MessageSquare size={28} style={{ color: "var(--brand-600)", marginBottom: 8 }} />
              <div style={{ fontSize: 24, fontWeight: 700, color: "var(--brand-600)" }}>
                {stats.total_conversations}
              </div>
              <div style={{ fontSize: 13, color: "var(--text-3)" }}>会话总数</div>
            </div>
            <div className="tqa3-group-card" style={{ textAlign: "center", padding: 24 }}>
              <BarChart3 size={28} style={{ color: "var(--brand-600)", marginBottom: 8 }} />
              <div style={{ fontSize: 24, fontWeight: 700, color: "var(--brand-600)" }}>
                {stats.total_messages}
              </div>
              <div style={{ fontSize: 13, color: "var(--text-3)" }}>消息总数</div>
            </div>
          </div>
        )}

        {/* ── 会话列表 ── */}
        {tab === "conversations" && (
          <>
            <div className="tqa3-groups-toolbar" style={{ marginBottom: 12 }}>
              <div className="tqa3-search-box">
                <Search size={15} className="tqa3-search-icon" />
                <input
                  className="tqa3-search-input"
                  placeholder="搜索会话标题或用户名..."
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter") loadConversations(); }}
                />
                {loading && <Loader2 size={14} className="spin" />}
              </div>
            </div>
            <div className="tqa3-group-list">
              {conversations.map((c) => (
                <div
                  key={c.id}
                  className="tqa3-group-card"
                  style={{ cursor: "pointer" }}
                  onClick={() => handleViewMessages(c)}
                >
                  <div className="tqa3-group-header">
                    <span className="tqa3-group-label">{c.title}</span>
                    <span className="tqa3-group-count">{c.message_count} 条消息</span>
                  </div>
                  <div style={{ display: "flex", gap: 12, fontSize: 12, color: "var(--text-3)", marginTop: 4 }}>
                    <span>👤 {c.username}</span>
                    <span>{DOMAIN_LABELS[c.domain] || c.domain}</span>
                    <span>{c.updated_at}</span>
                  </div>
                </div>
              ))}
              {conversations.length === 0 && !loading && (
                <div style={{ textAlign: "center", padding: 30, color: "var(--text-3)" }}>
                  暂无会话记录
                </div>
              )}
            </div>
          </>
        )}

        {/* ── 消息详情 ── */}
        {tab === "messages" && selectedConv && (
          <>
            <button
              className="tqa3-back-btn"
              style={{ marginBottom: 12 }}
              onClick={() => { setTab("conversations"); setSelectedConv(null); }}
            >
              <ChevronLeft size={14} /> 返回会话列表
            </button>
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              {messages.map((m) => (
                <div
                  key={m.id}
                  className="tqa3-group-card"
                  style={{
                    borderLeft: `3px solid ${m.role === "user" ? "var(--brand-500)" : "var(--text-3)"}`,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 4 }}>
                    <span style={{ fontSize: 12, fontWeight: 600, color: m.role === "user" ? "var(--brand-600)" : "var(--text-2)" }}>
                      {m.role === "user" ? "👤 用户" : "🤖 助手"}
                    </span>
                    <span style={{ fontSize: 11, color: "var(--text-3)" }}>{m.created_at}</span>
                  </div>
                  <p style={{ fontSize: 13, lineHeight: 1.6, color: "var(--text-1)", marginBottom: 4 }}>
                    {m.question}
                  </p>
                  {m.sql && (
                    <pre style={{
                      fontSize: 11.5, background: "var(--code-bg)", color: "#e2e8f0",
                      padding: "8px 10px", borderRadius: 6, overflow: "auto",
                      whiteSpace: "pre-wrap", wordBreak: "break-all",
                    }}>
                      {m.sql}
                    </pre>
                  )}
                  {m.error && (
                    <p style={{ fontSize: 12, color: "var(--danger)", marginTop: 4 }}>
                      ❌ {m.error}
                    </p>
                  )}
                </div>
              ))}
              {messages.length === 0 && (
                <div style={{ textAlign: "center", padding: 30, color: "var(--text-3)" }}>
                  暂无消息
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
