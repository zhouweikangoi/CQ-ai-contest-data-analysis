import { useEffect, useRef, useState } from "react";
import { Loader2, Send } from "lucide-react";

interface Props {
  onSend: (question: string) => void;
  loading: boolean;
  domain: string;
  /** 挂载后自动聚焦（悬浮球面板打开时使用） */
  autoFocus?: boolean;
}

interface Suggestion {
  kind: "table" | "column" | "function";
  table: string;
  tableCn: string;
  name: string;
  cn: string;
  sample?: string;
  template?: string; // 函数插入模板（含括号，光标停在括号内）
}

/** 常用聚合/函数（输入前缀匹配） */
const FUNCTIONS: { name: string; cn: string; template: string }[] = [
  { name: "COUNT", cn: "计数", template: "COUNT()" },
  { name: "SUM", cn: "求和", template: "SUM()" },
  { name: "AVG", cn: "平均值", template: "AVG()" },
  { name: "MIN", cn: "最小值", template: "MIN()" },
  { name: "MAX", cn: "最大值", template: "MAX()" },
  { name: "ROUND", cn: "四舍五入", template: "ROUND()" },
  { name: "ABS", cn: "绝对值", template: "ABS()" },
  { name: "COALESCE", cn: "取首个非空", template: "COALESCE()" },
  { name: "IFNULL", cn: "空值替换", template: "IFNULL()" },
  { name: "DISTINCT", cn: "去重", template: "DISTINCT()" },
  { name: "CAST", cn: "类型转换", template: "CAST( AS )" },
  { name: "STRFTIME", cn: "时间格式化", template: "STRFTIME('%Y-%m', )" },
  { name: "DATE", cn: "日期函数", template: "DATE()" },
];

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
      list.push({
        kind: "table", table: t.name, tableCn: t.cn || "",
        name: t.name, cn: t.cn || "", sample: `约 ${t.row_count ?? "?"} 行`,
      });
      for (const c of t.columns || []) {
        list.push({
          kind: "column", table: t.name, tableCn: t.cn || "",
          name: c.name, cn: c.cn || c.comment || "",
          sample: c.sample || "",
        });
      }
    }
    schemaCache.set(domain, list);
    return list;
  } catch {
    return [];
  }
}

export default function ChatInput({ onSend, loading, domain, autoFocus = false }: Props) {
  const [input, setInput] = useState("");
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [showList, setShowList] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const debounceRef = useRef<number | null>(null);
  // 域切换序号：异步补全回调完成后校验，丢弃过期域的匹配结果（防串域建议）
  const domainSeqRef = useRef(0);

  // 挂载后自动聚焦（面板每次打开都重新挂载本组件）
  useEffect(() => {
    if (autoFocus) inputRef.current?.focus();
  }, [autoFocus]);

  // 切换数据域时清空建议（序号 +1 使在途的异步匹配结果失效）
  useEffect(() => {
    setSuggestions([]);
    setShowList(false);
    domainSeqRef.current += 1;
  }, [domain]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (input.trim() && !loading) {
      onSend(input.trim());
      setInput("");
      setShowList(false);
    }
  };

  // 输入变化 → debounce 匹配表名/字段名/函数（英文名 + 中文名）
  const handleChange = (value: string) => {
    setInput(value);
    if (debounceRef.current) window.clearTimeout(debounceRef.current);
    if (!value.trim()) {
      setShowList(false);
      return;
    }
    debounceRef.current = window.setTimeout(async () => {
      const seq = domainSeqRef.current;
      const kw = value.toLowerCase();
      const schema = await getSchemaSuggestions(domain);
      // 等待期间切换了数据域 → 丢弃过期建议
      if (seq !== domainSeqRef.current) return;
      const matchedSchema = schema
        .filter(
          (s) =>
            s.name.toLowerCase().includes(kw) ||
            s.cn.includes(value) ||
            s.table.toLowerCase().includes(kw) ||
            s.tableCn.includes(value)
        )
        .slice(0, 8);
      const matchedFuncs: Suggestion[] = FUNCTIONS.filter(
        (f) => f.name.toLowerCase().includes(kw) || f.cn.includes(value)
      ).map((f) => ({
        kind: "function", table: "", tableCn: "",
        name: f.template, cn: f.cn, template: f.template,
      }));
      const matched = [...matchedFuncs, ...matchedSchema].slice(0, 10);
      setSuggestions(matched);
      setShowList(matched.length > 0);
    }, 300);
  };

  // 点击建议 → 插入到光标位置（函数插入后光标停在括号内）
  const insertSuggestion = (s: Suggestion) => {
    const el = inputRef.current;
    if (!el) return;
    const text = s.template || s.name;
    const cursorOffset = s.kind === "function" ? text.lastIndexOf(")") : text.length;
    const start = el.selectionStart ?? el.value.length;
    const end = el.selectionEnd ?? el.value.length;
    const next = el.value.slice(0, start) + text + el.value.slice(end);
    setInput(next);
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(start + cursorOffset, start + cursorOffset);
    });
    setShowList(false);
  };

  const kindLabel = (k: Suggestion["kind"]) =>
    k === "table" ? "表" : k === "column" ? "列" : "函数";

  return (
    <form onSubmit={handleSubmit} className="chat-input">
      <div className="chat-input-wrap">
        <input
          ref={inputRef}
          className="input-field"
          placeholder="输入问题，如：统计各客户类型的数量（输入表名/字段名/函数自动提示）"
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
                <span className="suggest-kind">{kindLabel(s.kind)}</span>
                <span className="suggest-name">{s.template || s.name}</span>
                {s.cn && <span className="suggest-cn">{s.cn}</span>}
                {s.sample && <span className="suggest-sample">示例: {s.sample}</span>}
                <span className="suggest-table">{s.tableCn || s.table}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
      <button
        type="submit"
        disabled={loading || !input.trim()}
        className="send-btn"
        onMouseEnter={() => void import("../components/ChartDisplay")}
      >
        <span className="send-btn-icon" key={loading ? "loading" : "ready"}>
          {loading ? <Loader2 size={16} className="spin" /> : <Send size={16} />}
        </span>
      </button>
    </form>
  );
}
