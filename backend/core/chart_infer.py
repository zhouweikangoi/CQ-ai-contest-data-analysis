"""
图表类型自动推断模块

根据查询结果的列类型和数据特征，自动推荐合适的图表类型。
"""
import re
from typing import Optional


def infer_chart_type(columns: list[str], rows: list[list]) -> Optional[dict]:
    """
    推断图表类型和配置

    Returns: {"type": "bar"|"line"|"pie", "config": {...}} 或 None（不适合图表）
    """
    if not columns or not rows:
        return None

    col_types = _classify_columns(columns, rows)
    string_cols = [c for c, t in col_types.items() if t == "string"]
    numeric_cols = [c for c, t in col_types.items() if t == "numeric"]
    date_cols = [c for c, t in col_types.items() if t == "date"]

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
        if any(kw in col_lower for kw in ("date", "time", "月份", "日期", "年份", "季度")):
            col_types[col_name] = "date"
            continue
        if any(kw in col_lower for kw in ("count", "cnt", "数量", "人数", "金额", "amount",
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
            elif re.match(r"\d{4}-\d{2}-\d{2}", s):
                date_count += 1

        if date_count > numeric_count and date_count >= len(sample_vals) * 0.5:
            col_types[col_name] = "date"
        elif numeric_count >= len(sample_vals) * 0.6:
            col_types[col_name] = "numeric"
        else:
            col_types[col_name] = "string"

    return col_types
