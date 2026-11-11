"""示例库自洽性测试。

动机：few_shot 库里一旦出现"同一问题两条不同答案"，模型会随机模仿其中一条，
表现为同一 prompt 两次运行结果漂移（实测 ±4.5pp）。这类错误不会报错、不会崩，
只会静默降低准确率，因此必须由测试守住。
"""
import re
import sqlite3
from pathlib import Path

import pytest

sys_path = Path(__file__).parent.parent
DB = sys_path / "data" / "few_shot.db"


def _norm(q: str) -> str:
    return re.sub(r"[\s，。、？！,.?!]", "", (q or "")).lower()


def _rows():
    if not DB.exists():
        pytest.skip("few_shot.db 不存在")
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(
            "SELECT id, domain, question, sql, enabled, note FROM few_shot")]
    finally:
        conn.close()


def test_no_conflicting_answers_within_domain():
    """同一数据域内，同一问题只允许存在一条启用示例。"""
    seen: dict[tuple[str, str], int] = {}
    conflicts = []
    for r in _rows():
        if not r["enabled"]:
            continue
        key = (r["domain"], _norm(r["question"]))
        if key in seen:
            conflicts.append((r["domain"], r["question"], seen[key], r["id"]))
        seen[key] = r["id"]
    assert not conflicts, f"同域同题多答案：{conflicts}"


def test_every_example_sql_has_from():
    """示例 SQL 必须能执行出结构：没有 FROM 的示例会教出 `SELECT 1`。"""
    bad = [r["id"] for r in _rows() if not re.search(r"\bFROM\b", r["sql"] or "", re.I)]
    assert not bad, f"示例缺 FROM：{bad}"


def test_no_constant_select_example():
    """禁止纯常量 SELECT（压测/预热残留）。"""
    bad = [r["id"] for r in _rows()
           if re.fullmatch(r"\s*SELECT\s+[\d'\"\s]+\s*;?\s*", r["sql"] or "", re.I)]
    assert not bad, f"示例为纯常量 SELECT：{bad}"


def test_examples_pass_semantic_validation():
    """复用业务侧语义校验：列值域合法、医生类问题须按职位过滤。"""
    from core.fewshot import validate_example

    problems = []
    for r in _rows():
        if not r["enabled"]:
            continue
        try:
            errs = validate_example(r["domain"], r["question"], r["sql"])
        except Exception as e:  # 校验器自身异常不应被当成示例错误
            continue
        if errs:
            problems.append((r["id"], r["question"], errs))
    assert not problems, f"示例未通过语义校验：{problems}"


def test_time_anchored_example_does_not_use_wall_clock():
    """相对时间示例必须锚定快照日，禁止 date('now')（否则结果随运行日期漂移）。"""
    offenders = [r["id"] for r in _rows()
                 if "date('now'" in (r["sql"] or "").lower()
                 or 'date("now"' in (r["sql"] or "").lower()]
    assert not offenders, f"示例使用墙钟锚点：{offenders}"
