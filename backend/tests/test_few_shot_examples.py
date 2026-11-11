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
    """按域渲染注入文本：各域只出现本域表名，不混入其他域示例。

    断言对象是**表名**而不是中文域特征词：早期用「客户经理」这类中文词，
    示例措辞一换就误报，而它想守住的其实是「别把 healthcare 示例注入 finance」，
    表名才是这件事的真实信号。
    """
    fin = fewshot.render_examples("finance")
    assert ("clients" in fin or "counterparties" in fin or "risk_metrics" in fin)
    assert "medical_staff" not in fin and "cdr_detail" not in fin

    hc = fewshot.render_examples("healthcare")
    assert "medical_encounters" in hc or "billing_transactions" in hc
    assert "monthly_bills" not in hc and "counterparties" not in hc

    tel = fewshot.render_examples("telecom")
    assert "cdr_detail" in tel or "customers" in tel
    assert "medical_encounters" not in tel and "risk_metrics" not in tel


# ─── 示例库不得与评测集重叠（防"把考卷答案写进提示词"）─────────────
# 背景：2026-11 审计发现 12 条启用示例中 11 条是基准题原题，其中 6 条 SQL
# 与金标准逐字相同——45 题的成绩因此虚高 13.3pp（84.4% vs 去泄漏后 71.1%）。
# 去泄漏后又用"列选择规则"（规则 6③/④）把分补回 6.7pp 至 77.8%，那是规则收益、
# 不是示例回归；示例库必须保持与两套评测集零重叠，不允许用加示例的方式提分。
# 这条测试是防回归闸门：以后任何人往示例库加题，只要撞上基准集/held-out 就红。

def _norm_q(s: str) -> str:
    import re as _re

    return _re.sub(r"[\s，。？?、（）()]", "", s).lower()


def _eval_questions() -> tuple[dict, dict]:
    import json

    root = Path(__file__).resolve().parent.parent.parent
    b = json.loads((root / "scripts" / "benchmark.json").read_text(encoding="utf-8"))
    h = json.loads((root / "scripts" / "benchmark_heldout.json").read_text(encoding="utf-8"))
    return (
        {_norm_q(q["question"]): q["id"] for q in b},
        {_norm_q(q["question"]): q["id"] for q in h},
    )


def test_no_example_duplicates_eval_question():
    """启用示例的问题不得与基准题/held-out 题同题"""
    bq, hq = _eval_questions()
    hits = []
    for r in fewshot.list_examples(enabled_only=True):
        k = _norm_q(r["question"])
        if k in bq:
            hits.append(f"示例{r['id']} = 基准题 {bq[k]}：{r['question']}")
        if k in hq:
            hits.append(f"示例{r['id']} = held-out {hq[k]}：{r['question']}")
    assert not hits, "示例库泄漏评测集：\n" + "\n".join(hits)


def test_example_gold_sql_not_copied_from_benchmark():
    """启用示例的 SQL 不得与任何基准题金标准逐字相同

    同题检测挡不住"换了问法但 SQL 照抄"——金标准 SQL 本身就是最强提示。
    """
    import json

    root = Path(__file__).resolve().parent.parent.parent
    bench = json.loads((root / "scripts" / "benchmark.json").read_text(encoding="utf-8"))
    gold = {_norm_q(q["expected_sql"]): q["id"] for q in bench}
    hits = []
    for r in fewshot.list_examples(enabled_only=True):
        gid = gold.get(_norm_q(r["sql"]))
        if gid:
            hits.append(f"示例{r['id']} 的 SQL 与基准题 {gid} 金标准逐字相同")
    assert not hits, "示例 SQL 抄袭金标准：\n" + "\n".join(hits)
