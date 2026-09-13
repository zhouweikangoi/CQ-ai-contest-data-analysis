"""
建模数学函数单测：异常检测 / 趋势预测 / 季节检测 / 指数平滑 / 回测精度。

此前这几个函数没有任何直接单测（现有建模测试覆盖的是模式判定、选列、fallback
导入），补边界用例：数据点不足、全相同值（std=0）、完美直线（R²=1）、
留出段含 0（MAPE 应跳过）等——这些正是历史上容易出"除以零/假趋势"的地方。
"""
import asyncio
import sqlite3 as _sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import Config  # noqa: E402
from core.modeling import (  # noqa: E402
    backtest_trend,
    detect_anomalies,
    detect_seasonality,
    exp_smoothing_forecast,
    trend_forecast,
)


# ── 异常检测（z-score 2σ + IQR 双规则） ──

def test_anomalies_requires_min_points():
    """少于 4 个点不判（样本太小，均值/分位数无意义）"""
    assert detect_anomalies([1.0, 2.0, 3.0]) == []
    assert detect_anomalies([]) == []


def test_anomalies_constant_series_no_flags():
    """全相同值：std=0 且 IQR=0，两条规则都跳过——不能把整列都标成异常"""
    assert detect_anomalies([5.0] * 10) == []


def test_anomalies_detects_extreme_point_with_reason():
    """极端离群点必须被标出，且带可追溯的 reason"""
    values = [10.0] * 20 + [100.0]
    hits = detect_anomalies(values)
    assert [h["index"] for h in hits] == [20]
    assert hits[0]["value"] == 100.0
    assert ("σ" in hits[0]["reason"]) or ("IQR" in hits[0]["reason"])


def test_anomalies_no_duplicate_index():
    """两条规则同时命中同一 index 时只保留一条（dict 去重）"""
    values = [1.0, 2.0, 3.0, 4.0, 5.0, 100.0]
    hits = detect_anomalies(values)
    idxs = [h["index"] for h in hits]
    assert idxs == sorted(set(idxs))
    assert 5 in idxs


# ── 趋势预测（线性回归） ──

def test_trend_requires_min_points():
    out = trend_forecast([1.0, 2.0])
    assert out["forecast"] == []
    assert out["slope"] == 0


def test_trend_perfect_line_extrapolates():
    """完美直线：斜率/截距/R² 精确，外推延续直线"""
    values = [2.0 * i + 1 for i in range(10)]      # y = 2x + 1
    out = trend_forecast(values, periods=3)
    assert out["slope"] == pytest.approx(2.0, abs=1e-9)
    assert out["intercept"] == pytest.approx(1.0, abs=1e-9)
    assert out["r2"] == pytest.approx(1.0, abs=1e-9)
    assert out["forecast"] == pytest.approx([21.0, 23.0, 25.0])


def test_trend_flat_series_r2_zero():
    """全相同值：ss_tot=0 时约定 R²=0（上层据此判"趋势不明显"，不硬吹趋势）"""
    out = trend_forecast([5.0] * 8)
    assert out["slope"] == pytest.approx(0.0, abs=1e-9)
    assert out["r2"] == 0.0


# ── 季节检测（周期 3/4/6/12 试配） ──

def test_seasonality_short_series_none():
    assert detect_seasonality([1.0, 2.0, 3.0])["has_seasonality"] is False


def test_seasonality_constant_series_zero_strength():
    """全相同值：var=0 直接返回 0 强度，不判周期"""
    out = detect_seasonality([7.0] * 24)
    assert out["has_seasonality"] is False
    assert out["strength"] == 0.0


def test_seasonality_detects_period4():
    """明显 4 期循环：应识别 period=4 且强度 ≥0.3（阈值）"""
    values = [10.0, 20.0, 30.0, 40.0] * 5
    out = detect_seasonality(values)
    assert out["has_seasonality"] is True
    assert out["period"] == 4
    assert out["strength"] >= 0.3


# ── 指数平滑（Holt） ──

def test_smoothing_requires_two_points():
    assert exp_smoothing_forecast([1.0]) == []


def test_smoothing_follows_upward_trend():
    out = exp_smoothing_forecast([float(i) for i in range(1, 11)], periods=3)
    assert len(out) == 3
    assert out[0] > 10.0                    # 延续上升趋势，不低于最后一个观测
    assert out[-1] > out[0]                 # 逐期递增


# ── 回测精度（留出尾部若干期） ──

def test_backtest_skips_when_insufficient():
    """训练段不足 3 点 → 返回空，不硬凑指标"""
    assert backtest_trend([1.0, 2.0, 3.0, 4.0], holdout=3) == {}
    assert backtest_trend([1.0, 2.0, 3.0, 4.0], holdout=0) == {}


def test_backtest_perfect_line_has_zero_error():
    values = [3.0 * i for i in range(12)]
    out = backtest_trend(values, holdout=3)
    assert out["holdout"] == 3
    assert out["mae"] == pytest.approx(0.0, abs=1e-9)
    assert out["rmse"] == pytest.approx(0.0, abs=1e-9)
    assert out["mape"] == pytest.approx(0.0, abs=1e-9)


def test_backtest_beats_naive_on_trending_series():
    """线性上升序列：趋势预测应优于"照抄最后值"的朴素基线"""
    out = backtest_trend([float(i) for i in range(20)], holdout=3)
    assert out["naive_mae"] > 0
    assert out["skill_vs_naive"] > 0


def test_backtest_mape_skipped_when_actual_zero():
    """留出段真值含 0 → 不给 MAPE（避免除零放大成无意义数字），MAE 照给"""
    out = backtest_trend([0.0, 0.0, 0.0, 0.0, 0.0, 1.0], holdout=3)
    assert "mae" in out
    assert "mape" not in out


# ── 接线：analyze 时间序列模式必须带上回测结果 ──

def test_analyze_timeseries_includes_backtest(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    db_path = Config.get_db_path("bt_domain")
    conn = _sqlite3.connect(db_path)
    conn.execute('CREATE TABLE "月度销量" ("月份" TEXT, "销售额" REAL)')
    # 带波动的上升趋势（严格等差数列会被 _is_sequence_column 判为"序号列"而排除）
    values = [100.0, 113.0, 121.0, 136.0, 144.0, 159.0,
              167.0, 182.0, 190.0, 205.0, 213.0, 228.0]
    conn.executemany('INSERT INTO "月度销量" VALUES (?, ?)',
                     [(f"2025-{i:02d}", v) for i, v in enumerate(values, start=1)])
    conn.commit()
    conn.close()

    from core import modeling

    async def fake_generate_sql(question, domain, history=None):
        return {"sql": 'SELECT "月份", "销售额" FROM "月度销量"', "error": None}

    async def fake_llm(messages, temperature=0.3, max_tokens=512):
        return "测试解读"

    monkeypatch.setattr(modeling, "generate_sql", fake_generate_sql)
    monkeypatch.setattr(modeling, "call_deepseek", fake_llm)

    result = asyncio.run(modeling.analyze("分析销售额的趋势变化", domain="bt_domain"))
    assert result["error"] is None, result["error"]
    m = result["modeling"]
    assert m["mode"] == "timeseries"
    assert m["data_points"] == 12
    bt = m.get("backtest")
    assert bt, "时间序列模式必须带回测结果"
    assert bt["holdout"] == 3
    assert bt["mae"] > 0                          # 留出段真实误差
    assert bt["mae"] < bt["naive_mae"]            # 趋势预测优于"照抄最后值"
    assert bt["skill_vs_naive"] > 0
    assert m["trend_direction"] == "上升 ↗"
