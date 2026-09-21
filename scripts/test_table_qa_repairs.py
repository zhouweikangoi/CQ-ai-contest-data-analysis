"""
table_qa 多跳增强的确定性逻辑单元测试（不调 LLM）

覆盖：_extract_sql 提取、_repair_sql 三类修复、修复后 SQL 真实可执行
"""
import sqlite3
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

from core.table_qa import _extract_sql, _repair_sql, parse_table, get_table_text  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {detail}")


print("== _extract_sql ==")
check("完整代码块", _extract_sql("```sql\nSELECT 1\n```") == "SELECT 1")
check("截断代码块", _extract_sql("```sql\nSELECT a, b FROM t WHERE x = 1 AND").startswith("SELECT a, b"))
check("WITH开头", _extract_sql("WITH c AS (SELECT 1) SELECT * FROM c") .startswith("WITH"))
check("SELECT裸文本", _extract_sql("SELECT count(*) FROM t;") == "SELECT count(*) FROM t")
check("纯解释文本返回空", _extract_sql("这道题需要先计算平均值，然后再...") == "")

print("== _repair_sql：作用域修复（题1 JobRole）==")
df = pd.DataFrame({"JobRole": ["a"], "Department": ["b"], "Attrition": ["Yes"]})
sql = "WITH x AS (SELECT JobRole FROM t GROUP BY JobRole) SELECT t.JobRole FROM x"
fixed, note = _repair_sql(sql, df, "no such column: t.JobRole")
check("去前缀", "t.JobRole" not in fixed and "SELECT JobRole FROM x" in fixed, f"note={note}")

# 修复后的 SQL 应真实可执行
conn = sqlite3.connect(":memory:")
pd.DataFrame({"JobRole": ["a", "b"], "Department": ["d1", "d2"]}).to_sql("t", conn, index=False)
conn.execute("CREATE TABLE x AS SELECT JobRole FROM t GROUP BY JobRole")
try:
    conn.execute(fixed).fetchall()
    check("修复后可执行", True)
except Exception as e:
    check("修复后可执行", False, str(e))

print("== _repair_sql：列名幻觉纠正 ==")
df2 = pd.DataFrame({"PercentSalaryHike": [1.0], "Job Role": ["x"], "JobRole": ["y"]})
fixed, note = _repair_sql(
    "SELECT Job_Role FROM t WHERE Percenthike > 5",
    df2, "no such column: Job_Role")
check("归一化匹配 Job_Role→JobRole", '"JobRole"' in fixed, f"note={note} fixed={fixed}")
# 前缀截断型幻觉（LLM 常把长列名写短）→ 就近纠正到最短前缀候选
fixed, note = _repair_sql(
    "SELECT PercentSalary FROM t",
    df2, "no such column: PercentSalary")
check("前缀匹配 PercentSalary→PercentSalaryHike", '"PercentSalaryHike"' in fixed, f"note={note}")

print("== _repair_sql：全角引号（题2）==")
df3 = pd.DataFrame({"民族": ["a"], "采矿业-小计": [1.0]})
conn3 = sqlite3.connect(":memory:")
pd.DataFrame({"民族": ["a", "电力、热力"]}).to_sql("t", conn3, index=False)
# 全角包裹的真实列名 → 双引号标识符
fixed, note = _repair_sql('SELECT “民族” FROM t', df3, 'no such column: “民族”')
check("全角列名→双引号", '"民族"' in fixed and "“" not in fixed, f"note={note}")
# 半角开+全角闭的字符串值 → 单引号（复现题2的 unrecognized token）
bad_sql = 'SELECT * FROM t WHERE 民族 = "电力、热力”'
fixed, note = _repair_sql(bad_sql, df3, 'unrecognized token: ""电力、热”"')
check("混搭引号→单引号字符串", "'电力、热力'" in fixed and "”" not in fixed, f"note={note} fixed={fixed}")
try:
    conn3.execute(fixed).fetchall()
    check("混搭引号修复后可执行", True)
except Exception as e:
    check("混搭引号修复后可执行", False, str(e))
# 全角包裹的非列名 → 字符串值
fixed, note = _repair_sql('SELECT * FROM t WHERE 民族 = “电力”', df3, 'no such column: “电力”')
check("全角字符串→单引号", "'电力'" in fixed, f"note={note}")
# 双写双引号
fixed, note = _repair_sql('SELECT ""民族"" FROM t', df3, 'near """": syntax error')
check("双写双引号→单个", '"民族"' in fixed and '""' not in fixed, f"note={note}")

print("== 真实失败题的表结构回归 ==")
for qid, err in [
    ("1ea5382c94324f3", "no such column: t.JobRole"),
    ("3c19fe35126d449", "no such column: t.地区生产总值"),
]:
    t = get_table_text("multi_step", qid)
    dfq = parse_table(t)
    sql = f'WITH c AS (SELECT x FROM t) SELECT t.{ "JobRole" if "JobRole" in err else "地区生产总值"} FROM c'
    fixed, note = _repair_sql(sql, dfq, err)
    check(f"{qid[:6]} 去前缀", "t." not in fixed.split("FROM c")[0].replace("FROM t", ""), f"note={note}")

print(f"\n结果: {PASS} pass / {FAIL} fail")
sys.exit(1 if FAIL else 0)
