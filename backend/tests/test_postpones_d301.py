"""D-301: «Переносы сроков» на пульте — задачи, которые видит ЗГД; личные задачи сотрудников не попадают."""
from __future__ import annotations

import os
import tempfile
from app.calc.calendar import DEFAULT_CALENDAR as CAL
from datetime import date, timedelta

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


def _wd(d: date) -> date:
    while not CAL.is_workday(d):   # производственный календарь: новогодние праздники и переносы, как на сервере
        d += timedelta(days=1)
    return d


def _postpone_twice(c, email, tid, due):
    for _ in range(2):   # каждый перенос — на рабочий день позже прежнего срока (в праздники +3/+6 дней могли совпасть)
        due = _wd(due + timedelta(days=3))
        r = c.patch(f"/api/work-tasks/{tid}", headers=H(email), json={"due_on": due.isoformat(), "postpone_reason": "ждём"})
        assert r.status_code == 200, r.text


def test_postpones_visible_only():
    seed()
    with TestClient(app) as c:
        mgr = c.get("/api/auth/me", headers=H(MGR)).json()["id"]
        due = _wd(date.today() + timedelta(days=5))
        shared = c.post("/api/work-tasks", headers=H(GD), json={"title": "Общая с переносами D301", "assignee_ids": [mgr], "due_on": due.isoformat()}).json()
        _postpone_twice(c, MGR, shared["id"], due)
        own = c.post("/api/work-tasks", headers=H(MGR), json={"title": "Личная с переносами D301", "due_on": due.isoformat()}).json()
        _postpone_twice(c, MGR, own["id"], due)
        pp = c.get("/api/workplace/executive/analytics", headers=H(GD)).json()["postpones"]
        titles = [h["title"] for h in pp["hot"]]
        assert any("Общая с переносами D301" in t for t in titles)
        assert not any("Личная с переносами D301" in t for t in titles)
        assert any(r["month"] >= 2 for r in pp["people"])
