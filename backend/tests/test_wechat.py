"""Этап C (10.12.2026): копия уведомлений о задачах в WeChat через приложение WeCom — очередь с задержкой, короткий текст,
личные настройки, тихие часы, повторы при сбое, адрес подтверждения WeCom."""
from __future__ import annotations

import base64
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
from sqlalchemy import select  # noqa: E402

from app.adapters.messenger import ConsoleMessenger  # noqa: E402
from app.api import wecom as wecom_api  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.calc.calendar import DEFAULT_CALENDAR  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import NotificationLog, User  # noqa: E402
from app.services import deadlines, wechat  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
GD, MGR, CD = "evgeniy@dobrov.pro", "manager@example.com", "cd@example.com"
MIN = timedelta(minutes=1)


@pytest.fixture(autouse=True, scope="module")
def _unlink_after():
    yield
    with SessionLocal() as db:   # привязка WeCom и личные настройки не переходят в другие тесты
        for u in db.scalars(select(User).where(User.email.in_([MGR, CD]))).all():
            u.wecom_user_id = None
            n = dict((u.prefs or {}).get("notify") or {})
            n.pop("wechat", None)
            u.prefs = {**(u.prefs or {}), "notify": n}
        db.commit()


def _uid(c, email):
    return c.get("/api/auth/me", headers=H(email)).json()["id"]


def _workday(d: date) -> date:
    """По производственному календарю, как в приложении: иначе срок на праздник (31.12) сервер переносит, а тест ждёт исходный."""
    while not DEFAULT_CALENDAR.is_workday(d):
        d += timedelta(days=1)
    return d


def _link(uid: str, wid: str | None):
    with SessionLocal() as db:
        u = db.get(User, uid)
        u.wecom_user_id = wid
        db.commit()


def _rows(link: str, uid: str, channel: str = "wecom"):
    with SessionLocal() as db:
        return db.scalars(select(NotificationLog).where(NotificationLog.link == link, NotificationLog.user_id == uid,
                                                        NotificationLog.channel == channel)).all()


def _task(c, title: str, assignee: str, days: int = 3) -> str:
    due = _workday(date.today() + timedelta(days=days)).isoformat()
    r = c.post("/api/work-tasks", headers=H(GD), json={"title": title, "assignee_ids": [assignee], "due_on": due, "due_time": "11:30"})
    assert r.status_code == 200, r.text
    return f"/tasks?t={r.json()['id']}"


def _run(at):
    with SessionLocal() as db:
        n = wechat.run(db, at)
        db.commit()
    return n


def test_queue_delay_short_text_and_read_skip():
    seed()
    with TestClient(app) as c:
        mgr, cd = _uid(c, MGR), _uid(c, CD)
        _link(mgr, "wx_manager")
        _link(cd, None)
        st = c.get("/api/notifications/settings", headers=H(MGR)).json()["wechat"]
        assert st["on"] is True and st["delay"] == 15 and st["linked"] is True and st["connected"] is False
        ConsoleMessenger.cards.clear()
        link = _task(c, "Секретный клиент ООО Ромашка 12 345 678 CNY", mgr)
        [q] = _rows(link, mgr)
        assert q.status == "pending" and q.parent_id
        # короткий текст: вид события и срок — без названия задачи, клиента и сумм
        assert "Ромашка" not in q.text and "CNY" not in q.text and "11:30" in q.text and q.text.startswith("CRM Берг-Хаус: ")
        now = deadlines.now_utc()
        assert timedelta(minutes=14) < q.send_after - now <= timedelta(minutes=15, seconds=5)
        assert not _rows(link, cd)   # без WeCom ID — копии нет
        _run(now + 5 * MIN)
        assert _rows(link, mgr)[0].status == "pending" and not ConsoleMessenger.cards
        _run(now + 16 * MIN)
        [q] = _rows(link, mgr)
        assert q.status == "queued" and "не подключён" in q.error   # на стенде WeCom не подключён — запись в журнале
        assert ConsoleMessenger.cards[-1]["to"] == "wx_manager" and ConsoleMessenger.cards[-1]["url"].endswith(link)
        assert "Ромашка" not in ConsoleMessenger.cards[-1]["description"]

        # прочитано в CRM до истечения задержки — в WeChat не дублируем
        link2 = _task(c, "Вторая задача", mgr)
        app_id = _rows(link2, mgr, "app")[0].id
        c.post("/api/notifications/popups", headers=H(MGR), json={"ids": [app_id], "action": "read"})
        _run(deadlines.now_utc() + 16 * MIN)
        [q] = _rows(link2, mgr)
        assert q.status == "skipped" and q.error == "прочитано в CRM"


