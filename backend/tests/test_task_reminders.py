"""Этап B (10.12.2026): напоминания о сроках задач и поручений — график, личные настройки, тихие часы, свои напоминания."""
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

from app.calc.calendar import DEFAULT_CALENDAR  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import NotificationLog  # noqa: E402
from app.services import deadlines, task_reminders as rem  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
GD, MGR, CD, LOG = "evgeniy@dobrov.pro", "manager@example.com", "cd@example.com", "logist@example.com"
M = timedelta(minutes=1)


def _uid(c, email):
    return c.get("/api/auth/me", headers=H(email)).json()["id"]


def _workday(d: date) -> date:
    """По производственному календарю, как в приложении: иначе срок на праздник (31.12) сервер переносит, а тест ждёт исходный."""
    while not DEFAULT_CALENDAR.is_workday(d):
        d += timedelta(days=1)
    return d


def _got(db, link, uid, text_like):
    return db.query(NotificationLog).filter(NotificationLog.link == link, NotificationLog.user_id == uid, NotificationLog.channel == "app",
                                            NotificationLog.event == "task_reminder", NotificationLog.text.ilike(f"%{text_like}%")).all()


def test_quiet_hours():
    st = {"quiet_from": "22:00", "quiet_to": "08:00"}
    msk = timezone(timedelta(hours=3))
    end = rem.quiet_end(st, datetime(2026, 12, 10, 23, 30, tzinfo=msk))
    assert end == datetime(2026, 12, 11, 8, 0, tzinfo=msk)
    assert rem.quiet_end(st, datetime(2026, 12, 10, 12, 0, tzinfo=msk)) is None
    assert rem.quiet_end(st, datetime(2026, 12, 11, 7, 0, tzinfo=msk)) == datetime(2026, 12, 11, 8, 0, tzinfo=msk)
    t = rem.times(deadlines.deadline(date(2026, 12, 14), "11:30"))
    assert t["day"] == datetime(2026, 12, 13, 6, 0, tzinfo=timezone.utc) and t["hour"] == datetime(2026, 12, 14, 7, 30, tzinfo=timezone.utc)
    assert t["overdue"] == datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc)


def test_work_task_reminders():
    seed()
    with TestClient(app) as c:
        mgr, gd, cd = _uid(c, MGR), _uid(c, GD), _uid(c, CD)
        for who in (MGR, GD, CD):   # настройки по умолчанию — от прошлых прогонов
            c.put("/api/notifications/settings", headers=H(who), json={"reminders": {"day": True, "hour": True, "due": True, "overdue": True,
                                                                                    "popups": True, "quiet_from": "", "quiet_to": ""}})
        due = _workday(date.today() + timedelta(days=3))
        t = c.post("/api/work-tasks", headers=H(GD), json={"title": "Напоминания", "assignee_ids": [mgr], "watcher_ids": [cd],
                                                           "due_on": due.isoformat(), "due_time": "11:30"}).json()
        link = f"/tasks?t={t['id']}"
        at = rem.times(deadlines.deadline(due, "11:30"))
        card = c.get(f"/api/notifications/reminders/work_task/{t['id']}", headers=H(MGR)).json()
        assert [x["kind"] for x in card["std"]] == ["day", "hour", "due", "overdue"]
        assert [x["kind"] for x in c.get(f"/api/notifications/reminders/work_task/{t['id']}", headers=H(CD)).json()["std"]] == ["overdue"]
        assert c.get(f"/api/notifications/reminders/work_task/{t['id']}", headers=H(LOG)).status_code == 403

        # личные настройки: менеджер отключил «за час»; у наблюдателя тихие часы на весь день
        s = c.put("/api/notifications/settings", headers=H(MGR), json={"reminders": {"hour": False}}).json()
        assert s["reminders"]["hour"] is False and s["reminders"]["day"] is True
        c.put("/api/notifications/settings", headers=H(CD), json={"reminders": {"quiet_from": "00:00", "quiet_to": "23:59"}})
        assert c.put("/api/notifications/settings", headers=H(CD), json={"reminders": {"quiet_from": "25:00"}}).status_code == 422

        with SessionLocal() as db:
            assert rem.run(db, at["day"] + M) >= 2
            assert rem.run(db, at["day"] + 2 * M) == 0                              # один раз на срок
            db.commit()
            assert _got(db, link, mgr, "Завтра срок") and _got(db, link, gd, "Завтра срок") and not _got(db, link, cd, "Завтра срок")
            rem.run(db, at["hour"] + M)
            db.commit()
            assert not _got(db, link, mgr, "Через час") and _got(db, link, gd, "Через час")
            rem.run(db, at["due"] + 3 * timedelta(hours=1))                          # пропущено больше чем на 2 часа — не догоняем
            db.commit()
            assert not _got(db, link, mgr, "Наступил срок")

        # «не напоминать» у автора; своё напоминание у исполнителя
        assert c.put(f"/api/notifications/reminders/work_task/{t['id']}/off", headers=H(GD), json={"off": True}).json()["off"] is True
        bad = c.post(f"/api/notifications/reminders/work_task/{t['id']}", headers=H(MGR), json={"at": "2020-01-01T09:00"})
        assert bad.status_code == 422
        r = c.post(f"/api/notifications/reminders/work_task/{t['id']}", headers=H(MGR), json={"before_minutes": 30, "note": "позвонить"})
        assert r.status_code == 201 and len(r.json()["custom"]) == 1
        r2 = c.post(f"/api/notifications/reminders/work_task/{t['id']}", headers=H(MGR), json={"minutes": 90}).json()
        rid = next(x["id"] for x in r2["custom"] if x["note"] == "")
        assert len(c.delete(f"/api/notifications/reminders/work_task/{t['id']}/{rid}", headers=H(MGR)).json()["custom"]) == 1

        with SessionLocal() as db:
            rem.run(db, at["due"] - timedelta(minutes=29))
            db.commit()
            assert _got(db, link, mgr, "позвонить")
            rem.run(db, at["overdue"] + M)
            db.commit()
            assert _got(db, link, mgr, "Просрочено") and _got(db, link, cd, "Просрочено") and not _got(db, link, gd, "Просрочено")
            w = _got(db, link, cd, "Просрочено")[0]
            assert w.popup and w.popup_snooze_until is not None                     # тихие часы — окно позже

        # выполнено — напоминаний больше нет
        assert c.patch(f"/api/work-tasks/{t['id']}", headers=H(MGR), json={"status": "done"}).status_code == 200
        c.post(f"/api/notifications/reminders/work_task/{t['id']}", headers=H(CD), json={"minutes": 5})
        with SessionLocal() as db:
            before = db.query(NotificationLog).filter(NotificationLog.link == link, NotificationLog.event == "task_reminder").count()
            rem.run(db, datetime.now(timezone.utc) + 10 * M)
            db.commit()
            assert db.query(NotificationLog).filter(NotificationLog.link == link, NotificationLog.event == "task_reminder").count() == before
            assert all(x.read_at for x in _got(db, link, mgr, "Просрочено"))      # окна закрытой задачи погашены
        for who in (MGR, CD):
            c.put("/api/notifications/settings", headers=H(who), json={"reminders": {"hour": True, "quiet_from": "", "quiet_to": ""}})
