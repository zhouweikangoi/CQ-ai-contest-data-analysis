"""
非结构化数据问答引擎

三种任务：
- table_query: 表格内容理解（500 题，小表）
- multi_step: 大数据集多步分析（48 题，大表用 SQL 路线）
- domain_ops: 表格算术计算（239 题，小表）

策略：
- 小表（< 12K 字符）→ 直接把表格文本给 LLM 推理
- 大表（≥ 12K 字符）→ 转为 SQLite，LLM 生成 SQL → 执行 → LLM 转最终答案
  - 执行失败先做确定性修复（列名护栏/引号规范化），再 LLM 修正，最后分解重写
- 统计推断类（相关系数等 SQLite 无内置函数）→ pandas 代码路线
"""
import json
import logging
import re
import sqlite3
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from core.llm import call_deepseek
from core.pii_mask import mask_dataframe, mask_rows, mask_text_table
from core.db import get_connection, _install_timeout
from core.sql_rewrite import rewrite_latest_per_group
from config import Config

logger = logging.getLogger(__name__)

# 非结构化数据目录（来自配置，可通过环境变量覆盖）
DATA_DIR = Path(Config.NONSTRUCTURED_DATA_DIR)

# 任务 → (数据文件, 题目文件)
TASK_FILES = {
    "table_query": ("Table_Query-数据.md", "Table_Query_task.json"),
    "multi_step": ("Multi-step_Retrieval-数据.md", "Multi-step_Retrieval_task.json"),
    "domain_ops": ("Table_Domain-specific_Operations-数据.md", "Table_Domain-specific_Operations_task.json"),
}

# 大表阈值：超过则走 SQL 路线
LARGE_TABLE_THRESHOLD = 12_000

# SQL 生成/修正的输出上限：宽表（80+ 列）多 CTE 语句 1024 不够会被截断（incomplete input）
_SQL_MAX_TOKENS = 3072

# 内存缓存：{task: {qid: table_text}}
_CACHE: dict[str, dict[str, str]] = {}

# 表格题特征词：命中则尝试从题库匹配
TABLE_KEYWORDS = [
    "表格", "列名", "第1列", "第2列", "第3列", "第4列", "第5列",
    "列被称为", "列的名称", "单元格", "数据编码", "数据从", "行名称",
    "字段名", "表中", "表内",
]

# 题库匹配阈值（bigram 相似度）
MATCH_THRESHOLD = 0.18
# RAG 语义匹配阈值（正常命中 ≥0.65，不相关题 <0.55）
RAG_MATCH_THRESHOLD = 0.55

# 题库缓存：{task: [questions]}
_QUESTION_CACHE: dict[str, list[dict]] = {}


def _char_bigrams(text: str) -> set[str]:
    """中文 2-gram 提取"""
    import re
    cn_chars = re.findall(r"[\u4e00-\u9fff]+", text)
    grams = set()
    for chunk in cn_chars:
        for i in range(len(chunk) - 1):
            grams.add(chunk[i:i + 2])
    return grams


def _quoted_entities(text: str) -> set[str]:
    """提取引号内的实体词（如 '谓词'、\"subject\"）"""
    import re
    entities = re.findall(r"[\"'\u201c\u201d]([^\"'\u201c\u201d]{1,30})[\"'\u201c\u201d]", text)
    return {e.strip() for e in entities if e.strip()}


def _bigram_match(question: str, q_bigrams: set, q_entities: set) -> dict | None:
    """bigram Jaccard + 引号实体精排（含长度惩罚），返回最佳匹配或 None"""
    best = None
    best_score = 0.0

    for task in TASK_FILES:
        if task not in _QUESTION_CACHE:
            try:
                _QUESTION_CACHE[task] = load_task_questions(task)
            except Exception:
                continue
        for item in _QUESTION_CACHE[task]:
            text = str(item.get("question", ""))
            if not text:
                continue
            item_bigrams = _char_bigrams(text)
            if not item_bigrams:
                continue
            # Jaccard 相似度
            inter = len(q_bigrams & item_bigrams)
            union = len(q_bigrams | item_bigrams)
            score = inter / union if union else 0

            # 引号实体匹配：实体一致大幅加分（解决同模板题误匹配）
            item_entities = _quoted_entities(text)
            if q_entities and item_entities:
                overlap = len(q_entities & item_entities)
                if overlap > 0:
                    score += 0.25 * overlap
                elif score > MATCH_THRESHOLD:
                    # 双方都有实体但不同 → 降权（不是同一题）
                    score *= 0.5

            # 长度差异惩罚：题目比问题长很多时降权
            if len(text) > len(question) * 1.8:
                score *= 0.7
            if score > best_score:
                best_score = score
                best = {"task": task, "id": str(item["id"]), "question": text}

    if best and best_score >= MATCH_THRESHOLD:
        best["score"] = round(best_score, 3)
        return best
    return None


