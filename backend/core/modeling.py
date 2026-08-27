"""
自动数据建模：3σ 异常检测 + 线性趋势预测

流程：问题 → SQL 获取数据 → Python 建模 → LLM 解读
"""
import re

import numpy as np

from core.llm import call_deepseek
from core.text2sql import generate_sql, fix_sql
from core.safety import validate_sql
from core.db import execute_query


def detect_anomalies(values: list[float]) -> list[dict]:
    """
    异常检测：z-score（2σ）+ IQR 双规则（任一命中即标记）

    - z-score：|x - mean| > 2 * std（对成绩/横截面数据足够敏感，
      可检出班级中的极端低分/高分；时间序列下约标记 ~5% 极端点）
    - IQR：超出 [Q1-1.0*IQR, Q3+1.0*IQR]（偏态分布下的补充）

    Returns: [{"index": int, "value": float, "reason": str}]
    """
    if len(values) < 4:
        return []
    arr = np.array(values, dtype=float)
    anomalies: dict[int, dict] = {}

    # 规则 1：z-score（2σ）
    mean = float(np.mean(arr))
    std = float(np.std(arr))
    if std > 0:
        for i, v in enumerate(values):
            z = abs(v - mean) / std
            if z > 2:
                anomalies[i] = {
                    "index": i,
                    "value": float(v),
                    "reason": f"偏离均值 {z:.1f}σ（均值 {mean:.2f}）",
                }

    # 规则 2：IQR（1.0 倍四分位距）
    q1, q3 = np.percentile(arr, [25, 75])
    iqr = q3 - q1
    if iqr > 0:
        low, high = q1 - 1.0 * iqr, q3 + 1.0 * iqr
        for i, v in enumerate(values):
            if v < low or v > high:
                anomalies[i] = {
                    "index": i,
                    "value": float(v),
                    "reason": f"超出 IQR 范围 [{low:.1f}, {high:.1f}]",
                }

    return list(anomalies.values())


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


# 非业务指标列名（建模时跳过：id/序号/学号/姓名/班级等不是可分析的数值序列）
_NON_METRIC_COLUMNS = (
    "id", "id_", "序号", "no", "编号", "学号", "姓名", "班级", "性别",
    "年龄", "手机号", "电话", "身份证", "row", "行号",
)


def _is_non_metric_column(col: str) -> bool:
    """列名是否命中非指标黑名单（忽略大小写与空格）"""
    name = str(col).strip().lower().replace(" ", "")
    return any(name == k or name.startswith(k) for k in _NON_METRIC_COLUMNS)


def _is_sequence_column(values: list[float]) -> bool:
    """
    序号列检测：序列严格等差递增（如 1,2,3,...,N 或学号），
    这类列建模无意义（R² 恒为 1.0 的"完美线性"是假象）
    """
    if len(values) < 6:
        return False
    arr = np.array(values, dtype=float)
    diffs = np.diff(arr)
    if not np.allclose(diffs, diffs[0], rtol=1e-6, atol=1e-6):
        return False
    # 等差的"序号"还需是单调递增/递减且步长一致——上面已保证；
    # 若步长恰好 1（行号/id）或大跨度（学号）都算序号列
    return abs(diffs[0]) > 1e-9


def _find_columns(columns: list[str], rows: list[list]) -> tuple[str | None, list[str]]:
    """
    识别日期列和数值列（多行采样：前 10 行中 ≥80% 可转 float 才算数值列，
    避免首行是表头文本/标题导致整列被误判为文本）
    """
    date_col = None
    numeric_cols = []

    if not rows:
        return None, []

    sample = rows[:10]
    for i, col in enumerate(columns):
        vals = [row[i] if i < len(row) else None for row in sample]
        if not vals:
            continue
        # 日期列识别（看列名 + 值形态）
        if date_col is None:
            looks_date = any(v is not None and _is_date_str(str(v)) for v in vals)
            if looks_date or "日期" in str(col) or "时间" in str(col) or "date" in str(col).lower():
                date_col = col
        # 数值列：采样行中 ≥80% 可转 float
        numeric_count = 0
        total = 0
        for v in vals:
            if v is None or str(v).strip() == "":
                continue
            total += 1
            try:
                float(str(v).replace(",", "").replace("$", ""))
                numeric_count += 1
            except (ValueError, TypeError):
                pass
        if total > 0 and numeric_count / total >= 0.8:
            numeric_cols.append(col)
    return date_col, numeric_cols


def _pick_model_column(columns: list[str], rows: list[list]) -> tuple[str | None, list[float] | None]:
    """
    选择建模数值列：跳过 id/序号/学号/姓名等非指标列与等差序号列，
    取第一个"业务数值列"。返回 (列名, 数值序列) 或 (None, None)
    """
    date_col, numeric_cols = _find_columns(columns, rows)
    for col in numeric_cols:
        if _is_non_metric_column(col):
            continue
        idx = columns.index(col)
        values = []
        for row in rows:
            v = row[idx] if idx < len(row) else None
            try:
                values.append(float(str(v).replace(",", "").replace("$", "").replace("%", "")))
            except (ValueError, TypeError):
                continue
        if len(values) < 4:
            continue
        if _is_sequence_column(values):
            # 等差序号列（行号/学号形态）→ 跳过，继续找下一列
            continue
        return col, values
    return None, None


