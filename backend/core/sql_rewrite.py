"""
SQL 确定性等价改写：把"每组最新一条"的相关子查询换成一次算完的写法。

背景：`A.col = (SELECT MAX(x) FROM T WHERE T.k = A.k)` 这类相关子查询会被
SQLite 对**外层每一行**重复执行；库里没有索引时是 O(N×M)，实测金融"预警组合
最新一期"题 150 秒都跑不完，而整张 risk_metrics 只有 10 万行、全表聚合 0.03 秒
——慢的根因是写法，不是数据量。

改写（严格等价，含并列值取到多行的情况）：
    A.col = (SELECT MAX(x) FROM T WHERE T.k = A.k [AND 其他条件])
        ↓
    (A.k, A.col) IN (SELECT T.k, MAX(x) FROM T [WHERE 其他条件] GROUP BY T.k)

为什么不让 LLM 改：实测 LLM 会把外层的过滤条件下推进聚合子查询（语义被改，
同一题结果 15 行变 355 行），也会用 ROW_NUMBER 丢掉并列行。确定性改写只做
可证明等价的变换——匹配不上就原样返回，宁可不优化也不改错语义。
"""
import re

_AGG = r"MAX|MIN|AVG|SUM"

# 形态：<外层别名>.<列> = ( SELECT AGG(<列>) FROM <表> [别名] WHERE <无括号条件> )
_PATTERN = re.compile(
    r"(?P<outer>[A-Za-z_]\w*)\.(?P<ocol>[A-Za-z_]\w*)\s*=\s*\(\s*SELECT\s+"
    r"(?P<agg>" + _AGG + r")\s*\(\s*(?P<acol>[A-Za-z_][\w\.]*)\s*\)\s*"
    r"FROM\s+(?P<table>[A-Za-z_\"\[\]]+)(?:\s+(?:AS\s+)?(?P<alias>[A-Za-z_]\w*))?\s+"
    r"WHERE\s+(?P<where>[^()]*?)\s*\)",
    re.IGNORECASE | re.DOTALL)

_EQ_RE = re.compile(r"^([A-Za-z_][\w\.]*)\s*=\s*([A-Za-z_][\w\.]*)$")


def _split_qual(name: str) -> tuple[str | None, str]:
    """'rm.portfolio_id' → ('rm', 'portfolio_id')；无前缀 → (None, name)"""
    parts = name.split(".")
    return (parts[0], parts[1]) if len(parts) == 2 else (None, name)


def rewrite_latest_per_group(sql: str) -> tuple[str, int]:
    """
    把"每组最新/最旧一条"的相关子查询改写成一次聚合的行值 IN。

    Returns: (改写后 SQL, 改写处数)；未命中返回 (原 SQL, 0)
    """
    count = 0

    def _replace(m: re.Match) -> str:
        nonlocal count
        outer = m.group("outer")
        ocol = m.group("ocol")
        agg = m.group("agg").upper()
        acol = m.group("acol")
        table = m.group("table")
        alias = m.group("alias")
        qual = (alias or table).lower()

        # 聚合列若带前缀，必须是子表自己的别名（引用外层就放弃改写）
        aq, _ = _split_qual(acol)
        if aq and aq.lower() != qual:
            return m.group(0)

        # 子表侧列判定：带前缀须等于子表名/别名；不带前缀时（子表无别名）
        # 按 SQLite 名称解析规则属于子表——`WHERE portfolio_id = rm.portfolio_id`
        # 正是模型最常见的写法
        def _is_inner(col: str) -> bool:
            q, _ = _split_qual(col)
            return (not alias) if q is None else q.lower() == qual

        def _is_outer(col: str) -> bool:
            q, _ = _split_qual(col)
            return q is not None and q.lower() == outer.lower()

        # WHERE 必须恰好含一条"子表列 = 外层别名.列"的关联条件（其余原样保留）
        conds = [c.strip() for c in re.split(r"\s+AND\s+", m.group("where"), flags=re.I)]
        corr: list[tuple[str, str]] = []   # (子表侧引用, 外层侧引用)
        extra: list[str] = []
        for c in conds:
            eq = _EQ_RE.match(c)
            if eq:
                if _is_inner(eq.group(1)) and _is_outer(eq.group(2)):
                    corr.append((eq.group(1), eq.group(2)))
                    continue
                if _is_inner(eq.group(2)) and _is_outer(eq.group(1)):
                    corr.append((eq.group(2), eq.group(1)))
                    continue
            extra.append(c)
        if len(corr) != 1:
            return m.group(0)   # 无法证明等价 → 不动

        inner_key, outer_key = corr[0]
        inner = f"SELECT {inner_key}, {agg}({acol}) FROM {table}"
        if alias:
            inner += f" {alias}"
        if extra:
            inner += " WHERE " + " AND ".join(extra)
        inner += f" GROUP BY {inner_key}"
        count += 1
        return f"({outer_key}, {outer}.{ocol}) IN ({inner})"

    return _PATTERN.sub(_replace, sql), count
