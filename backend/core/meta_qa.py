"""
数据说明类问题（元问题）的确定性回答 —— 不执行 SQL、不调用 LLM。

动机（实测案例）：用户上传数据后问"这是什么数据？"，系统判成默认 SQL 意图、
生成 `SELECT * FROM Sheet1 LIMIT 10` 返回一张裸表，答非所问。
这类问题问的是"数据本身"（有哪些表/多少行/字段含义/取值/缺失），
元数据里全都有，代码直接答即可：零成本、零幻觉、毫秒级。

对应分层设计里的第 ① 层（廉价确定性门控）：能确定的绝不给模型做。
只覆盖高频的 5 类问法，命中不了就返回 None，交回原有 SQL 链路。
"""
import logging
import re

logger = logging.getLogger(__name__)

# ── 5 类元问题模式（按优先级） ──
_PATTERNS = [
    # 数据概览：最初的真实案例"这是什么数据？"就属这类（先于其它模式匹配）
    ("describe", re.compile(
        r"这是什么数据|这(份|批|些|张|个)?数据(是|有什么|说明|介绍|干嘛|干什么)|"
        r"数据(是|有)什么(内容|东西)|介绍(一下)?(这份|这批|这个)?数据|数据(概)?览|"
        r"这表(是|有)什么|这张表(是|有)什么")),
    ("tables", re.compile(
        r"(有哪些|有什么|哪些|多少个|多少张|有几张|几张|有几个|几个|多少)\s*(张|个)?\s*(表|数据表)|"
        r"表清单|数据表清单")),
    ("rows", re.compile(r"(多少|几)\s*(行|条|个记录|条记录)|数据量|有多少数据|数据条数|记录数")),
    ("columns", re.compile(r"(有哪些|有什么|哪些|多少个|几)\s*(字段|列|列名)|字段列表|表结构|字段含义|字段是什么意思|"
                            r"有哪些指标|字段说明")),
    ("values", re.compile(r"取值(范围|有哪些)|有哪些取值|值域|有哪些状态|枚举值|可能的值")),
    ("nulls", re.compile(r"空值|缺失(值|率)|null\s*比|数据质量|完整性")),
]


# 查询动词/结构定位词：出现这些词说明是在查数据或做表格定位，不是问数据本身
_QUERY_WORDS = re.compile(
    r"统计|查询|计算|排名|排序|平均|总和|合计|占比|分布|趋势|预测|列出|"
    r"多少(个|位|名|元|笔|条客户)|"
    # 最高级/数据量类：如"找出数据量最大的产品"是数据查询，不是元问题
    r"最[大宽高多少长短新旧优劣]|数据量最|"
    # 表格结构定位类：如"名为X的列是第几列""内容为X的单元格位于第几列"
    r"第几列|第几行|单元格|所在|位于|是第几|"
    # 赛题结构化题一律带这句后缀
    r"请输出对应SQL"
)


def match_meta_kind(question: str) -> str | None:
    """命中哪一类元问题（tables/rows/columns/values/nulls），未命中返回 None"""
    q = (question or "").strip()
    # 元问题都很短，且不含查询动词——否则交给常规 SQL 链路
    if not q or len(q) > 40 or _QUERY_WORDS.search(q):
        return None
    for kind, pat in _PATTERNS:
        if pat.search(q):
            return kind
    return None


def _tables(domain: str) -> list[dict]:
    from core.db import get_table_schemas
    return get_table_schemas(domain)


def _cn_names(domain: str) -> dict:
    try:
        from core.text2sql import _load_schema_cn
        return _load_schema_cn().get(domain, {})
    except Exception:
        return {}


def _pick_tables(question: str, schemas: list[dict], cn: dict | None = None) -> list[dict]:
    """问题里点名了某张表就只答那张表，否则答全部。

    命名匹配要同时认三种写法（真实案例：问"客户表有哪些字段"，只按
    table_name='clients' 匹配必然落空，于是答成了清单前三张表，第一张是
    managers——用户会以为系统连表都认错了）：
      · 英文表名 clients
      · 中文表名 客户表
      · 去掉"表"后缀的简称 客户
    """
    q = (question or "").lower()
    cn = cn or {}
    hit: list[dict] = []
    for s in schemas:
        name = str(s["table_name"])
        aliases = {name.lower()}
        cn_name = str((cn.get(name) or {}).get("table_cn") or "").strip()
        if cn_name:
            aliases.add(cn_name.lower())
            if cn_name.endswith("表") and len(cn_name) >= 3:
                aliases.add(cn_name[:-1].lower())
        if any(a and a in q for a in aliases):
            hit.append(s)
    return hit or schemas


