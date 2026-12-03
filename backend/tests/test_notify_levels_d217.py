"""D-217: уровни уведомлений (срочно / важно / к сведению) и дневная сводка на почту по желанию сотрудника."""
import uuid
from datetime import datetime

from sqlalchemy import select

from tests.test_api_flow import client, _ok, H  # noqa: F401

WHO = "logist@example.com"


def test_levels_and_digest(client, monkeypatch):  # noqa: F811
    from app import adapters
    from app.core.clock import MSK
    from app.db import SessionLocal
    from app.models import NotificationLog, User
    from app.services import notify_digest
    from app.services.notification_kinds import level

    assert level("task_overdue") == "urgent" and level("assignment", "Поручение П-1: просрочено 2 дн.") == "urgent"
    assert level("assignment", "новое поручение") == "action" and level("won") == "info"

    t = uuid.uuid4().hex[:6]
    _ok(client.post("/api/notifications/read", headers=H(WHO), json={}))
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == WHO))
        db.add_all([NotificationLog(user_id=uid, event="task_new", channel="app", status="sent", text=f"Новая задача {t}"),
                    NotificationLog(user_id=uid, event="task_overdue", channel="app", status="sent", text=f"Просрочена задача {t}"),
                    NotificationLog(user_id=uid, event="won", channel="app", status="sent", text=f"Сделка выиграна {t}")])
        db.commit()
    r = _ok(client.get("/api/notifications?kind=action", headers=H(WHO)))
    assert r["urgent_unread"] == 1 and r["items"][0]["level"] == "urgent" and r["items"][0]["text"].endswith(t)
    assert _ok(client.get("/api/notifications/unread-count", headers=H(WHO)))["urgent"] == 1

    # D-253: сводка включена у всех по умолчанию; сотрудник, который её выключил, писем не получает
    mailed = []
    monkeypatch.setattr(adapters, "mail", lambda *a, **k: type("M", (), {"send": lambda self, m: mailed.append(m)})())
    nine = datetime(2026, 11, 30, 9, 20, tzinfo=MSK)
    assert _ok(client.get("/api/notifications/settings", headers=H(WHO)))["digest"] is True
    assert _ok(client.put("/api/notifications/settings", headers=H(WHO), json={"digest": False}))["digest"] is False
    with SessionLocal() as db:
        notify_digest.send_all(db, nine)
        db.commit()
    assert not [m for m in mailed if WHO in m.to]
    assert _ok(client.put("/api/notifications/settings", headers=H(WHO), json={"digest": True}))["digest"] is True
    # до 9:15 — не отправляется; после — одно письмо: срочное первым, сведений нет; повтор в тот же день — без письма
    with SessionLocal() as db:
        notify_digest.send_all(db, datetime(2026, 11, 30, 8, 30, tzinfo=MSK))
        notify_digest.send_all(db, datetime(2026, 11, 30, 9, 10, tzinfo=MSK))
        notify_digest.send_all(db, nine)
        db.commit()
        notify_digest.send_all(db, nine)
        db.commit()
    mine = [m for m in mailed if WHO in m.to]
    assert len(mine) == 1
    body = mine[0].body_html
    assert "срочных — 1" in mine[0].subject and body.index(f"Просрочена задача {t}") < body.index(f"Новая задача {t}")
    assert f"Сделка выиграна {t}" not in body
    # всё прочитано — на следующий день письма нет
    _ok(client.post("/api/notifications/read", headers=H(WHO), json={}))
    with SessionLocal() as db:
        notify_digest.send_all(db, datetime(2026, 12, 1, 9, 20, tzinfo=MSK))
        db.commit()
    assert len([m for m in mailed if WHO in m.to]) == 1
    # после 12:00 утренняя сводка уже не уходит
    _ok(client.post("/api/notifications/read", headers=H(WHO), json={}))
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == WHO))
        db.add(NotificationLog(user_id=uid, event="task_new", channel="app", status="sent", text=f"Поздняя задача {t}"))
        db.commit()
        notify_digest.send_all(db, datetime(2026, 12, 2, 12, 5, tzinfo=MSK))
        db.commit()
    assert len([m for m in mailed if WHO in m.to]) == 1
    _ok(client.put("/api/notifications/settings", headers=H(WHO), json={"digest": False}))
