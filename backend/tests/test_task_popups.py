"""Этап A (10.12.2026): время срока задач и поручений (пусто — 17:00), всплывающие окна и письма участникам."""
from __future__ import annotations

import os
import tempfile
from datetime import date, datetime, timedelta, timezone

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.services import deadlines  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
GD, MGR, CD, LOG = "evgeniy@dobrov.pro", "manager@example.com", "cd@example.com", "logist@example.com"


def _uid(c, email):
    return c.get("/api/auth/me", headers=H(email)).json()["id"]


def _workday(d: date) -> date:
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def test_deadline_rules():
    d = date(2026, 12, 10)
    assert deadlines.norm_time("9:05") == "09:05" and deadlines.norm_time("") == ""
    with pytest.raises(Exception):
        deadlines.norm_time("25:00")
    assert deadlines.label(d, "") == "10.12.2026 17:00"
    dl = deadlines.deadline(d, "")
    assert dl.astimezone(timezone.utc) == datetime(2026, 12, 10, 14, 0, tzinfo=timezone.utc)
    assert not deadlines.is_overdue(d, "", datetime(2026, 12, 10, 13, 59, tzinfo=timezone.utc))
    assert deadlines.is_overdue(d, "", datetime(2026, 12, 10, 14, 0, tzinfo=timezone.utc))
    assert deadlines.is_overdue(d, "10:30", datetime(2026, 12, 10, 7, 31, tzinfo=timezone.utc))


def _popups(c, email):
    return c.get("/api/notifications/popups", headers=H(email)).json()


def test_work_task_popups_and_time():
    seed()
    with TestClient(app) as c:
        mgr, cd, log = _uid(c, MGR), _uid(c, CD), _uid(c, LOG)
        due = _workday(date.today() + timedelta(days=3)).isoformat()
        r = c.post("/api/work-tasks", headers=H(GD), json={"title": "Проверить окно 1", "assignee_ids": [mgr], "watcher_ids": [cd],
                                                           "due_on": due, "due_time": "11:30"})
        assert r.status_code == 200, r.text
        t = r.json()
        assert t["due_time"] == "11:30" and t["due_time_eff"] == "11:30"
        p = _popups(c, MGR)
        mine = [x for x in p["items"] if x["url"] == f"/tasks?t={t['id']}"]
        assert mine and "11:30" in mine[0]["text"] and mine[0]["event"] == "work_task_assigned"
        w = [x for x in _popups(c, CD)["items"] if x["url"] == f"/tasks?t={t['id']}"]
        assert w and w[0]["event"] == "work_task_watch"
        assert not [x for x in _popups(c, GD)["items"] if x["url"] == f"/tasks?t={t['id']}"]   # автору — нет
        # письмо дублируется (в тестах почта — console: запись в журнале со статусом queued)
        from app.db import SessionLocal
        from app.models import NotificationLog
        from sqlalchemy import select
        with SessionLocal() as db:
            chs = {(n.user_id, n.channel) for n in db.scalars(select(NotificationLog).where(NotificationLog.link == f"/tasks?t={t['id']}")).all()}
        assert (mgr, "email") in chs and (cd, "email") in chs
        # отложить и закрыть
        pid = mine[0]["id"]
        c.post("/api/notifications/popups", headers=H(MGR), json={"ids": [pid], "action": "snooze", "minutes": 15})
        assert pid not in {x["id"] for x in _popups(c, MGR)["items"]}
        # перенос времени исполнителем — с причиной; окно автору и наблюдателю
        r = c.patch(f"/api/work-tasks/{t['id']}", headers=H(MGR), json={"due_time": "16:00"})
        assert r.status_code == 422
        r = c.patch(f"/api/work-tasks/{t['id']}", headers=H(MGR), json={"due_time": "16:00", "postpone_reason": "ждём ответ"})
        assert r.status_code == 200 and r.json()["due_time"] == "16:00"
        assert any(x["event"] == "work_task_due" and "16:00" in x["text"] for x in _popups(c, GD)["items"])
        # новый наблюдатель
        r = c.patch(f"/api/work-tasks/{t['id']}", headers=H(GD), json={"watcher_ids": [cd, log]})
        assert any(x["event"] == "work_task_watch" for x in _popups(c, LOG)["items"])
        # выполнено — окна закрываются у всех
        c.patch(f"/api/work-tasks/{t['id']}", headers=H(MGR), json={"status": "done"})
        assert not [x for x in _popups(c, CD)["items"] if x["url"] == f"/tasks?t={t['id']}"]
        assert any(x["event"] == "work_task_done" for x in _popups(c, GD)["items"])
        # без времени — 17:00
        r = c.post("/api/work-tasks", headers=H(GD), json={"title": "Без времени", "assignee_ids": [mgr], "due_on": due}).json()
        assert r["due_time"] == "" and r["due_time_eff"] == "17:00"
        assert c.post("/api/work-tasks", headers=H(GD), json={"title": "x", "due_on": due, "due_time": "7"}).status_code == 422


