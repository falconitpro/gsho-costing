"""D-302: «Сделать поручением» (только ЗГД, правила поручений, файлы и ссылка переходят) и задачи по сделке."""
from __future__ import annotations

import os
import tempfile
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
GD, MGR, SVC = "evgeniy@dobrov.pro", "manager@example.com", "service@example.com"


def test_to_assignment():
    seed()
    with TestClient(app) as c:
        mgr = c.get("/api/auth/me", headers=H(MGR)).json()["id"]
        due = (date.today() + timedelta(days=7)).isoformat()
        t = c.post("/api/work-tasks", headers=H(GD), json={"title": "Подготовить отчёт D302", "details": "детали", "assignee_ids": [mgr], "due_on": due}).json()
        c.post(f"/api/work-tasks/{t['id']}/files", headers=H(GD), files=[("files", ("отчёт.txt", b"x", "text/plain"))])
        body = {"assignee_id": mgr, "due_on": due, "expected_result": "", "priority": "high"}
        assert c.post(f"/api/work-tasks/{t['id']}/to-assignment", headers=H(GD), json=body).status_code == 422      # результат обязателен
        body["expected_result"] = "Отчёт в папке"
        assert c.post(f"/api/work-tasks/{t['id']}/to-assignment", headers=H(MGR), json=body).status_code == 403     # только ЗГД
        r = c.post(f"/api/work-tasks/{t['id']}/to-assignment", headers=H(GD), json=body)
        assert r.status_code == 200, r.text
        a = c.get(f"/api/management/assignments/{r.json()['assignment_id']}", headers=H(GD)).json()
        assert a["title"] == "Подготовить отчёт D302" and a["source_url"] == f"/tasks?t={t['id']}" and len(a["files"]) == 1
        d = c.get(f"/api/work-tasks/{t['id']}", headers=H(GD)).json()
        assert d["status"] == "cancelled" and d["assignment_id"] and any("поручение" in x["body"] for x in d["comment_list"])
        assert c.post(f"/api/work-tasks/{t['id']}/to-assignment", headers=H(GD), json=body).status_code == 409
        assert c.get("/api/work-tasks/meta", headers=H(GD)).json()["can_assign"] is True
        assert c.get("/api/work-tasks/meta", headers=H(MGR)).json()["can_assign"] is False


def test_deal_tasks_filter():
    seed()
    with TestClient(app) as c:
        cl = c.get("/api/refs/clients", headers=H(MGR)).json()[0]
        r = c.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "Участок D302"})
        assert r.status_code == 201, r.text
        deal = r.json()
        t = c.post("/api/work-tasks", headers=H(MGR), json={"title": "По сделке D302", "deal_id": deal["id"]}).json()
        other = c.post("/api/work-tasks", headers=H(MGR), json={"title": "Без сделки D302"}).json()
        ids = [x["id"] for x in c.get(f"/api/work-tasks?deal_id={deal['id']}", headers=H(MGR)).json()["items"]]
        assert t["id"] in ids and other["id"] not in ids
        assert t["id"] not in [x["id"] for x in c.get(f"/api/work-tasks?deal_id={deal['id']}", headers=H(SVC)).json()["items"]]   # чужая личная задача не видна