def match_question(question: str) -> dict | None:
    """
    从题库（787 题）中匹配与问题最相似的题目

    混合策略（引号实体精确 + RAG 语义互补）：
    1. 引号实体题（"表格中哪一列被称为X"）：实体是匹配关键，embedding 对
       引号内实体不敏感 → 优先 bigram + 实体精排，实体命中直接返回
    2. 无引号实体（同义改写、模板题）：RAG 向量检索（bge-small-zh 中文语义）
    3. 兜底：bigram Jaccard

    Returns: {"task": str, "id": str, "question": str} 或 None
    """
    q_entities = _quoted_entities(question)
    q_bigrams = _char_bigrams(question)

    # 路径 A：引号实体题 → bigram + 实体精排优先
    if q_entities and q_bigrams:
        match = _bigram_match(question, q_bigrams, q_entities)
        if match:
            # 实体精确命中（"谓词"对"谓词"）→ 最可靠，直接返回
            if _quoted_entities(match["question"]) & q_entities:
                return match
            # 实体未命中但字面分足够高（模板几乎一致）也可信
            if match["score"] >= MATCH_THRESHOLD + 0.1:
                return match

    # 路径 B：RAG 语义匹配（改写题、无实体题；0.55 阈值过滤不相关题）
    # 注：本函数为同步（bigram 链），用同步版检索；模型未预热时返回空 → 继续兜底
    try:
        from core import rag
        if rag.is_available():
            results = rag.search_similar_question_sync(question, top_k=1)
            if results and results[0].get("score", 0) > RAG_MATCH_THRESHOLD:
                best = results[0]
                return {
                    "task": best["task"],
                    "id": best["qid"],
                    "question": best["question"],
                    "score": best["score"],
                }
    except Exception:
        pass  # 继续兜底

    # 路径 C：bigram 兜底
    if q_bigrams:
        match = _bigram_match(question, q_bigrams, q_entities)
        if match:
            return match
    return None


# ─── 数据加载 ─────────────────────────────────────────────────

def _load_data_file(task: str) -> dict[str, str]:
    """解析数据文件 → {question_id: 表格原始文本}"""
    if task in _CACHE:
        return _CACHE[task]

    data_file, _ = TASK_FILES[task]
    path = DATA_DIR / data_file
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()

    # 按 === id === 分割
    sections = re.split(r"=== (\w+) ===", content)
    result = {}
    for i in range(1, len(sections), 2):
        qid = sections[i]
        body = sections[i + 1].strip()
        result[qid] = body

    _CACHE[task] = result
    return result


def load_task_questions(task: str) -> list[dict]:
    """加载题目列表 [{id, question, answer}]"""
    _, task_file = TASK_FILES[task]
    path = DATA_DIR / task_file
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_table_text(task: str, qid: str) -> str:
    """获取指定题目的表格文本"""
    return _load_data_file(task).get(qid, "")


# ─── 表格解析 ─────────────────────────────────────────────────

def parse_table(text: str) -> pd.DataFrame:
    """
    解析 markdown/HTML 表格为 DataFrame

    Args:
        text: 表格原始文本（含 ```markdown 或 ```html 围栏）

    Returns: DataFrame
    """
    # 去掉围栏
    text = re.sub(r"^```\w*\s*$", "", text, flags=re.MULTILINE).strip()

    # 尝试 HTML
    if "<table" in text.lower():
        try:
            from io import StringIO
            dfs = pd.read_html(StringIO(text))
            if dfs:
                df = dfs[0]
                # 处理多级表头（两行表头的情况）
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = ["_".join(str(c) for c in col if str(c) != "nan") for col in df.columns]
                return df
        except Exception:
            pass

    # Markdown 表格：管道分隔
    lines = [l for l in text.splitlines() if l.strip()]
    # 去掉分隔行（|:---|:---|）
    data_lines = [l for l in lines if not re.match(r"^\s*\|?[\s:|-]+\|?\s*$", l) or "---" not in l]

    def split_row(line: str) -> list[str]:
        """拆分管道行，保留空单元格（双管道 = 空表头）"""
        cells = line.split("|")
        if cells and cells[0] == "":
            cells = cells[1:]
        if cells and cells[-1] == "":
            cells = cells[:-1]
        return [c.strip() for c in cells]

    if not data_lines:
        return pd.DataFrame()

    headers = split_row(data_lines[0])
    # 空表头补名
    for i, h in enumerate(headers):
        if not h:
            headers[i] = f"col_{i}"

    rows = []
    for line in data_lines[1:]:
        cells = split_row(line)
        if len(cells) < len(headers):
            cells += [""] * (len(headers) - len(cells))
        rows.append(cells[: len(headers)])

    return pd.DataFrame(rows, columns=headers)


def _try_numeric(s: pd.Series) -> pd.Series:
    """能整体转数值就转，否则整列原样返回（等价 to_numeric errors='ignore'，规避弃用告警）"""
    try:
        return pd.to_numeric(s)
    except (ValueError, TypeError):
        return s


def _table_to_sqlite(df: pd.DataFrame, table_name: str) -> str:
    """将 DataFrame 写入临时 SQLite 数据库，返回 db 路径"""
    fd, db_path = tempfile.mkstemp(suffix=".db")
    import os
    os.close(fd)
    conn = sqlite3.connect(db_path)
    try:
        # 尝试数值类型转换
        for col in df.columns:
            df[col] = _try_numeric(df[col])
        df.to_sql(table_name, conn, index=False, if_exists="replace")
    finally:
        conn.close()
    return db_path


# ─── Prompt 构建 ──────────────────────────────────────────────

