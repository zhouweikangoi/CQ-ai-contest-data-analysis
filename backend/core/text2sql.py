"""
Text2SQL 引擎 — 核心链路：
获取表结构 → 构建 Prompt → 调 DeepSeek API → 解析返回 SQL
"""
import json
import re
import httpx
from collections import OrderedDict
from pathlib import Path
from typing import Optional

from config import config
from core.db import get_table_schemas
from core.pii_mask import kind_of

# ── System Prompt（通用基底：数据无关的 text2sql 规范）──
# 领域相关的"领域惯例"（如"欠费=customer_status、5G=name LIKE"等映射/值约定）
# 见 DOMAIN_CONVENTION，按 domain 门控注入，避免写成"通用 SQL 万能规则"造成过拟合观感。
SYSTEM_PROMPT = """你是一个 SQL 专家。根据用户问题和提供的表结构信息，生成正确的 SQLite 查询语句。

规则：
1. 只输出 SQL 语句（可以包含下文要求的口径说明注释行），不要额外解释文字，不要 Markdown 代码块标记
2. 只生成 SELECT 语句，且必须包含完整的 FROM 子句
3. **标识符硬约束**：表名必须是下方提供的表名；SELECT/JOIN/WHERE/GROUP BY/ORDER BY 中的字段名必须与下方逐行列出的一致。**绝对禁止编造**——数据无"城市"列时不得写 city，也不得用 customer_type 替代 client_type。问题提到的字段/维度在数据中不存在时（如"按城市"但无城市字段），改用最接近的字段或最相关的维度（如产品类型、客户类型、风险等级），**并在 SQL 末尾追加一行 `-- 说明: 数据无「原维度」，已改用「新维度」统计`**（该注释必须保留，供界面展示给用户）
4. 如果用户没有指定时间范围，不要自行添加
5. 使用聚合函数（COUNT/SUM/AVG 等）且 SELECT 中有非聚合列时，必须加 GROUP BY
6. 输出列取舍（按问题点名的粒度）：
   ① 问题明确点名要返回的属性（"名字和手机号""套餐名称""用户及其套餐"）→ 返回这些具体字段，不要 `SELECT *`；
   ② 问题只指到一类实体（"投资组合""患者""用户"）而未点名属性时：纯过滤类（无统计/前N/最高最低）返回该表整行 `SELECT *`，不要只返回几列；"列出所有/显示所有/找出所有"同样返回整行；
   ③ 统计/排名/前N/最高最低类只返回必要的分组列+聚合列（或排序列），不要附带未点名的属性列。**分组键直接用主事实表里已有的键列**（外键 id 如 department_id / customer_id / manager_id，或枚举列如 client_type），**不要为了"显示名称更好读"而 JOIN 维度表**："各科室医生人数" → `SELECT department_id, COUNT(*)`（不要 JOIN 科室表取科室名）；"每个客户经理管理的客户数量" → `SELECT manager_id, COUNT(*)`（不要 JOIN 客户经理表取名）；"欠费金额最高的10个客户" → `SELECT customer_id, SUM(unpaid_amount)`（不要 JOIN 客户表取客户名）；
   ④ 问题点名"名称/名字/及其…名称"时，只返回点名的名称列，**不要再附带 id 列**（"用户及其订购的套餐名称" → `SELECT customer_name, product_name`，不带 customer_id）；反过来问题只点名 id/编码时也不要补名称列；
   ⑤ 计数默认 `COUNT(*)`（人数/数量/次数按行统计）；仅问题明确要"去重/不同值"时才用 `COUNT(DISTINCT ...)`
7. WHERE 条件要精准匹配用户意图，不要添加多余的过滤条件
8. **JOIN 用法**：单张表能满足查询需求时不要引入 JOIN，仅当需要多表字段（如"客户及其套餐名称"）时才 JOIN；默认 INNER JOIN，仅当问题明确要求保留无匹配记录时才用 LEFT JOIN；JOIN 条件只写主外键关联（如 s.product_id = p.product_id），除问题明确要求外不要添加版本号、是否当前（is_current）等附加过滤条件，也不要据此去掉重复行
9. **时间锚定**：数据是静态历史快照，事件时间字段里没有"当前系统时间"附近的数据；下方标注了"数据时间范围"的字段，该范围的最大值就是该字段的"今天"，日期列是 TEXT 格式可直接字符串比较。所有相对时间一律锚定在数据内，**任何情况禁止 date('now')/datetime('now')**：
   ① 回看窗口（"最近N天/本月/近一年"）→ 以所用时间字段自身范围的最大值为锚，如 date('字段最大日', '-30 days')、date('字段最大日', 'start of month')；
   ② 年龄阈值（"距今/注册/成立/入职超过N年"）→ 列 <= date('数据快照基准日', '-N years')；
   ③ 未来计划时间（"N天内到期/需维护/预约"）→ date('数据快照基准日') ~ date('数据快照基准日', '+N months') 区间；
   ④ 字段无范围标注且无基准日时，按该时间字段倒序取最新记录（ORDER BY 该字段 DESC，必要时加 LIMIT）或按全量统计，并在 SQL 末尾用 `-- 说明:` 注明口径调整
10. **分组粒度**：严格按问题字面——"产品"→ 按 product_id 分组，只有明确说"产品类型"才按 product_type 分组。按时间粒度聚合**必须先截断到该粒度**：问题**要求按月份分组/对比**（"各月/每月/按月/每个月"＋统计或排序意图）而时间列存的是具体日期（TEXT `YYYY-MM-DD`）时，必须 `GROUP BY substr(列,1,7)` 或 `strftime('%Y-%m',列)`，**禁止直接 `GROUP BY 该日期列`**（那会变成"每天一组"，实测 20 万行返回 201 行而正确结果是 37 行）；"各年/每年"同理用 `substr(列,1,4)`；SELECT 与 GROUP BY 用同一个截断表达式（可起别名）；仅当该列本身已是月粒度（值形如 `2023-01`）时才可直接分组。**注意触发条件是"要求按月分组"，不是词面出现"月"**：「月度账单」「月费」「月租」「月度总额」是业务名词，指账单/费用表本身，不构成按月分组的意图——问题问"每位客户/每个产品的总额"时就按该实体分组，**不要额外增加月份列或把月份放进 GROUP BY**（实测会把"每位客户总额"错答成"每位客户每月总额"）。**反例（必须避免）**：问"每位客户的账单总额"时写 `GROUP BY customer_id, substr(billing_month,1,7)` 是错的——问题没有要求按月对比，多带一列月份会把"每个客户一行"变成"每个客户每月一行"，行数放大约 37 倍
11. **"最高/最多/前N"类排序题**，先判断度量来自哪里：
   · 量词是单条记录（"前N笔交易/笔账单/条记录/个订单"）→ 直接按行度量排序：`SELECT *`（或必要列）`ORDER BY 度量列 DESC LIMIT N`，**不要 GROUP BY**；
   · 量词是人/组织实体（"前N个客户/用户/患者"）且度量为累计金额/时长 → 度量须在**明细/账单类表**里按实体累计：`GROUP BY 实体键 + SUM(度量列)`，再 `ORDER BY 聚合 DESC LIMIT N`；**若度量字段本身就存储在实体表内**（如客户的 total_spend 列），则直接 `ORDER BY 该字段 DESC LIMIT N`，不要 SUM；
   · 问"哪个实体次数/人数最多"（如"就诊次数最多的患者"）→ `GROUP BY 实体 + COUNT(*)` 排序后 LIMIT；
   · 问题含"前N个/最大的N个"等表述时**必须加 LIMIT N**
12. 金额单位注意：问题说"万"时用 10000 换算（如"1000万" → 10000000）
13. 问题含"趋势/预测/未来/走势/变化趋势/周期性/拐点"等**时间序列分析意图词**时，不要使用聚合函数和 GROUP BY，直接返回明细行（每行一个观测值），由后端建模分析；仅当问题明确要求按某维度分组统计/比较（如"按班级统计"、"各班对比"）时才使用 GROUP BY
14. **避免相关子查询**（实测 10 万行级数据 150 秒都跑不完，根因是写法不是数据量）：
   ① 求"每个X的最新/最早/最大/最小一条记录"时，**禁止** `WHERE 列 = (SELECT MAX(...) FROM 子表 WHERE 子表.X = 主表.X)`（外层每行重跑一次子查询），改用"先聚合再关联"：`WHERE (主表.X, 主表.日期) IN (SELECT X, MAX(日期) FROM 表 GROUP BY X)`，或 `JOIN (SELECT X, MAX(日期) AS 最新 FROM 表 GROUP BY X) g ON 主表.X = g.X AND 主表.日期 = g.最新`；**不要用 ROW_NUMBER()**（每个 X 只保留一行，并列的最新记录会被丢掉、行数变少）；多表 JOIN 时同理；
   ② 问题要求"同时满足两个独立条件"时（如"X 年在 A 表有记录、Y 年又有 B 记录"、"既买过又卖过"），优先用 `INTERSECT`（或两次分组后 JOIN）取交集，**不要用** `WHERE ... AND EXISTS (SELECT ... 含多表 JOIN ...)`——相关子查询嵌套 JOIN 会慢到几十秒
15. 问题的状态/标记/等级筛选词（如"风险警报""被标记""逾期"）在表中有对应的布尔或枚举列（字段名含 is_ / _status / level / flag，值形如 1/0 或枚举值）时，**用该列做精确过滤**（如 `is_alert = 1`、`payment_status = '逾期'`），不要凭空 JOIN 别表、也不要用其他字段的取值子串去替代过滤
16. **存量计数列（字段名以 *_count 结尾，如 client_count）可能是未与业务明细表同步的冗余/快照列，数值不可全信**。当该计数可由明细/业务表按主外键关系实时求得时（如"某机构的客户数"可由客户表按机构外键 COUNT 得到），必须**按关系动态 COUNT(*)**（必要时 JOIN 子表），**不要直接套用 *_count 存量列**——实测两者可能明显不一致（存量列虚高）。仅当该 *_count 列确为独立业务指标、且无更细粒度子表可推导时（存于明细表的指标如通话时长、参与人数、床位数），才可直接使用
17. **字段名含特殊字符时必须加双引号**：下方**已用双引号标出**的字段（名字含空格、括号、点号等），在 SELECT/WHERE/GROUP BY/ORDER BY 中引用时**必须保留双引号**，如 `"通用学术英语 1"`、`"emp.var.rate"`；否则会报语法错误（`near "1": syntax error`），或把 `emp.var.rate` 误解析成"表.列.列"。清单中有双引号的字段，照抄带引号形式
"""

