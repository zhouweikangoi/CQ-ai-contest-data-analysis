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
  UploadProgress,
  UploadCallbacks,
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

/**
 * 带进度的文件上传（XHR 实现上传进度 + SSE 导入进度）
 * 返回 Promise<UploadResponse>，同时通过 callbacks 实时推送进度
 */
export function uploadFile(
  file: File,
  domain: string,
  customDomainName?: string,
  callbacks?: UploadCallbacks,
  options?: { allowBuiltin?: boolean },
): Promise<UploadResponse> {
  return new Promise((resolve, reject) => {
    // 生成 upload_id 用于 SSE 进度订阅
    const uploadId = `u_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;

    // ── 1. 先启动 SSE 监听导入进度 ──
    const sseUrl = `${API_BASE}/upload/progress/${uploadId}`;
    const evtSource = new EventSource(sseUrl);

    evtSource.onmessage = (e) => {
      try {
        const data: UploadProgress = JSON.parse(e.data);
        callbacks?.onImportProgress?.(data);
        if (data.phase === "done" || data.phase === "error") {
          evtSource.close();
        }
      } catch {
        // ignore parse errors
      }
    };
    evtSource.onerror = () => {
      // SSE 连接断开（可能是正常结束）
      evtSource.close();
    };

    // ── 2. XHR 上传文件（支持 upload progress） ──
    const xhr = new XMLHttpRequest();
    const formData = new FormData();
    formData.append("file", file);
    formData.append("domain", domain);
    if (customDomainName) {
      formData.append("custom_domain_name", customDomainName);
    }
    formData.append("upload_id", uploadId);
    if (options?.allowBuiltin) {
      formData.append("allow_builtin", "true");
    }

    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) {
        const pct = Math.round((e.loaded / e.total) * 100);
        callbacks?.onUploadProgress?.(pct);
      }
    };

    xhr.onload = () => {
      // 上传完成，等待 SSE 推送导入结果
      try {
        const resp: UploadResponse = JSON.parse(xhr.responseText);
        if (xhr.status >= 200 && xhr.status < 300) {
          // 如果 SSE 已结束且有 error，走 error 分支
          if (resp.error) {
            callbacks?.onError?.(resp.error);
            reject(new Error(resp.error));
          } else {
            callbacks?.onDone?.(resp);
            resolve(resp);
          }
        } else {
          const msg = resp.error || `上传失败 (${xhr.status})`;
          callbacks?.onError?.(msg);
          reject(new Error(msg));
        }
      } catch {
        const msg = `解析响应失败 (${xhr.status})`;
        callbacks?.onError?.(msg);
        reject(new Error(msg));
      }
    };

    xhr.onerror = () => {
      const msg = "网络错误，上传失败";
      callbacks?.onError?.(msg);
      reject(new Error(msg));
    };

    xhr.open("POST", `${API_BASE}/upload`);
    xhr.send(formData);
  });
}

export async function fetchDomains(): Promise<DomainInfo[]> {
  const resp = await fetch(`${API_BASE}/domains`);
  if (!resp.ok) {
    throw new Error(`获取域列表失败 (${resp.status})`);
  }
  return resp.json();
}

/** 删除自定义域（数据库文件 + 注册信息）；内置域后端拒绝 */
export async function deleteDomain(domainKey: string): Promise<{ ok?: boolean; error?: string }> {
  const resp = await fetch(`${API_BASE}/domains/${encodeURIComponent(domainKey)}`, {
    method: "DELETE",
  });
  try {
    return await resp.json();
  } catch {
    return { error: `删除失败 (${resp.status})` };
  }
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
  /** 显式确认写入内置演示域（后端默认拒绝，防止误传污染基准数据） */
  allow_builtin?: boolean;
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

/** 当前推理模型标识（界面展示「跑在哪个模型上」） */
export interface ModelInfo {
  provider: string;
  model: string;
  style: string;
  label: string;
  fallback: string | null;
  /** 请求实际发往的主机名（换供应商时必然变化） */
  endpoint_host?: string;
}

export async function getModelInfo(): Promise<ModelInfo> {
  const resp = await fetch(`${API_BASE}/model-info`);
  if (!resp.ok) throw new Error(`获取模型信息失败 (${resp.status})`);
  return resp.json();
}

/** 只读直连：只探测连通性与只读性，不复制数据 */
export interface DbConnectRequest {
  db_type: "mysql" | "postgresql";
  host: string;
  port: number;
  user: string;
  password: string;
  database: string;
  /** 登记后的域名，用于切换数据源 */
  domain_name: string;
  label?: string;
}

export interface DbConnectResponse {
  ok: boolean;
  domain?: string;
  label?: string;
  readonly?: boolean;
  tables?: { name: string; rows: number }[];
  error?: string;
  /** 写入自检时服务端返回的原始报错——证明只读是服务端强制的 */
  readonly_probe?: string;
  /** 对端指纹：版本 + 服务端自身地址（导入的快照不可能有） */
  server?: { version?: string | null; server_addr?: string | null };
  /** 本地是否留有该域的 SQLite 落地文件（直连域恒为不存在） */
  local_artifact?: { exists: boolean; bytes: number };
  kind?: string;
  table_count?: number;
}

export async function connectDatabase(params: DbConnectRequest): Promise<DbConnectResponse> {
  const resp = await fetch(`${API_BASE}/connect-db`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(params),
  });

  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`连接失败 (${resp.status}): ${text}`);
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