_SMALL_SYSTEM = """你是一个数据分析专家。根据提供的表格内容和问题，推理出答案。
规则：
1. 只输出最终答案，不要解释过程
2. 只输出答案本身，不要单位文字和解释：数值直接写（百分比写成两位小数并带 % 号），名称/选项原样输出
3. **必须优先计算推导**：表格里通常没有直接写着答案的那一行，答案需要用表内数值组合算出来。
   只有当你需要的数值在表格中确实找不到时，才输出"无法确定：缺少<具体缺什么>"；
   禁止因为"没有直接对应的行"就放弃作答。
4. 常见推导关系（先套这些再回答）：
   - 流通股数（加权平均股数）= 净利润 ÷ 每股收益(EPS)
   - 变动额 = 期末 − 期初；期末 = 期初 + 本期变动
   - 毛利率 = 毛利 ÷ 营业收入；占比 = 部分 ÷ 整体
   - 同比/环比变化率 = (本期 − 上期) ÷ 上期
   - "假设某因素未发生"：反事实值 = 实际值 − 该因素的影响额
5. 表格中"数字 ( 数字 )"的形式表示负数，括号内是绝对值，计算时取负号
6. 表格中的货币符号（$、￥ 等）与千分位逗号在计算时忽略
7. 多条件问题（含"同时满足…且…"）逐条核对每个条件，给出满足全部条件的答案
8. 数值答案保留合理精度（百分比一般两位小数），不要带单位文字
9. 问题给出筛选条件时（如"人口为467052的县"、"11部电梯"、"第N行"），**先在表中定位满足条件的行**，再读该行对应列的值——不要因为"没有直接写着答案的那一行"就放弃；表里确实找不到才输出无法确定"""

_LARGE_SYSTEM = """你是一个数据分析专家。根据提供的表名、表结构和示例数据，生成 SQLite 查询语句来回答问题。
规则：
1. 只输出一条可执行的 SQL 语句，不要解释、不要问候语、不要"我可以帮你…"等任何文字；SQL 必须以 SELECT 或 WITH 开头
2. 只生成 SELECT 语句
3. **整个问题只基于一张表 t 计算**：FROM 只能引用 t；**禁止写 FROM t1/t2/任何未定义的别名**。多条件、多步、跨步骤比较一律用 (SELECT ... FROM t) 子查询或 WITH 定义的 CTE 表达，且 FROM 引用的每个名称都必须在语句中真实定义过
4. 使用表格提供的列名，列名含特殊字符（空格、%、日期数字等）时用双引号引用，如 "Status"、\"20240930\"
5. 聚合计算（求和、均值、百分比变化等）用 SQL 完成；需要子计算（如基准/平均/排名）就写子查询或在 SELECT 里嵌套标量子查询
6. 注意：数值列可能需要类型转换（如 CAST(col AS REAL)）
7. SQLite 没有 MEDIAN，计算中位数用子查询对排序结果取中间索引（行数为偶时取两个中间值平均或取较小索引近似），保证可执行
8. 百分比值若存储为文本（如 \"12.5%\"），用 CAST(REPLACE(col, '%', '') AS REAL) 转换
9. 字符串值一律用单引号（'电力'）；值内出现的单引号写成两个连续单引号（''）；**禁止使用中文全角引号**
10. **列引用注意作用域**：CTE/子查询内部只能引用该层 FROM 出现的表；外层表 t 的列不得在 CTE 内以 t. 前缀引用——把所需列 SELECT 进 CTE，或直接用不带前缀的列名
11. SQLite 没有相关系数函数，皮尔逊相关系数用公式：
    (AVG(x*y) - AVG(x)*AVG(y)) / (SQRT(AVG(x*x) - AVG(x)*AVG(x)) * SQRT(AVG(y*y) - AVG(y)*AVG(y)))
12. SQL 必须能被 SQLite 直接 execute：括号成对、逗号/引号齐全，无半截子句（例如 FROM 后漏子查询、WHERE 后漏条件）"""

_ANSWER_SYSTEM = """你是一个数据分析专家。根据查询结果回答原始问题。
规则：
1. 只输出最终答案，不要解释过程
2. 数字直接输出（如 2369.4），百分比带 %（如 -2.86%），名称直接输出
3. 需要计算时（如百分比变化），根据查询结果自行计算
4. 查询结果为空（0 行）时输出"无"（即没有满足条件的结果），禁止输出"无法确定"——空结果本身就是确定答案"""


def _build_schema_prompt(df: pd.DataFrame, table_name: str = "t") -> str:
    """构建表结构描述 + 示例数据（示例数据出网前脱敏）"""
    cols_desc = []
    for col in df.columns:
        dtype = "数值" if pd.api.types.is_numeric_dtype(df[col]) else "文本"
        cols_desc.append(f"  {col} ({dtype})")
    schema = "列:\n" + "\n".join(cols_desc)

    samples = mask_dataframe(df).head(10).to_string()
    return f"表名: {table_name}（SQL 中必须使用该表名）\n表结构:\n{schema}\n\n示例数据(前10行):\n{samples}"


# ─── 小表直接推理 ─────────────────────────────────────────────

async def _answer_small(question: str, table_text: str) -> dict:
    """小表：直接给 LLM 推理（整表出网，发前按表头脱敏）"""
    messages = [
        {"role": "system", "content": _SMALL_SYSTEM},
        {"role": "user", "content": f"表格:\n{mask_text_table(table_text)}\n\n问题: {question}\n答案:"},
    ]
    try:
        answer = await call_deepseek(messages, temperature=0.1, max_tokens=256)
        return {"answer": answer.strip(), "route": "direct", "error": None}
    except Exception as e:
        return {"answer": "", "route": "direct", "error": f"LLM 调用失败: {str(e)}"}


