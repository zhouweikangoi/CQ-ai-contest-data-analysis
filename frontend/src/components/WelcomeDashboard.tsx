import type { DomainInfo } from "../types";

interface Props {
  domains: DomainInfo[];
  onQuickAsk: (question: string) => void;
}

const EXAMPLES: Record<string, string[]> = {
  finance: [
    "统计不同类型的客户数量",
    "找出总资产超过1000万的客户",
    "显示每个客户经理管理的客户数",
  ],
  healthcare: [
    "查下咱医院有多少个科室",
    "统计各科室的就诊人数",
    "查出库存不足的药品",
  ],
  telecom: [
    "找出所有在北京的用户",
    "统计各类产品的订购数量",
    "列出所有欠费的用户",
  ],
};

const CAPABILITIES = [
  { icon: "💬", title: "自然语言查询", desc: "输入中文问题，自动生成 SQL 并返回结果", color: "#6366f1" },
  { icon: "📝", title: "智能决策报告", desc: "AI 自动拆解问题为多维子查询，生成专业分析报告", color: "#8b5cf6" },
  { icon: "🔬", title: "数据建模分析", desc: "趋势预测、异常检测、季节性分析一键完成", color: "#0ea5e9" },
  { icon: "📋", title: "表格智能问答", desc: "787 道竞赛题库题目智能匹配与解答", color: "#10b981" },
];

export default function WelcomeDashboard({ domains, onQuickAsk }: Props) {
  const totalTables = domains.reduce((s, d) => s + d.table_count, 0);
  const totalRows = domains.reduce((s, d) => s + d.total_rows, 0);

  const formatNum = (n: number) => {
    if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
    if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
    return String(n);
  };

  return (
    <div className="welcome-dashboard">
      {/* Hero 区域 */}
      <div className="welcome-hero">
        <div className="welcome-hero-badge">AI-Powered</div>
        <h2>智能数据分析系统</h2>
        <p>用自然语言与数据对话 — 提问即分析，秒出 SQL、图表与专业报告</p>
      </div>

      {/* 核心能力卡片 */}
      <div className="welcome-capabilities">
        {CAPABILITIES.map((cap) => (
          <div key={cap.title} className="cap-card" style={{ "--cap-color": cap.color } as React.CSSProperties}>
            <div className="cap-icon-ring">
              <span className="cap-icon">{cap.icon}</span>
            </div>
            <div className="cap-title">{cap.title}</div>
            <div className="cap-desc">{cap.desc}</div>
          </div>
        ))}
      </div>

      {/* 快速开始 */}
      <div className="welcome-quick-start">
        <h3 className="welcome-section-title">⚡ 快速开始 <span className="section-hint">点击即可提问</span></h3>
        <div className="welcome-qs-grid">
          {domains.filter(d => !d.is_custom).map((d) =>
            (EXAMPLES[d.key] || []).map((q, i) => (
              <div key={`${d.key}-${i}`} className="qs-card" onClick={() => onQuickAsk(q)}>
                <div className="qs-domain">
                  <span className="qs-emoji">{d.key === "finance" ? "💰" : d.key === "healthcare" ? "🏥" : "📡"}</span>
                  {d.label}
                </div>
                <div className="qs-question">{q}</div>
                <div className="qs-arrow">→</div>
              </div>
            ))
          )}
        </div>
      </div>

      {/* 系统统计 */}
      <div className="welcome-stats">
        <div className="stat-item">
          <span className="stat-num">{domains.filter(d => !d.is_custom).length}</span>
          <span className="stat-label">数据域</span>
        </div>
        <div className="stat-item">
          <span className="stat-num">{totalTables}</span>
          <span className="stat-label">数据表</span>
        </div>
        <div className="stat-item">
          <span className="stat-num">{formatNum(totalRows)}</span>
          <span className="stat-label">数据行</span>
        </div>
        <div className="stat-item">
          <span className="stat-num">787</span>
          <span className="stat-label">题库题目</span>
        </div>
      </div>

      {/* 技术亮点标签 */}
      <div className="welcome-tech-tags">
        {[
          "DeepSeek 大模型", "RAG 向量检索", "ChromaDB",
          "流式输出 SSE", "多层安全校验", "智能意图路由",
          "React 19", "FastAPI", "SQLite",
        ].map((tag) => (
          <span key={tag} className="tech-tag">{tag}</span>
        ))}
      </div>
    </div>
  );
}