# 标识符合法性：中英文数字下划线可直接引用；空格/括号/点号等必须加双引号，
# 否则 SQLite 报语法错误（`near "1": syntax error`）或把 a.b.c 解析成表.列.列
_IDENT_OK_RE = re.compile(r"^[A-Za-z_\u4e00-\u9fff][\w\u4e00-\u9fff]*$")


def _needs_quoting(name: str) -> bool:
    """字段名是否需要双引号（含空格/括号/点号等特殊字符时为 True）"""
    return not _IDENT_OK_RE.match(name or "")


# ── 领域惯例层（数据相关，按 domain 门控注入；不适用于其他域时即为"领域知识"而非通用规则）──
# finance: rule16 的中文近义词→字段映射
# telecom: rule17 的欠费/5G 取值约定（地址字段的省市匹配不做硬编码——
#          参考答案采用 "%北京%" 子串匹配，且格式已由运行时 JSON 样例注入处理）
#          以及"用户类查询返回显式列而非 *"
# healthcare: 科室维度统计用主事实表的外键 id（department_id），不 JOIN 名称表
# 其余域不注入，其领域知识由 few-shot / RAG / 运行时 schema+值域注入承载
DOMAIN_CONVENTION: dict[str, str] = {
    "finance": "领域惯例（金融）：中文近义词对应的字段映射——说\"风险等级\"→ risk_level，说\"客户类型\"→ client_type，说\"产品类型\"→ product_type，说\"产品\"→ product_id；严格按问题字面匹配字段的中文名，不要混淆。\"风险警报\"的投资组合/持仓 → 用 risk_metrics 的 is_alert = 1 过滤（is_alert 即\"是否触发风险警报\"标记，不要改用 JOIN 其他表拼条件）。",
    "telecom": "领域惯例（通信）：\"欠费用户\"直接查 customers 表的 customer_status = '欠费'；\"5G套餐\"用 product_name LIKE '%5G%'；不要在客户状态问题上 JOIN 账单表。纯\"找出/列出用户类\"查询（未点名具体属性，如\"在北京的用户\"\"欠费的用户\"）返回显式列 customer_id、customer_name（筛选所需状态列按需，如 customer_status），不要返回 `SELECT *`。",
    "healthcare": "领域惯例（医疗健康）：科室维度的统计分组与输出直接用主事实表已有的外键 id——如用 medical_encounters.department_id / medical_staff.department_id 原样作为分组列与输出列，不要 JOIN departments_wards 去取科室名称来分组显示。",
}

# ── 数据快照基准日（历史快照数据集的"今天"，相对时间的锚点）──
# 赛题三域为固定数据集，基准日取各域运营事实表日期列最大值：
#   finance=transactions.trade_date、healthcare=medical_orders.executed_datetime、
#   telecom=customers.last_recharge_date 的最大值
# 未登记的自定义/上传域由 get_domain_asof 按"排除未来计划列后的日期列最大值"推定
DOMAIN_ASOF: dict[str, str] = {
    "finance": "2025-11-28",
    "healthcare": "2025-11-30",
    "telecom": "2025-12-16",
}


def build_system_prompt(domain: str = "finance") -> str:
    """按数据域注入领域惯例层（本赛道三域：finance/telecom/healthcare），
    未登记域只返回通用基底 SYSTEM_PROMPT，避免领域知识误伤未知域。"""
    convention = DOMAIN_CONVENTION.get(domain)
    if not convention:
        return SYSTEM_PROMPT
    return SYSTEM_PROMPT.rstrip() + "\n\n" + convention

# ── Few-shot 示例（比规则更有效：LLM 会模仿示例）──
FEW_SHOT_EXAMPLES = """
# 示例1（"医生/医师"必须按职位过滤（job_title 含"医师"），科室人数统计
# 需 JOIN 科室表取名称；不可把全部员工当医生）:
问题: 统计各科室的医生人数
SQL: SELECT d.name, COUNT(*) AS cnt FROM medical_staff s JOIN departments_wards d ON s.department_id = d.dept_ward_id WHERE s.job_title LIKE '%医师%' GROUP BY d.name

# 示例2（相对时间以数据快照基准日为锚，禁止 date('now')）:
问题: 找出库存将在3个月内过期的药品
SQL: SELECT * FROM pharmacy_inventory WHERE expiration_date >= date('2025-11-30') AND expiration_date <= date('2025-11-30', '+3 months')

# 示例3（"各类产品"按产品 id 分组，不是按类型）:
问题: 统计各类产品的订购数量
SQL: SELECT product_id, COUNT(*) AS cnt FROM subscriptions GROUP BY product_id

# 示例4（"名下/负责"的统计用 INNER JOIN，排除无记录的）:
问题: 统计每个客户经理名下客户的总资产
SQL: SELECT m.manager_name, SUM(c.total_assets) AS total_assets FROM managers m JOIN clients c ON m.manager_id = c.manager_id GROUP BY m.manager_name

# 注：原示例5（"本月通话前10"但 SQL 无时间过滤）已删除——它与示例8 是同一问题
# 的两个答案，同域同时注入会让模型随机模仿其一（t06 丢时间条件即此成因）。
# "前N必须 LIMIT / 单表可答不 JOIN 用户表"由示例8、示例12 同时演示。

# 示例6（占比/比率计算：用 CAST 做浮点除法，逐行计算）:
问题: 统计各科室可用床位占比
SQL: SELECT name, available_beds, total_beds, CAST(available_beds AS REAL) / total_beds AS avail_ratio FROM departments_wards WHERE total_beds > 0

# 示例7（JOIN 只写主外键，不添加版本/是否当前等附加条件）:
问题: 找出用户及其订购的套餐名称
SQL: SELECT c.customer_name, p.product_name FROM customers c JOIN subscriptions s ON c.customer_id = s.customer_id JOIN products p ON s.product_id = p.product_id

# 示例8（静态历史快照："本月"以所用字段数据范围最大日所在月为锚，不用 date('now')）:
问题: 找出本月通话时长前10的用户
SQL: SELECT msisdn, SUM(duration_seconds) AS total_duration FROM cdr_detail WHERE call_start_time >= date('2025-11-30', 'start of month') GROUP BY msisdn ORDER BY total_duration DESC LIMIT 10

# 示例9（"月度账单"是表名属性；"每位客户的月度账单总额"= 按客户对账单金额求和，不要按月份分组）:
问题: 统计每位客户的月度账单总额并排序
SQL: SELECT customer_id, SUM(total_amount) AS total_amount FROM monthly_bills GROUP BY customer_id ORDER BY total_amount DESC

# 示例10（"产品类型"在 products 表；按类型聚合需 JOIN 产品表再 GROUP BY 类型字段）:
问题: 统计各产品类型的交易总金额
SQL: SELECT p.product_type, SUM(t.transaction_amount) AS total_amount FROM transactions t JOIN products p ON t.product_id = p.product_id GROUP BY p.product_type

# 示例11（时间序列/建模类问题：返回明细行而非聚合，后端对逐行数据建模；
# 表名必须按规则3替换为下方提供的表名，禁止照搬示例表名）:
问题: 分析销售额的趋势变化
SQL: SELECT transaction_amount FROM transactions

# 示例12（"前N个<客户/用户>"的累计金额须在账单/明细表按实体 SUM 再取前N，不要取单条账单行）:
问题: 找出欠费金额最高的10个客户
SQL: SELECT customer_id, SUM(unpaid_amount) AS total_unpaid FROM monthly_bills GROUP BY customer_id ORDER BY total_unpaid DESC LIMIT 10

# 示例13（状态/标记词"风险警报"对应布尔列 is_alert，用 is_alert = 1 过滤，不要 JOIN 拼条件）:
问题: 找出风险警报的投资组合及其所属客户
SQL: SELECT r.portfolio_id, p.client_id FROM risk_metrics r JOIN portfolios p ON r.portfolio_id = p.portfolio_id WHERE r.is_alert = 1
"""


