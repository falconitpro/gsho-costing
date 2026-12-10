"""Напоминания о сроках задач и поручений (этап B, решение владельца 10.12.2026).

Стандартные напоминания: за день в 9:00, за час, в срок и при просрочке (на следующий день в 9:00). Получают исполнитель
и автор; наблюдатели и руководитель — только просрочку. Каждое уходит один раз на срок: перенос срока — новый график.
Свои напоминания сотрудник ставит в карточке («через час», «завтра в 9:00», на выбранное время); там же — «не напоминать».
Личные настройки (prefs.notify.reminders): какие напоминания, окна, звук, почта, тихие часы.
Проверка — каждую минуту (worker); пропущенное больше чем на 2 часа (сервер был остановлен) не догоняется,
кроме просрочки — её отправляем в течение суток. Задачи по сделкам — без напоминаний (решение владельца).
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.clock import MSK
from ..models import Assignment, TaskReminder, User, WorkTask
from . import deadlines

STD = ("day", "hour", "due", "overdue")
STD_TITLES = {"day": "за день, в 9:00", "hour": "за час", "due": "в срок", "overdue": "при просрочке"}
GRACE = timedelta(hours=2)
GRACE_OVERDUE = timedelta(hours=24)
MORNING = time(9, 0)
DEFAULTS = {"day": True, "hour": True, "due": True, "overdue": True, "popups": True, "sound": False, "email": True,
            "quiet_from": "", "quiet_to": ""}


# ------------------------------------------------------------------ настройки сотрудника

def settings_of(user: Optional[User]) -> dict:
    r = (((user.prefs if user else None) or {}).get("notify") or {}).get("reminders") or {}
    return {**DEFAULTS, **{k: v for k, v in r.items() if k in DEFAULTS}}


def save_settings(user: User, data: dict) -> dict:
    cur = settings_of(user)
    for k, v in data.items():
        if k not in DEFAULTS or v is None:
            continue
        if k in ("quiet_from", "quiet_to"):
            v = deadlines.norm_time(v)
        else:
            v = bool(v)
        cur[k] = v
    prefs = dict(user.prefs or {})
    n = dict(prefs.get("notify") or {})
    n["reminders"] = cur
    prefs["notify"] = n
    user.prefs = prefs
    return cur


def quiet_end(st: dict, now: datetime) -> Optional[datetime]:
    """Сейчас тихие часы — вернуть их окончание (UTC), иначе None. Интервал может переходить через полночь."""
    a, b = st.get("quiet_from") or "", st.get("quiet_to") or ""
    if not a or not b or a == b:
        return None
    loc = now.astimezone(MSK)
    hm = loc.strftime("%H:%M")
    inside = (a <= hm < b) if a < b else (hm >= a or hm < b)
    if not inside:
        return None
    h, m = map(int, b.split(":"))
    end = loc.replace(hour=h, minute=m, second=0, microsecond=0)
    if end <= loc:
        end += timedelta(days=1)
    return end.astimezone(timezone.utc)


# ------------------------------------------------------------------ объекты

def _open_tasks(db: Session):
    from .work_tasks import OPEN
    return db.scalars(select(WorkTask).where(WorkTask.status.in_(OPEN), WorkTask.due_on.is_not(None))).all()


def _open_assignments(db: Session):
    from .assignments import OPEN
    return db.scalars(select(Assignment).where(Assignment.status.in_(tuple(s for s in OPEN if s != "review")))).all()


def recipients(kind: str, o) -> tuple[list[str], list[str]]:
    """(исполнитель и автор — все напоминания; наблюдатели и руководитель — только просрочка)."""
    if kind == "work_task":
        main = list(o.assignee_ids or []) or [o.author_id]
        main = list(dict.fromkeys(main + [o.author_id]))
        watch = [u for u in (o.watcher_ids or []) if u not in main]
    else:
        main = list(dict.fromkeys(u for u in (o.assignee_id, o.executor_id, o.author_id) if u))
        watch = [u for u in (o.head_id,) if u and u not in main]
    return main, watch


def participants(kind: str, o) -> set[str]:
    a, b = recipients(kind, o)
    return set(a) | set(b)


def load(db: Session, kind: str, oid: str):
    return db.get(WorkTask if kind == "work_task" else Assignment, oid) if kind in ("work_task", "assignment") else None


def times(due_dt: datetime) -> dict[str, datetime]:
    loc = due_dt.astimezone(MSK)
    day = datetime.combine(loc.date() - timedelta(days=1), MORNING, tzinfo=MSK)
    over = datetime.combine(loc.date() + timedelta(days=1), MORNING, tzinfo=MSK)
    out = {"day": day, "hour": due_dt - timedelta(hours=1), "due": due_dt, "overdue": max(over, due_dt + timedelta(hours=1))}
    return {k: v.astimezone(timezone.utc) for k, v in out.items()}


def _title(kind: str, o) -> str:
    return f"задача №{o.seq} «{o.title[:120]}»" if kind == "work_task" else f"поручение {o.number} «{o.title[:120]}»"


def _link(kind: str, o) -> str:
    return f"/tasks?t={o.id}" if kind == "work_task" else f"/assignments?open={o.id}"


def _text(rk: str, kind: str, o, note: str = "") -> str:
    lbl = deadlines.label(o.due_on, o.due_time)
    head = {"day": f"Завтра срок: {_title(kind, o)} — {lbl}", "hour": f"Через час срок: {_title(kind, o)} — {lbl}",
            "due": f"Наступил срок: {_title(kind, o)} — {lbl}", "overdue": f"Просрочено: {_title(kind, o)} — срок был {lbl}",
            "custom": f"Напоминание: {_title(kind, o)} — срок {lbl}"}[rk]
    return (f"{head}. {note}" if note else head)[:500]


def _send(db: Session, uid: str, rk: str, kind: str, o, now: datetime, note: str = "") -> None:
    from .deal_service import notify
    u = db.get(User, uid)
    if u is None or not u.is_active:
        return
    st = settings_of(u)
    snooze = quiet_end(st, now)
    notify(db, None, uid, "task_reminder", None, _text(rk, kind, o, note), _link(kind, o),
           popup=bool(st["popups"]), email=bool(st["email"]) and rk in ("day", "overdue", "custom"), snooze_until=snooze)


# ------------------------------------------------------------------ проверка (раз в минуту)

def run(db: Session, now: Optional[datetime] = None) -> int:
    now = now or deadlines.now_utc()
    sent = 0
    objs = [("work_task", t) for t in _open_tasks(db)] + [("assignment", a) for a in _open_assignments(db)]
    ids = {o.id for _k, o in objs}
    rows = db.scalars(select(TaskReminder).where(TaskReminder.obj_id.in_(ids))).all() if ids else []
    done = {(r.obj_kind, r.obj_id, r.user_id, r.kind, r.due_key) for r in rows if r.kind in STD}
    off = {(r.obj_kind, r.obj_id, r.user_id) for r in rows if r.kind == "off"}
    users = {u.id: u for u in db.scalars(select(User).where(User.is_active.is_(True))).all()}
    for kind, o in objs:
        dl = deadlines.deadline(o.due_on, o.due_time)
        if dl is None:
            continue
        key = deadlines.label(o.due_on, o.due_time)
        created = o.created_at.astimezone(timezone.utc) if getattr(o, "created_at", None) else None
        main, watch = recipients(kind, o)
        for rk, at in times(dl).items():
            grace = GRACE_OVERDUE if rk == "overdue" else GRACE
            if not (at <= now < at + grace):
                continue
            if rk in ("day", "hour") and created and at < created:
                continue   # задачу поставили позже, чем это напоминание имело смысл
            who = main + watch if rk == "overdue" else main
            for uid in who:
                if uid not in users or (kind, o.id, uid) in off or (kind, o.id, uid, rk, key) in done:
                    continue
                if not settings_of(users[uid]).get(rk, True):
                    continue
                db.add(TaskReminder(obj_kind=kind, obj_id=o.id, user_id=uid, kind=rk, due_key=key, remind_at=at, sent_at=now))
                done.add((kind, o.id, uid, rk, key))
                _send(db, uid, rk, kind, o, now)
                sent += 1
    # свои напоминания сотрудников
    open_ids = {(k, o.id): o for k, o in objs}
    for r in db.scalars(select(TaskReminder).where(TaskReminder.kind == "custom", TaskReminder.sent_at.is_(None),
                                                   TaskReminder.remind_at <= now)).all():
        o = open_ids.get((r.obj_kind, r.obj_id))
        r.sent_at = now
        if o is None:
            continue   # задача закрыта — напоминание погашено без отправки
        _send(db, r.user_id, "custom", r.obj_kind, o, now, r.note)
        sent += 1
    if sent:
        db.flush()
    return sent


# ------------------------------------------------------------------ карточка

def card(db: Session, user_id: str, kind: str, o) -> dict:
    st = settings_of(db.get(User, user_id))
    rows = db.scalars(select(TaskReminder).where(TaskReminder.obj_kind == kind, TaskReminder.obj_id == o.id,
                                                 TaskReminder.user_id == user_id)).all()
    main, watch = recipients(kind, o)
    dl = deadlines.deadline(o.due_on, o.due_time)
    key = deadlines.label(o.due_on, o.due_time)
    sent = {r.kind for r in rows if r.kind in STD and r.due_key == key}
    mine = ("all" if user_id in main else "overdue" if user_id in watch else "")
    std = []
    if dl is not None and mine:
        for rk, at in times(dl).items():
            if mine == "overdue" and rk != "overdue":
                continue
            std.append({"kind": rk, "title": STD_TITLES[rk], "at": at.isoformat(), "enabled": bool(st.get(rk, True)), "sent": rk in sent})
    custom = [{"id": r.id, "at": r.remind_at.isoformat() if r.remind_at else None, "note": r.note, "sent": r.sent_at is not None}
              for r in sorted(rows, key=lambda r: r.remind_at or datetime.min.replace(tzinfo=timezone.utc)) if r.kind == "custom"]
    return {"std": std, "custom": custom, "off": any(r.kind == "off" for r in rows), "settings": st}
