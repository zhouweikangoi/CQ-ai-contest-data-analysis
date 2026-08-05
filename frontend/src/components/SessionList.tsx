import { useEffect, useState } from "react";
import { MessageSquare, Plus, Trash2 } from "lucide-react";
import type { Conversation } from "../types";
import {
  fetchConversations,
  createConversation,
  deleteConversation,
} from "../api/conversations";

interface Props {
  token: string;
  currentDomain: string;
  activeId: number | null;
  onSelect: (conv: Conversation) => void;
  onNew: (conv: Conversation) => void;
  onDeleted: () => void;
  onError: (msg: string) => void;
}

export default function SessionList({
  token, currentDomain, activeId, onSelect, onNew, onDeleted, onError,
}: Props) {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(false);

  const load = async () => {
    const list = await fetchConversations(token);
    setConversations(list);
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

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
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async (id: number) => {
    const ok = await deleteConversation(token, id);
    if (ok) {
      await load();
      onDeleted();
    } else {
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

  return (
    <div className="session-list">
      <div className="session-header">
        <span className="session-title">历史会话</span>
        <button className="session-new-btn" onClick={handleNew} disabled={loading}>
          <Plus size={13} /> 新建
        </button>
      </div>

      {conversations.length === 0 && (
        <div className="session-empty">
          <MessageSquare size={24} strokeWidth={1.5} style={{ marginBottom: 6, opacity: 0.5 }} />
          <br />
          暂无历史会话
          <br />
          开始提问后将自动保存
        </div>
      )}

      <div className="session-items">
        {conversations.map((c) => (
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
      </div>
    </div>
  );
}
