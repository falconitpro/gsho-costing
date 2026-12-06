"""D-296: пульт — «Мои решения», аналитика (конверсия, сервис); рабочие места делопроизводителя и специалиста по гарантии."""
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
GD, MGR = "evgeniy@dobrov.pro", "manager@example.com"


def test_decisions_and_analytics():
    seed()
    with TestClient(app) as c:
        x = c.get("/api/workplace/executive?fresh=1", headers=H(GD)).json()["executive"]
        keys = [g["key"] for g in x["decisions"]]
        assert keys == ["visas", "docs", "asg_review", "asg_blocked", "questions"]
        for g in x["decisions"]:
            assert g["count"] >= len(g["items"]) and len(g["items"]) <= 4 and g["url"].startswith("/")
        assert [k["key"] for k in x["kpis"]][0] == "revenue_plan"      # порядок показателей не тронут
        a = c.get("/api/workplace/executive/analytics", headers=H(GD))
        assert a.status_code == 200
        a = a.json()
        assert [s["code"] for s in a["conversion"]] == ["request", "calc", "kp", "won"]
        cnt = [s["count"] for s in a["conversion"]]
        assert cnt == sorted(cnt, reverse=True) and cnt[0] == a["deals"] and a["conversion"][0]["pct"] is None
        assert {"open", "overdue", "requests_new", "machine_down", "rows"} <= set(a["service"])
        assert c.get("/api/workplace/executive/analytics", headers=H(MGR)).status_code == 403


def test_clerk_and_warranty_workplaces():
    seed()
    with TestClient(app) as c:
        o = c.get("/api/workplace", headers=H("office@example.com")).json()
        assert o["user"]["role"] == "clerk"
        assert [k["title"] for k in o["kpis"]][:3] == ["Документы в работе", "Срок исполнения истёк", "Ознакомление не завершено"]
        assert "deals" not in o["layout"]["order"] and "funnel" not in o["layout"]["order"]
        assert {q["title"] for q in o["quick"]} >= {"Входящие", "На контроле"} and "Договор" not in {q["title"] for q in o["quick"]}
        w = c.get("/api/workplace", headers=H("warranty@example.com")).json()
        assert w["user"]["role"] == "warranty" and w["kpis"][0]["title"] == "Гарантийные дела"
        assert not any("Воронка" in k["title"] for k in w["kpis"])
