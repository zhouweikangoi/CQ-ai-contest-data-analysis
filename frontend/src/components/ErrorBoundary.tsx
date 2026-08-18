import { Component, type ReactNode } from "react";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  error: string;
}

/**
 * 全局错误边界 — 捕获子组件渲染错误，防止白屏
 */
export default class ErrorBoundary extends Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false, error: "" };
  }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error: error.message || String(error) };
  }

  componentDidCatch(error: Error, info: { componentStack: string }) {
    console.error("[ErrorBoundary]", error, info.componentStack);
  }

  handleReload = () => {
    // 清除可能导致问题的本地存储
    localStorage.removeItem("cqa_token");
    localStorage.removeItem("cqa_user");
    window.location.reload();
  };

  render() {
    if (this.state.hasError) {
      return (
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
            height: "100vh",
            fontFamily:
              '-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
            background: "#f8fafc",
            color: "#0f172a",
            padding: 24,
            textAlign: "center",
          }}
        >
          <div style={{ fontSize: 48, marginBottom: 16 }}>😵</div>
          <h2 style={{ fontSize: 18, fontWeight: 600, marginBottom: 8 }}>
            页面遇到了问题
          </h2>
          <p
            style={{
              fontSize: 14,
              color: "#475569",
              maxWidth: 400,
              marginBottom: 20,
              lineHeight: 1.6,
            }}
          >
            {this.state.error}
          </p>
          <button
            onClick={this.handleReload}
            style={{
              padding: "10px 24px",
              fontSize: 14,
              fontWeight: 600,
              color: "#fff",
              background: "linear-gradient(135deg, #4f46e5, #7c3aed)",
              border: "none",
              borderRadius: 10,
              cursor: "pointer",
              boxShadow: "0 4px 14px rgba(79,70,229,0.3)",
            }}
          >
            刷新页面
          </button>
        </div>
      );
    }

    return this.props.children;
  }
}