def test_assignment_time_and_popup():
    seed()
    with TestClient(app) as c:
        mgr = _uid(c, MGR)
        due = _workday(date.today() + timedelta(days=2)).isoformat()
        r = c.post("/api/management/assignments", headers=H(GD), json={"title": "Окно поручения", "assignee_id": mgr, "due_on": due,
                                                                      "due_time": "10:00", "expected_result": "отчёт"})
        assert r.status_code in (200, 201), r.text
        aid = r.json()["id"]
        a = c.get(f"/api/management/assignments/{aid}", headers=H(MGR)).json()
        a = a.get("item", a)
        assert a["due_time"] == "10:00" and not a["overdue"]
        pop = [x for x in _popups(c, MGR)["items"] if x["url"] == f"/assignments?open={aid}"]
        assert pop and "10:00" in pop[0]["text"]
        r = c.post(f"/api/management/assignments/{aid}/action", headers=H(GD), json={"action": "reschedule", "due_on": due, "due_time": "15:00", "comment": "сдвиг"})
        assert r.status_code == 200, r.text
        mine = lambda: [x for x in _popups(c, MGR)["items"] if x["url"] == f"/assignments?open={aid}"]   # noqa: E731
        assert mine()
        c.post("/api/notifications/popups", headers=H(MGR), json={"ids": [x["id"] for x in mine()], "action": "read"})
        assert not mine()


def test_snooze_until_tomorrow():
    """Отложить на завтра: окно уходит, уведомление снова непрочитанное и вернётся завтра в 9:00 МСК (с учётом тихих часов)."""
    seed()
    from app.api.notifications import tomorrow_morning
    from app.core.clock import MSK
    from app.db import SessionLocal
    from app.models import NotificationLog
    with TestClient(app) as c:
        mgr = _uid(c, MGR)
        due = _workday(date.today() + timedelta(days=4)).isoformat()
        t = c.post("/api/work-tasks", headers=H(GD), json={"title": "Отложить на завтра", "assignee_ids": [mgr], "due_on": due}).json()
        pid = next(x["id"] for x in _popups(c, MGR)["items"] if x["url"] == f"/tasks?t={t['id']}")
        assert c.post("/api/notifications/popups", headers=H(MGR), json={"ids": [pid], "action": "read"}).status_code == 200
        r = c.post("/api/notifications/popups", headers=H(MGR), json={"ids": [pid], "action": "tomorrow"})
        assert r.status_code == 200 and pid not in {x["id"] for x in r.json()["items"]}
        with SessionLocal() as db:
            n = db.get(NotificationLog, pid)
            loc = n.popup_snooze_until.astimezone(MSK)
            assert n.read_at is None and n.popup_closed_at is None and n.popup
            assert loc.date() == datetime.now(MSK).date() + timedelta(days=1) and (loc.hour, loc.minute) == (9, 0)
            n.popup_snooze_until = datetime.now(timezone.utc) - timedelta(minutes=1)   # «наступило завтра»
            db.commit()
        assert pid in {x["id"] for x in _popups(c, MGR)["items"]}
        item = next(x for x in c.get("/api/notifications?kind=all&limit=200", headers=H(MGR)).json()["items"] if x["id"] == pid)
        assert item["read"] is False and item["snoozed_until"] is None
        # тихие часы до 10:00 — перенос на их окончание
        c.put("/api/notifications/settings", headers=H(MGR), json={"reminders": {"quiet_from": "22:00", "quiet_to": "10:00"}})
        with SessionLocal() as db:
            class U:   # noqa: N801
                id = mgr
            at = tomorrow_morning(db, U, datetime(2026, 12, 12, 19, 0, tzinfo=timezone.utc)).astimezone(MSK)
        assert (at.date().isoformat(), at.hour) == ("2026-12-13", 10)
        c.put("/api/notifications/settings", headers=H(MGR), json={"reminders": {"quiet_from": "", "quiet_to": ""}})
        assert c.post("/api/notifications/popups", headers=H(MGR), json={"ids": [pid], "action": "nope"}).status_code == 422
