"""
Few-shot 示例正确性测试：FEW_SHOT_EXAMPLES 中每条示例 SQL 必须在
包含其主表的真实域库中可执行且非空——防止"示例本身就是错误 SQL"
（曾发生：示例1 统计医生不过滤医师，教坏 LLM）再次出现。
"""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.db import execute_query
from core.text2sql import FEW_SHOT_EXAMPLES
from api.ask import is_empty_result

# 示例涉及的表 → 所在域（按真实库归属）
TABLE_DOMAIN = {}
for domain in ("finance", "healthcare", "telecom"):
    import sqlite3
    conn = sqlite3.connect(f"file:data/{domain}.db?mode=ro", uri=True)
    for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        TABLE_DOMAIN[t] = domain
    conn.close()


def _example_sqls():
    """从 FEW_SHOT_EXAMPLES 文本解析 问题/SQL 对"""
    pairs = []
    for block in FEW_SHOT_EXAMPLES.strip().split("# 示例"):
        if "SQL:" not in block:
            continue
        sql = block.split("SQL:")[-1].strip()
        # 去掉示例块内可能的多行续行
        sql = sql.split("\n")[0].strip().rstrip(";")
        if sql:
            pairs.append(sql)
    return pairs


def test_few_shot_has_examples():
    assert len(_example_sqls()) >= 10


@pytest.mark.parametrize("sql", _example_sqls(),
                         ids=[f"ex{i}-{s[:28]}" for i, s in enumerate(_example_sqls())])
def test_few_shot_example_executes(sql):
    """示例 SQL 的主表必须存在于真实库且 SQL 可执行非空"""
    froms = re.findall(r"FROM\s+([a-z_]+)", sql, re.IGNORECASE)
    assert froms, f"示例无 FROM: {sql}"
    # 全部 FROM 表须在同一域（示例不允许跨域）
    domains = {TABLE_DOMAIN.get(t) for t in froms}
    assert len(domains) == 1 and None not in domains, \
        f"示例表 {froms} 不在同一真实库或不存在: {sql}"
    domain = domains.pop()
    try:
        r = execute_query(sql, domain=domain)
    except Exception as e:
        pytest.fail(f"示例 SQL 在 {domain} 执行失败: {sql}\n{e}")
    assert not is_empty_result(r["rows"]), f"示例 SQL 返回空: {sql}"