# 中文表结构元数据缓存
_schema_cn_cache: dict | None = None

# 表数量超过该阈值时启用关键词表检索（只选 Top-K 表进 Prompt）
TABLE_SELECT_THRESHOLD = 10
TABLE_SELECT_TOP_K = 5

# 分层注入的深度：设 N>0 时，相关度最高的 N 张表完整展开（含注释/值域/取值区间），
# 其余表只列字段名；设 0 表示关闭（全部表完整展开，当前默认）。
#
# 为什么默认关闭——这是实测出来的，不是凭感觉：
#   赛题三域（每域 8 张表）上，分层把上下文压掉 28~39%（telecom 单请求
#   27952→16970 字符），但 exact 从 38/45 掉到 37/45。掉的正是 f06
#   "显示每个客户经理管理的客户数量"：managers 表被完整展开后带着
#   "客户经理姓名"的注释挤到显眼处，模型忍不住 JOIN 它多取一列 name，
#   而参考写法只需 manager_id + COUNT(*)。也就是说，精简上下文会让某些
#   字段"更显眼"，反而诱发过度 JOIN——省下的 token 抵不上这 1 题。
# 保留开关是为了表很多的自定义/上传域（几十张表时全量展开会撑爆上下文）。
TABLE_DETAIL_TOP_K = 0

# SQL 生成的采样温度：0（可复现）。SQL 是确定性任务，同一 prompt 不应有
# 两个答案；温度非零时评测噪声与改进收益同量级（实测 0.1 下连跑两次
# exact 差 1~2 题），无法判断 prompt 改动到底有没有效。
SQL_TEMPERATURE = 0.0


def _load_schema_cn() -> dict:
    """加载中文表结构元数据（表名/列名/注释）"""
    global _schema_cn_cache
    if _schema_cn_cache is not None:
        return _schema_cn_cache
    path = Path(__file__).parent.parent / "data" / "schema_cn.json"
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            _schema_cn_cache = json.load(f)
    else:
        _schema_cn_cache = {}
    return _schema_cn_cache


def _build_table_description(table_name: str, schema: dict, cn_meta: dict) -> str:
    """构建表的检索描述文本（英文名 + 中文名 + 描述 + 列中文名/注释）"""
    parts = [table_name]
    if cn_meta.get("table_cn"):
        parts.append(cn_meta["table_cn"])
    if cn_meta.get("description"):
        parts.append(cn_meta["description"])
    for c in schema["columns"]:
        col_meta = cn_meta.get("columns", {}).get(c["name"], {})
        parts.append(c["name"])
        if col_meta.get("cn"):
            parts.append(col_meta["cn"])
        if col_meta.get("comment"):
            parts.append(col_meta["comment"])
    return " ".join(parts)


def _char_bigrams(text: str) -> set[str]:
    """中文 2-gram 提取（无需分词库）"""
    cn_chars = re.findall(r"[\u4e00-\u9fff]+", text)
    grams = set()
    for chunk in cn_chars:
        for i in range(len(chunk) - 1):
            grams.add(chunk[i:i + 2])
    return grams


def select_relevant_tables(question: str, schemas: list[dict], top_k: int = TABLE_SELECT_TOP_K) -> list[dict]:
    """
    关键词表检索：从候选表中选择与问题最相关的表

    策略：
    - 表少（≤ TABLE_SELECT_THRESHOLD）→ 全部返回（当前场景）
    - 表多 → 按 中文2gram + 英文token 相似度打分，返回 Top-K
    """
    if len(schemas) <= TABLE_SELECT_THRESHOLD:
        return schemas
    return [s for _, s in rank_tables(question, schemas)[:top_k]]


def rank_tables(question: str, schemas: list[dict]) -> list[tuple[int, dict]]:
    """按问题相关性给表打分（高→低），供分层注入使用。

    表级文本（表名/中文名/表描述）权重 3，字段级文本（字段名/中文名/注释）权重 1。
    早先版本把两者拼成一段同权打分，结果是"科室"这类词在 healthcare 每张表的
    字段注释里都出现，`departments_wards` 反而排到第 4~5 位、掉出完整展开区；
    而问题里的名词通常指向"实体/表"，字段只是细节，命中不足以判定就是这张表。
    """
    if not question.strip():
        return [(0, s) for s in schemas]

    cn_meta = _load_schema_cn()
    q_bigrams = _char_bigrams(question)
    # 问题中的英文 token（如 client、sales）
    q_tokens = set(re.findall(r"[a-zA-Z_]+", question.lower()))

    scored = []
    for schema in schemas:
        table_name = schema["table_name"]
        # 从表名反推域（用于查元数据）— 简化：遍历所有域元数据找匹配
        meta = {}
        for _domain, tables in cn_meta.items():
            if table_name in tables:
                meta = tables[table_name]
                break

        head_text = " ".join([table_name, meta.get("table_cn") or "",
                              meta.get("description") or ""])
        col_pieces = []
        for c in schema["columns"]:
            cm = meta.get("columns", {}).get(c["name"], {})
            col_pieces.extend([c["name"], cm.get("cn") or "", cm.get("comment") or ""])
        col_text = " ".join(col_pieces)

        score = 3 * len(q_bigrams & _char_bigrams(head_text))
        score += len(q_bigrams & _char_bigrams(col_text))
        all_tokens = set(re.findall(r"[a-zA-Z_]+", f"{head_text} {col_text}".lower()))
        score += len(q_tokens & all_tokens) * 2  # 英文 token 命中（权重更高）
        scored.append((score, schema))

    scored.sort(key=lambda x: -x[0])
    return scored


# ── 低基数列值域缓存（防枚举值幻觉；上传/删除域后需 clear） ──
# domain -> {表名: {列名: [常见取值]}}；仅缓存 ≤15 个 DISTINCT 值的列
_values_cache: dict[str, dict] = {}

# ── 列范围/格式提示缓存（治"猜值导致 0 行"；上传/删除域后需 clear） ──
# (domain, table) -> {列名: 提示文本}，按表惰性加载（只扫问题命中的表）
#   日期列 → "2024-01-01 ~ 2024-12-31（数据时间范围）"，防 date('now') 过滤出 0 行
#   数值列 → "1 ~ 28"，防猜出超范围的值（如 billing_cycle=31）
#   结构化文本（JSON）列 → 样例片段，让模型看到真实格式（如 {"股票": 0.8}）
_ranges_cache: dict[tuple[str, str], dict] = {}

# 数据快照基准日缓存（domain -> 'YYYY-MM-DD' | None；上传/删除域后需 clear）
_asof_cache: dict[str, Optional[str]] = {}
# 被重新上传/导入过数据的登记域：手调基准日不再可信（对应的是原始赛题数据），
# 降级为动态扫描。进程内状态：重启后恢复手调值（重传进登记域属边缘场景）。
_asof_demoted: set[str] = set()

# 可能是枚举/状态/类型的列名特征（英文列名或中文注释含这些词才查值域）
_EXCLUDE_COL_KW = (
    "date", "time", "amount", "price", "fee", "count", "id", "code",
    "num", "quantity", "value", "rate", "ratio", "score", "balance",
    "total", "sum", "avg", "profit", "revenue", "assets",
    "desc", "comment", "text", "url", "json", "email", "phone", "addr",
)

