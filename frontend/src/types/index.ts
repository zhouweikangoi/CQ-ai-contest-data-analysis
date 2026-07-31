/// <reference types="vite/client" />

/** 后端 Chat API 请求 */
export interface ChatRequest {
  question: string;
  domain?: string;
  session_id?: string;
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
}

/** 上传响应 */
export interface UploadResponse {
  tables: { name: string; rows: number }[];
  domain: string;
  error: string | null;
}

/** 域信息 */
export interface DomainInfo {
  key: string;
  label: string;
  is_custom: boolean;
  table_count: number;
}