# ─── 大表 SQL 路线 ────────────────────────────────────────────

_FULLWIDTH_OPEN = "\u201c"
_FULLWIDTH_CLOSE = "\u201d"


def _norm_col(name: str) -> str:
    return re.sub(r"[\s_\-]", "", str(name)).lower()


def _repair_sql(sql: str, df: pd.DataFrame, err: str) -> tuple[str, str]:
    """
    SQL 执行失败后的确定性修复（不调 LLM，毫秒级），返回 (修复后 SQL, 修复说明)。

    覆盖全量测评中 5 道 multi_step 失败题的 3 类机械错误：
    - no such column: t.X（X 真实存在）→ CTE 作用域外引用，单表下去掉前缀即可解析
    - no such column: X（X 不存在）→ 列名幻觉，按"去空格下划线小写"精确/前缀就近纠正
    - unrecognized token / syntax error → 全角或混搭引号、双写双引号，规范化为单引号
    """
    note = ""

    if "no such column" in err:
        m = re.search(r"no such column: (.+)$", err, re.MULTILINE)
        if not m:
            return sql, note
        raw_ref = m.group(1).strip()
        ref = raw_ref.strip('"').strip(_FULLWIDTH_OPEN).strip(_FULLWIDTH_CLOSE)
        prefix, _, col = ref.rpartition(".")
        real_cols = [str(c) for c in df.columns]

        if col in real_cols:
            if prefix:
                # 单表问题：t.col ≡ col；报错说明该前缀在当前作用域不可见，去掉前缀重试
                fixed = re.sub(
                    rf"(?<![\w\u4e00-\u9fff]){re.escape(prefix)}\.{re.escape(col)}(?![\w\u4e00-\u9fff])",
                    col, sql)
                if fixed != sql:
                    sql, note = fixed, f"去掉作用域外前缀 {prefix}.{col}"
            elif _FULLWIDTH_OPEN in raw_ref:
                fixed = sql.replace(f"{_FULLWIDTH_OPEN}{col}{_FULLWIDTH_CLOSE}", f'"{col}"')
                if fixed != sql:
                    sql, note = fixed, f"全角引号列名 {col} → 双引号"
        else:
            if _FULLWIDTH_OPEN in raw_ref and _FULLWIDTH_CLOSE in raw_ref:
                # 全角引号包裹的不是列名 → 本意是字符串值
                fixed = sql.replace(f"{_FULLWIDTH_OPEN}{col}{_FULLWIDTH_CLOSE}", f"'{col}'")
                if fixed != sql:
                    return fixed, "全角引号字符串 → 单引号"
            norm_map = {_norm_col(c): c for c in real_cols}
            target = norm_map.get(_norm_col(col))
            if not target and _norm_col(col):
                cands = [c for c in real_cols if _norm_col(c).startswith(_norm_col(col))]
                target = min(cands, key=len) if cands else None
            if target:
                fixed = sql.replace(f'"{col}"', f'"{target}"')
                fixed = re.sub(
                    rf"(?<![\w\u4e00-\u9fff]){re.escape(col)}(?![\w\u4e00-\u9fff])",
                    f'"{target}"', fixed)
                if fixed != sql:
                    sql, note = fixed, f"列名纠正 {col} → {target}"
        return sql, note

    if "unrecognized token" in err or "syntax error" in err:
        original = sql
        # 混搭引号（半角开+全角闭 / 全角开+半角闭）→ 单引号字符串
        sql = re.sub(rf'"([^"{_FULLWIDTH_OPEN}{_FULLWIDTH_CLOSE}]*){_FULLWIDTH_CLOSE}', r"'\1'", sql)
        sql = re.sub(rf'{_FULLWIDTH_OPEN}([^"{_FULLWIDTH_OPEN}{_FULLWIDTH_CLOSE}]*)"', r"'\1'", sql)
        # 剩余全角引号（成对或散落）→ 单引号
        sql = sql.replace(_FULLWIDTH_OPEN, "'").replace(_FULLWIDTH_CLOSE, "'")
        # 双写双引号（""列名""）→ 单个双引号
        if '""' in sql:
            sql = sql.replace('""', '"')
        if sql != original:
            note = "引号规范化"
        return sql, note

    return sql, note


