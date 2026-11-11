/** 意图中文标签（App / 悬浮球 / 会话历史共用） */
export const INTENT_LABEL: Record<string, string> = {
  chat: "SQL 查询",
  report: "决策报告",
  model: "建模分析",
  table_qa: "表格问答",
  faq: "功能咨询",
  meta: "数据说明",
};

/** 带图标的意图标签（会话历史消息展示用） */
export const INTENT_ICON_LABEL: Record<string, string> = {
  chat: "📊 SQL 查询",
  report: "📝 决策报告",
  model: "🔬 建模分析",
  table_qa: "📋 表格问答",
  faq: "💬 功能咨询",
  meta: "🗂 数据说明",
};

/** 意图处理中的状态文案（App 顶栏 / 悬浮球消息流共用） */
export const INTENT_PENDING_LABEL: Record<string, string> = {
  chat: "正在生成 SQL…",
  report: "正在生成决策报告…",
  model: "正在建模分析…",
  table_qa: "正在匹配题库…",
  faq: "正在回答…",
  meta: "正在读取数据结构…",
};

/** 安全取值：未知意图回退到原始值 */
export function intentLabel(intent: string): string {
  return INTENT_LABEL[intent] || intent;
}