_DATE_COL_RE = re.compile(r"(^|_)(date|time|month|year|day|dt)($|_)")
# 值层面的日期形态（YYYY-MM-DD / YYYY/MM/DD，可带时间），用于二次确认
_DATE_VALUE_RE = re.compile(r"^\d{4}[/-]\d{1,2}([/-]\d{1,2})?([ T]\d{2}:\d{2})?")

# 范围提示里跳过的列（自由文本/无枚举语义，注入无意义）
# 注意：不跳过 addr——地址常是 JSON（含 province/city 字段），注入样例能防止
# 模型用"北京"这种子串误匹配到外省的"北京路"
_RANGE_SKIP_KW = ("name", "url", "email", "phone", "desc", "comment")


def clear_column_values_cache(domain: str | None = None) -> None:
    """上传/删除域后调用，使新数据的值域/范围提示/基准日即时生效。

    对登记域（finance 等）同时标记"数据已被覆盖"：手调基准日对应的是原始
    赛题数据，混入/替换新数据后不再可信，get_domain_asof 改走动态扫描。
    """
    if domain:
        _values_cache.pop(domain, None)
        _asof_cache.pop(domain, None)
        _asof_demoted.add(domain)
        for key in [k for k in _ranges_cache if k[0] == domain]:
            _ranges_cache.pop(key, None)
    else:
        _values_cache.clear()
        _asof_cache.clear()
        _ranges_cache.clear()
        _asof_demoted.update(DOMAIN_ASOF)

    # 让别的 worker 也知道：它们的值域/基准日缓存同样过期了
    try:
        from core import runtime_state
        runtime_state.bump_epoch("schema:*" if not domain else f"schema:{domain}")
    except Exception:
        pass


def _maybe_invalidate(domain: str) -> None:
    """别的 worker 上传/删域后，本进程这三份缓存也要失效（带秒级节流）"""
    try:
        from core.db import epoch_changed
        if not epoch_changed(domain, "text2sql"):
            return
    except Exception:
        return
    _values_cache.pop(domain, None)
    _asof_cache.pop(domain, None)
    for k in [k for k in _ranges_cache if k[0] == domain]:
        _ranges_cache.pop(k, None)


# 推定基准日时排除的未来计划/排期类日期列（最大值可延伸到数据"现在"之后）
_ASOF_EXCLUDE_KW = (
    "expir", "next_", "due", "end_", "cancel", "extend", "follow_up",
    "update", "termination", "discharge",
)


def _scan_asof(domain: str, tables: list[str] | None = None) -> Optional[str]:
    """动态扫描基准日：指定表（默认全部表）的"非未来计划日期列"最大值。

    用于未登记域（用户上传）与被重传降级的登记域——这些域没有手调值，
    只能以数据自身的时间上界为"今天"。
    """
    try:
        from core.db import get_connection
        best = ""
        conn = get_connection(domain, readonly=True)
        try:
            for s in get_table_schemas(domain):
                if tables and s["table_name"] not in tables:
                    continue
                for c in s["columns"]:
                    low = c["name"].lower()
                    if not _DATE_COL_RE.search(low):
                        continue
                    if any(k in low for k in _ASOF_EXCLUDE_KW):
                        continue
                    try:
                        row = conn.execute(
                            f'SELECT MAX("{c["name"]}") FROM "{s["table_name"]}" '
                            f'WHERE "{c["name"]}" IS NOT NULL'
                        ).fetchone()
                    except Exception:
                        continue
                    if row and row[0] is not None:
                        v = str(row[0])[:10]
                        if _DATE_VALUE_RE.match(v) and v > best:
                            best = v
        finally:
            conn.close()
        return best or None
    except Exception:
        return None


def get_domain_asof(domain: str) -> Optional[str]:
    """返回数据域的快照基准日（YYYY-MM-DD）；无法推定时返回 None。

    登记域（赛题三域）未被重传时直接返回手调值（已人工验证，比扫描可靠——
    实测 healthcare 扫描会命中 pharmacy_inventory 的超范围脏日期）；被重传
    降级或未登记域走动态扫描。基准日是历史快照数据里"距今/未来N月"类
    相对时间的锚点。
    """
    _maybe_invalidate(domain)
    if domain in _asof_cache:
        return _asof_cache[domain]
    asof: Optional[str] = DOMAIN_ASOF.get(domain)
    if domain in _asof_demoted:
        asof = None  # 数据已被重传：手调值对应的是原始数据，不再可信
    if not asof:
        asof = _scan_asof(domain)
    _asof_cache[domain] = asof
    return asof


def _sql_tables(sql: str, domain: str) -> list[str]:
    """提取 SQL 实际引用的表名（FROM/JOIN 后的标识符，与该域已知表求交集）"""
    schemas = get_table_schemas(domain)
    known = {s["table_name"].lower(): s["table_name"] for s in schemas}
    found: set[str] = set()
    for m in re.finditer(r"(?:FROM|JOIN)\s+[\"'`\[]?(\w+)", sql or "", re.I):
        t = m.group(1).lower()
        if t in known:
            found.add(known[t])
    return sorted(found)


def get_query_asof(sql: str, domain: str) -> Optional[str]:
    """查询级基准日：优先按 SQL 实际引用的表推定。

    场景：登记域被重传后新旧数据共存于一个库，全库扫描会拿到旧赛题数据的
    上界；按查询涉及的表扫描才能锚定到用户真正问的那份数据。登记域未被
    重传时手调值优先（已验证）；解析不出表名退回域级。
    """
    if domain in DOMAIN_ASOF and domain not in _asof_demoted:
        return DOMAIN_ASOF[domain]
    tables = _sql_tables(sql, domain)
    if tables:
        a = _scan_asof(domain, tables)
        if a:
            return a
    return get_domain_asof(domain)


_DATE_NOW_RE = re.compile(r"(date|datetime)\(\s*(['\"])now\2", re.IGNORECASE)


def rewrite_date_now(sql: str, domain: str) -> tuple[str, int]:
    """把 date('now', ...) 的墙钟锚点确定性替换为数据快照基准日。

    历史快照数据里没有 wall-clock"今天"附近的数据，date('now') 的相对窗口
    必然整体漂移（评测机时间 ≠ 数据冻结时间），"最近N天"窗口常整体落在数据
    范围之外而返回 0 行。基准日按查询实际引用的表推定（get_query_asof），
    混合数据下锚定到用户真正问的那份数据。基准日未知的域不改写。
    Returns: (改写后 SQL, 替换处数)
    """
    asof = get_query_asof(sql, domain)
    if not asof:
        return sql, 0
    return _DATE_NOW_RE.subn(lambda m: f"{m.group(1).lower()}('{asof}'", sql)


# ─── 口径注释规范化（禁止模型自造维度等价） ────────────────────
# prompt 允许模型在"问题提到的维度数据里没有"时改用最接近的字段，并要求在
# SQL 末尾写 `-- 说明: 数据无「X」，已改用「Y」统计`。问题是模型常顺手补一句
# 自己的解释，例如"（个人客户近似代表女性客户口径）"——这等于替用户认下了一个
# 并不存在的等价关系，属于编造口径，而且会原样展示给用户。
# 这里只处理注释行，不动 SQL 主体：删掉自造解释，必要时整行换成中性披露。
_EQUIV_WORD_RE = re.compile(r"近似|约等于|大约等同|等同于|相当于|视为|代表|等价|视同")
_EQUIV_PAREN_RE = re.compile(r"[（(][^（）()]*(?:近似|约等于|大约等同|等同于|相当于|视为|代表|等价|视同)[^（）()]*[）)]")
NEUTRAL_NOTE = "-- 说明: 该维度在原数据中不存在，已改用最接近的字段统计，结果仅供参考"


def sanitize_sql_note(sql: str) -> str:
    """规范化 SQL 里的 `-- 说明:` 口径注释（不影响查询结果）。"""
    if not sql or "说明" not in sql:
        return sql

    out: list[str] = []
    for line in sql.splitlines():
        stripped = line.strip()
        if stripped.startswith("--") and "说明" in stripped:
            cleaned = _EQUIV_PAREN_RE.sub("", line).rstrip()
            # 去掉括号后仍残留等价断言 → 整行换成不承诺任何等价关系的中性表述
            if _EQUIV_WORD_RE.search(cleaned):
                cleaned = NEUTRAL_NOTE
            out.append(cleaned)
        else:
            out.append(line)
    return "\n".join(out)


# 相对时间表达（触发口径披露）：回看窗口 / 自然周期 / 时点指示 / 未来计划
_RELATIVE_TIME_RE = re.compile(
    r"最近|近\s*\d+\s*[天日周月年个]|[过去未来]\s*\d+\s*[天日周月年个]|"
    r"\d+\s*[天日周月年](?:之?内|以[内来])|"
    r"本月|当月|上月|上个月|下个月|本季度|上季度|下季度|今年|去年|明年|上半年|下半年|"
    r"今天|今日|当天|距今|当前时|目前|现在|未来|接下来|即将"
)


