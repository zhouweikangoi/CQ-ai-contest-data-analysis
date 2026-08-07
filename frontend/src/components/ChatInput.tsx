import { useEffect, useRef, useState } from "react";
import { Loader2, Send } from "lucide-react";

interface Props {
  onSend: (question: string) => void;
  loading: boolean;
  domain: string;
}

interface Suggestion {
  kind: "table" | "column";
  table: string;
  tableCn: string;
  name: string;
  cn: string;
}

// schema 建议缓存（按域，避免重复请求）
const schemaCache = new Map<string, Suggestion[]>();

async function getSchemaSuggestions(domain: string): Promise<Suggestion[]> {
  const cached = schemaCache.get(domain);
  if (cached) return cached;
  try {
    const resp = await fetch(`/api/domains/${encodeURIComponent(domain)}/schema`);
    const data = await resp.json();
    const list: Suggestion[] = [];
    for (const t of data.tables || []) {
      list.push({ kind: "table", table: t.name, tableCn: t.cn || "", name: t.name, cn: t.cn || "" });
      for (const c of t.columns || []) {
        list.push({ kind: "column", table: t.name, tableCn: t.cn || "", name: c.name, cn: c.cn || c.comment || "" });
      }
    }
    schemaCache.set(domain, list);
    return list;
  } catch {
    return [];
  }
}

export default function ChatInput({ onSend, loading, domain }: Props) {
  const [input, setInput] = useState("");
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [showList, setShowList] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const debounceRef = useRef<number | null>(null);

  // 切换数据域时清空建议
  useEffect(() => {
    setSuggestions([]);
    setShowList(false);
  }, [domain]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (input.trim() && !loading) {
      onSend(input.trim());
      setInput("");
      setShowList(false);
    }
  };

  // 输入变化 → debounce 匹配表名/字段名（英文名 + 中文名）
  const handleChange = (value: string) => {
    setInput(value);
    if (debounceRef.current) window.clearTimeout(debounceRef.current);
    if (!value.trim()) {
      setShowList(false);
      return;
    }
    debounceRef.current = window.setTimeout(async () => {
      const all = await getSchemaSuggestions(domain);
      const kw = value.toLowerCase();
      const matched = all
        .filter(
          (s) =>
            s.name.toLowerCase().includes(kw) ||
            s.cn.includes(value) ||
            s.table.toLowerCase().includes(kw) ||
            s.tableCn.includes(value)
        )
        .slice(0, 8);
      setSuggestions(matched);
      setShowList(matched.length > 0);
    }, 300);
  };

  // 点击建议 → 插入到光标位置
  const insertSuggestion = (s: Suggestion) => {
    const el = inputRef.current;
    if (!el) return;
    const start = el.selectionStart ?? el.value.length;
    const end = el.selectionEnd ?? el.value.length;
    const next = el.value.slice(0, start) + s.name + el.value.slice(end);
    setInput(next);
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(start + s.name.length, start + s.name.length);
    });
    setShowList(false);
  };

  return (
    <form onSubmit={handleSubmit} className="chat-input">
      <div className="chat-input-wrap">
        <input
          ref={inputRef}
          className="input-field"
          placeholder="输入问题，如：统计各客户类型的数量（输入表名/字段名自动提示）"
          value={input}
          disabled={loading}
          onChange={(e) => handleChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape") setShowList(false);
          }}
          onBlur={() => setTimeout(() => setShowList(false), 150)}
        />
        {showList && (
          <ul className="suggest-list">
            {suggestions.map((s, i) => (
              <li
                key={`${s.kind}-${s.table}-${s.name}-${i}`}
                onMouseDown={(e) => {
                  e.preventDefault();
                  insertSuggestion(s);
                }}
              >
                <span className="suggest-kind">{s.kind === "table" ? "表" : "列"}</span>
                <span className="suggest-name">{s.name}</span>
                {s.cn && <span className="suggest-cn">{s.cn}</span>}
                <span className="suggest-table">{s.tableCn || s.table}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <button type="submit" disabled={loading || !input.trim()} className="send-btn">
        {loading ? <Loader2 size={16} className="spin" /> : <Send size={16} />}
      </button>
    </form>
  );
}
