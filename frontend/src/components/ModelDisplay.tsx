import { useEffect, useState } from "react";
import { Activity, Loader2, RefreshCw } from "lucide-react";
import type { ModelResponse } from "../types";
import { runModel } from "../api/chat";
import SqlCode from "./SqlCode";

interface Props {
  question: string;
  domain: string;
  onError: (msg: string) => void;
}

export default function ModelDisplay({ question, domain, onError }: Props) {
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<ModelResponse | null>(null);

  // 问题/数据域变化时清空旧结果（避免展示与当前问题不匹配的上一份分析）
  useEffect(() => {
    setResult(null);
    setLoading(false);
  }, [question, domain]);

  const handleRun = async () => {
    setLoading(true);
    setResult(null);
    try {
      const resp = await runModel(question, domain);
      if (resp.error) {
        onError(resp.error);
      } else {
        setResult(resp);
      }
    } catch (err: unknown) {
      onError(err instanceof Error ? err.message : "建模分析失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="report-display">
      {!result && !loading && (
        <button className="model-btn" onClick={handleRun}>
          🔬 自动数据建模
        </button>
      )}
      {loading && <div className="report-loading"><Loader2 size={16} className="spin" /> AI 正在执行异常检测与趋势预测...</div>}
      {result && (
        <div className="report-content">
          <div className="report-header">
            <span className="report-title"><Activity size={16} /> 数据建模分析</span>
            <button className="report-regenerate" onClick={handleRun}><RefreshCw size={12} /> 重新分析</button>
          </div>

          {result.summary && (
            <div className="model-summary">
              <h3 className="report-h3">📝 AI 解读</h3>
              <p className="report-p">{result.summary}</p>
            </div>
          )}

          {result.modeling && (
            <div className="model-stats">
              <h3 className="report-h3">📊 建模指标</h3>
              <div className="model-grid">
                <div className="model-card">
                  <span className="model-label">数据列</span>
                  <span className="model-value">{result.modeling.column || "-"}</span>
                </div>
                <div className="model-card">
                  <span className="model-label">数据点</span>
                  <span className="model-value">{result.modeling.data_points ?? "-"}</span>
                </div>
                <div className="model-card">
                  <span className="model-label">均值</span>
                  <span className="model-value">
                    {(result.modeling.mean ?? 0).toLocaleString(undefined, { maximumFractionDigits: 2 })}
                  </span>
                </div>
                <div className="model-card">
                  <span className="model-label">异常点</span>
                  <span className="model-value">
                    {Array.isArray(result.modeling.anomalies) ? result.modeling.anomalies.length : "-"}
                  </span>
                </div>
              </div>

              {result.modeling.trend && (
                <div className="model-trend">
                  <p className="report-p">
                    📈 趋势方向：{result.modeling.trend.slope > 0 ? "上升" : "下降"}
                    （斜率 {Number(result.modeling.trend.slope).toFixed(4)}）
                  </p>
                  <p className="report-p">
                    拟合优度 R²：{Number(result.modeling.trend.r2).toFixed(3)}
                  </p>
                  {result.modeling.backtest && (
                    <p className="report-p">
                      🧪 回测（留出最后 {result.modeling.backtest.holdout} 期）：MAE{" "}
                      {Number(result.modeling.backtest.mae).toLocaleString(undefined, {
                        maximumFractionDigits: 2,
                      })}
                      {result.modeling.backtest.mape != null &&
                        ` · MAPE ${result.modeling.backtest.mape}%`}
                      {result.modeling.backtest.skill_vs_naive != null &&
                        ` · 较朴素基线${
                          result.modeling.backtest.skill_vs_naive >= 0 ? "优" : "劣"
                        } ${Math.abs(result.modeling.backtest.skill_vs_naive)}%`}
                    </p>
                  )}
                  {result.modeling.trend.forecast.length > 0 && (
                    <p className="report-p">
                      🔮 线性预测：{result.modeling.trend.forecast.map((v) =>
                        Number(v).toLocaleString(undefined, { maximumFractionDigits: 0 })
                      ).join(" → ")}
                    </p>
                  )}
                </div>
              )}

              {/* 横截面分布模式：中位数/标准差/百分位 */}
              {result.modeling.mode === "distribution" && (
                <div className="model-trend">
                  <p className="report-p">
                    中位数 {result.modeling.median ?? "-"} · 标准差 {result.modeling.std ?? "-"}
                  </p>
                  <p className="report-p">
                    P25 {result.modeling.percentile_25 ?? "-"} · P75 {result.modeling.percentile_75 ?? "-"}
                  </p>
                </div>
              )}

              {result.modeling.seasonality && (
                <div className="model-trend">
                  <p className="report-p">
                    {result.modeling.seasonality.has_seasonality
                      ? `🌀 检测到季节性：周期 ${result.modeling.seasonality.period}，强度 ${result.modeling.seasonality.strength}`
                      : `🌀 无明显季节性（最强周期强度 ${result.modeling.seasonality.strength}）`}
                  </p>
                </div>
              )}

              {result.modeling.smoothing_forecast && result.modeling.smoothing_forecast.length > 0 && (
                <div className="model-trend">
                  <p className="report-p">
                    ✨ 指数平滑预测：{result.modeling.smoothing_forecast.map((v) =>
                      Number(v).toLocaleString(undefined, { maximumFractionDigits: 0 })
                    ).join(" → ")}
                  </p>
                </div>
              )}
            </div>
          )}

          {result.sql && (
            <details className="report-sql-details">
              <summary>查看分析 SQL</summary>
              <SqlCode sql={result.sql} className="report-sql-code" />
            </details>
          )}
        </div>
      )}
    </div>
  );
}