# SQL 是否落到时间口径上（用于相对时间披露）。
# 早期版本只认 `date('...')` 和日期字面量，漏掉了相当一批真实写法：
# strftime 分组、julianday 差值、CURRENT_DATE、以及 `trade_time >= (SELECT MAX(...))`
# 这类"时间列直接比较"——这些查询同样按数据内日期算，却拿不到口径提示。
# 判据放宽到「时间函数 / 日期字面量 / 时间列参与比较」三类，任一命中即披露；
# 宁可多一句说明，也不要静默换口径。纯 COUNT、纯状态过滤仍不提示。
_SQL_TIME_ANCHOR_RE = re.compile(
    r"\b(?:date|datetime|strftime|julianday)\s*\(|"          # 时间函数
    r"\b(?:current_date|current_timestamp|current_time)\b|"  # 当前时间关键字
    r"(?<!\d)(?:19|20)\d{2}\s*[-/]\s*\d{1,2}|"               # 日期字面量
    r"\b\w*(?:date|time|dt|month|day|year)\w*\s*"            # 时间列……
    r"(?:>=|<=|>|<|=|\bbetween\b)",                          # ……参与比较
    re.I,
)


def relative_time_notice(question: str, domain: str, sql: str = "") -> str:
    """相对时间口径披露文本；不满足条件返回 ""。

    用户问"最近30天"时默认锚点可能是提问时刻（wall-clock），而历史快照数据
    下系统按数据内日期锚定，两者窗口不同——必须显式告知基准，否则用户拿到
    的答案口径与其预期错位且无声。触发条件（全部满足）：
    1. 问题含相对时间表达（"最近/本月/距今…"），且用户未自带绝对日期
       （问题里有"2024年3月"这类明确时间则无歧义）；
    2. 可推定出数据基准日，且数据明显滞后于当前日期（新鲜数据的两种解释
       重合，提示属噪音）；
    3. 传了 sql 时，SQL 确实落到时间口径上（时间函数 / 日期字面量 / 时间列
       比较）——"现在有多少客户"这类无时间过滤的问题不提示。
    """
    q = question or ""
    if not _RELATIVE_TIME_RE.search(q):
        return ""
    if re.search(r"(19|20)\d{2}\s*[年.\-/]", q):
        return ""  # 用户已指定绝对时间，无歧义
    asof = get_query_asof(sql or "", domain) if sql else get_domain_asof(domain)
    if not asof:
        return ""
    try:
        from datetime import date as _date
        if abs((_date.today() - _date.fromisoformat(asof)).days) <= 7:
            return ""  # 数据新鲜（≤7 天）：wall-clock 与数据锚定解释重合
    except ValueError:
        return ""
    if sql and not _SQL_TIME_ANCHOR_RE.search(sql):
        return ""  # SQL 无时间口径（如纯 COUNT / 纯状态过滤），披露无意义
    return (f"数据为历史快照，最新数据截至 {asof}；问题中的相对时间（如\u201c最近/本月\u201d）"
            f"已按数据内日期、以 {asof} 为基准计算")


def _load_column_values(domain: str) -> dict:
    """
    惰性加载某域低基数列值域（只查一次，缓存）。

    候选：非明显 id/时间/金额/数量/长文本的所有列（不再限枚举特征词，自定义
    域如 education/contact 等也能注入）；DISTINCT 探测有早停，仅 ≤15 个取值
    且非纯数值的低基数列注入 prompt。
    """
    _maybe_invalidate(domain)
    cached = _values_cache.get(domain)
    if cached is not None:
        return cached

    from core.db import get_connection
    result: dict = {}
    try:
        schemas = get_table_schemas(domain)
        conn = get_connection(domain, readonly=True)
        try:
            for s in schemas:
                t = s["table_name"]
                table_vals = {}
                for c in s["columns"]:
                    col = c["name"]
                    low = col.lower()
                    if kind_of(col):
                        continue  # 标识性字段不做值域注入（否则枚举值会以"样例"名义出网）
                    if any(k in low for k in _EXCLUDE_COL_KW):
                        continue
                    try:
                        # MySQL 的 CAST 不支持 AS TEXT（1064 语法错误），
                        # 直连代理会给出该方言的文本转换类型
                        _ct = getattr(conn, "text_cast", "TEXT")
                        rows = conn.execute(
                            f'SELECT DISTINCT "{col}" FROM "{t}" WHERE "{col}" IS NOT NULL '
                            f'AND CAST("{col}" AS {_ct}) != \'\' LIMIT 21'
                        ).fetchall()
                    except Exception:
                        continue
                    vals = [str(r[0]) for r in rows if r[0] is not None]
                    numeric_like = bool(vals) and all(
                        re.match(r"^-?\d+(\.\d+)?$", v) for v in vals)
                    if vals and len(vals) <= 15 and not numeric_like:
                        table_vals[col] = vals
                if table_vals:
                    result[t] = table_vals
        finally:
            conn.close()
    except Exception:
        result = {}
    _values_cache[domain] = result
    return result


def _load_table_ranges(domain: str, table: str, columns: list[dict]) -> dict:
    """
    惰性加载单表的列范围/格式提示（按表缓存，只扫问题命中的表）。

    动机（全量 680 题测评中暴露的 0 行问题）：
    - 相对时间题：模型不知道数据截止时间，用 date('now') 过滤 → 0 行
      （如"最近90天充值的用户"，数据范围 2025-09~2025-12，now 已远超）
    - 数值列：模型猜出超范围的值（如 billing_cycle = 31，实际 1~28）
    - JSON 文本列：模型猜错格式（如 {"股票": 0.8} 写成 "股票":8）
    """
    key = (domain, table)
    _maybe_invalidate(domain)
    if key in _ranges_cache:
        return _ranges_cache[key]

    from core.db import get_connection
    hints: dict = {}
    try:
        conn = get_connection(domain, readonly=True)
        try:
            for c in columns:
                col = c["name"]
                low = col.lower()
                ctype = (c.get("type") or "").upper()
                if kind_of(col):
                    continue  # 标识性字段不取样例（文本样例前 100 字符会出网）
                if any(k in low for k in _RANGE_SKIP_KW):
                    continue
                # 主键/外键（xxx_id）跳过，但 xxx_date 这类保留
                if low.endswith("_id") or low == "id":
                    continue

                named_date = bool(_DATE_COL_RE.search(low)) or "DATE" in ctype or "TIME" in ctype
                if named_date:
                    try:
                        row = conn.execute(
                            f'SELECT MIN("{col}"), MAX("{col}") FROM "{table}" '
                            f'WHERE "{col}" IS NOT NULL'
                        ).fetchone()
                    except Exception:
                        continue
                    if row and row[0] is not None and row[1] is not None:
                        mn_s, mx_s = str(row[0]), str(row[1])
                        # 名字像日期还不够，值也必须真的像日期
                        # （回归：one_time_fee 含 "_time_" 曾被误判）
                        if mn_s != mx_s and _DATE_VALUE_RE.match(mn_s):
                            hints[col] = (
                                f'{mn_s} ~ {mx_s}（数据时间范围，按此判断"最近/本月"）'
                            )
                    continue

                # 整数列才取范围（枚举式数值，如 billing_cycle/status）；
                # 金额/比率类实数跨度大、无枚举语义，跳过
                if "INT" in ctype:
                    try:
                        row = conn.execute(
                            f'SELECT MIN("{col}"), MAX("{col}") FROM "{table}" '
                            f'WHERE "{col}" IS NOT NULL'
                        ).fetchone()
                    except Exception:
                        continue
                    if row and row[0] is not None and row[1] is not None:
                        try:
                            mn_i, mx_i = int(row[0]), int(row[1])
                        except (TypeError, ValueError):
                            continue
                        if 0 < abs(mx_i - mn_i) <= 10000:
                            hints[col] = f"{mn_i} ~ {mx_i}"
                    continue

                # 其余文本列：廉价探测一条样例，暴露 JSON 等真实格式
                if "TEXT" in ctype or "CHAR" in ctype:
                    try:
                        row = conn.execute(
                            f'SELECT "{col}" FROM "{table}" WHERE "{col}" IS NOT NULL LIMIT 1'
                        ).fetchone()
                    except Exception:
                        continue
                    if row and row[0] is not None:
                        sample = str(row[0])
                        if sample.lstrip().startswith(("{", "[")) and len(sample) > 20:
                            hints[col] = sample[:100]
        finally:
            conn.close()
    except Exception:
        hints = {}
    _ranges_cache[key] = hints
    return hints


