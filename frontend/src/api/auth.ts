import type { AuthResponse, User } from "../types";

const API_BASE = "/api";
const TOKEN_KEY = "cqa_token";
const USER_KEY = "cqa_user";

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) || "";
}

export function getStoredUser(): User | null {
  try {
    const raw = localStorage.getItem(USER_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    // 校验必要字段，防止脏数据导致白屏
    if (parsed && typeof parsed.id === "number" && typeof parsed.username === "string") {
      return parsed as User;
    }
    // 脏数据，清除并返回 null
    localStorage.removeItem(USER_KEY);
    localStorage.removeItem(TOKEN_KEY);
    return null;
  } catch {
    return null;
  }
}

export function saveAuth(token: string, user: User): void {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USER_KEY, JSON.stringify(user));
}

export function clearAuth(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}

export async function register(username: string, password: string): Promise<AuthResponse> {
  const resp = await fetch(`${API_BASE}/auth/register`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!resp.ok) {
    return { token: "", user: null, error: `注册失败 (${resp.status})` };
  }
  return resp.json();
}

export async function login(username: string, password: string): Promise<AuthResponse> {
  const resp = await fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!resp.ok) {
    return { token: "", user: null, error: `登录失败 (${resp.status})` };
  }
  return resp.json();
}

export async function logout(token: string): Promise<void> {
  try {
    await fetch(`${API_BASE}/auth/logout`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token }),
    });
  } catch {
    // 忽略网络错误，本地清除即可
  }
}
export async function fetchMe(token: string): Promise<AuthResponse> {
  const resp = await fetch(`${API_BASE}/auth/me?token=${encodeURIComponent(token)}`);
  return resp.json();
}