async def _answer_large(question: str, df: pd.DataFrame) -> dict:
    """大表：转 SQLite → LLM 生成 SQL → 执行（确定性修复 + LLM 修正 + 分解重写）→ LLM 转答案"""
    table_name = "t"
    db_path = _table_to_sqlite(df, table_name)

    def exec_sql(sql: str, budget: float) -> tuple[tuple | None, str | None, str]:
        # 确定性等价改写（幂等）："每组最新一条"相关子查询 → 行值 IN 聚合
        sql, _ = rewrite_latest_per_group(sql)
        conn = sqlite3.connect(db_path)
        try:
            _install_timeout(conn, budget)
            cursor = conn.execute(sql)
            columns = [d[0] for d in cursor.description] if cursor.description else []
            rows = cursor.fetchall()
            return (columns, rows), None, sql
        except Exception as e:
            return None, str(e), sql
        finally:
            conn.close()

    try:
        # Step 1: 生成 SQL（失败时二次强调"只输出一条 SELECT"，再生成一次）
        schema_prompt = _build_schema_prompt(df, table_name)
        messages = [
            {"role": "system", "content": _LARGE_SYSTEM},
            {"role": "user", "content": f"{schema_prompt}\n\n问题: {question}\nSQL:"},
        ]
        raw_sql = await call_deepseek(messages, temperature=0.1, max_tokens=_SQL_MAX_TOKENS)
        sql = _extract_sql(raw_sql)
        if not sql:
            messages = [
                {"role": "system", "content": _LARGE_SYSTEM},
                {"role": "user", "content": (
                    f"{schema_prompt}\n\n问题: {question}\nSQL:\n"
                    f"[你的上一轮回复没有包含可执行的 SQL：{raw_sql[:200]}]。\n"
                    f"请重试：只输出一条以 SELECT 开头、可被 SQLite 直接执行的 SQL 语句，"
                    f"基于单表 t 用子查询/CTE 逐步计算，不要输出任何解释文字。"
                )},
            ]
            raw_sql = await call_deepseek(messages, temperature=0.1, max_tokens=_SQL_MAX_TOKENS)
            sql = _extract_sql(raw_sql)
        if not sql:
            return {"answer": "", "route": "sql", "error": "LLM 未生成有效 SQL"}

        # Step 2: 执行 + 修复循环
        # 每次执行装 progress-handler 超时：临时库没有索引，相关子查询极易卡死。
        # 前两轮用快速预算（超时信息进 fix prompt 促使改写），最后一轮放宽预算兜底
        # （正确但慢的查询仍能拿到结果）。每轮先试确定性修复，再交 LLM：
        # 第 1 轮常规修正，第 2 轮分解重写（多步问题拆成 CTE 链）。
        result = None
        exec_error = None
        for fix_round in range(3):
            budget = (Config.SQL_TIMEOUT_EXECUTE_SECONDS if fix_round >= 2
                      else Config.SQL_TIMEOUT_SECONDS)
            result, exec_error, sql = exec_sql(sql, budget)
            if result is not None:
                break

            repaired, repair_note = _repair_sql(sql, df, exec_error)
            if repaired != sql:
                logger.debug("SQL 确定性修复[%s]，原错误: %s", repair_note, exec_error)
                result, exec_error, sql = exec_sql(repaired, budget)
                if result is not None:
                    break

            if fix_round >= 2:
                break

            if fix_round == 0:
                fix_prompt = (
                    f"{schema_prompt}\n\n问题: {question}\n"
                    f"你之前生成的 SQL 执行报错:\n{sql}\n\n错误信息: {exec_error}\n"
                    f"请修正 SQL。注意：列名加双引号；字符串值用单引号且值内单引号写成两个连续单引号；"
                    f"禁止中文全角引号；CTE/子查询内不能以外层别名（如 t.）引用列；"
                    f"若错误是执行超时，请消除相关子查询（先按分组聚合再 JOIN 回主表）并保持语义等价；"
                    f"若错误是 incomplete input（SQL 被截断），请重新输出完整 SQL。"
                    f"只输出修正后的 SQL。"
                )
            else:
                fix_prompt = (
                    f"{schema_prompt}\n\n问题: {question}\n"
                    f"此前生成的 SQL 多次执行失败:\n{sql}\n\n最后的错误信息: {exec_error}\n"
                    f"请换一种思路重写：把问题分解为多个简单步骤，写成 CTE 链 "
                    f"(WITH step1 AS (...), step2 AS (...), ...)，每个 CTE 只做一个聚合或筛选动作，"
                    f"最后的 SELECT 从最后一个 CTE 取答案。每个 CTE 只能引用 t 或更早定义的 CTE，"
                    f"禁止引用外层别名。只输出一条完整可执行的 SQL。"
                )
            raw_fix = await call_deepseek(
                [{"role": "system", "content": _LARGE_SYSTEM},
                 {"role": "user", "content": fix_prompt}],
                temperature=0.1, max_tokens=_SQL_MAX_TOKENS,
            )
            new_sql = _extract_sql(raw_fix)
            if new_sql:
                sql = new_sql
            # 修正未返回有效 SQL 时保留原 SQL，交给下一轮（分解/兜底执行）

        if result is None:
            return {"answer": "", "route": "sql", "error": f"SQL 执行失败: {exec_error}"}
        columns, rows = result
        if not columns:
            return {"answer": "", "route": "sql", "error": "SQL 无返回结果"}

        result_str = f"列: {columns}\n" + "\n".join(
            str(r) for r in mask_rows(columns, rows, limit=50))

        # Step 3: LLM 转最终答案
        messages = [
            {"role": "system", "content": _ANSWER_SYSTEM},
            {"role": "user", "content": f"原始问题: {question}\n\n查询结果:\n{result_str}\n\n最终答案:"},
        ]
        answer = await call_deepseek(messages, temperature=0.1, max_tokens=256)
        return {
            "answer": answer.strip(),
            "route": "sql",
            "sql": sql,
            "result_rows": len(rows),
            "error": None,
        }
    except Exception as e:
        return {"answer": "", "route": "sql", "error": f"分析失败: {str(e)}"}
    finally:
        import os
        if os.path.exists(db_path):
            os.remove(db_path)


