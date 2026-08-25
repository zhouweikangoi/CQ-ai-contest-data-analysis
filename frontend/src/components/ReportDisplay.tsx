import { useEffect, useState } from "react";
import { FileText, Loader2, RefreshCw } from "lucide-react";
import type { ReportResponse } from "../types";
import { generateReport } from "../api/chat";
import SqlCode from "./SqlCode";

interface Props {
  question: string;
  domain: string;
  onError: (msg: string) => void;
}

/** HTML 转义（LLM 输出进入 dangerouslySetInnerHTML 前必须转义，防注入） */
function escapeHtml(s: string): string {
  return s
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** 行内 Markdown：先转义 HTML 防注入，再转换 **加粗** → <strong> */
function inline(s: string): string {
  return escapeHtml(s).replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>");
}

export default function ReportDisplay({ question, domain, onError }: Props) {
  const [loading, setLoading] = useState(false);
  const [report, setReport] = useState<ReportResponse | null>(null);

  // 问题/数据域变化时清空旧报告（避免展示与当前问题不匹配的上一份内容）
  useEffect(() => {
    setReport(null);
    setLoading(false);
  }, [question, domain]);

  const handleGenerate = async () => {
    setLoading(true);
    setReport(null);
    try {
      const resp = await generateReport(question, domain);
      if (resp.error) {
        onError(resp.error);
      } else {
        setReport(resp);
      }
    } catch (err: unknown) {
      onError(err instanceof Error ? err.message : "报告生成失败");
    } finally {
      setLoading(false);
    }
  };

  // 简单的 markdown 渲染（处理标题/列表/表格）
  const renderMarkdown = (md: string) => {
    const lines = md.split("\n");
    const blocks: React.ReactNode[] = [];
    let inList = false;
    let listItems: string[] = [];

    const flushList = () => {
      if (inList) {
        blocks.push(
          <ul key={`list-${blocks.length}`} className="report-list">
            {listItems.map((item, i) => (
              <li key={i} dangerouslySetInnerHTML={{ __html: inline(item) }} />
            ))}
          </ul>
        );
        listItems = [];
        inList = false;
      }
    };

    lines.forEach((line, idx) => {
      const trimmed = line.trim();
      if (trimmed.startsWith("### ")) {
        flushList();
        blocks.push(<h4 key={idx} className="report-h3" dangerouslySetInnerHTML={{ __html: inline(trimmed.slice(4)) }} />);
      } else if (trimmed.startsWith("## ")) {
        flushList();
        blocks.push(<h3 key={idx} className="report-h3" dangerouslySetInnerHTML={{ __html: inline(trimmed.slice(3)) }} />);
      } else if (trimmed.startsWith("# ")) {
        flushList();
        blocks.push(<h2 key={idx} className="report-h2" dangerouslySetInnerHTML={{ __html: inline(trimmed.slice(2)) }} />);
      } else if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
        inList = true;
        listItems.push(trimmed.slice(2));
      } else if (trimmed.startsWith("|")) {
        flushList();
        // 表格行
        const cells = trimmed.split("|").filter((c) => c.trim() !== "").map((c) => c.trim());
        if (!cells.every((c) => /^:?-{2,}:?$/.test(c))) {
          blocks.push(
            <div key={idx} className="report-table-row">
              {cells.map((c, i) => (
                <span key={i} className="report-table-cell" dangerouslySetInnerHTML={{ __html: inline(c) }} />
              ))}
            </div>
          );
        }
      } else if (trimmed.startsWith("> ")) {
        flushList();
        blocks.push(<blockquote key={idx} className="report-quote" dangerouslySetInnerHTML={{ __html: inline(trimmed.slice(2)) }} />);
      } else if (/^-{3,}$/.test(trimmed) || /^\*{3,}$/.test(trimmed)) {
        flushList();
        blocks.push(<hr key={idx} className="report-hr" />);
      } else if (trimmed === "") {
        flushList();
      } else if (trimmed.startsWith("**") && trimmed.endsWith("**")) {
        flushList();
        blocks.push(<p key={idx} className="report-bold">{trimmed.replace(/\*\*/g, "")}</p>);
      } else {
        flushList();
        // 行内加粗（先转义再替换，防止 LLM 输出中的 HTML 注入）
        blocks.push(<p key={idx} className="report-p" dangerouslySetInnerHTML={{ __html: inline(trimmed) }} />);
      }
    });
    flushList();
    return blocks;
  };

  return (
    <div className="report-display">
      {!report && !loading && (
        <button className="report-btn" onClick={handleGenerate}>
          📄 生成决策报告
        </button>
      )}
      {loading && <div className="report-loading"><Loader2 size={16} className="spin" /> AI 正在分析数据并撰写报告...</div>}
      {report && report.report && (
        <div className="report-content">
          <div className="report-header">
            <span className="report-title"><FileText size={16} /> 决策分析报告</span>
            <button className="report-regenerate" onClick={handleGenerate}><RefreshCw size={12} /> 重新生成</button>
          </div>
          {report.sub_queries && report.sub_queries.length > 0 && (
            <div className="report-subqueries">
              <span className="report-subquery-label">🤖 智能编排 {report.sub_queries.length} 个分析维度：</span>
              <div className="report-subquery-list">
                {report.sub_queries.map((q, i) => (
                  <span key={i} className="report-subquery-tag">{i + 1}. {q.slice(0, 30)}{q.length > 30 ? "…" : ""}</span>
                ))}
              </div>
            </div>
          )}
          {renderMarkdown(report.report)}
          {report.sql && (
            <details className="report-sql-details">
              <summary>查看分析 SQL</summary>
              <SqlCode sql={report.sql} className="report-sql-code" />
            </details>
          )}
        </div>
      )}
    </div>
  );
}