def test_settings_off_delay_quiet_hours_and_urgent():
    seed()
    with TestClient(app) as c:
        mgr = _uid(c, MGR)
        _link(mgr, "wx_manager")
        assert c.put("/api/notifications/settings", headers=H(MGR), json={"wechat": {"delay": 7}}).status_code == 422
        r = c.put("/api/notifications/settings", headers=H(MGR), json={"wechat": {"on": False}}).json()["wechat"]
        assert r["on"] is False
        link = _task(c, "Без WeChat", mgr)
        assert not _rows(link, mgr)
        r = c.put("/api/notifications/settings", headers=H(MGR), json={"wechat": {"on": True, "delay": 0}}).json()["wechat"]
        assert r["on"] is True and r["delay"] == 0
        link = _task(c, "Сразу", mgr)
        [q] = _rows(link, mgr)
        assert q.send_after - deadlines.now_utc() < MIN
        # тихие часы на всё время суток, кроме минуты — копия переносится на их окончание
        from app.core.clock import MSK
        loc = deadlines.now_utc().astimezone(MSK)
        q_from = (loc - timedelta(hours=1)).strftime("%H:%M")
        q_to = (loc + timedelta(hours=2)).strftime("%H:%M")
        c.put("/api/notifications/settings", headers=H(MGR), json={"reminders": {"quiet_from": q_from, "quiet_to": q_to}})
        _run(deadlines.now_utc() + MIN)
        [q] = _rows(link, mgr)
        assert q.status == "pending" and q.send_after > deadlines.now_utc() + timedelta(minutes=100)
        c.put("/api/notifications/settings", headers=H(MGR), json={"reminders": {"quiet_from": "", "quiet_to": ""}, "wechat": {"delay": 15}})

    # просрочка — срочно: сразу, даже если задержка 15 минут
    with SessionLocal() as db:
        from app.services.deal_service import notify
        notify(db, None, mgr, "task_reminder", None, "Просрочено: Задача X — срок был 01.12.2026 17:00", "/tasks?t=urgent-1", popup=True)
        db.commit()
    [q] = _rows("/tasks?t=urgent-1", mgr)
    assert q.send_after - deadlines.now_utc() < MIN and q.text.startswith("CRM Берг-Хаус: Просрочено")
    assert "Задача X" not in q.text and "01.12.2026 17:00" in q.text


def test_retry_backoff_and_failure(monkeypatch):
    seed()
    with TestClient(app) as c:
        mgr = _uid(c, MGR)
        _link(mgr, "wx_manager")
        c.put("/api/notifications/settings", headers=H(MGR), json={"wechat": {"on": True, "delay": 0}})
        link = _task(c, "Сбой WeCom", mgr)
        monkeypatch.setattr(wechat, "connected", lambda: True)
        monkeypatch.setattr(ConsoleMessenger, "fail", "WeCom 60020: not allow to access from your ip")
        at = deadlines.now_utc() + MIN
        for i in range(1, 6):
            _run(at)
            [q] = _rows(link, mgr)
            assert q.attempts == i and "60020" in q.error
            at = (q.send_after or at) + MIN
        assert q.status == "failed"
        # сбой ушёл — следующая копия отправляется со статусом sent
        monkeypatch.setattr(ConsoleMessenger, "fail", "")
        link2 = _task(c, "После сбоя", mgr)
        _run(deadlines.now_utc() + MIN)
        assert _rows(link2, mgr)[0].status == "sent"
        c.put("/api/notifications/settings", headers=H(MGR), json={"wechat": {"delay": 15}})


def test_test_button_and_match_rights():
    seed()
    with TestClient(app) as c:
        cd = _uid(c, CD)
        _link(cd, None)
        r = c.post("/api/notifications/wechat/test", headers=H(CD)).json()
        assert r["ok"] is False and "WeCom ID" in r["error"]
        assert c.post("/api/wecom/match-users", headers=H(MGR)).status_code == 403
        r = c.post("/api/wecom/match-users", headers=H(GD)).json()
        assert r["error"] == "WeCom ещё не подключён на сервере"


def test_callback_url_verification(monkeypatch):
    s = get_settings()
    key = base64.b64encode(os.urandom(32)).decode().rstrip("=")
    monkeypatch.setattr(s, "wecom_token", "tok123")
    monkeypatch.setattr(s, "wecom_aes_key", key)
    monkeypatch.setattr(s, "wecom_corp_id", "ww_corp")
    echo = wecom_api.encrypt(key, "1616140317555161061", "ww_corp")
    sig = wecom_api.signature("tok123", "1409659813", "nonce1", echo)
    with TestClient(app) as c:
        r = c.get("/api/wecom/callback", params={"msg_signature": sig, "timestamp": "1409659813", "nonce": "nonce1", "echostr": echo})
        assert r.status_code == 200 and r.text == "1616140317555161061"
        r = c.get("/api/wecom/callback", params={"msg_signature": "bad", "timestamp": "1409659813", "nonce": "nonce1", "echostr": echo})
        assert r.status_code == 403
        enc = wecom_api.encrypt(key, "<xml><Content>hi</Content></xml>", "ww_corp")
        body = f"<xml><ToUserName><![CDATA[ww_corp]]></ToUserName><Encrypt><![CDATA[{enc}]]></Encrypt></xml>"
        sig2 = wecom_api.signature("tok123", "1", "n", enc)
        r = c.post("/api/wecom/callback", params={"msg_signature": sig2, "timestamp": "1", "nonce": "n"}, content=body)
        assert r.status_code == 200 and r.text == "success"
    monkeypatch.setattr(s, "wecom_token", "")
    with TestClient(app) as c:
        assert c.get("/api/wecom/callback", params={"echostr": echo}).status_code == 404