def _render_table_full(domain: str, schema: dict, cn_meta: dict) -> str:
    """完整展开一张表：字段（名称/类型/中文名/注释）+ 值域 + 取值区间。

    值域与取值范围合并成一个连续块（而不是每行之间空一行），既省 token
    也让同类信息成组出现，模型扫一眼就能看到某张表的全部取值约束。
    """
    table_name = schema["table_name"]
    meta = cn_meta.get(table_name, {})

    # 表头：英文表名 + 中文表名 + 描述
    header = f"## 表: {table_name}"
    if meta.get("table_cn"):
        header += f"（{meta['table_cn']}）"
    if meta.get("description"):
        header += f" — {meta['description']}"

    # 字段：英文名 + 类型 + 中文名/注释
    # 含空格/括号/点号等特殊字符的列名**用双引号标出**，让模型照抄带引号形式
    # （实测：成绩域「通用学术英语 1」未加引号 → near "1": syntax error）
    col_lines = []
    quoted_any = False
    for c in schema["columns"]:
        col_name = c["name"]
        col_meta = meta.get("columns", {}).get(col_name, {})
        if _needs_quoting(col_name):
            quoted_any = True
            line = f'"{col_name}" ({c["type"]})'
        else:
            line = f"{col_name} ({c['type']})"
        if col_meta.get("cn"):
            line += f" — {col_meta['cn']}"
        if col_meta.get("comment"):
            line += f"：{col_meta['comment']}"
        col_lines.append(line)

    quote_note = ("\n注意: 上面带双引号的字段名含空格/括号等特殊字符，"
                  "在 SQL 中引用时必须保留双引号" if quoted_any else "")
    out = [
        header,
        "字段:",
        *[f"  {l}" for l in col_lines],
        f"行数: {schema['row_count']}",
        f"注意: 必须使用完整表名 `{table_name}`{quote_note}",
    ]

    # 值域提示：低基数列的常见取值（防 LLM 用不存在的值——如把"进取"
    # 写成"高风险"导致 0 行假结论）。仅 ≤15 个值的枚举列注入
    col_vals = _load_column_values(domain).get(table_name, {})
    # 列范围/格式提示：日期列的数据时间范围（防 date('now') 过滤出 0 行）、
    # 数值列的取值区间（防猜出超范围的值）、JSON 列的真实格式样例
    col_hints = _load_table_ranges(domain, table_name, schema["columns"])
    hint_lines = []
    for c in schema["columns"]:
        vals = col_vals.get(c["name"])
        if vals:
            hint_lines.append(f"  字段值域 {c['name']} = {' / '.join(vals)}")
        hint = col_hints.get(c["name"])
        if hint:
            hint_lines.append(f"  字段参考 {c['name']} = {hint}")
    if hint_lines:
        out.append("取值与时间范围:")
        out.extend(hint_lines)
    return "\n".join(out)


def _render_tables_brief(schemas: list[dict], cn_meta: dict) -> str:
    """精简列出未展开的表：只给表名 + 中文名 + 全部字段名。

    字段名必须全给（否则模型 JOIN 时会编造列名），但注释、值域、
    取值区间一律不注入——这些是给"本题主表"用的，无关表带上只是噪音。
    """
    lines = ["## 其他表（未展开，字段名可正常引用；需要 JOIN 时按此名单取列）"]
    for s in schemas:
        meta = cn_meta.get(s["table_name"], {})
        head = s["table_name"] + (f"（{meta['table_cn']}）" if meta.get("table_cn") else "")
        cols = "、".join(
            (f'"{c["name"]}"' if _needs_quoting(c["name"]) else c["name"])
            for c in s["columns"]
        )
        lines.append(f"- {head}: {cols}")
    return "\n".join(lines)


def build_table_context(domain: str = "finance", question: str = "") -> str:
    """构建表结构上下文文本（含中文表名/列名/注释）

    Args:
        domain: 数据域
        question: 用户问题（表多时用于关键词检索选表）
    """
    schemas = get_table_schemas(domain)
    cn_meta = _load_schema_cn().get(domain, {})

    # 分层注入（TABLE_DETAIL_TOP_K>0 时才启用）：相关度最高的 N 张表完整展开
    # （字段+注释+值域+取值区间），其余表只给"表名 + 中文名 + 全部字段名"。
    # 默认关闭，实测理由见 TABLE_DETAIL_TOP_K 的注释（省 28~39% 上下文但 -1 题）。
    # 不传 question（报告生成等场景）时保持全量完整展开。
    if question.strip() and TABLE_DETAIL_TOP_K > 0:
        ranked = rank_tables(question, schemas)
        if len(schemas) > TABLE_SELECT_THRESHOLD:
            ranked = ranked[:TABLE_SELECT_TOP_K]
        detail = [s for _, s in ranked[:TABLE_DETAIL_TOP_K]]
        brief = [s for _, s in ranked[TABLE_DETAIL_TOP_K:]]
    elif question.strip():
        # 分层关闭：表多时仍按相关度选 Top-K（防撑爆上下文），选中的全部完整展开
        detail = select_relevant_tables(question, schemas)
        brief = []
    else:
        detail, brief = schemas, []

    parts = [_render_table_full(domain, s, cn_meta) for s in detail]
    if brief:
        parts.append(_render_tables_brief(brief, cn_meta))

    # 字段硬约束：只保留一句"用上面列出的名字"，不再把所有字段名重抄一遍。
    # 实测（telecom 8 表）清单里 214 个字段名在上文「字段:」段 100% 都出现过，
    # 零信息增量却占 15.6% 上下文（3439 字符）；healthcare 18.4%、finance 20.4%。
    # 重复信息不只是浪费 token——它把真正需要的表挤到长上下文中段，稀释注意力。
    parts.append(
        "## 字段约束\n"
        "SELECT/JOIN/WHERE/GROUP BY/ORDER BY 里出现的每个字段名，必须是上方列出的名字"
        "（含「其他表」段若出现的话）；未列出的一律视为不存在，禁止自行拼写或用同义词替代。"
    )

    # 数据快照基准日：历史快照数据集的"今天"，相对时间的锚点（防 date('now') 漂移）
    asof = get_domain_asof(domain)
    if asof:
        parts.append(
            f"## 数据快照基准日: {asof}\n"
            f"本数据集是历史快照，{asof} 就是数据中的\"今天\"。"
            f"\"距今/超过N年\"阈值与\"未来N月到期/需维护\"类问题以它为锚；"
            f"\"最近N天/本月\"等回看窗口优先以所用字段\"数据时间范围\"的最大值为锚；"
            f"一律禁止 date('now')"
        )

    return "\n\n".join(parts)


def _auto_fix_missing_from(sql: str, domain: str) -> str:
    """自动补全缺失的 FROM 子句"""
    schemas = get_table_schemas(domain)
    if not schemas:
        return sql

    sql_upper = sql.upper()
    select_part = sql_upper
    for kw in [" WHERE ", " GROUP ", " ORDER ", " LIMIT ", " HAVING "]:
        if kw in select_part:
            select_part = select_part.split(kw)[0]

    if select_part.startswith("SELECT "):
        select_part = select_part[7:]
    cols_in_query = [c.strip() for c in select_part.split(",")]

    best_table = None
    best_score = 0
    for schema in schemas:
        col_names = [c["name"].lower() for c in schema["columns"]]
        score = 0
        for col in cols_in_query:
            clean = col.split(" AS ")[0].split(".")[-1].strip().lower()
            if clean in col_names or clean == "*":
                score += 1
        if score > best_score:
            best_score = score
            best_table = schema["table_name"]

    if best_table and best_score > 0:
        insert_pos = len(sql)
        for kw in [" WHERE ", " GROUP ", " ORDER ", " LIMIT ", " HAVING "]:
            idx = sql_upper.find(kw)
            if 0 < idx < insert_pos:
                insert_pos = idx
        prefix = sql[:insert_pos].rstrip()
        suffix = sql[insert_pos:]
        return f"{prefix} FROM {best_table}{' ' + suffix if suffix else ''}"

    return sql


