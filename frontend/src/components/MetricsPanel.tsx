import { useCallback, useEffect, useState } from "react";
import { Activity, RefreshCw } from "lucide-react";
import ReactECharts from "echarts-for-react";
import echarts from "../lib/echarts";

interface SlowRecord {
  method: string;
  path: string;
  duration: number;
  status: number;
  ts: string;
}

interface EndpointStat {
  path: string;
  count: number;
  avg_ms: number;
  slow: number;
}

interface HistoryPoint {
  minute: string;
  requests: number;
  avg_ms: number;
  p50_ms: number;
  p95_ms: number;
  max_ms: number;
}

interface MetricsData {
  total_requests: number;
  p50_ms: number;
  p95_ms: number;
  max_ms: number;
  slow_requests: SlowRecord[];
  endpoints: EndpointStat[];
  history: HistoryPoint[];
}

/** 性能监控面板：请求耗时趋势 + 端点统计 + 慢请求（30s 自动刷新） */
export default function MetricsPanel() {
  const [data, setData] = useState<MetricsData | null>(null);
  const [error, setError] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);

  const load = useCallback(async () => {
    try {
      const resp = await fetch("/api/metrics");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      setData(await resp.json());
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载监控数据失败");
    }
  }, []);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  // 30 秒自动刷新
  useEffect(() => {
    const t = setInterval(() => setRefreshKey((k) => k + 1), 30_000);
    return () => clearInterval(t);
  }, []);

  const history = data?.history || [];
  const trendOption = {
    tooltip: { trigger: "axis" as const, confine: true },
    legend: { data: ["请求数", "p50(ms)", "p95(ms)"] },
    grid: { left: "3%", right: "4%", bottom: "3%", containLabel: true },
    xAxis: { type: "category" as const, data: history.map((h) => h.minute) },
    yAxis: [
      { type: "value" as const, name: "请求数" },
      { type: "value" as const, name: "耗时(ms)" },
    ],
    series: [
      {
        name: "请求数",
        type: "bar" as const,
        data: history.map((h) => h.requests),
        itemStyle: { color: "#6366f1", borderRadius: [4, 4, 0, 0] },
      },
      {
        name: "p50(ms)",
        type: "line" as const,
        yAxisIndex: 1,
        data: history.map((h) => h.p50_ms),
        smooth: true,
        symbolSize: 4,
      },
      {
        name: "p95(ms)",
        type: "line" as const,
        yAxisIndex: 1,
        data: history.map((h) => h.p95_ms),
        smooth: true,
        symbolSize: 4,
      },
    ],
  };

  const stats = [
    { label: "请求总数", value: data?.total_requests ?? "-" },
    { label: "p50 耗时", value: data ? `${data.p50_ms}ms` : "-" },
    { label: "p95 耗时", value: data ? `${data.p95_ms}ms` : "-" },
    { label: "最大耗时", value: data ? `${data.max_ms}ms` : "-" },
    { label: "慢请求(>5s)", value: data?.slow_requests.length ?? "-" },
  ];

  return (
    <div className="result-section metrics-panel">
      <div className="metrics-header">
        <span className="metrics-title">
          <Activity size={15} /> 性能监控
        </span>
        <button className="toolbar-btn" onClick={() => setRefreshKey((k) => k + 1)}>
          <RefreshCw size={13} /> 刷新
        </button>
      </div>
      {error && <div className="upload-error">❌ {error}</div>}

      <div className="metrics-cards">
        {stats.map((s) => (
          <div key={s.label} className="metrics-card">
            <span className="model-label">{s.label}</span>
            <span className="metrics-value">{s.value}</span>
          </div>
        ))}
      </div>

      <div className="chart-container">
        <div className="chart-title">
          <Activity size={14} /> 请求耗时趋势（最近 60 分钟）
        </div>
        {history.length > 0 ? (
          <ReactECharts echarts={echarts} option={trendOption} style={{ height: 300 }} />
        ) : (
          <div className="empty-result" style={{ height: 300 }}>
            暂无请求数据，稍后自动刷新
          </div>
        )}
      </div>

      <div className="chart-container">
        <div className="chart-title">端点统计</div>
        {(data?.endpoints.length ?? 0) > 0 ? (
          <table className="result-table">
            <thead>
              <tr>
                <th>路径</th>
                <th>请求数</th>
                <th>平均耗时</th>
                <th>慢请求</th>
              </tr>
            </thead>
            <tbody>
              {data!.endpoints.map((e) => (
                <tr key={e.path}>
                  <td><code>{e.path}</code></td>
                  <td>{e.count}</td>
                  <td>{e.avg_ms}ms</td>
                  <td>{e.slow > 0 ? <span className="route-badge sql">{e.slow}</span> : e.slow}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="empty-result">暂无端点数据</div>
        )}
      </div>

      {(data?.slow_requests.length ?? 0) > 0 && (
        <div className="chart-container">
          <div className="chart-title">慢请求（{data!.slow_requests.length} 条）</div>
          <table className="result-table">
            <thead>
              <tr>
                <th>时间</th>
                <th>方法</th>
                <th>路径</th>
                <th>耗时</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody>
              {data!.slow_requests.map((r, i) => (
                <tr key={i}>
                  <td>{r.ts}</td>
                  <td>{r.method}</td>
                  <td><code>{r.path}</code></td>
                  <td className="metrics-slow">{r.duration.toFixed(2)}s</td>
                  <td>{r.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
