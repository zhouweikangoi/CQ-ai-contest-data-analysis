"""
Few-shot 示例质量测试（DB 驱动，seed 内置示例后验证）：
1. 可执行且非空：每条启用示例 SQL 在其归属域真实库执行返回非空
2. 语义正确性：validate_example（值域预检 + 医生须过滤医师）——
   语义不通过的示例在 seed 时被自动禁用，测试断言"启用条目语义全过"
   （堵"示例本身是错误 SQL 教坏 LLM"的漏洞：旧示例1 会被 validate
   判失败 → 禁用 → 不再注入 prompt；修好后语义校验通过 → 启用）
"""
import re
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import Config  # noqa: E402
from core.db import execute_query  # noqa: E402
from core import fewshot  # noqa: E402
from api.ask import is_empty_result  # noqa: E402

# seed 幂等（表空才入库），测试基于 DB 实际条目
fewshot.seed_from_builtin()


def _table_domain(sql: str) -> str | None:
    for m in re.finditer(r"(?:FROM|JOIN)\s+([A-Za-z_]\w*)", sql, re.IGNORECASE):
        t = m.group(1).lower()
        for dom in ("finance", "healthcare", "telecom"):
            # 绝对路径（不依赖 cwd，仓库根目录/IDE 里跑同样通过）
            c = sqlite3.connect(f"file:{Config.get_db_path(dom)}?mode=ro", uri=True)
            hit = c.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()
            c.close()
            if hit:
                return dom
    return None


def test_enabled_examples_pass_semantic_validation():
    """启用示例必须全部通过语义校验（不通过者应已被 seed 禁用）"""
    for r in fewshot.list_examples(enabled_only=True):
        probs = fewshot.validate_example(r["domain"], r["question"], r["sql"])
        assert not probs, f"启用示例语义校验失败: {r['question']} -> {probs}"


@pytest.mark.parametrize(
    "row", fewshot.list_examples(enabled_only=True),
    ids=[f"ex{r['id']}-{r['question'][:12]}" for r in fewshot.list_examples(enabled_only=True)])
def test_example_executes_nonempty(row):
    """启用示例在其归属域真实库可执行且结果非空"""
    domain = _table_domain(row["sql"]) or row["domain"]
    assert domain, f"示例主表无法归属域: {row['sql']}"
    try:
        r = execute_query(row["sql"], domain=domain)
    except Exception as e:
        pytest.fail(f"示例 SQL 执行失败({domain}): {row['sql']}\n{e}")
    assert not is_empty_result(r["rows"]), f"示例 SQL 返回空: {row['sql']}"


def test_render_per_domain():
    """按域渲染注入文本：finance 域不应混入 healthcare 专属示例"""
    fin = fewshot.render_examples("finance")
    assert "客户经理" in fin and "medical_staff" not in fin