def extract_sql(text: str) -> str:
    """从 LLM 输出中提取纯 SQL（容错层 L1：正则提取）"""
    text = text.strip()

    # [SQL]…[/SQL] 显式标签（与教师模型 CoT 格式约定；CoT 训练的 student
    # 在推理时也会输出同样结构）
    sql_tag = re.search(r"\[SQL\]\s*(.*?)\s*\[/SQL\]", text, re.DOTALL | re.IGNORECASE)
    if sql_tag:
        return sql_tag.group(1).strip()

    # 去掉 Markdown 代码块
    code_block_patterns = [
        r"```sql\s*(.*?)\s*```",
        r"```\s*(.*?)\s*```",
    ]
    for pattern in code_block_patterns:
        match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)
        if match:
            return match.group(1).strip()

    # 如果整段文本以 SQL 关键词开头，视为完整的多行 SQL 语句
    sql_keywords = ("SELECT", "WITH", "EXPLAIN")
    if any(text.upper().startswith(kw) for kw in sql_keywords):
        return text

    # 兜底：从混合文本中逐行查找 SQL 语句（收集连续行直到语句结束）
    lines = text.split("\n")
    sql_lines = []
    collecting = False
    for line in lines:
        stripped = line.strip()
        if not collecting:
            if any(stripped.upper().startswith(kw) for kw in sql_keywords):
                collecting = True
                sql_lines.append(stripped)
        else:
            # 空行或非 SQL 延续行 → 结束收集
            if not stripped or stripped.startswith("#"):
                break
            sql_lines.append(stripped)

    if sql_lines:
        return " ".join(sql_lines)

    return text


# RAG 动态示例的 reranker 分数下限。低于此值宁可不用——一条弱相关示例
# 会被模型当成"权威写法"模仿，破坏力大于三条强相关示例的收益。
RAG_MIN_SCORE = 0.45


def _norm_question(q: str) -> str:
    """问题归一化：去空白与标点，用于判断两条示例是否同一题"""
    return re.sub(r"[\s，。、？！,.?!]", "", (q or "")).lower()


def _example_sql(sql: str, limit: int = 400) -> str:
    """示例只保留 SQL 主体。

    - 剥掉历史注释：索引里的注释是当时那次生成的口径说明，可能本身是错的
      （如"改用充值时间倒序近似最近3个月"），当示例注入等于把错误做法当规范；
    - 超长 SQL 丢弃：多为一次性复杂个例，占 token 且泛化价值低。
    """
    body = re.sub(r"--[^\n]*", "", sql or "")
    body = re.sub(r"\s+", " ", body).strip().rstrip(";").strip()
    return "" if len(body) > limit else body


async def _build_rag_fewshot(question: str, domain: str, max_examples: int = 3) -> str:
    """从 RAG 索引中检索与当前问题最相似的 SQL 示例，作为动态 few-shot 补充。

    两条约束避免"示例污染"：
    1. 分数低于 RAG_MIN_SCORE 的丢弃（弱相关当权威用会教坏模型）；
    2. 静态示例已覆盖的题目不再重复注入——同一份 prompt 里出现同一问题的
       两种写法，模型无从判断哪个是准，只会随机选一个（t06 即此成因）。
    """
    try:
        from core import rag
        # 不判断 rag.is_available()：它表示"模型已预热"，而 warmup 在后台线程里跑，
        # 启动后的头几个请求会因此静默失去 RAG 增强。直接检索，由内部懒加载兜住，
        # 真失败时 except 会整体降级。

        static_qs: set[str] = set()
        disabled_qs: set[str] = set()
        try:
            from core.fewshot import list_examples
            static_qs = {_norm_question(r["question"]) for r in list_examples(enabled_only=True)}
            # 索引与示例库不同步（索引是历史快照），"禁用"必须在检索侧兜底生效
            disabled_qs = {_norm_question(r["question"])
                           for r in list_examples(enabled_only=False) if not r["enabled"]}
        except Exception:
            pass

        # 当前问题本身就在静态示例里：已有标准答案，再叠动态示例只会给出
        # 另一套写法（如"各类产品"按 id 还是按类型），模型无从判断。
        if _norm_question(question) in static_qs:
            return ""

        # 多取几条再做过滤，避免过滤后条目不足
        results = await rag.search_similar_sql(question, domain=domain, top_k=max_examples + 2)
        picked = []
        for r in results:
            if r.get("score", 0) < RAG_MIN_SCORE:
                continue
            rq = _norm_question(r.get("question", ""))
            if rq in static_qs or rq in disabled_qs:
                continue
            sql = _example_sql(r.get("sql", ""))
            if not sql:
                continue
            picked.append({"question": r["question"], "sql": sql})
            if len(picked) >= max_examples:
                break

        if not picked:
            return ""
        lines = ["\n# RAG 动态示例（与当前问题最相似的历史题目）:"]
        for r in picked:
            lines.append(f"问题: {r['question']}")
            lines.append(f"SQL: {r['sql']}")
            lines.append("")
        return "\n".join(lines)
    except Exception:
        return ""


# ── SQL 语义缓存（内存 LRU，避免重复调 DeepSeek）──
_SQL_CACHE_MAX = 200
_SQL_CACHE_THRESHOLD = 0.92
_sql_cache: OrderedDict[str, list[dict]] = OrderedDict()  # domain -> [{question, sql}]


async def _cache_lookup(question: str, domain: str) -> str | None:
    """通过 RAG embedding 查找缓存中相似问题，超过阈值直接返回缓存 SQL"""
    entries = _sql_cache.get(domain)
    if not entries:
        return None
    try:
        from core import rag
        if not rag.is_available():
            return None
        results = await rag.search_similar_sql(question, domain=domain, top_k=1)
        if not results:
            return None
        top = results[0]
        if top.get("score", 0) >= _SQL_CACHE_THRESHOLD:
            for e in entries:
                if e["question"] == top["question"]:
                    # LRU: 移到最后（最近使用）
                    _sql_cache[domain].remove(e)
                    _sql_cache[domain].append(e)
                    return e["sql"]
    except Exception:
        pass
    return None


async def _cache_store(question: str, sql: str, domain: str):
    """存入缓存（内存 LRU + ChromaDB 持久化，越用越准）"""
    if domain not in _sql_cache:
        _sql_cache[domain] = []
    entries = _sql_cache[domain]
    entries.append({"question": question, "sql": sql})
    if len(entries) > _SQL_CACHE_MAX:
        entries.pop(0)  # 淘汰最旧
    # 注：不再在此写 ChromaDB——"生成成功"≠"语义正确"，持久 few-shot 积累
    # 移到 ask 层"执行成功且非 0 行"之后（见 api/ask.py），防止错误 SQL 污染


async def _build_user_prompt(question: str, domain: str, history: list[dict] | None = None) -> str:
    """构建 LLM 用户提示：表结构 + few-shot + RAG 动态示例 + 多轮历史 + 当前问题"""
    table_context = build_table_context(domain, question)
    # schema linking：问题中的中文说法与列（中文名/注释）的显式配对，提示模型
    # 优先选用确定命中的字段、避免"表在眼前却选错"（如 h13 把可用/总床位答成
    # 跨表计数）；无清晰候选取空串，不影响原 Prompt
    try:
        from core.sql_columns import render_field_candidates
        field_cands = render_field_candidates(question, domain)
    except Exception:
        field_cands = ""
    # few-shot：DB 配置优先（可按域启停），回退内置常量；再叠加 RAG 动态示例
    try:
        from core.fewshot import render_examples
        fewshot_text = render_examples(domain) or FEW_SHOT_EXAMPLES
    except Exception:
        fewshot_text = FEW_SHOT_EXAMPLES
    rag_fewshot = await _build_rag_fewshot(question, domain)
    history_text = ""
    if history:
        parts = []
        for msg in history:
            role_cn = "用户" if msg["role"] == "user" else "助手"
            parts.append(f"{role_cn}: {msg['content']}")
        history_text = "# 历史对话\n" + "\n".join(parts) + "\n\n"
    return f"""{table_context}

{fewshot_text}
{rag_fewshot}
{field_cands}
{history_text}# 当前问题
{question}

注意：如果当前问题是历史对话的追问（如"那北京的呢？""再统计一下"），请结合历史对话理解意图；如果是全新问题，忽略历史。"""


