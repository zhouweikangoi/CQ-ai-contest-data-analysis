/**
 * 管理后台接口封装。
 *
 * 后端 /api/admin/* 只放行本机回环；远程访问需 X-Admin-Token。
 * 令牌存 localStorage，用户可在管理面板顶部填写（一次性，之后自动带上）。
 */

const API_BASE = "/api";
const ADMIN_TOKEN_KEY = "cqa_admin_token";

export class AdminAuthError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "AdminAuthError";
  }
}

export function getAdminToken(): string {
  return localStorage.getItem(ADMIN_TOKEN_KEY) || "";
}

export function setAdminToken(token: string): void {
  if (token) localStorage.setItem(ADMIN_TOKEN_KEY, token);
  else localStorage.removeItem(ADMIN_TOKEN_KEY);
}

async function adminFetch<T>(path: string): Promise<T> {
  const token = getAdminToken();
  const headers: Record<string, string> = {};
  if (token) headers["X-Admin-Token"] = token;

  const resp = await fetch(`${API_BASE}${path}`, { headers });
  if (resp.status === 403) {
    let detail = "管理接口拒绝访问";
    try {
      const body = await resp.json();
      if (body && typeof body.detail === "string") detail = body.detail;
    } catch {
      /* 非 JSON 响应，用默认文案 */
    }
    throw new AdminAuthError(detail);
  }
  if (!resp.ok) throw new Error(`请求失败（HTTP ${resp.status}）`);
  return (await resp.json()) as T;
}

export function adminStats<T>(): Promise<T> {
  return adminFetch<T>("/admin/stats");
}

export function adminConversations<T>(params: URLSearchParams): Promise<T> {
  return adminFetch<T>(`/admin/conversations?${params}`);
}

export function adminMessages<T>(conversationId: number): Promise<T> {
  return adminFetch<T>(`/admin/messages/${conversationId}`);
}
