/// <reference types="vite/client" />

/** 后端 Chat API 请求 */
export interface ChatRequest {
  question: string;
  domain?: string;
  session_id?: string;
  token?: string;
  conversation_id?: number;
}

/** 图表配置 */
export interface ChartConfig {
  type: "bar" | "line" | "pie";
  config: Record<string, unknown>;
}

/** 后端 Chat API 响应 */
export interface ChatResponse {
  sql: string;
  columns: string[];
  rows: (string | number)[][];
  chart: ChartConfig | null;
  error: string | null;
  conversation_id?: number | null;
}

/** 对话消息 */
export interface Message {
  id: string;
  role: "user" | "assistant";
  question: string;
  sql?: string;
  columns?: string[];
  rows?: (string | number)[][];
  chart?: ChartConfig | null;
  error?: string;
  timestamp: number;
  /** 流式状态文案（"正在生成 SQL…"，完成后收起） */
  thinking?: string;
  /** 流式生成中标记 */
  streaming?: boolean;
  /** 流式 SQL 累积 token */
  sqlTokens?: string[];
  /** 意图标签（流式返回） */
  intent?: string;
  /** 查询结果摘要（层次化回答） */
  summary?: string;
  /** 友好提示（0 行结果等） */
  notice?: string;
  /** 追问选项（摘要模式） */
  options?: string[];
  /** 结果总行数（摘要模式） */
  row_count?: number;
  /** 匹配到的题库原题（intent=table_qa） */
  matched_question?: string;
}

/** 上传响应 */
export interface UploadResponse {
  tables: { name: string; rows: number }[];
  domain: string;
  error: string | null;
  /** 以下三项仅只读直连时返回，用于在界面上自证「连了、没搬数据」 */
  readonly_probe?: string;
  server?: { version?: string | null; server_addr?: string | null };
  local_artifact?: { exists: boolean; bytes: number };
}

/** 域信息 */
export interface DomainInfo {
  key: string;
  label: string;
  is_custom: boolean;
  table_count: number;
  total_rows: number;
}

/** 非结构化问答请求 */
export interface TableQaRequest {
  task: string;
  question_id?: string;
  question?: string;
}

/** 非结构化问答响应 */
export interface TableQaResponse {
  answer: string;
  route: string; // direct / sql
  sql: string;
  result_rows: number;
  question_id: string;
  question: string;
  error: string | null;
}

/** 非结构化任务信息 */
export interface TableQaTaskInfo {
  task: string;
  label: string;
  description: string;
  difficulty: string;
  count: number;
}

/** 题目分组 */
export interface QuestionGroup {
  group_id: string;
  label: string;
  count: number;
  previews: { id: string; question: string }[];
  question_ids: string[];
}

/** 分组摘要响应 */
export interface TaskGroupsResponse {
  task: string;
  label: string;
  total: number;
  groups: QuestionGroup[];
}

/** 单题预览响应 */
export interface QuestionPreviewResponse {
  id: string;
  task: string;
  question: string;
  table_preview: {
    columns: string[];
    rows: (string | number)[][];
    total_rows: number;
    raw_preview?: string;
  };
}

/** 语义搜索结果项 */
export interface SearchResultItem {
  task: string;
  qid: string;
  question: string;
  score: number;
}

/** 决策报告响应 */
export interface ReportResponse {
  report: string;
  sub_queries: string[];
  sql: string;
  columns: string[];
  rows: (string | number)[][];
  error: string | null;
}

/** 数据建模响应 */
export interface ModelResponse {
  summary: string;
  modeling: {
    column: string;
    date_column: string | null;
    data_points: number;
    min: number;
    max: number;
    mean: number;
    anomalies: { index: number; value: number; reason: string }[];
    trend: {
      slope: number;
      intercept: number;
      r2: number;
      forecast: number[];
    };
    seasonality: {
      has_seasonality: boolean;
      period: number;
      strength: number;
    };
    smoothing_forecast: number[];
    trend_direction?: string;
    anomaly_count?: number;
    seasonality_text?: string;
    /** 回测精度（留出尾部若干期验证）：MAE/RMSE/MAPE + 与朴素基线对比 */
    backtest?: {
      holdout: number;
      mae: number;
      rmse: number;
      naive_mae: number;
      mape?: number;
      skill_vs_naive?: number;
    };
    /** 分析模式：distribution（横截面分布）/ timeseries（时间序列） */
    mode?: "distribution" | "timeseries";
    median?: number;
    std?: number;
    percentile_25?: number;
    percentile_75?: number;
    /** 提示（如"无时间列，趋势基于行序仅供参考"） */
    note?: string;
  };
  sql: string;
  columns: string[];
  rows: (string | number)[][];
  error: string | null;
}

/** 智能路由响应 */
export interface AskResponse {
  /** meta = 数据说明类问题（有多少张表/字段含义/取值分布），确定性回答、不执行 SQL */
  intent: "chat" | "report" | "model" | "table_qa" | "faq" | "meta";
  report: string;
  summary: string;
  modeling: ModelResponse["modeling"] | null;
  answer: string;
  matched_question: string;
  sql: string;
  columns: string[];
  rows: (string | number)[][];
  chart: ChartConfig | null;
  options?: string[];
  row_count?: number;
  conversation_id?: number | null;
  /** 友好提示（0 行结果等） */
  notice?: string;
  error: string | null;
}

/** 用户 */
export interface User {
  id: number;
  username: string;
  created_at: string;
}

/** 认证响应 */
export interface AuthResponse {
  token: string;
  user: User | null;
  error: string | null;
}

/** 会话摘要 */
export interface Conversation {
  id: number;
  title: string;
  domain: string;
  created_at: string;
  updated_at: string;
  message_count: number;
  error?: string | null;
}

/** 历史消息 */
export interface HistoryMessage {
  id: number;
  conversation_id: number;
  role: "user" | "assistant";
  question: string;
  sql: string | null;
  columns: string[] | null;
  rows: (string | number)[][] | null;
  row_count: number;
  chart: ChartConfig | null;
  error: string | null;
  /** 查询结果摘要（层次化回答） */
  summary: string | null;
  /** 追问选项（摘要模式） */
  options: string[] | null;
  created_at: string;
}

/** SSE 流式事件回调 */
export interface StreamCallbacks {
  onIntent?: (intent: string) => void;
  onSqlToken?: (token: string) => void;
  onSqlDone?: (sql: string) => void;
  onResult?: (data: Record<string, unknown>) => void;
  onError?: (message: string) => void;
  onDone?: () => void;
}

/** 上传/导入进度 */
export interface UploadProgress {
  phase: "waiting" | "uploading" | "saving" | "importing" | "done" | "error";
  progress: number;
  message: string;
  current_table: string;
  tables_done: number;
  total_tables: number;
  rows_imported: number;
  error: string | null;
}

/** 上传进度回调 */
export interface UploadCallbacks {
  onUploadProgress?: (percent: number) => void;
  onImportProgress?: (p: UploadProgress) => void;
  onDone?: (resp: UploadResponse) => void;
  onError?: (msg: string) => void;
}
