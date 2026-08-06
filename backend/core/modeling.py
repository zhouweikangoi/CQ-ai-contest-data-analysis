"""
自动数据建模：3σ 异常检测 + 线性趋势预测

流程：问题 → SQL 获取数据 → Python 建模 → LLM 解读
"""
import re
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.llm import call_deepseek
from core.text2sql import generate_sql, fix_sql
from core.safety import validate_sql
from core.db import execute_query


def detect_anomalies(values: list[float]) -> list[dict]:
    """
    3σ 异常检测：|x - mean| > 3 * std 判定为异常

    Returns: [{"index": int, "value": float, "reason": str}]
    """
    if len(values) < 4:
        return []
    arr = np.array(values, dtype=float)
    mean = float(np.mean(arr))
    std = float(np.std(arr))
    if std == 0:
        return []

    anomalies = []
    for i, v in enumerate(values):
        z = abs(v - mean) / std
        if z > 3:
            anomalies.append({
                "index": i,
                "value": float(v),
                "reason": f"偏离均值 {z:.1f}σ（均值 {mean:.2f}）",
            })
    return anomalies


def trend_forecast(values: list[float], periods: int = 5) -> dict:
    """
    线性回归趋势预测

    Returns: {"slope", "intercept", "r2", "forecast": [float]}
    """
    if len(values) < 3:
        return {"slope": 0, "intercept": 0, "r2": 0, "forecast": []}

    x = np.arange(len(values), dtype=float)
    y = np.array(values, dtype=float)

    slope, intercept = np.polyfit(x, y, 1)
    y_pred = slope * x + intercept
    ss_res = np.sum((y - y_pred) ** 2)
    ss_tot = np.sum((y - np.mean(y)) ** 2)
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0

    future_x = np.arange(len(values), len(values) + periods)
    forecast = [float(slope * xi + intercept) for xi in future_x]

    return {
        "slope": float(slope),
        "intercept": float(intercept),
        "r2": float(r2),
        "forecast": forecast,
    }