def _extract_sql(text: str) -> str:
    """从 LLM 输出提取 SQL（支持截断的代码块与 WITH 开头）"""
    text = text.strip()
    # 完整代码块
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.DOTALL)
    if m:
        return m.group(1).strip().rstrip(";")
    # 截断的代码块（结尾 ``` 被 max_tokens 截掉）→ 取围栏后全部内容
    m = re.search(r"```(?:sql)?\s*(.+)$", text, re.DOTALL)
    if m:
        return m.group(1).strip().rstrip(";")
    # 直接以 SELECT / WITH 开头
    if re.match(r"(?is)^\s*(SELECT|WITH|VALUES)\b", text):
        return text.rstrip(";")
    return ""


# ─── 统计推断类：pandas 代码路线 ───────────────────────────────

_STATS_RE = re.compile(r"相关系数|相关性|皮尔逊|pearson|spearman|斯皮尔曼|协方差")

_STATS_SYSTEM = """你是一个数据分析专家。给你一个 pandas DataFrame 变量 df 和一个问题，写一段 Python 代码算出答案。
规则：
1. 只输出 Python 代码，不要 markdown 围栏、不要解释、不要 print
2. 只能使用已提供的 df、pd、np 三个变量；禁止 import、读写文件、网络请求、input
3. 最终答案必须赋值给变量 result（字符串或数值；多个对象拼接成一个字符串）
4. 引用列一律 df["列名"]；数值列先 pd.to_numeric(df["列名"], errors="coerce") 清洗
5. 相关系数用 df["x"].corr(df["y"])；分组相关用 df.groupby("g").apply(lambda g: g["x"].corr(g["y"]))
6. 逐年增长率等时序计算可用 pct_change()；注意除零与 NaN，必要时 dropna()/过滤
7. 代码执行不能超过几十行，直接给出计算 result 的最短路径"""


