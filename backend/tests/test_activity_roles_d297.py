"""D-297: «Последняя активность» у ролей без реестра сделок — своя лента, без сумм, оплаты труда и просмотров личных данных."""
from __future__ import annotations

import os
import tempfile

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731


def test_role_feeds():
    seed()
    with TestClient(app) as c:
        scopes = {}
        for u in ("engineer", "office", "warranty", "payroll", "accountant", "manager"):
            r = c.get("/api/workplace/activity?limit=10", headers=H(f"{u}@example.com"))
            assert r.status_code == 200, u
            d = r.json()
            scopes[u] = d["scope"]
            for i in d["items"]:
                assert i["url"].startswith("/") and i["title"] and "author" in i
                if u != "manager":
                    assert not i["url"].startswith("/deals/")
                if u == "payroll":
                    assert not any(x in i["kind"] for x in ("pay_", "personal_view", "rate")), i["kind"]
        assert scopes["manager"] == "по сделкам, которые вы видите"
        assert scopes["engineer"] == "по вашим нарядам" and scopes["office"] == "по документам Канцелярии"
        assert len(set(scopes.values())) == 6
