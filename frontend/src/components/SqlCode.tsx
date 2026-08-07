import { useMemo, useState } from "react";
import { Check, Copy } from "lucide-react";
import { toast } from "../lib/toast";

interface Props {
  sql: string;
  showCopy?: boolean;
  className?: string; // 追加样式（如 inline-sql-code）
}

/** SQL 关键字（SQLite + 项目常见用法） */
const KEYWORDS = new Set([
  "SELECT", "FROM", "WHERE", "GROUP", "BY", "ORDER", "HAVING", "LIMIT", "OFFSET",
  "JOIN", "INNER", "LEFT", "RIGHT", "FULL", "OUTER", "ON", "AND", "OR", "NOT",
  "IN", "LIKE", "BETWEEN", "IS", "NULL", "AS", "DISTINCT", "ASC", "DESC",
  "UNION", "ALL", "CASE", "WHEN", "THEN", "ELSE", "END", "CAST", "EXISTS",
  "WITH", "EXPLAIN", "PRAGMA", "SHOW", "TABLE", "TABLES", "DATABASE",
  "COUNT", "SUM", "AVG", "MIN", "MAX", "TOTAL", "ROUND", "ABS",
  "DATE", "STRFTIME", "SUBSTR", "IFNULL", "COALESCE", "REAL", "INTEGER", "TEXT",
]);

interface Token {
  text: string;
  cls: string;
}

/** 正则分词：注释 / 字符串 / 数字 / 标识符 / 空白 / 其他 */
const TOKEN_RE =
  /(--[^\n]*|\/\*[\s\S]*?\*\/|'[^']*'|"[^"]*"|\b\d+(?:\.\d+)?\b|[A-Za-z_][A-Za-z0-9_]*|\s+|.)/g;

function tokenize(sql: string): Token[] {
  const tokens: Token[] = [];
  let m: RegExpExecArray | null;
  while ((m = TOKEN_RE.exec(sql)) !== null) {
    const t = m[0];
    if (t.startsWith("--") || t.startsWith("/*")) tokens.push({ text: t, cls: "sql-comment" });
    else if (t.startsWith("'") || t.startsWith('"')) tokens.push({ text: t, cls: "sql-string" });
    else if (/^\d/.test(t)) tokens.push({ text: t, cls: "sql-number" });
    else if (/^\s+$/.test(t)) tokens.push({ text: t, cls: "" });
    else if (KEYWORDS.has(t.toUpperCase())) tokens.push({ text: t, cls: "sql-keyword" });
    else if (/^[A-Za-z_]/.test(t)) tokens.push({ text: t, cls: "sql-ident" });
    else tokens.push({ text: t, cls: "" });
  }
  return tokens;
}

export default function SqlCode({ sql, showCopy = true, className }: Props) {
  const [copied, setCopied] = useState(false);
  const tokens = useMemo(() => tokenize(sql), [sql]);

  if (!sql) return null;

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(sql);
      setCopied(true);
      toast("SQL 已复制");
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // 剪贴板不可用时静默失败
    }
  };

  return (
    <pre className={`sql-code ${className || ""}`}>
      <code>
        {tokens.map((t, i) =>
          t.cls ? (
            <span key={i} className={t.cls}>{t.text}</span>
          ) : (
            t.text
          )
        )}
      </code>
      {showCopy && (
        <button className="sql-copy-btn" onClick={handleCopy} title="复制 SQL">
          {copied ? <Check size={13} /> : <Copy size={13} />}
          {copied ? "已复制" : "复制"}
        </button>
      )}
    </pre>
  );
}
