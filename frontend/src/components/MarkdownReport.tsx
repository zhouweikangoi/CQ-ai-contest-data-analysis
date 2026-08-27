import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import "./MarkdownReport.css";

interface Props {
  content: string;
}

/**
 * 决策报告 Markdown 渲染组件
 * 将后端返回的 Markdown 报告渲染为排版良好的标题 / 表格 / 列表
 */
export default function MarkdownReport({ content }: Props) {
  return (
    <div className="markdown-report">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{content}</ReactMarkdown>
    </div>
  );
}
