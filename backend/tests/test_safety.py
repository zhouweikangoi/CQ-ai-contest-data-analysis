"""SQL 三层安全链单元测试（S1 正则 / S2 语法 / S3 dry-run）"""
import sqlite3

import pytest

from core.safety import s1_regex_check, s2_sqlparse_check, s3_dry_run, validate_sql


# ── S1: 禁止关键词 ──
@pytest.mark.parametrize("sql", [
    "SELECT * FROM t; DROP TABLE users",
    "DELETE FROM users",
    "INSERT INTO t VALUES (1)",
    "UPDATE t SET a = 1",
    "ALTER TABLE t ADD COLUMN x",
    "TRUNCATE TABLE t",
    "CREATE TABLE x (id INT)",
])
def test_s1_forbidden(sql):
    ok, err = s1_regex_check(sql)
    assert ok is False
    assert "禁止" in err


def test_s1_case_insensitive():
    ok, _ = s1_regex_check("select * from t; drop table x")
    assert ok is False


def test_s1_word_boundary():
    """词边界：DELETED 不应命中 DELETE"""
    ok, _ = s1_regex_check("SELECT * FROM deleted_records")
    assert ok is True


def test_s1_allows_select():
    ok, _ = s1_regex_check("SELECT * FROM t WHERE amount > 100")
    assert ok is True


# ── S2: 语法类型校验 ──
def test_s2_empty_or_junk():
    assert s2_sqlparse_check("")[0] is False
    assert s2_sqlparse_check(";;;")[0] is False


@pytest.mark.parametrize("sql", [
    "INSERT INTO t VALUES (1)",
    "UPDATE t SET a = 1",
    "BEGIN TRANSACTION",
    "BEGIN",
])
def test_s2_rejects_mutation(sql):
    ok, err = s2_sqlparse_check(sql)
    assert ok is False
    assert "不支持" in err


@pytest.mark.parametrize("sql", [
    "SELECT * FROM t",
    "WITH x AS (SELECT 1) SELECT * FROM x",
    "EXPLAIN SELECT * FROM t",
    "PRAGMA table_info(t)",
])
def test_s2_allows_read_only(sql):
    ok, err = s2_sqlparse_check(sql)
    assert ok is True, err


# ── S3: dry-run（使用临时库，不依赖真实数据） ──
@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    from config import Config
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    db_path = tmp_path / "finance.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE t (id INTEGER, name TEXT)")
    conn.execute("INSERT INTO t VALUES (1, 'a')")
    conn.commit()
    conn.close()
    return db_path


def test_s3_valid_sql(tmp_db):
    ok, err = s3_dry_run("SELECT * FROM t")
    assert ok is True, err


def test_s3_missing_table(tmp_db):
    ok, err = s3_dry_run("SELECT * FROM missing_table")
    assert ok is False
    assert "校验失败" in err


def test_s3_explain_not_nested(tmp_db):
    ok, err = s3_dry_run("EXPLAIN SELECT * FROM t")
    assert ok is True, err


def test_s3_catches_bad_syntax(tmp_db):
    """sqlparse 宽松放行的坏语法由 S3 EXPLAIN 拦截"""
    ok, err = s3_dry_run("SELECT FROM WHERE")
    assert ok is False


# ── 完整链路 ──
def test_validate_chain(tmp_db):
    ok, err = validate_sql("SELECT * FROM t")
    assert ok is True

    ok, err = validate_sql("DROP TABLE t")
    assert ok is False and "[S1]" in err

    ok, err = validate_sql("INSERT INTO t VALUES (2)")
    assert ok is False and "[S1]" in err  # S1 前置拦截

    ok, err = validate_sql("BEGIN TRANSACTION")
    assert ok is False and "[S2]" in err  # S2 拦截非查询语句

    ok, err = validate_sql("SELECT * FROM nope")
    assert ok is False and "[S3]" in err

    ok, err = validate_sql("SELECT FROM WHERE")
    assert ok is False and "[S3]" in err
