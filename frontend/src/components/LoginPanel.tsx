import { useState } from "react";
import { BarChart3, Eye, LogIn, UserPlus } from "lucide-react";
import type { User } from "../types";
import { login, register, saveAuth } from "../api/auth";

interface Props {
  onLogin: (user: User, token: string) => void;
  onGuest: () => void;
}

export default function LoginPanel({ onLogin, onGuest }: Props) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async () => {
    if (!username.trim() || !password) {
      setError("请输入用户名和密码");
      return;
    }
    if (mode === "register" && password !== confirm) {
      setError("两次输入的密码不一致");
      return;
    }
    setLoading(true);
    setError("");

    try {
      const resp = mode === "login"
        ? await login(username.trim(), password)
        : await register(username.trim(), password);

      if (resp.error || !resp.token || !resp.user) {
        setError(resp.error || "操作失败");
      } else {
        saveAuth(resp.token, resp.user);
        onLogin(resp.user, resp.token);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "网络错误");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-overlay">
      <div className="login-panel">
        <div className="login-brand">
          <div className="login-logo">
            <BarChart3 size={28} />
          </div>
          <h2>智能数据分析系统</h2>
          <p className="login-sub">自然语言 → SQL → 结果 → 决策</p>
        </div>

        <div className="login-tabs">
          <button
            className={`login-tab ${mode === "login" ? "active" : ""}`}
            onClick={() => { setMode("login"); setError(""); }}
          >
            登录
          </button>
          <button
            className={`login-tab ${mode === "register" ? "active" : ""}`}
            onClick={() => { setMode("register"); setError(""); }}
          >
            注册
          </button>
        </div>

        <div className="login-form">
          <input
            className="login-input"
            placeholder="用户名"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
          />
          <input
            className="login-input"
            type="password"
            placeholder="密码"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
          />
          {mode === "register" && (
            <input
              className="login-input"
              type="password"
              placeholder="确认密码"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
            />
          )}

          {error && <div className="login-error">❌ {error}</div>}

          <button
            className="login-btn"
            disabled={loading}
            onClick={handleSubmit}
          >
            {loading ? (
              <span key="loading" style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                <span className="spin">⏳</span> 处理中...
              </span>
            ) : mode === "login" ? (
              <span key="login" style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                <LogIn size={16} /> 登录
              </span>
            ) : (
              <span key="register" style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
                <UserPlus size={16} /> 注册
              </span>
            )}
          </button>

          <button className="guest-btn" onClick={onGuest} disabled={loading}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
              <Eye size={15} /> 游客模式进入（不保留历史）
            </span>
          </button>
        </div>

        <p className="login-hint">
          {mode === "login"
            ? "登录后可跨设备保留对话历史"
            : "注册后自动登录，对话历史将持久保存"}
        </p>
      </div>
    </div>
  );
}
