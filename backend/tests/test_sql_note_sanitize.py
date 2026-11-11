"""口径注释规范化：禁止模型自造维度等价

真实案例：问"统计性别为女的客户数量"，clients 表没有性别字段，模型改用
client_type 统计（正确），但在 SQL 注释里补了一句

    -- 说明: 数据无「性别」字段，已改用「客户类型」统计（个人客户近似代表女性客户口径）

这句"近似代表"是模型自己发明的等价关系，会原样展示给用户——等于系统替用户
认下了"个人客户 = 女性客户"这个并不成立的口径。护栏只处理注释行，不动 SQL
主体，对查询结果零影响。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.text2sql import NEUTRAL_NOTE, sanitize_sql_note  # noqa: E402


def test_removes_self_made_equivalence_in_parentheses():
    sql = ("SELECT client_type, COUNT(*) FROM clients GROUP BY client_type\n"
           "-- 说明: 数据无「性别」字段，已改用「客户类型」统计（个人客户近似代表女性客户口径）")
    out = sanitize_sql_note(sql)
    assert "近似代表" not in out
    assert "个人客户" not in out
    # 事实层披露必须保留
    assert "数据无「性别」字段，已改用「客户类型」统计" in out


def test_keeps_plain_note_untouched():
    sql = ("SELECT client_type, COUNT(*) FROM clients GROUP BY client_type\n"
           "-- 说明: 数据无「职业」字段，已改用「客户类型」统计")
    assert sanitize_sql_note(sql) == sql


def test_residual_equivalence_replaced_with_neutral_note():
    """括号外的等价断言无法安全裁剪 → 整行换成不承诺任何等价关系的中性表述"""
    sql = "SELECT 1\n-- 说明: 无城市字段，用客户类型等同于城市维度"
    out = sanitize_sql_note(sql)
    assert out.endswith(NEUTRAL_NOTE)
    assert "等同于" not in out


def test_sql_body_never_modified():
    sql = ("SELECT client_type, COUNT(*) FROM clients WHERE client_type = '个人'\n"
           "-- 说明: 数据无「性别」字段，已改用「客户类型」统计（近似代表女性）")
    out = sanitize_sql_note(sql)
    assert out.splitlines()[0] == "SELECT client_type, COUNT(*) FROM clients WHERE client_type = '个人'"


def test_noop_when_no_note():
    assert sanitize_sql_note("SELECT COUNT(*) FROM clients") == "SELECT COUNT(*) FROM clients"
    assert sanitize_sql_note("") == ""


def test_multiple_note_lines():
    sql = ("SELECT 1\n-- 说明: 数据无「城市」，已改用「客户类型」统计\nSELECT 2\n"
           "-- 说明: 数据无「星座」，已改用「风险等级」统计（视为等价维度）")
    out = sanitize_sql_note(sql)
    assert "视为等价" not in out
    assert "已改用「客户类型」统计" in out
    assert "已改用「风险等级」统计" in out