def answer_meta(question: str, domain: str) -> str | None:
    """
    元问题确定性回答。返回可直接展示的文本；不是元问题则返回 None。
    """
    kind = match_meta_kind(question)
    if not kind:
        return None
    try:
        schemas = _tables(domain)
    except Exception as e:  # 元数据读不到 → 交回常规链路
        logger.debug("元问题读取表结构失败: %s", e)
        return None
    if not schemas:
        return "当前数据域还没有导入任何数据，请先在「上传数据」里导入文件。"

    cn = _cn_names(domain)
    picked = _pick_tables(question, schemas, cn)
    total_rows = sum(s.get("row_count", 0) for s in schemas)

    if kind == "describe":
        lines = [f"这是一份包含 {len(schemas)} 张表、合计 {total_rows:,} 行的数据："]
        for s in schemas[:5]:
            meta = cn.get(s["table_name"], {})
            label = s["table_name"] + (f"（{meta['table_cn']}）" if meta.get("table_cn") else "")
            cols = "、".join(c["name"] for c in s["columns"][:8])
            if len(s["columns"]) > 8:
                cols += "…"
            line = f"- {label}：{s.get('row_count', 0):,} 行、{len(s['columns'])} 个字段（{cols}）"
            if meta.get("description"):
                line += f"\n{meta['description']}"
            lines.append(line)
        lines.append("可以直接用自然语言提问，例如「统计各客户类型的数量」。")
        return "\n".join(lines)

    if kind == "tables":
        lines = [f"当前数据集共 {len(schemas)} 张表，合计 {total_rows:,} 行："]
        for s in schemas:
            meta = cn.get(s["table_name"], {})
            label = f"{s['table_name']}"
            if meta.get("table_cn"):
                label += f"（{meta['table_cn']}）"
            line = f"- {label}：{s.get('row_count', 0):,} 行、{len(s['columns'])} 个字段"
            if meta.get("description"):
                line += f" — {meta['description']}"
            lines.append(line)
        return "\n".join(lines)

    if kind == "rows":
        if len(picked) == 1:
            s = picked[0]
            return f"{s['table_name']} 共 {s.get('row_count', 0):,} 行、{len(s['columns'])} 个字段。"
        lines = [f"合计 {total_rows:,} 行，分表如下："]
        lines += [f"- {s['table_name']}：{s.get('row_count', 0):,} 行" for s in schemas]
        return "\n".join(lines)

    if kind == "columns":
        lines = []
        for s in picked[:3]:
            meta = cn.get(s["table_name"], {})
            name = s["table_name"] + (f"（{meta['table_cn']}）" if meta.get("table_cn") else "")
            cols = []
            for c in s["columns"]:
                cm = meta.get("columns", {}).get(c["name"], {})
                desc = cm.get("cn") or cm.get("comment") or ""
                cols.append(f"{c['name']}({c['type']})" + (f" — {desc}" if desc else ""))
            lines.append(f"{name}：{len(s['columns'])} 个字段\n  " + "；".join(cols))
        return "\n".join(lines)

    if kind == "values":
        lines = []
        try:
            from core.text2sql import _load_column_values
            values = _load_column_values(domain)
        except Exception:
            values = {}
        for s in picked[:3]:
            tv = values.get(s["table_name"], {})
            for col, vals in list(tv.items())[:8]:
                lines.append(f"- {s['table_name']}.{col} 取值：{' / '.join(vals)}")
        return "\n".join(lines) if lines else "这批数据里没有可枚举取值的字段（都是自由文本或数值列）。"

    if kind == "nulls":
        from core.db import get_connection
        lines = []
        conn = get_connection(domain, readonly=True)
        try:
            for s in picked[:3]:
                t = s["table_name"]
                try:
                    n = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                except Exception:
                    continue
                if not n:
                    continue
                missing = []
                for c in s["columns"][:20]:
                    try:
                        m = conn.execute(
                            f'SELECT COUNT(*) FROM "{t}" WHERE "{c["name"]}" IS NULL '
                            f"OR CAST(\"{c['name']}\" AS TEXT) = ''"
                        ).fetchone()[0]
                    except Exception:
                        continue
                    if m:
                        missing.append(f"{c['name']} {m/n*100:.1f}%")
                if missing:
                    lines.append(f"- {t}（{n:,} 行）空值率较高的字段：" + "、".join(missing[:8]))
        finally:
            conn.close()
        return "\n".join(lines) if lines else "抽查的字段里没有发现空值，数据完整性良好。"

    return None
