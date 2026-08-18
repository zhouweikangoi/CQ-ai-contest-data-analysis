import type {
  AskResponse,
  ChatRequest,
  ChatResponse,
  DomainInfo,
  ModelResponse,
  ReportResponse,
  StreamCallbacks,
  TableQaRequest,
  TableQaResponse,
  TableQaTaskInfo,
  TaskGroupsResponse,
  QuestionPreviewResponse,
  SearchResultItem,
  UploadResponse,
} from "../types";

const API_BASE = "/api";

export async function sendQuestion(
  question: string,
  domain = "finance",
  sessionId?: string,
  token?: string,
  conversationId?: number
): Promise<ChatResponse> {
  const body: ChatRequest = {
    question,
    domain,
    session_id: sessionId,
    token,
    conversation_id: conversationId,
  };

  const resp = await fetch(`${API_BASE}/chat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`请求失败 (${resp.status}): ${text}`);
  }

  return resp.json();
}

export async function uploadFile(
  file: File,
  domain: string,
  customDomainName?: string
): Promise<UploadResponse> {
  const formData = new FormData();
  formData.append("file", file);
  formData.append("domain", domain);
  if (customDomainName) {
    formData.append("custom_domain_name", customDomainName);
  }

  const resp = await fetch(`${API_BASE}/upload`, {
    method: "POST",
    body: formData,
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`上传失败 (${resp.status}): ${text}`);
  }

  return resp.json();
}

export async function fetchDomains(): Promise<DomainInfo[]> {
  const resp = await fetch(`${API_BASE}/domains`);
  if (!resp.ok) {
    throw new Error(`获取域列表失败 (${resp.status})`);
  }
  return resp.json();
}

export interface DbImportRequest {
  db_type: "mysql" | "postgresql";
  host: string;
  port: number;
  user: string;
  password: string;
  database: string;
  domain: string;
  custom_domain_name?: string;
  tables?: string[];
}

export async function importFromDatabase(params: DbImportRequest): Promise<UploadResponse> {
  const resp = await fetch(`${API_BASE}/import-db`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`导入失败 (${resp.status}): ${text}`);
  }

  return resp.json();
}

export async function askTableQa(req: TableQaRequest): Promise<TableQaResponse> {
  const resp = await fetch(`${API_BASE}/table-qa`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`问答失败 (${resp.status}): ${text}`);
  }

  return resp.json();
}

export async function fetchTableQaTasks(): Promise<TableQaTaskInfo[]> {
  const resp = await fetch(`${API_BASE}/table-qa/tasks`);
  if (!resp.ok) {
    throw new Error(`获取任务失败 (${resp.status})`);
  }
  return resp.json();
}

export async function fetchTaskGroups(task: string): Promise<TaskGroupsResponse> {
  const resp = await fetch(`${API_BASE}/table-qa/groups?task=${encodeURIComponent(task)}`);
  if (!resp.ok) {
    throw new Error(`获取分组失败 (${resp.status})`);
  }
  return resp.json();
}

export async function fetchQuestionPreview(task: string, id: string): Promise<QuestionPreviewResponse> {
  const resp = await fetch(`${API_BASE}/table-qa/preview?task=${encodeURIComponent(task)}&id=${encodeURIComponent(id)}`);
  if (!resp.ok) {
    throw new Error(`获取预览失败 (${resp.status})`);
  }
  return resp.json();
}

export async function searchQuestions(q: string, topK = 5): Promise<SearchResultItem[]> {
  const resp = await fetch(`${API_BASE}/table-qa/search?q=${encodeURIComponent(q)}&top_k=${topK}`);
  if (!resp.ok) {
    throw new Error(`搜索失败 (${resp.status})`);
  }
  return resp.json();
}

export async function generateReport(question: string, domain: string): Promise<ReportResponse> {
  const resp = await fetch(`${API_BASE}/report`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, domain }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`报告生成失败 (${resp.status}): ${text}`);
  }

  return resp.json();
}

export async function runModel(question: string, domain: string): Promise<ModelResponse> {
  const resp = await fetch(`${API_BASE}/model`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, domain }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`建模分析失败 (${resp.status}): ${text}`);
  }

  return resp.json();
}

export async function smartAsk(
  question: string,
  domain: string,
  sessionId?: string,
  token?: string,
  conversationId?: number
): Promise<AskResponse> {
  const resp = await fetch(`${API_BASE}/ask`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      question,
      domain,
      session_id: sessionId,
      token,
      conversation_id: conversationId,
    }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`智能分析失败 (${resp.status}): ${text}`);
  }

  return resp.json();
}

/**
 * SSE 流式智能路由 — 前端打字机效果
 * 通过 fetch + ReadableStream 读取 text/event-stream
 */
export async function smartAskStream(
  question: string,
  domain: string,
  callbacks: StreamCallbacks,
  sessionId?: string,
  token?: string,
  conversationId?: number,
): Promise<void> {
  const resp = await fetch(`${API_BASE}/ask/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      question,
      domain,
      session_id: sessionId,
      token,
      conversation_id: conversationId,
    }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`流式请求失败 (${resp.status}): ${text}`);
  }

  const reader = resp.body?.getReader();
  if (!reader) throw new Error("ReadableStream 不可用");

  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    // 按双换行分割 SSE 事件
    const parts = buffer.split("\n\n");
    buffer = parts.pop() || "";

    for (const part of parts) {
      if (!part.trim()) continue;
      let eventType = "message";
      let data = "";
      for (const line of part.split("\n")) {
        if (line.startsWith("event: ")) {
          eventType = line.slice(7).trim();
        } else if (line.startsWith("data: ")) {
          data = line.slice(6);
        }
      }
      if (!data) continue;

      try {
        const parsed = JSON.parse(data);
        switch (eventType) {
          case "intent":
            callbacks.onIntent?.(parsed.intent);
            break;
          case "sql_token":
            callbacks.onSqlToken?.(parsed.token);
            break;
          case "sql_done":
            callbacks.onSqlDone?.(parsed.sql);
            break;
          case "result":
            callbacks.onResult?.(parsed);
            break;
          case "error":
            callbacks.onError?.(parsed.message);
            break;
          case "done":
            callbacks.onDone?.();
            break;
        }
      } catch {
        // JSON 解析失败，跳过
      }
    }
  }
}
