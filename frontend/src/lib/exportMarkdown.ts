import type { Message } from "../types";

function chartTypeCn(t?: string): string {
  if (t === "bar") return "柱状图";
  if (t === "line") return "折线图";
  if (t === "pie") return "饼图";
  return t || "";
}

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

function defaultFilename(ext: string): string {
  const d = new Date();
  return `conversation-${d.getFullYear()}${pad2(d.getMonth() + 1)}${pad2(d.getDate())}.${ext}`;
}

/** 下载文本文件（Blob） */
function downloadBlob(content: string, filename: string, mime: string): void {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

/** HTML 转义（导出 HTML 前对用户/助手文本统一转义，防止破坏文档结构） */
function escapeHtml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** 把消息流转为 Markdown 文本 */
export function messagesToMarkdown(messages: Message[]): string {
  const lines: string[] = [
    "# 对话记录",
    "",
    `- 导出时间：${new Date().toLocaleString("zh-CN")}`,
    `- 消息数：${messages.length}`,
    "",
  ];

  for (const m of messages) {
    if (m.role === "user") {
      lines.push("## 👤 用户", "", m.question, "");
      continue;
    }
    lines.push("## 🤖 AI 助手", "");
    if (m.error) {
      lines.push(`> ❌ ${m.error}`, "");
    } else if (m.question) {
      lines.push(m.question, "");
    }
    if (m.sql) {
      lines.push("```sql", m.sql, "```", "");
    }
    if (m.columns && m.rows && m.rows.length > 0) {
      const chartDesc = m.chart ? `，图表：${chartTypeCn(m.chart.type)}` : "";
      lines.push(`**结果**（${m.rows.length} 行${chartDesc}）：`, "");
      lines.push(`| ${m.columns.join(" | ")} |`);
      lines.push(`|${m.columns.map(() => "---").join("|")}|`);
      for (const row of m.rows.slice(0, 10)) {
        lines.push(`| ${row.map((v) => String(v ?? "")).join(" | ")} |`);
      }
      if (m.rows.length > 10) {
        lines.push(`…（共 ${m.rows.length} 行，已省略）`, "");
      }
      lines.push("");
    }
  }
  return lines.join("\n");
}

/** 下载 Markdown 文件（Blob） */
export function downloadMarkdown(messages: Message[], filename?: string): void {
  downloadBlob(
    messagesToMarkdown(messages),
    filename || defaultFilename("md"),
    "text/markdown;charset=utf-8"
  );
}

// ═══════════════════════════════════════════════
// HTML 导出（内联样式，Word 可直接打开）
// ═══════════════════════════════════════════════

const HTML_STYLE = `
  body { font-family: "Microsoft YaHei", sans-serif; margin: 40px; color: #1f2937; line-height: 1.7; }
  h1 { color: #4f46e5; border-bottom: 2px solid #4f46e5; padding-bottom: 8px; }
  h2 { color: #374151; margin-top: 28px; }
  .msg { margin: 14px 0; }
  .user { color: #4f46e5; font-weight: 600; }
  .assistant { color: #059669; font-weight: 600; }
  .sql { background: #f1f5f9; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; font-family: Consolas, monospace; font-size: 13px; overflow-x: auto; }
  .sql-kw { color: #1d4ed8; font-weight: 600; }
  .sql-str { color: #047857; }
  .sql-num { color: #b91c1c; }
  table { border-collapse: collapse; margin: 10px 0; font-size: 13px; }
  th, td { border: 1px solid #d1d5db; padding: 6px 12px; text-align: left; }
  th { background: #eef2ff; }
  .meta { color: #6b7280; font-size: 12px; }
  .error { color: #dc2626; }
`;

/** 简单 SQL 高亮（HTML 内联） */
function highlightSql(sql: string): string {
  const kw =
    /\b(SELECT|FROM|WHERE|GROUP|BY|ORDER|HAVING|LIMIT|JOIN|ON|AND|OR|NOT|IN|LIKE|AS|DISTINCT|ASC|DESC|CASE|WHEN|THEN|ELSE|END|CAST|COUNT|SUM|AVG|MIN|MAX|DATE|STRFTIME|IFNULL|COALESCE)\b/g;
  const str = /('[^']*')/g;
  const num = /\b(\d+(?:\.\d+)?)\b/g;
  return escapeHtml(sql)
    .replace(str, '<span class="sql-str">$1</span>')
    .replace(num, '<span class="sql-num">$1</span>')
    .replace(kw, '<span class="sql-kw">$1</span>');
}

/** 把消息流转为 HTML 文档（内联样式，可直接用 Word 打开） */
export function messagesToHtml(messages: Message[]): string {
  const parts: string[] = [];
  parts.push(`<h1>对话记录</h1>`);
  parts.push(
    `<p class="meta">导出时间：${new Date().toLocaleString("zh-CN")} · 消息数：${messages.length}</p>`
  );
  for (const m of messages) {
    if (m.role === "user") {
      parts.push(`<div class="msg"><span class="user">👤 用户</span><p>${escapeHtml(m.question)}</p></div>`);
      continue;
    }
    parts.push(`<div class="msg"><span class="assistant">🤖 AI 助手</span>`);
    if (m.error) parts.push(`<p class="error">❌ ${escapeHtml(m.error)}</p>`);
    else if (m.question) parts.push(`<p>${escapeHtml(m.question)}</p>`);
    if (m.sql) parts.push(`<pre class="sql">${highlightSql(m.sql)}</pre>`);
    if (m.columns && m.rows && m.rows.length > 0) {
      const chartDesc = m.chart ? `（图表：${chartTypeCn(m.chart.type)}）` : "";
      parts.push(`<p class="meta">结果：${m.rows.length} 行${chartDesc}</p>`);
      parts.push(`<table><thead><tr>${m.columns.map((c) => `<th>${escapeHtml(c)}</th>`).join("")}</tr></thead><tbody>`);
      for (const row of m.rows.slice(0, 20)) {
        parts.push(`<tr>${row.map((v) => `<td>${escapeHtml(String(v ?? ""))}</td>`).join("")}</tr>`);
      }
      if (m.rows.length > 20) parts.push(`<tr><td colspan="${m.columns.length}">… 共 ${m.rows.length} 行（已省略）</td></tr>`);
      parts.push(`</tbody></table>`);
    }
    parts.push(`</div>`);
  }
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>对话记录</title><style>${HTML_STYLE}</style></head><body>${parts.join("")}</body></html>`;
}

/** 下载 HTML 文件 */
export function downloadHtml(messages: Message[], filename?: string): void {
  downloadBlob(messagesToHtml(messages), filename || defaultFilename("html"), "text/html;charset=utf-8");
}

// ═══════════════════════════════════════════════
// DOCX 导出（前端 docx 库）
// ═══════════════════════════════════════════════

/** 下载 Word 文档（.docx） */
export async function downloadDocx(messages: Message[], filename?: string): Promise<void> {
  const {
    Document,
    HeadingLevel,
    Packer,
    Paragraph,
    Table,
    TableCell,
    TableRow,
    TextRun,
    WidthType,
  } = await import("docx");

  const children: import("docx").FileChild[] = [];
  children.push(
    new Paragraph({
      heading: HeadingLevel.HEADING_1,
      children: [new TextRun({ text: "对话记录", color: "4F46E5", bold: true })],
    })
  );
  children.push(
    new Paragraph({
      children: [new TextRun({ text: `导出时间：${new Date().toLocaleString("zh-CN")} · 消息数：${messages.length}`, italics: true, color: "6B7280", size: 18 })],
    })
  );

  for (const m of messages) {
    if (m.role === "user") {
      children.push(new Paragraph({ children: [new TextRun({ text: "👤 用户", bold: true, color: "4F46E5" })] }));
      children.push(new Paragraph({ text: m.question }));
      continue;
    }
    children.push(new Paragraph({ children: [new TextRun({ text: "🤖 AI 助手", bold: true, color: "059669" })] }));
    if (m.error) children.push(new Paragraph({ children: [new TextRun({ text: `❌ ${m.error}`, color: "DC2626" })] }));
    else if (m.question) children.push(new Paragraph({ text: m.question }));
    if (m.sql) {
      children.push(
        new Paragraph({
          children: [new TextRun({ text: m.sql, font: "Consolas", size: 18 })],
          shading: { type: "clear", fill: "F1F5F9" },
        })
      );
    }
    if (m.columns && m.rows && m.rows.length > 0) {
      const chartDesc = m.chart ? `（图表：${chartTypeCn(m.chart.type)}）` : "";
      children.push(new Paragraph({ children: [new TextRun({ text: `结果：${m.rows.length} 行${chartDesc}`, italics: true, color: "6B7280", size: 18 })] }));
      const headerCells = m.columns.map(
        (c) => new TableCell({ children: [new Paragraph({ children: [new TextRun({ text: c, bold: true })] })] })
      );
      const bodyRows = m.rows.slice(0, 20).map(
        (row) => new TableRow({
          children: row.map((v) => new TableCell({ children: [new Paragraph({ text: String(v ?? "") })] })),
        })
      );
      children.push(new Table({ width: { size: 100, type: WidthType.PERCENTAGE }, rows: [new TableRow({ children: headerCells }), ...bodyRows] }));
    }
  }

  const doc = new Document({ sections: [{ children }] });
  const blob = await Packer.toBlob(doc);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename || defaultFilename("docx");
  a.click();
  URL.revokeObjectURL(url);
}
