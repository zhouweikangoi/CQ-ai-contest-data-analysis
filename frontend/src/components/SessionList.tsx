import { useEffect, useRef, useState } from "react";
import { MessageSquare, Plus, Search, Trash2 } from "lucide-react";
import type { Conversation } from "../types";
import {
  fetchConversations,
  createConversation,
  deleteConversation,
} from "../api/conversations";
import { toast } from "../lib/toast";

interface Props {
  token: string;
  currentDomain: string;
  activeId: number | null;
  refreshKey?: number; // 变化时重新加载列表（如提问后自动建会话）
  onSelect: (conv: Conversation) => void;
  onNew: (conv: Conversation) => void;
  onDeleted: () => void;
  onError: (msg: string) => void;
}

const PAGE_SIZE = 20; // 每页会话数（滚动到底自动加载下一页）

export default function SessionList({
  token, currentDomain, activeId, refreshKey = 0, onSelect, onNew, onDeleted, onError,
}: Props) {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(true);
  const [keyword, setKeyword] = useState("");
  const sentinelRef = useRef<HTMLDivElement>(null);

  const load = async () => {
    try {
      const list = await fetchConversations(token, PAGE_SIZE, 0);
      setConversations(list);
      setHasMore(list.length >= PAGE_SIZE);
    } catch {
      // 网络异常或解析失败时保持空列表
      setConversations([]);
      setHasMore(false);
    }
  };

  const loadMore = async () => {
    if (loadingMore || !hasMore) return;
    setLoadingMore(true);
    try {
      const more = await fetchConversations(token, PAGE_SIZE, conversations.length);
      setConversations((prev) => {
        // 去重（删除/新增并发场景）
        const known = new Set(prev.map((c) => c.id));
        return [...prev, ...more.filter((c) => !known.has(c.id))];
      });
      setHasMore(more.length >= PAGE_SIZE);
    } catch {
      // 加载更多失败时停止重试
      setHasMore(false);
    } finally {
      setLoadingMore(false);
    }
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, refreshKey]);

  // 滚动到底自动加载下一页
  useEffect(() => {
    const el = sentinelRef.current;
    if (!el || !hasMore) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting) loadMore();
      },
      { rootMargin: "120px" }
    );
    io.observe(el);
    return () => io.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasMore, conversations.length]);

  const handleNew = async () => {
    setLoading(true);
    try {
      const conv = await createConversation(token, currentDomain);
      if (conv && !conv.error) {
        await load();
        onNew(conv);
      } else {
        onError(conv?.error || "创建会话失败");
      }
    } catch {
      onError("创建会话失败");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: number) => {
    try {
      const ok = await deleteConversation(token, id);
      if (ok) {
        await load();
        onDeleted();
        toast("会话已删除");
      } else {
        onError("删除失败");
      }
    } catch {
      onError("删除失败");
    }
  };

  const formatTime = (ts: string): string => {
    try {
      const d = new Date(ts.replace(" ", "T"));
      return d.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
    } catch {
      return ts.slice(5, 16);
    }
  };

  // 本地搜索过滤（按标题匹配，支持中英文，忽略大小写）
  const kw = keyword.trim().toLowerCase();
  const filtered = kw
    ? conversations.filter((c) => (c.title || "").toLowerCase().includes(kw))
    : conversations;

  return (
    <div className="session-list">
      <div className="session-header">
        <span className="session-title">历史会话</span>
        <button className="session-new-btn" onClick={handleNew} disabled={loading}>
          <Plus size={13} /> 新建
        </button>
      </div>

      <div className="session-search">
        <Search size={13} className="session-search-icon" />
        <input
          className="session-search-input"
          placeholder="搜索会话标题…"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
        />
      </div>

      {filtered.length === 0 && (
        <div className="session-empty">
          <MessageSquare size={24} strokeWidth={1.5} style={{ marginBottom: 6, opacity: 0.5 }} />
          <br />
          {kw ? "未找到匹配的会话" : "暂无历史会话"}
          <br />
          {kw ? "换个关键词试试" : "开始提问后将自动保存"}
        </div>
      )}

      <div className="session-items">
        {filtered.map((c) => (
          <div
            key={c.id}
            className={`session-item ${activeId === c.id ? "active" : ""}`}
            onClick={() => onSelect(c)}
          >
            <MessageSquare size={15} className="session-item-icon" />
            <div className="session-item-main">
              <span className="session-item-title">{c.title || "未命名会话"}</span>
              <span className="session-item-meta">
                {c.domain} · {c.message_count} 条 · {formatTime(c.updated_at)}
              </span>
            </div>
            <button
              className="session-item-del"
              title="删除会话"
              onClick={(e) => {
                e.stopPropagation();
                handleDelete(c.id);
              }}
            >
              <Trash2 size={14} />
            </button>
          </div>
        ))}
        {/* 底部哨兵：滚动到此处自动加载下一页 */}
        <div ref={sentinelRef} className="session-sentinel">
          {loadingMore && <span className="session-loading-more">加载更多…</span>}
        </div>
      </div>
    </div>
  );
}
