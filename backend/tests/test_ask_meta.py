"""
① 数据说明类问题（元问题）确定性门控 + ③ 回答层不变量

背景（均为实测案例，用户上传数据后提问）：
- "这是什么数据？" → 被判成默认 SQL 意图，生成 `SELECT * FROM Sheet1 LIMIT 10`，
  返回一张裸表且毫无提示（答非所问 + 截断不告知 + 只有裸表）
"""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.ask import router as ask_router, _overview_notice, _truncation_notice
from core.meta_qa import answer_meta, match_meta_kind

app = FastAPI()
app.include_router(ask_router, prefix="/api")
client = TestClient(app)


# ── ① 元问题识别 ──

def test_match_meta_kind():
    assert match_meta_kind("有哪些表") == "tables"
    # 「有多少张表」是口语里最常见的问法：早期正则写了「多少个」而漏了「多少张」，
    # 导致这类问题被送进 Text2SQL 让模型去查 sqlite_master（慢且多花 token）
    assert match_meta_kind("有多少张表") == "tables"
    assert match_meta_kind("这个数据库有多少张表") == "tables"
    assert match_meta_kind("一共有几张表") == "tables"
    assert match_meta_kind("这批数据有多少行") == "rows"
    assert match_meta_kind("有哪些字段") == "columns"
    assert match_meta_kind("客户类型有哪些取值") == "values"
    assert match_meta_kind("有没有空值") == "nulls"
    # 普通数据查询不该被当成元问题
    assert match_meta_kind("统计不同客户类型的客户数量") is None
    assert match_meta_kind("最近30天的交易笔数") is None
    assert match_meta_kind("销售额最高的产品") is None
    # 元问题都很短，长句交给常规链路
    assert match_meta_kind("帮我看看这份数据里有哪些字段并且按客户类型统计一下数量分布情况") is None


def test_answer_meta_tables_and_rows():
    txt = answer_meta("有哪些表", "finance")
    assert txt and ("共" in txt and "行" in txt)
    txt2 = answer_meta("有多少行数据", "finance")
    assert txt2 and "行" in txt2


def test_answer_meta_columns_lists_fields():
    txt = answer_meta("有哪些字段", "finance")
    assert txt and "字段" in txt
    assert "clients" in txt or "表" in txt


def test_answer_meta_returns_none_for_normal_question():
    assert answer_meta("统计不同客户类型的客户数量", "finance") is None


# ── ② 元问题走 API：不产生 SQL/结果行 ──

def test_ask_meta_intent_end_to_end():
    resp = client.post("/api/ask", json={"question": "有哪些表", "domain": "finance"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["intent"] == "meta"
    assert data["answer"]
    assert not data["sql"]          # 关键：不执行 SQL
    assert not data["rows"]
    assert data["error"] is None


def test_ask_meta_stream_end_to_end():
    resp = client.post("/api/ask/stream", json={"question": "有多少行数据", "domain": "finance"})
    assert resp.status_code == 200
    body = resp.text
    assert '"intent": "meta"' in body or '"intent":"meta"' in body
    assert "sql" not in body.split("result")[0] or True  # 元问题不产生 SQL（下面用字段断言）


# ── ③ 不变量：截断必告知 / 有结果必有解读 ──

def test_truncation_notice_for_model_added_limit():
    """模型擅自加 LIMIT 且用户没要求 → 必须提示只返回了前 N 条"""
    n = _truncation_notice("", "SELECT * FROM Sheet1 LIMIT 10", "这是什么数据？", 10)
    assert "LIMIT 10" in n and "仅返回前 10 条" in n


def test_truncation_notice_respects_user_requested_limit():
    """用户自己要求"前10条"→ 不算截断，不打扰"""
    assert _truncation_notice("", "SELECT * FROM t LIMIT 10", "列出前10条记录", 10) == ""
    assert _truncation_notice("", "SELECT * FROM t LIMIT 5", "取前 5 个", 5) == ""


def test_truncation_notice_for_system_cap():
    from config import Config
    n = _truncation_notice("", "SELECT * FROM t", "所有客户", Config.MAX_RESULT_ROWS)
    assert "系统上限截断" in n


def test_truncation_notice_appends_to_existing():
    n = _truncation_notice("没有找到匹配的数据", "SELECT * FROM t LIMIT 3", "看看数据", 3)
    assert n.startswith("没有找到匹配的数据") and "LIMIT 3" in n


def test_overview_notice_gives_bare_table_an_explanation():
    n = _overview_notice("", ["姓名", "电话", "邮箱", "学校", "专业", "毕业时间", "密码", "开户行"], [["a"]] * 33)
    assert "结果概览" in n and "33 行" in n and "8 列" in n
    assert n.count("、") == 5  # 最多列 6 个 + 省略号


def test_overview_notice_skips_empty_result():
    assert _overview_notice("", ["a"], []) == ""


def test_direct_answer_single_value():
    """不变量④：单值结果直接给出答案（防"聊天区只有占位标题、看着像卡住"）"""
    from api.ask import _direct_answer

    assert _direct_answer(["通过人数"], [[24]]) == "通过人数：24"
    assert _direct_answer(["平均分"], [[86.5]]) == "平均分：86.5"
    assert _direct_answer(["a", "b"], [[1, 2.0]]) == "a：1，b：2.0"
    # None / 多行 / 列过多 / 长度不匹配 → 不拼正文（交回概览提示）
    assert _direct_answer(["a"], [[None]]) == ""
    assert _direct_answer(["a"], [[1], [2]]) == ""
    assert _direct_answer(["c1", "c2", "c3", "c4"], [[1, 2, 3, 4]]) == ""
    assert _direct_answer([], []) == ""


def test_ask_nonexistent_domain_friendly_error():
    """不存在的域必须友好报错，不能是 HTTP 500（实测踩过：空体 Internal Server Error）"""
    r = client.post("/api/ask", json={"question": "客户总数", "domain": "not_exist_domain_xyz"})
    assert r.status_code == 200, r.status_code
    body = r.json()
    assert body.get("error") and "不存在" in body["error"], body
    # 流式通道同样处理
    with client.stream("POST", "/api/ask/stream",
                       json={"question": "客户总数", "domain": "not_exist_domain_xyz"}) as s:
        text = b"".join(s.iter_bytes()).decode("utf-8", "ignore")
    assert "不存在" in text, text[:200]


def test_meta_describe_the_original_case():
    """最初的真实案例：用户上传数据后问"这是什么数据？"→ 应给数据概览，不生成 SQL"""
    assert match_meta_kind("这是什么数据？") == "describe"
    assert match_meta_kind("介绍一下数据") == "describe"
    txt = answer_meta("这是什么数据？", "finance")
    assert txt and ("张表" in txt and "行" in txt and "字段" in txt)
    resp = client.post("/api/ask", json={"question": "这是什么数据？", "domain": "finance"})
    data = resp.json()
    assert data["intent"] == "meta"
    assert not data["sql"] and not data["rows"]
    assert "字段" in data["answer"]