def _extract_code(text: str) -> str:
    """从 LLM 输出提取 Python 代码（支持截断的代码块）"""
    text = text.strip()
    m = re.search(r"```(?:python)?\s*(.*?)```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    m = re.search(r"```(?:python)?\s*(.+)$", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    if re.match(r"^\s*(df|pd|np|result|#)", text):
        return text
    return ""


async def _answer_stats_pandas(question: str, df: pd.DataFrame) -> dict:
    """统计推断类问题（相关系数/协方差等 SQLite 无内置函数）→ LLM 写 pandas 代码本地执行"""
    # 与 SQL 路线同口径：能转数值的列先转数值，降低代码出错面
    dfn = df.copy()
    for c in dfn.columns:
        dfn[c] = _try_numeric(dfn[c])

    cols_desc = "\n".join(
        f'  {c} ({"数值" if pd.api.types.is_numeric_dtype(dfn[c]) else "文本"})'
        for c in dfn.columns)
    messages = [
        {"role": "system", "content": _STATS_SYSTEM},
        {"role": "user", "content": f"df 的列:\n{cols_desc}\n\n问题: {question}\n代码:"},
    ]
    raw = await call_deepseek(messages, temperature=0.1, max_tokens=1536)
    code = _extract_code(raw)
    if not code:
        return {"answer": "", "route": "stats", "error": "LLM 未生成分析代码"}

    ns = {"df": dfn, "pd": pd, "np": np, "result": None}
    try:
        exec(code, ns)  # noqa: S102 - 仅执行自家 LLM 针对本地题目生成的分析代码
    except Exception as e:
        return {"answer": "", "route": "stats", "error": f"分析代码执行失败: {e}", "code": code}
    result = ns.get("result")
    if result is None:
        return {"answer": "", "route": "stats", "error": "分析代码未产出 result 变量", "code": code}

    result_str = result.to_string() if isinstance(result, (pd.DataFrame, pd.Series)) else str(result)
    if len(result_str) > 3000:
        result_str = result_str[:3000] + "\n...(截断)"

    # 与 SQL 路线一致：LLM 把分析结果转成贴合问题的最终答案
    messages = [
        {"role": "system", "content": _ANSWER_SYSTEM},
        {"role": "user", "content": f"原始问题: {question}\n\n分析结果:\n{result_str}\n\n最终答案:"},
    ]
    answer = await call_deepseek(messages, temperature=0.1, max_tokens=256)
    return {"answer": answer.strip(), "route": "stats", "error": None, "code": code}


# ─── 表格定位类问题：确定性解析（列名查找 / 按内容定位单元格取邻格） ──

_NEIGHBOR_MAP = [
    (re.compile(r"右边|右侧|右方|右面"), (0, 1)),
    (re.compile(r"左边|左侧|左方|左面"), (0, -1)),
    (re.compile(r"下面|下方|正下方|下边"), (1, 0)),
    (re.compile(r"上面|上方|正上方|上边"), (-1, 0)),
]
_COL_LOOKUP_RE = re.compile(
    r"哪一列[^“”\"']*[“\"']([^”\"']+)[”\"']"      # 哪一列名为"object"
    r"|名为\s*[“\"']([^”\"']+)[”\"']\s*的列"        # 名为"0"的列
)
_CELL_TARGET_RE = re.compile(
    r"内容为\s*[“\"']([^”\"']+)[”\"']"              # 内容为"yes"的单元格
    r"|[“\"']([^”\"']+)[”\"']\s*(?:所在)?单元格"     # "mogelijk"单元格
)


def _locate_answer(df: pd.DataFrame, question: str) -> str | None:
    """
    表格定位类问题的确定性解答（列名查找 / 按内容定位单元格并取邻格）。

    动机：全量测评里 table_query 有 20 题是纯定位题
    （如"内容为 X 的单元格右边的单元格是什么"、"哪一列名为 Y"），
    模型一律答"无法确定"——其实遍历表格字符串即可精确回答，零成本零幻觉。
    """
    if df.empty:
        return None
    q = question or ""

    # 1) 列名查找：答案就是匹配到的表头
    m = _COL_LOOKUP_RE.search(q)
    if m:
        name = next((g for g in m.groups() if g), "").strip()
        if name:
            for col in df.columns:
                if str(col).strip().lower() == name.lower():
                    return str(col).strip()

    # 2) 单元格导航：定位目标值所在格 → 取指定方向的邻格
    nav = next(((rgx, d) for rgx, d in _NEIGHBOR_MAP if rgx.search(q)), None)
    if not nav:
        return None
    _, (dr, dc) = nav
    m2 = _CELL_TARGET_RE.search(q)
    if not m2:
        return None
    target = next((g for g in m2.groups() if g), "").strip().lower()
    if not target:
        return None

    n_rows, n_cols = len(df), len(df.columns)
    for r in range(n_rows):
        for c in range(n_cols):
            if str(df.iat[r, c]).strip().lower() != target:
                continue
            nr, nc = r + dr, c + dc
            if 0 <= nr < n_rows and 0 <= nc < n_cols:
                return str(df.iat[nr, nc]).strip()
            # 目标在第一行、取"上面"→ 表头就是它的上方单元格
            if nr < 0 and 0 <= nc < n_cols and r == 0:
                return str(df.columns[nc]).strip()
            return None
    return None


# ─── 预测/趋势类问题：确定性趋势外推（复用 core.modeling） ──────

_FORECAST_RE = re.compile(r"预测|预计|预期|趋势|走势|未来|下一个|下一届|下一年|下一期|接下来|展望")
_CN_NUM = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5,
           "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _is_forecast_question(question: str) -> bool:
    return bool(_FORECAST_RE.search(question or ""))


def _forecast_periods(question: str) -> int:
    """从问题里取外推期数（"未来5年"→5、"接下来5集"→5、"下一个"→1），默认 3"""
    m = re.search(
        r"(?:未来|接下来|后续|之后|下)\s*(\d+|[一二两三四五六七八九十]+)\s*"
        r"(?:年|期|集|个|届|季度|月|轮|张|次)?",
        question or "",
    )
    if m:
        t = m.group(1)
        if t.isdigit():
            return max(1, min(int(t), 20))
        if t in _CN_NUM:
            return _CN_NUM[t]
    if re.search(r"下一个|下一届|下一年|下一期|下个", question or ""):
        return 1
    return 3


_TIME_COL_RE = re.compile(r"year|date|period|time|season|episode|election|年|期", re.I)


def _looks_like_time_axis(col: str, vals: list[float]) -> bool:
    """判断某列是不是时间轴（年份/期号），外推时应该拿它当 x 轴而不是当指标"""
    if _TIME_COL_RE.search(str(col)):
        return True
    if len(vals) >= 3 and all(abs(v - round(v)) < 1e-9 for v in vals):
        increasing = all(b >= a for a, b in zip(vals, vals[1:]))
        if increasing and 1900 <= vals[0] <= 2100:
            return True
        if increasing and abs(vals[-1] - vals[0] - (len(vals) - 1)) < 1e-6:
            return True
    return False


def _numeric_series(df: pd.DataFrame, min_points: int = 4):
    """
    挑出可做趋势外推的数值列 → [(列名, [数值])]

    要求：点数足够、列基本填满、**排除时间轴列**（否则会把"year 上升"这种
    无意义结果写进答案）。
    """
    out = []
    for col in df.columns:
        cleaned = df[col].astype(str).str.replace(r"[,$%\s]", "", regex=True)
        vals = pd.to_numeric(cleaned, errors="coerce")
        vlist = [float(v) for v in vals.dropna().tolist()]
        if len(vlist) < min_points or len(vlist) < 0.6 * len(df):
            continue
        if _looks_like_time_axis(str(col), vlist):
            continue
        out.append((str(col), vlist))
    return out


def _table_last_year(df: pd.DataFrame) -> int | None:
    """取表格第一列最后一行里的年份（用于把"预测2015年"换算成外推期数）"""
    try:
        m = re.search(r"(19|20)\d{2}", str(df.iloc[-1, 0]))
        return int(m.group(0)) if m else None
    except Exception:
        return None


def _forecast_periods(question: str, df: pd.DataFrame | None = None) -> tuple[int, str]:
    """
    确定外推期数与依据说明。

    优先按问题给出的目标年份换算：问题问 2015 年、表止于 2008 年 → 外推 7 期
    （比固定 3 期准得多，全量测评里 17 道预测题多数都点明了目标年份）。
    """
    years = [int(y) for y in re.findall(r"(?:19|20)\d{2}", question or "")]
    if df is not None and years:
        last = _table_last_year(df)
        ahead = [y for y in years if last is not None and y > last]
        if ahead:
            target = min(ahead)
            return max(1, min(target - last, 30)), f"至 {target} 年"
    m = re.search(
        r"(?:未来|接下来|后续|之后|下)\s*(\d+|[一二两三四五六七八九十]+)\s*"
        r"(?:年|期|集|个|届|季度|月|轮|张|次)?",
        question or "",
    )
    if m:
        t = m.group(1)
        if t.isdigit():
            return max(1, min(int(t), 30)), f"{int(t)} 期"
        if t in _CN_NUM:
            return _CN_NUM[t], f"{_CN_NUM[t]} 期"
    if re.search(r"下一个|下一届|下一年|下一期|下个", question or ""):
        return 1, "下一期"
    return 3, "3 期"


def _forecast_answer(df: pd.DataFrame, question: str) -> str | None:
    """
    对表内数值列做线性趋势外推，返回"方向 + 预测值 + 依据"。

    动机：全量测评发现 43 道"无法确定"里有 17 道（40%）是"预测未来X期"类问题，
    模型一律答"缺少预测模型"——而项目本来就有趋势外推能力（core.modeling，
    结构化路径在用），只是表格问答这条链路没接上。
    """
    series = _numeric_series(df)
    if not series:
        return None
    from core.modeling import trend_forecast

    periods, note = _forecast_periods(question, df)
    try:
        first, last = str(df.iloc[0, 0])[:12], str(df.iloc[-1, 0])[:12]
        span = f"{first}→{last}"
    except Exception:
        span = ""

    parts = []
    for col, vals in series[:4]:
        fc = trend_forecast(vals, periods=periods)
        if not fc.get("forecast"):
            continue
        v = fc["forecast"][-1]
        shown = f"{v:,.0f}" if all(abs(x - round(x)) < 1e-9 for x in vals) else f"{v:,.2f}"
        direction = "上升" if fc["slope"] > 0 else ("下降" if fc["slope"] < 0 else "基本持平")
        parts.append(f"{col} {direction}，外推约 {shown}")
    if not parts:
        return None
    basis = f"（按 {span} 的历史数据线性趋势外推{note}）" if span else f"（线性趋势外推{note}）"
    return "；".join(parts) + basis


# ─── 主入口 ───────────────────────────────────────────────────

async def answer_question(task: str, qid: str, question: str) -> dict:
    """
    回答非结构化数据问题

    Args:
        task: table_query / multi_step / domain_ops
        qid: 题目 ID
        question: 问题文本

    Returns: {"answer", "route", "sql", "error"}
    """
    table_text = get_table_text(task, qid)
    if not table_text:
        return {"answer": "", "route": "", "error": f"未找到题目 {qid} 的表格数据"}

    # 表格定位类（列名查找 / 按内容取邻格）→ 确定性解析，零成本零幻觉
    try:
        df_locate = parse_table(table_text)
        if not df_locate.empty:
            located = _locate_answer(df_locate, question)
            if located:
                return {"answer": located, "route": "locate", "error": None}
    except Exception as e:  # noqa: BLE001 - 定位失败退回常规路径
        logger.debug("单元格定位失败，回退常规路径: %s", e)

    # 预测/趋势类 → 先试确定性趋势外推（复用 modeling，避免"缺少预测模型"式放弃）
    if _is_forecast_question(question):
        try:
            df = parse_table(table_text)
            if not df.empty:
                forecast = _forecast_answer(df, question)
                if forecast:
                    return {"answer": forecast, "route": "forecast", "error": None}
        except Exception as e:  # noqa: BLE001 - 外推失败退回常规路径
            logger.debug("趋势外推失败，回退常规路径: %s", e)

    # 小表 → 直接推理
    if len(table_text) < LARGE_TABLE_THRESHOLD:
        return await _answer_small(question, table_text)

    # 大表 → 统计推断类（相关系数等无 SQL 内置函数）优先走 pandas 代码路线，失败回退 SQL
    if _STATS_RE.search(question or ""):
        try:
            df_stats = parse_table(table_text)
            if not df_stats.empty:
                stats = await _answer_stats_pandas(question, df_stats)
                if stats.get("answer"):
                    return stats
                logger.debug("stats 路线未产出答案，回退 SQL 路线: %s", stats.get("error"))
        except Exception as e:  # noqa: BLE001 - 统计路线失败退回 SQL 路线
            logger.debug("stats 路线异常，回退 SQL 路线: %s", e)

    # 大表 → SQL 路线（彻底失败时用 pandas 代码路线兜底）
    stats_tried = _STATS_RE.search(question or "") is not None
    try:
        df = parse_table(table_text)
        if df.empty:
            return {"answer": "", "route": "sql", "error": "表格解析失败"}
        res = await _answer_large(question, df)
    except Exception as e:
        return {"answer": "", "route": "sql", "error": f"表格解析失败: {str(e)}"}

    if not res.get("answer") and not stats_tried:
        # SQL 生成/执行反复失败（如宽表透视、连续N期增长率等 SQL 难表达的题）→ pandas 代码兜底
        try:
            fallback = await _answer_stats_pandas(question, df)
            if fallback.get("answer"):
                return fallback
            logger.debug("pandas 兜底未产出答案: %s", fallback.get("error"))
        except Exception as e:  # noqa: BLE001 - 兜底也失败则返回 SQL 路线的原始结果
            logger.debug("pandas 兜底异常: %s", e)
    return res