def _decide_mode(date_col: str | None, question: str) -> str:
    """
    分析模式判定：
    - 有日期列，或问题含趋势/预测/未来/走势/周期性/季节等时间词 → timeseries
    - 其余（如"异常检测"对成绩表）→ distribution（横截面分布分析，
      避免对无时间维度的数据硬套趋势/季节/预测）
    """
    trend_words = ("趋势", "预测", "未来", "走势", "周期性", "季节", "拐点", "波动")
    if date_col or any(w in question for w in trend_words):
        return "timeseries"
    return "distribution"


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

    # Step 2: 选择建模列（跳过 id/序号/学号/姓名等非指标列与等差序号列）
    model_col, values = _pick_model_column(columns, rows)
    if model_col is None:
        return {"summary": "", "modeling": {}, "sql": sql, "columns": columns, "rows": rows,
                "error": "未找到适合建模的数值列（表头含序号/学号等非指标列，或数值数据不足）"}

    modeling = {}
    date_col, _ = _find_columns(columns, rows)

    # Step 3: 数值序列已由 _pick_model_column 提取
    if len(values) < 4:
        return {"summary": "", "modeling": {}, "sql": sql, "columns": columns, "rows": rows,
                "error": f"数值数据不足（{len(values)} 个），无法建模"}

    # Step 4: 分析模式分流——横截面数据（无日期列，如成绩表）走分布分析；
    # 有日期列或用户明确要趋势/预测/周期性时才做时间序列分析
    # （对横截面数据硬套趋势/季节/预测会产出"预测下个学生成绩"式荒谬结论）
    mode = _decide_mode(date_col, question)

    anomalies = detect_anomalies(values)
    modeling = {
        "column": model_col,
        "date_column": date_col,
        "data_points": len(values),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
        "mean": round(float(np.mean(values)), 4),
        "median": round(float(np.median(values)), 4),
        "std": round(float(np.std(values)), 4),
        "anomalies": anomalies,
        "mode": mode,
    }

    # 通俗化字段
    modeling["anomaly_count"] = len(anomalies)

    anomaly_text = "\n".join(
        f"  第 {a['index']} 个数据点: {a['value']} ({a['reason']})"
        for a in anomalies[:10]
    ) or "  未检测到明显异常"

    if mode == "timeseries":
        # ── 时间序列模式：趋势 + 季节 + 预测（完整链路） ──
        trend = trend_forecast(values)
        seasonality = detect_seasonality(values)
        smoothing = exp_smoothing_forecast(values)
        modeling["trend"] = trend
        modeling["seasonality"] = seasonality
        modeling["smoothing_forecast"] = [round(v, 2) for v in smoothing]

        slope = trend["slope"]
        r2 = trend["r2"]
        if abs(slope) < 1e-6 or r2 < 0.3:
            trend_direction = "趋势不明显"
        else:
            trend_direction = "上升 ↗" if slope > 0 else "下降 ↘"
        modeling["trend_direction"] = trend_direction
        modeling["seasonality_text"] = (
            f"存在明显周期性（每 {seasonality['period']} 期循环一次）"
            if seasonality["has_seasonality"]
            else "无明显周期性，走势相对平稳"
        )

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

        system_prompt = (
            "你是一位数据分析专家。根据建模结果撰写简要解读，包含：\n"
            "1. 整体趋势判断\n2. 季节性/周期性说明\n3. 异常点解释\n4. 预测建议。"
            "语言简洁，3-5 句话，中文输出。"
        )
        user_prompt = f"""# 用户问题
{question}

# 建模数据（列: {model_col}，日期列: {date_col}，共 {len(values)} 个点）

# 数据分布
最小值: {min(values):.2f} / 最大值: {max(values):.2f} / 均值: {float(np.mean(values)):.2f} / 标准差: {float(np.std(values)):.2f}

# 异常检测结果（z-score 2σ + IQR 规则）
{anomaly_text}

# 趋势预测结果（线性回归）
{trend_text}

# 季节检测
{season_text}

# 指数平滑预测
{smooth_text}

请解读分析结果。"""
    else:
        # ── 横截面分布模式：集中趋势/离散度/极端值 + 业务化解读 ──
        modeling["percentile_25"] = round(float(np.percentile(values, 25)), 4)
        modeling["percentile_75"] = round(float(np.percentile(values, 75)), 4)
        # 低于均值 1σ 或高于均值 1σ 的极端区间提示（分布解读用）
        mean_v = float(np.mean(values))
        std_v = float(np.std(values))
        modeling["low_zone"] = round(mean_v - std_v, 4)
        modeling["high_zone"] = round(mean_v + std_v, 4)

        system_prompt = (
            "你是一位数据分析专家。以下数据是横截面样本（如一批学生成绩/一批订单金额等，"
            "不存在时间先后），请基于分布特征解读：\n"
            "1. 整体水平与集中趋势（均值/中位数，数据是否均衡）\n"
            "2. 离散程度（标准差，样本差异大小）\n"
            "3. 极端值解释（最高/最低值及其业务含义，如成绩场景下高分优秀、低分需关注）\n"
            "4. 结合用户问题的业务场景给出针对性结论与建议。\n"
            "注意：横截面数据不存在趋势/季节/预测，不要编造这些内容。"
            "语言简洁，3-5 句话，中文输出。"
        )
        user_prompt = f"""# 用户问题
{question}

# 建模数据（列: {model_col}，共 {len(values)} 个样本，横截面数据）

# 数据分布
最小值: {min(values):.2f} / 最大值: {max(values):.2f} / 均值: {float(np.mean(values)):.2f}
中位数: {float(np.median(values)):.2f} / 标准差: {float(np.std(values)):.2f}
第25百分位: {modeling['percentile_25']} / 第75百分位: {modeling['percentile_75']}

# 异常检测结果（z-score 2σ + IQR 规则）
{anomaly_text}

请解读分析结果。"""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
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
