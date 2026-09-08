"""
图表类型自动推断模块

根据查询结果的列类型和数据特征，自动推荐合适的图表类型。
"""
import re
from typing import Optional


def infer_chart_type(columns: list[str], rows: list[list], sql: str = "") -> Optional[dict]:
    """
    推断图表类型和配置

    Args:
        sql: 生成该结果的 SQL（可选）——用于识别明细/时间聚合形态，
             避免排名/明细被误画成折线等

    Returns: {"type": "bar"|"line"|"pie", "config": {...}} 或 None（不适合图表）
    """
    if not columns or not rows:
        return None
    # 单行结果无对比意义，不画图
    if len(rows) < 2:
        return None
    # SELECT * 明细/排名（ORDER BY LIMIT 取前 N 条明细）不适合图表
    sql_up = (sql or "").upper()
    if "SELECT *" in sql_up:
        return None

    col_types = _classify_columns(columns, rows)
    string_cols = [c for c, t in col_types.items() if t == "string"]
    numeric_cols = [c for c, t in col_types.items() if t == "numeric"]
    date_cols = [c for c, t in col_types.items() if t == "date"]

    # 明细/多维度结果（≥2 个字符串列，如 SELECT * 的客户明细/排名）不适合折线/饼
    # 注：带日期+数值的明细（如 SELECT * FROM t ORDER BY date）此前被误判折线
    if len(string_cols) >= 2:
        return None

    # 规则0: 按时间函数聚合（strftime('%Y-%m', date)/date() GROUP BY）→ 折线
    if len(date_cols) >= 1 and len(numeric_cols) >= 1 and "STRFTIME" in sql_up:
        return {
            "type": "line",
            "config": {
                "xField": date_cols[0],
                "yFields": numeric_cols[:2],
            },
        }

    # 规则1: 1个字符串列 + 1个数值列 → 柱状图
    if len(string_cols) == 1 and len(numeric_cols) == 1:
        if len(rows) <= 8:
            # 类别少 → 饼图更合适
            return {
                "type": "pie",
                "config": {
                    "nameField": string_cols[0],
                    "valueField": numeric_cols[0],
                },
            }
        return {
            "type": "bar",
            "config": {
                "xField": string_cols[0],
                "yField": numeric_cols[0],
            },
        }

    # 规则2: 1个日期列 + 1个数值列 → 折线图（时序）
    if len(date_cols) >= 1 and len(numeric_cols) >= 1:
        return {
            "type": "line",
            "config": {
                "xField": date_cols[0],
                "yFields": numeric_cols[:2],  # 最多2条线
            },
        }

    # 规则3: 1个字符串列 + 多个数值列 → 多系列柱状图
    if len(string_cols) == 1 and len(numeric_cols) >= 2:
        return {
            "type": "bar",
            "config": {
                "xField": string_cols[0],
                "yFields": numeric_cols[:3],  # 最多3组数据
            },
        }

    # 规则4: 只有数值列（2列以内，如 COUNT）→ 不画图
    if len(numeric_cols) <= 2 and len(string_cols) == 0 and len(date_cols) == 0:
        return None

    # 规则5: 多列混合，不适合图表
    return None


def _classify_columns(columns: list[str], rows: list[list]) -> dict:
    """分类每列的数据类型"""
    col_types = {}

    for col_idx, col_name in enumerate(columns):
        # 按列名推断
        col_lower = col_name.lower()
        # ID 列（xxx_id / 主键）不是可绘制的数值/维度 → 标记为 id，不参与图表
        if col_lower == "id" or col_lower.endswith("_id") or col_lower.endswith("_code") or col_lower.endswith("_no"):
            col_types[col_name] = "id"
            continue
        if _name_has_kw(col_lower, ("date", "time", "month", "year", "月份", "日期", "年份", "季度")):
            col_types[col_name] = "date"
            continue
        # 数值关键词需按"独立词段"匹配（下划线分隔），避免 encounter/account 等
        # 含 count 子串被误判为数值（encounter_type 曾被误判 numeric 而不画图）
        if _name_has_kw(col_lower, ("count", "cnt", "数量", "人数", "金额", "amount",
                                     "total", "sum", "avg", "rate", "ratio", "score",
                                     "percentage", "fee", "price", "cost", "value",
                                     "assets", "revenue", "profit", "balance")):
            col_types[col_name] = "numeric"
            continue

        # 按数据推断
        sample_vals = [rows[i][col_idx] for i in range(min(10, len(rows)))
                       if col_idx < len(rows[i])]
        numeric_count = 0
        date_count = 0
        for v in sample_vals:
            if v is None:
                continue
            s = str(v)
            if re.match(r"^-?\d+(\.\d+)?$", s):
                numeric_count += 1
            elif re.match(r"\d{4}-\d{2}(-\d{2})?", s):
                date_count += 1

        if date_count > numeric_count and date_count >= len(sample_vals) * 0.5:
            col_types[col_name] = "date"
        elif numeric_count >= len(sample_vals) * 0.6:
            col_types[col_name] = "numeric"
        else:
            col_types[col_name] = "string"

    return col_types


def _name_has_kw(name: str, keywords: tuple[str, ...]) -> bool:
    """列名是否含关键词。英文关键词按"独立词段"匹配（_ 分隔或整名），
    防子串误伤（encounter_type 含 count 子串但不应判数值；
    total_amount 的 amount 独立成段 ✓）；中文关键词直接子串匹配"""
    for kw in keywords:
        if not kw.isascii():
            if kw in name:
                return True
        elif (name == kw or name.startswith(kw + "_")
              or name.endswith("_" + kw) or ("_" + kw + "_") in name):
            return True
    return False
