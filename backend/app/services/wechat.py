"""Этап C (10.12.2026): копия уведомлений о задачах и поручениях в WeChat — личным сообщением от приложения WeCom.

Решения владельца: «чуть позже» — копия уходит, только если уведомление в CRM за N минут (по умолчанию 15) не прочитано
и окно не закрыто; срочное (просрочка) — сразу. В WeChat только короткий текст: вид события, срок и ссылка —
без названий задач, клиентов, сумм и цен (сообщение проходит через серверы Tencent).
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import get_settings
from ..models import NotificationLog, User
from . import deadlines

DEFAULTS = {"on": True, "delay": 15}
DELAYS = (0, 5, 15, 30, 60)
MAX_ATTEMPTS = 5
PER_USER_TICK = 20          # WeCom: не больше 30 сообщений в минуту одному сотруднику
BATCH = 200
STALE = timedelta(days=2)   # копия, которая не ушла за двое суток, уже не нужна
# события задач и поручений — всё, что идёт во всплывающие окна и на почту
TASK_EVENTS = {"task", "task_new", "task_overdue", "task_reminder", "assignment", "work_task_assigned", "work_task_watch",
               "work_task_due", "work_task_done"}
_DATE = re.compile(r"\d{2}\.\d{2}\.\d{4}(?:,? \d{1,2}:\d{2})?")
_REM_HEADS = ("Завтра срок", "Через час срок", "Наступил срок", "Просрочено", "Напоминание")


def settings_of(user: Optional[User]) -> dict:
    w = (((user.prefs if user else None) or {}).get("notify") or {}).get("wechat") or {}
    out = {**DEFAULTS, **{k: v for k, v in w.items() if k in DEFAULTS}}
    out["on"] = bool(out["on"])
    out["delay"] = out["delay"] if out["delay"] in DELAYS else DEFAULTS["delay"]
    return out


def save_settings(user: User, data: dict) -> dict:
    cur = settings_of(user)
    if data.get("on") is not None:
        cur["on"] = bool(data["on"])
    if data.get("delay") is not None:
        try:
            d = int(data["delay"])
        except (TypeError, ValueError):
            d = -1
        if d not in DELAYS:
            raise ValueError("Задержка: 0, 5, 15, 30 или 60 минут")
        cur["delay"] = d
    prefs = dict(user.prefs or {})
    n = dict(prefs.get("notify") or {})
    n["wechat"] = cur
    prefs["notify"] = n
    user.prefs = prefs
    return cur


def connected() -> bool:
    s = get_settings()
    return s.messenger_provider == "wecom" and bool(s.wecom_corp_id and s.wecom_agent_id and s.wecom_secret)


def status_of(user: Optional[User]) -> dict:
    return {**settings_of(user), "linked": bool(user and user.wecom_user_id), "connected": connected(), "delays": list(DELAYS)}


def _base_url() -> str:
    s = get_settings()
    return (s.public_url or (s.cors_origins or [""])[0]).rstrip("/")


def short(event: str, text: str) -> tuple[str, str]:
    """Заголовок и описание для WeChat: вид события и срок — без названия задачи, клиента и сумм."""
    from ..api.notifications import EVENT_TITLES
    head = next((h for h in _REM_HEADS if (text or "").startswith(h)), "") if event == "task_reminder" else ""
    if event in ("task", "task_new") and (text or "").startswith("Новая задача"):
        head = "Новая задача"
    title = f"CRM Берг-Хаус: {head or EVENT_TITLES.get(event, 'уведомление')}"
    m = _DATE.findall(text or "")
    desc = (f"Срок: {m[-1]}. " if m else "") + "Подробности — в CRM."
    return title, desc


def wanted(event: str, popup: bool, email: bool) -> bool:
    return popup or email or event in TASK_EVENTS


def enqueue(db: Session, user: User, app_row: NotificationLog, event: str, text: str, link: Optional[str],
            deal_id: Optional[str], snooze_until=None) -> Optional[NotificationLog]:
    """Поставить копию в очередь. Срочное — сразу, остальное — через задержку сотрудника; тихие часы — после них."""
    from .notification_kinds import level
    st = settings_of(user)
    if not st["on"] or not user.wecom_user_id:
        return None
    if not app_row.id:
        app_row.id = str(uuid.uuid4())
    now = deadlines.now_utc()
    at = now if level(event, text) == "urgent" else now + timedelta(minutes=st["delay"])
    if snooze_until is not None and snooze_until > at:
        at = snooze_until
    title, desc = short(event, text)
    row = NotificationLog(id=str(uuid.uuid4()), deal_id=deal_id, user_id=user.id, event=event, channel="wecom",
                          text=f"{title}\n{desc}", link=(link or (f"/deals/{deal_id}" if deal_id else None)),
                          status="pending", send_after=at, parent_id=app_row.id, attempts=0)
    db.add(row)
    return row


def _deliver(user: User, row: NotificationLog) -> None:
    from .. import adapters
    title, _, desc = (row.text or "").partition("\n")
    base = _base_url()
    adapters.messenger().send_card(user.wecom_user_id, title, desc, f"{base}{row.link}" if base and row.link else base)


def run(db: Session, now: Optional[datetime] = None) -> int:
    """Раз в минуту (worker): отправить копии, у которых наступило время. Прочитанное в CRM — не дублируем."""
    from .notification_kinds import level
    from .task_reminders import quiet_end, settings_of as rem_settings
    now = now or deadlines.now_utc()
    rows = db.scalars(select(NotificationLog).where(NotificationLog.channel == "wecom", NotificationLog.status == "pending",
                                                    NotificationLog.send_after <= now)
                      .order_by(NotificationLog.send_after).limit(BATCH)).all()
    if not rows:
        return 0
    parents = {p.id: p for p in db.scalars(select(NotificationLog).where(NotificationLog.id.in_({r.parent_id for r in rows if r.parent_id}))).all()}
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_({r.user_id for r in rows if r.user_id}))).all()}
    sent, per_user = 0, {}
    for r in rows:
        u = users.get(r.user_id)
        p = parents.get(r.parent_id)
        if u is None or not u.is_active or not u.wecom_user_id or not settings_of(u)["on"]:
            r.status, r.error = "skipped", "WeChat отключён или нет WeCom ID"
            continue
        from ..core.task_policy import TASK_EVENTS, may_send_task
        from ..models import Deal
        if r.deal_id and r.event in TASK_EVENTS and not may_send_task(db, u, db.get(Deal, r.deal_id)):
            r.status, r.error = "skipped", "Нет доступа к сделке"
            continue
        if p is not None and (p.read_at is not None or p.popup_closed_at is not None) and level(r.event, p.text) != "urgent":
            r.status, r.error = "skipped", "прочитано в CRM"
            continue
        if r.at and now - r.at > STALE:
            r.status, r.error = "skipped", "устарело"
            continue
        q = quiet_end(rem_settings(u), now)
        if q is not None:
            r.send_after = q
            continue
        if per_user.get(u.id, 0) >= PER_USER_TICK:
            continue   # остальное — на следующем тике
        if not connected() and get_settings().messenger_provider != "console":
            r.status, r.error = "queued", "WeCom не подключён"
            continue
        try:
            _deliver(u, r)
        except Exception as e:   # сбой WeCom — повтор через 2, 4, 8… минут
            r.attempts = (r.attempts or 0) + 1
            r.error = str(e)[:500]
            if r.attempts >= MAX_ATTEMPTS:
                r.status = "failed"
            else:
                r.send_after = now + timedelta(minutes=2 ** r.attempts)
            continue
        per_user[u.id] = per_user.get(u.id, 0) + 1
        r.status = "sent" if connected() else "queued"
        r.error = "" if connected() else "WeCom не подключён (журнал)"
        sent += 1
    return sent


def send_test(user: User) -> dict:
    """Кнопка «Отправить тестовое сообщение» — сразу, без очереди."""
    if not user.wecom_user_id:
        return {"ok": False, "error": "В карточке сотрудника не указан WeCom ID — обратитесь к администратору"}
    if not connected():
        return {"ok": False, "error": "WeCom ещё не подключён на сервере"}
    from .. import adapters
    try:
        adapters.messenger().send_card(user.wecom_user_id, "CRM Берг-Хаус: проверка", "WeChat подключён. Сюда будут приходить задачи и сроки.", _base_url())
    except Exception as e:
        return {"ok": False, "error": str(e)[:300]}
    return {"ok": True, "error": ""}


def match_by_mobile(db: Session) -> dict:
    """Администратор: найти WeCom ID по мобильному для сотрудников, у которых его ещё нет."""
    from .. import adapters
    if not connected():
        return {"found": 0, "missing": [], "error": "WeCom ещё не подключён на сервере"}
    m = adapters.messenger()
    found, missing = 0, []
    for u in db.scalars(select(User).where(User.is_active.is_(True), User.wecom_user_id.is_(None))).all():
        mob = re.sub(r"[^\d+]", "", ((u.contacts or {}).get("mobile") or ""))
        if not mob:
            missing.append(u.display_name)
            continue
        try:
            uid = m.userid_by_mobile(mob)
        except Exception as e:
            return {"found": found, "missing": missing, "error": str(e)[:300]}
        if uid:
            u.wecom_user_id = uid
            found += 1
        else:
            missing.append(u.display_name)
    return {"found": found, "missing": missing, "error": ""}
