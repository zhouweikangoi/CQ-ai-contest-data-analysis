"""上传/入库的内置域护栏

动机（真实风险）：内置域（finance/healthcare/telecom）是金标准 45 题与
1467 题交付结果的基准数据。演示前误传一个 Excel 进去，表结构、行数、口径
全变且不可回滚——比赛现场所有数字一夜之间对不上。
所以写入内置域必须显式 allow_builtin=true，把"手滑"挡在一步确认上。
"""
import io
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.upload import router as upload_router  # noqa: E402

app = FastAPI()
app.include_router(upload_router, prefix="/api")
client = TestClient(app)


def _fake_xlsx() -> dict:
    # 内容不重要：护栏在文件落盘之前就拦截，不会走到真正的解析
    return {"file": ("demo.xlsx", io.BytesIO(b"PK\x03\x04fake"), "application/vnd.ms-excel")}


# ── 1. 内置域默认拒绝 ──

@pytest.mark.parametrize("domain", ["finance", "healthcare", "telecom"])
def test_builtin_domain_rejected_by_default(domain):
    r = client.post("/api/upload", files=_fake_xlsx(), data={"domain": domain})
    assert r.status_code == 200
    err = r.json()["error"]
    assert err and "内置演示域" in err
    # 报错必须给出可操作的两条路，否则用户只会以为"坏了"
    assert "允许写入内置域" in err and "自定义域" in err


# ── 2. 显式确认后放行（用不存在的自定义域验证：能走到导入阶段即说明护栏已过） ──

def test_builtin_domain_allowed_with_explicit_flag(monkeypatch):
    """确认后不再被护栏拦住——用一个必然导入失败的文件，断言错误不是护栏文案"""
    captured = {}

    def fake_import_excel(path, domain, progress_tracker=None):
        captured["domain"] = domain
        return {"error": "模拟导入失败", "tables": []}

    monkeypatch.setattr("api.upload.import_excel", fake_import_excel)
    r = client.post("/api/upload", files=_fake_xlsx(),
                    data={"domain": "finance", "allow_builtin": "true"})
    assert captured.get("domain") == "finance"          # 确实走到了导入
    assert "内置演示域" not in (r.json()["error"] or "")  # 不是被护栏挡的


# ── 3. 自定义域不受影响 ──

def test_custom_domain_not_blocked(monkeypatch):
    captured = {}

    def fake_import_csv(path, domain, table_name, progress_tracker=None):
        captured["domain"] = domain
        return {"error": "模拟导入失败", "tables": []}

    monkeypatch.setattr("api.upload.import_csv", fake_import_csv)
    monkeypatch.setattr("api.upload.register_custom_domain", lambda k, l: None)
    r = client.post(
        "/api/upload",
        files={"file": ("data.csv", io.BytesIO(b"a,b\n1,2\n"), "text/csv")},
        data={"domain": "finance", "custom_domain_name": "我的测试域"},
    )
    assert captured.get("domain") == "我的测试域"
    assert "内置演示域" not in (r.json()["error"] or "")


# ── 4. import-db 同样受管 ──

def test_import_db_builtin_rejected():
    r = client.post("/api/import-db", json={
        "db_type": "mysql", "database": "x", "domain": "finance",
    })
    assert "内置演示域" in (r.json()["error"] or "")
