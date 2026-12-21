"""D-298: раздел «Задачи» — видимость (автор, исполнители, наблюдатели), права, перенос срока, файлы, импорт задачника."""
from __future__ import annotations

import json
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
GD, MGR, CD, SVC = "evgeniy@dobrov.pro", "manager@example.com", "cd@example.com", "service@example.com"


def _uid(c, email):
    return c.get("/api/auth/me", headers=H(email)).json()["id"]


def _workday(d: date) -> date:
    # рабочий день по производственному календарю CRM (праздники и переносы), а не только пн–пт: иначе в конце декабря
    # сроки попадают на 31.12 и январские праздники, и CRM сдвигает разные даты на один и тот же рабочий день
    from app.calc.calendar import DEFAULT_CALENDAR
    while not DEFAULT_CALENDAR.is_workday(d):
        d += timedelta(days=1)
    return d


def test_visibility_rights_and_postpone():
    seed()
    with TestClient(app) as c:
        mgr, cd = _uid(c, MGR), _uid(c, CD)
        due = _workday(date.today() + timedelta(days=10))
        t = c.post("/api/work-tasks", headers=H(GD), json={"title": "Проверить договор", "assignee_ids": [mgr], "watcher_ids": [cd],
                                                          "due_on": due.isoformat(), "priority": "high"}).json()
        assert t["kind"] == "delegated" and t["can_edit"] and t["assignees"]
        # исполнитель видит, третий — нет; наблюдатель видит, но не правит статус
        assert c.get(f"/api/work-tasks/{t['id']}", headers=H(MGR)).json()["kind"] == "to_me"
        assert c.get(f"/api/work-tasks/{t['id']}", headers=H(SVC)).status_code == 404
        assert c.get(f"/api/work-tasks/{t['id']}", headers=H(CD)).json()["kind"] == "watch"
        assert c.patch(f"/api/work-tasks/{t['id']}", headers=H(CD), json={"status": "done"}).status_code == 403
        # исполнитель: статус — да, название — нет, отмена — нет, перенос — только с причиной
        assert c.patch(f"/api/work-tasks/{t['id']}", headers=H(MGR), json={"title": "x"}).status_code == 403
        assert c.patch(f"/api/work-tasks/{t['id']}", headers=H(MGR), json={"status": "cancelled"}).status_code == 403
        later = _workday(due + timedelta(days=3))
        assert c.patch(f"/api/work-tasks/{t['id']}", headers=H(MGR), json={"due_on": later.isoformat()}).status_code == 422
        r = c.patch(f"/api/work-tasks/{t['id']}", headers=H(MGR), json={"due_on": later.isoformat(), "postpone_reason": "ждём ответа клиента"}).json()
        assert r["postpone_count"] == 1 and r["first_due_on"] == due.isoformat()
        assert any("перенесён" in x["body"] and "ждём ответа" in x["body"] for x in r["comment_list"])
        r = c.patch(f"/api/work-tasks/{t['id']}", headers=H(MGR), json={"status": "done"}).json()
        assert r["status"] == "done" and r["completed_at"] and any(x["body"].startswith("Статус:") for x in r["comment_list"])
        # личная задача менеджера ЗГД не видна
        own = c.post("/api/work-tasks", headers=H(MGR), json={"title": "Личное"}).json()
        assert own["kind"] == "own" and c.get(f"/api/work-tasks/{own['id']}", headers=H(GD)).status_code == 404
        assert all(x["id"] != own["id"] for x in c.get("/api/work-tasks", headers=H(GD)).json()["items"])
        # удалить может только автор
        assert c.delete(f"/api/work-tasks/{t['id']}", headers=H(MGR)).status_code == 403
        assert c.delete(f"/api/work-tasks/{t['id']}", headers=H(GD)).status_code == 200
        # срок на субботу — на пятницу
        sat = date.today() + timedelta(days=(5 - date.today().weekday()) % 7 + 7)
        s = c.post("/api/work-tasks", headers=H(MGR), json={"title": "Срок на выходной", "due_on": sat.isoformat()}).json()
        assert date.fromisoformat(s["due_on"]).weekday() < 5