def seasonal_strength(values: list[float], period: int) -> float:
    """计算给定周期的季节强度（1 - 残差方差/去季节方差），范围 [0,1]"""
    if len(values) < period * 2:
        return 0.0
    arr = np.array(values, dtype=float)
    # 计算周期均值（季节指数）
    seasonal = np.array([
        np.mean(arr[i::period]) for i in range(period)
    ])
    # 平铺季节指数并中心化
    n = len(arr)
    seas_tiled = np.tile(seasonal, (n + period - 1) // period)[:n]
    seas_tiled = seas_tiled - np.mean(seas_tiled)

    # 去季节后的残差
    residual = arr - seas_tiled
    var_res = np.var(residual)
    var_orig = np.var(arr)
    if var_orig == 0:
        return 0.0
    strength = max(0.0, 1.0 - var_res / var_orig)
    return float(strength)


def detect_seasonality(values: list[float]) -> dict:
    """
    季节检测：尝试常见周期 [3, 4, 6, 12]，返回最强周期

    Returns: {"has_seasonality": bool, "period": int, "strength": float}
    """
    best_period, best_strength = 0, 0.0
    for period in (3, 4, 6, 12):
        if len(values) < period * 2:
            continue
        strength = seasonal_strength(values, period)
        if strength > best_strength:
            best_period, best_strength = period, strength
    return {
        "has_seasonality": best_strength >= 0.3,
        "period": best_period,
        "strength": round(best_strength, 3),
    }


def exp_smoothing_forecast(values: list[float], periods: int = 5,
                           alpha: float = 0.3, beta: float = 0.1) -> list[float]:
    """
    Holt 线性指数平滑预测（水平 + 趋势）

    Returns: 未来 periods 期的预测值
    """
    if len(values) < 2:
        return []

    level = float(values[0])
    trend = float(values[1] - values[0]) if len(values) > 1 else 0.0

    for v in values[1:]:
        last_level = level
        level = alpha * float(v) + (1 - alpha) * (level + trend)
        trend = beta * (level - last_level) + (1 - beta) * trend

    return [float(level + trend * i) for i in range(1, periods + 1)]


def _is_date_str(s: str) -> bool:
    return bool(re.match(r"^\d{4}[-/]\d{1,2}", str(s)))


def _find_columns(columns: list[str], rows: list[list]) -> tuple[str | None, list[str]]:
    """识别日期列和数值列"""
    date_col = None
    numeric_cols = []

    if not rows:
        return None, []

    # 用第一行数据判断类型
    first_row = rows[0] if rows else []
    for i, col in enumerate(columns):
        val = first_row[i] if i < len(first_row) else None
        if val is None:
            continue
        if date_col is None and _is_date_str(str(val)):
            date_col = col
        else:
            try:
                float(str(val).replace(",", "").replace("$", ""))
                numeric_cols.append(col)
            except (ValueError, TypeError):
                pass
    return date_col, numeric_cols


async def analyze(question: str, domain: str = "finance") -> dict:
    """
    数据建模分析

    Returns: {"summary", "modeling", "sql", "columns", "rows", "error"}
    """
    # Step 1: 生成并执行 SQL
    result = await generate_sql(question, domain=domain)
    if result["error"] or not result["sql"]:
        return {"summary": "", "modeling": {}, "sql": "", "columns": [], "rows": [],
                "error": result.get("error") or "无法生成 SQL"}

    sql = result["sql"]
    ok, err_msg = validate_sql(sql, domain=domain)
    if not ok:
        return {"summary": "", "modeling": {}, "sql": sql, "columns": [], "rows": [],
                "error": f"SQL 校验失败: {err_msg}"}

    try:
        query_result = execute_query(sql, domain=domain)
    except Exception as e:
        return {"summary": "", "modeling": {}, "sql": sql, "columns": [], "rows": [],
                "error": f"查询失败: {str(e)}"}

    columns = query_result["columns"]
    rows = query_result["rows"]
    if not rows:
        return {"summary": "", "modeling": {}, "sql": sql, "columns": columns, "rows": rows,
                "error": "查询结果为空"}

    # Step 2: 识别日期列和数值列
    date_col, numeric_cols = _find_columns(columns, rows)
    if not numeric_cols:
        return {"summary": "", "modeling": {}, "sql": sql, "columns": columns, "rows": rows,
                "error": "未找到可建模的数值列"}

    modeling = {}
    model_col = numeric_cols[0]

    # Step 3: 提取数值序列（按日期排序，如有日期列）
    values = []
    for row in rows:
        idx = columns.index(model_col)
        try:
            values.append(float(str(row[idx]).replace(",", "").replace("$", "").replace("%", "")))
        except (ValueError, TypeError):
            continue

    if len(values) < 4:
        return {"summary": "", "modeling": {}, "sql": sql, "columns": columns, "rows": rows,
                "error": f"数值数据不足（{len(values)} 个），无法建模"}

    # Step 4: 异常检测 + 趋势预测 + 季节检测 + 指数平滑
    anomalies = detect_anomalies(values)
    trend = trend_forecast(values)
    seasonality = detect_seasonality(values)
    smoothing = exp_smoothing_forecast(values)

    modeling = {
        "column": model_col,
        "date_column": date_col,
        "data_points": len(values),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
        "mean": round(float(np.mean(values)), 4),
        "anomalies": anomalies,
        "trend": trend,
        "seasonality": seasonality,
        "smoothing_forecast": [round(v, 2) for v in smoothing],
    }

    # 通俗化字段：普通用户直接可读的结论
    slope = trend["slope"]
    r2 = trend["r2"]
    if abs(slope) < 1e-6 or r2 < 0.3:
        trend_direction = "趋势不明显"
    else:
        trend_direction = "上升 ↗" if slope > 0 else "下降 ↘"
    if seasonality["has_seasonality"]:
        seasonality_text = (
            f"存在明显周期性（每 {seasonality['period']} 期循环一次）"
        )
    else:
        seasonality_text = "无明显周期性，走势相对平稳"

    modeling["trend_direction"] = trend_direction
    modeling["anomaly_count"] = len(anomalies)
    modeling["seasonality_text"] = seasonality_text

    # Step 5: LLM 解读建模结果
    anomaly_text = "\n".join(
        f"  第 {a['index']} 个数据点: {a['value']} ({a['reason']})"
        for a in anomalies[:10]
    ) or "  未检测到明显异常"
    trend_text = (
        f"趋势斜率: {trend['slope']:.4f}（{'上升' if trend['slope'] > 0 else '下降'}）\n"
        f"拟合优度 R²: {trend['r2']:.3f}\n"
        f"未来 {len(trend['forecast'])} 期线性预测值: {[round(v, 2) for v in trend['forecast']]}"
    )
    season_text = (
        f"季节强度: {seasonality['strength']}（周期 {seasonality['period']}）"
        if seasonality["has_seasonality"]
        else f"无明显季节性（最强周期强度 {seasonality['strength']}）"
    )
    smooth_text = (
        f"指数平滑预测值: {smoothing}"
        if smoothing
        else "数据不足，无法指数平滑预测"
    )

    messages = [
        {"role": "system", "content": "你是一位数据分析专家。根据建模结果撰写简要解读，包含：\n1. 整体趋势判断\n2. 季节性/周期性说明\n3. 异常点解释\n4. 预测建议。语言简洁，3-5 句话，中文输出。"},
        {"role": "user", "content": f"""# 用户问题
{question}

# 建模数据（列: {model_col}{f'，日期列: {date_col}' if date_col else ''}，共 {len(values)} 个点）

# 异常检测结果（3σ 规则）
{anomaly_text}

# 趋势预测结果（线性回归）
{trend_text}

# 季节检测
{season_text}

# 指数平滑预测
{smooth_text}

请解读分析结果。"""},
    ]

    try:
        summary = await call_deepseek(messages, temperature=0.3, max_tokens=512)
    except Exception as e:
        summary = f"解读生成失败: {str(e)}"

    return {
        "summary": summary.strip(),
        "modeling": modeling,
        "sql": sql,
        "columns": columns,
        "rows": rows,
        "error": None,
    }