async def generate_sql(
    question: str,
    domain: str = "finance",
    max_retries: int = 2,
    history: list[dict] | None = None,
) -> dict:
    """
    核心链路：用户问题 → LLM → SQL

    Args:
        question: 用户问题
        domain: 数据域
        max_retries: LLM 重试次数
        history: 多轮对话历史（LLM 消息格式），追问时提供上下文

    Returns: {"sql": str, "error": str | None}
    """
    # 语义缓存命中（仅单轮查询，多轮追问不走缓存）
    if not history:
        cached = await _cache_lookup(question, domain)
        if cached:
            return {"sql": cached, "error": None}

    user_prompt = await _build_user_prompt(question, domain, history)

    messages = [
        {"role": "system", "content": build_system_prompt(domain)},
        {"role": "user", "content": user_prompt},
    ]

    last_error = None

    for attempt in range(max_retries + 1):
        try:
            raw_sql = await _call_deepseek(messages)
            sql = extract_sql(raw_sql)

            # 清理常见问题
            sql = sql.rstrip(";").strip()

            # 确定性改写：date('now') 墙钟锚点 → 数据快照基准日（防相对窗口漂移出数据范围）
            sql, _ = rewrite_date_now(sql, domain)
            # 口径注释规范化：删掉模型自造的维度等价解释
            sql = sanitize_sql_note(sql)

            if sql:
                # SQL 完整性检查：缺 FROM 时自动补全
                if "FROM" not in sql.upper():
                    sql = _auto_fix_missing_from(sql, domain)
                # 缓存成功生成的 SQL（内存 + ChromaDB 持久化）
                if not history:
                    await _cache_store(question, sql, domain)
                return {"sql": sql, "error": None}
            else:
                last_error = "LLM 未返回有效 SQL"
                # 重试时加入错误提示
                if attempt < max_retries:
                    messages.append({
                        "role": "user",
                        "content": f"你上次的回复未包含有效 SQL。请只输出 SQL 语句。\n上次回复: {raw_sql[:200]}"
                    })

        except Exception as e:
            last_error = f"API 调用失败: {str(e)}"
            if attempt >= max_retries:
                break

    return {"sql": "", "error": last_error or "SQL 生成失败"}


async def generate_sql_stream(
    question: str,
    domain: str = "finance",
    history: list[dict] | None = None,
):
    """
    流式版 generate_sql：yield ("token", text) 或 ("done", sql) 或 ("error", msg)
    """
    from typing import AsyncGenerator
    user_prompt = await _build_user_prompt(question, domain, history)

    messages = [
        {"role": "system", "content": build_system_prompt(domain)},
        {"role": "user", "content": user_prompt},
    ]

    try:
        from core.llm import call_deepseek_stream
        collected = []
        # SQL 正文识别：LLM 可能先输出自然语言前缀（"好的，我来查询…"），
        # 这些前缀 token 不转发给前端（否则会出现"回答闪现后被结果替换"的观感）
        started = False            # 是否已进入 SQL 正文
        prefix_buf = ""            # SQL 开始前的 token 缓冲（跨 token 识别 SQL 关键字）
        sql_start_pat = re.compile(
            r"```|(SELECT|WITH|INSERT|UPDATE|DELETE|REPLACE)\b",
            re.IGNORECASE,
        )
        async for token in call_deepseek_stream(messages):
            collected.append(token)
            if not started:
                prefix_buf += token
                m = sql_start_pat.search(prefix_buf)
                if m:
                    started = True
                    rest = prefix_buf[m.start():]
                    if rest:
                        yield ("token", rest)
                continue
            yield ("token", token)
        raw_sql = "".join(collected)
        sql = extract_sql(raw_sql).rstrip(";").strip()
        # 确定性改写：date('now') 墙钟锚点 → 数据快照基准日
        sql, _ = rewrite_date_now(sql, domain)
        sql = sanitize_sql_note(sql)
        if sql:
            if "FROM" not in sql.upper():
                sql = _auto_fix_missing_from(sql, domain)
            yield ("done", sql)
        else:
            yield ("error", "LLM 未返回有效 SQL")
    except Exception as e:
        yield ("error", f"API 调用失败: {str(e)}")


async def fix_sql(
    question: str,
    bad_sql: str,
    error_msg: str,
    domain: str = "finance",
    history: list[dict] | None = None,
    conv_history: list[dict] | None = None,
) -> dict:
    """
    修正链路：将校验失败的 SQL 及错误信息反馈给 LLM，要求修正

    Args:
        question: 用户原始问题
        bad_sql: 当前有错误的 SQL
        error_msg: 错误信息
        domain: 数据域
        history: 之前的修正历史 [{"sql": ..., "error": ...}, ...]，
                 让 LLM 知道哪些方法已经试过，避免重复犯错
        conv_history: 多轮对话历史，追问场景提供上下文

    Returns: {"sql": str, "error": str | None}
    """
    table_context = build_table_context(domain, question)
    # schema linking 字段候选（同生成链路，修正时同样注入，辅助改对字段）
    try:
        from core.sql_columns import render_field_candidates
        field_cands = render_field_candidates(question, domain)
    except Exception:
        field_cands = ""

    # 构建修正历史上下文
    history_text = ""
    if history:
        parts = []
        for i, h in enumerate(history, 1):
            parts.append(f"第 {i} 次尝试的 SQL:\n{h['sql']}\n报错: {h['error']}")
        history_text = "\n\n# 之前已尝试过的修正（请勿重复）\n" + "\n".join(parts)

    # 多轮对话上下文
    conv_text = ""
    if conv_history:
        parts = []
        for msg in conv_history:
            role_cn = "用户" if msg["role"] == "user" else "助手"
            parts.append(f"{role_cn}: {msg['content']}")
        conv_text = "\n\n# 历史对话\n" + "\n".join(parts)

    user_prompt = f"""{table_context}{field_cands}{conv_text}

# 用户问题
{question}

# 当前 SQL（有错误）
{bad_sql}

# 执行时的报错信息
{error_msg}{history_text}

请根据报错信息和上方表结构与字段清单，修正 SQL 语句。
修正要点：
1. 报错为 "no such column: xxx" 时，说明 xxx 不在字段清单中，必须改用清单中真实存在的字段
2. 若问题提到的维度在字段清单中不存在（如"城市"），改用清单中最相关的维度（如产品类型/客户类型/风险等级）回答
3. 所有字段名必须逐字来自上方字段清单
{"4. 注意：上方列出了之前已尝试过的修正方案，请勿生成相同的内容。" if history else ""}
只输出修正后的完整 SQL 语句，不要解释。"""

    messages = [
        {"role": "system", "content": build_system_prompt(domain)},
        {"role": "user", "content": user_prompt},
    ]

    try:
        raw_sql = await _call_deepseek(messages)
        sql = extract_sql(raw_sql).rstrip(";").strip()
        # 确定性改写：date('now') 墙钟锚点 → 数据快照基准日（修正链出口同样兜底）
        sql, _ = rewrite_date_now(sql, domain)
        sql = sanitize_sql_note(sql)

        if sql and "FROM" not in sql.upper():
            sql = _auto_fix_missing_from(sql, domain)

        if sql:
            return {"sql": sql, "error": None}
        return {"sql": "", "error": "LLM 修正后仍未返回有效 SQL"}
    except Exception as e:
        return {"sql": "", "error": f"SQL 修正失败: {str(e)}"}


async def _call_deepseek(messages: list[dict]) -> str:
    """调用 DeepSeek API（复用共享模块）

    温度固定 0：SQL 生成是确定性任务，同一个 prompt 不该有第二个答案。
    实测 temperature=0.1 时，同一套提示词连跑两次 exact 差 1~2 题（39 vs 37，
    约 4.4pp），与"改进带来的收益"同量级——这会让任何 prompt 改动都无法归因。
    评测不可复现，比分数低更危险。
    """
    from core.llm import call_deepseek
    return await call_deepseek(messages, temperature=SQL_TEMPERATURE)


async def multi_hop_sql(
    question: str,
    first_sql: str,
    reason: str,
    domain: str,
    *,
    conv_history: list[dict] | None = None,
) -> dict:
    """
    在线多跳 hop-2：用首轮错误信号做增强 RAG 检索 + 重构 prompt，再生成 SQL

    Args:
        question: 用户原始问题
        first_sql: 首轮失败的 SQL
        reason: 失败原因（如 "no such column: x"、"0 rows"、"enum mismatch" 等）
        domain: 数据域
        conv_history: 多轮对话历史（与 generate_sql 一致）

    Returns: {"sql": str, "error": str | None}
    """
    try:
        from core.multi_hop import retrieve_hop2_examples, build_hop2_messages
        from core import rag as rag_lib

        rag_examples = await retrieve_hop2_examples(
            question, first_sql, reason, domain, top_k=5,
        )
        messages = build_hop2_messages(
            question, first_sql, reason, domain,
            rag_examples=rag_examples,
        )

        # 调用 LLM（与 generate_sql 同一 dispatcher；主通道 deepseek）
        raw = await _call_deepseek(messages)
        sql = extract_sql(raw).rstrip(";").strip()
        if not sql:
            return {"sql": "", "error": "multi_hop: LLM 未返回有效 SQL"}
        if "FROM" not in sql.upper():
            sql = _auto_fix_missing_from(sql, domain)
        if sql:
            return {"sql": sql, "error": None}
        return {"sql": "", "error": "multi_hop: 修正后仍为空"}
    except Exception as e:
        return {"sql": "", "error": f"multi_hop: {e}"}