def test_comments_files_count():
    seed()
    with TestClient(app) as c:
        mgr = _uid(c, MGR)
        t = c.post("/api/work-tasks", headers=H(GD), json={"title": "С файлом", "assignee_ids": [mgr], "due_on": date.today().isoformat()}).json()
        r = c.post(f"/api/work-tasks/{t['id']}/comments", headers=H(MGR), json={"body": "Принял"}).json()
        assert r["comment_list"][-1]["body"] == "Принял" and r["comment_list"][-1]["mine"] is True
        r = c.post(f"/api/work-tasks/{t['id']}/files", headers=H(MGR), files=[("files", ("отчёт.txt", b"hello", "text/plain"))])
        assert r.status_code == 200, r.text
        f = r.json()["file_list"][0]
        assert c.get(f"/api/work-tasks/{t['id']}/files/{f['id']}", headers=H(GD)).content == b"hello"
        assert c.get(f"/api/work-tasks/{t['id']}/files/{f['id']}", headers=H(SVC)).status_code == 404
        assert c.get("/api/work-tasks/count", headers=H(MGR)).json()["open"] >= 1
        todo = c.get("/api/workplace", headers=H(MGR)).json()["todo"]
        assert any(x["kind"] == "work_task" and x["url"] == f"/tasks?t={t['id']}" for x in todo)


def test_import_zadachi_rules(tmp_path):
    """Импорт: правила видимости как в задачнике, повтор не дублирует, несопоставленный сотрудник — остановка."""
    seed()
    from scripts.import_zadachi import run
    with TestClient(app) as c:
        mgr_name = c.get("/api/auth/me", headers=H(MGR)).json()["display_name"].split(" (")[0]
        cd_name = c.get("/api/auth/me", headers=H(CD)).json()["display_name"].split(" (")[0]
    (tmp_path / "files" / "tasks" / "2").mkdir(parents=True)
    (tmp_path / "files" / "tasks" / "2" / "a.txt").write_bytes(b"abc")
    base = {"created_at": "2026-11-01T10:00:00.000Z", "details": "", "project": "П", "priority": "medium", "status": "new", "due_date": "2026-12-10",
            "original_due_date": "2026-12-01", "postpone_count": 1, "completed_at": None, "estimate_minutes": None, "with_admin": 0}
    data = {"tasks": [
        {**base, "id": 901, "title": "своя ЗГД", "kind": "own", "assignee": "", "created_by": None},
        {**base, "id": 902, "title": "поручение", "kind": "delegated", "assignee": f"{mgr_name}, {cd_name}", "created_by": None},
        {**base, "id": 903, "title": "личная менеджера", "kind": "own", "assignee": mgr_name, "created_by": mgr_name},
        {**base, "id": 904, "title": "руководителю", "kind": "own", "assignee": "", "created_by": mgr_name},
        {**base, "id": 905, "title": "коллеге", "kind": "delegated", "assignee": cd_name, "created_by": mgr_name},
        {**base, "id": 906, "title": "коллеге и руководителю", "kind": "delegated", "assignee": cd_name, "created_by": mgr_name, "with_admin": 1}],
        "comments": [{"id": 1, "task_id": 902, "author": "me", "body": "Срочно", "created_at": "2026-11-02T10:00:00Z"},
                     {"id": 2, "task_id": 902, "author": mgr_name, "body": "Ок", "created_at": "2026-11-02T11:00:00Z"}],
        "attachments": [{"id": 1, "task_id": 902, "pathname": "tasks/2/a.txt", "name": "a.txt", "content_type": "text/plain", "kind": "file",
                         "created_at": "2026-11-02T10:00:00Z", "added_by": None}],
        "meetings": 0, "inbound_emails": 0, "people": {}, "users": {}, "me_email": "evgeniy@dobrov.pro"}
    p = tmp_path / "export.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert run(str(p), str(tmp_path / "files"), yes=True) == 0
    assert run(str(p), str(tmp_path / "files"), yes=True) == 0      # повтор не дублирует
    with TestClient(app) as c:
        vis = lambda email: {x["title"] for x in c.get("/api/work-tasks", headers=H(email)).json()["items"] if x["title"] in {t["title"] for t in data["tasks"]}}   # noqa: E731
        assert vis(GD) == {"своя ЗГД", "поручение", "руководителю", "коллеге и руководителю"}
        assert vis(MGR) == {"поручение", "личная менеджера", "руководителю", "коллеге", "коллеге и руководителю"}
        assert vis(CD) == {"поручение", "коллеге", "коллеге и руководителю"}
        t = next(x for x in c.get("/api/work-tasks", headers=H(GD)).json()["items"] if x["title"] == "поручение")
        d = c.get(f"/api/work-tasks/{t['id']}", headers=H(GD)).json()
        assert d["seq"] == 902 and len(d["comment_list"]) == 2 and len(d["file_list"]) == 1 and d["postpone_count"] == 1
    data["tasks"].append({**base, "id": 907, "title": "чужой", "kind": "delegated", "assignee": "Неизвестный Сотрудник", "created_by": None})
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert run(str(p), str(tmp_path / "files"), yes=True) == 1
