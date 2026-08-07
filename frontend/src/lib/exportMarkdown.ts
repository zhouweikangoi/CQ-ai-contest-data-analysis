import type { Message } from "../types";

function chartTypeCn(t?: string): string {
  if (t === "bar") return "柱状图";
  if (t === "line") return "折线图";
  if (t === "pie") return "饼图";
  return t || "";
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
  const md = messagesToMarkdown(messages);
  const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  a.href = url;
  a.download =
    filename ||
    `conversation-${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}.md`;
  a.click();
  URL.revokeObjectURL(url);
}
