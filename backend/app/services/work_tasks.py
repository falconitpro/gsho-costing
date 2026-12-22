"""D-298: раздел «Задачи» — перенос задачника «Задачи и поручения» (согласовано владельцем 06.12.2026, вариант А).

Правила как в задачнике, обобщённые на всех пользователей CRM:
  • видят задачу автор, исполнители и наблюдатели — больше никто, ЗГД тоже (личные задачи сотрудника и задачи
    коллег друг другу руководителю не видны, как и раньше);
  • автор правит и удаляет; исполнитель меняет статус (кроме «отменена») и срок с причиной переноса;
    наблюдатель — только комментирует; комментарии и файлы — все, кто видит;
  • смена статуса и перенос срока пишут комментарий; срок на выходной или праздник — на рабочий день перед ним.
Формальный контроль с приёмкой — «Поручения» (services/assignments.py); из задачи ЗГД может сделать поручение.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..calc.calendar import DEFAULT_CALENDAR as CAL
from ..models import Deal, User, WorkTask, WorkTaskComment, WorkTaskFile

STATUSES = {"new": "Новая", "in_progress": "В работе", "waiting": "Ждём ответа", "done": "Выполнена", "cancelled": "Отменена"}
OPEN = ("new", "in_progress", "waiting")
PRIORITIES = {"low": "Низкий", "medium": "Обычный", "high": "Высокий", "critical": "Критичный"}
AUTHOR_FIELDS = {"title", "details", "assignee_ids", "watcher_ids", "project", "priority", "status", "due_on", "due_time", "postpone_reason",
                 "estimate_minutes", "deal_id"}
ASSIGNEE_FIELDS = {"status", "due_on", "due_time", "postpone_reason"}


def now() -> datetime:
    return datetime.now(timezone.utc)


def adjust_due(d: Optional[date]) -> Optional[date]:
    """Срок на выходной или праздник — последний рабочий день перед ним (как в задачнике)."""
    if d is None:
        return None
    for _ in range(14):
        if CAL.is_workday(d):
            return d
        d = date.fromordinal(d.toordinal() - 1)
    return d


def visible_query(user_id: str):
    from sqlalchemy import type_coerce
    from sqlalchemy.dialects.postgresql import JSONB
    return select(WorkTask).where(or_(WorkTask.author_id == user_id, type_coerce(WorkTask.assignee_ids, JSONB).contains([user_id]),
                                      type_coerce(WorkTask.watcher_ids, JSONB).contains([user_id])))


def role_of(user_id: str, t: WorkTask) -> set[str]:
    r = set()
    if t.author_id == user_id:
        r.add("author")
    if user_id in (t.assignee_ids or []):
        r.add("assignee")
    if user_id in (t.watcher_ids or []):
        r.add("watcher")
    return r


def visible_rows(db: Session, user, query):
    """Связанная со сделкой задача не расширяет объектный доступ."""
    from ..api.common import can_see_deal
    rows = db.scalars(query).all()
    ids = {t.deal_id for t in rows if t.deal_id}
    allowed = {d.id for d in db.scalars(select(Deal).where(Deal.id.in_(ids))).all()
               if can_see_deal(user, d)} if ids else set()
    return [t for t in rows if not t.deal_id or t.deal_id in allowed]


def get_visible(db: Session, user, tid: str) -> WorkTask:
    from ..api.common import can_see_deal
    t = db.get(WorkTask, tid)
    if t is None or not role_of(user.id, t) or (t.deal_id and
            ((deal := db.get(Deal, t.deal_id)) is None or not can_see_deal(user, deal))):
        raise HTTPException(404, "Задача не найдена")
    return t


def kind_of(t: WorkTask, user_id: str) -> str:
    """own — своя задача; delegated — я поставил другим; to_me — мне поставили; watch — наблюдаю."""
    if t.author_id == user_id:
        return "own" if not t.assignee_ids else "delegated"
    if user_id in (t.assignee_ids or []):
        return "to_me"
    return "watch"


def _people(db: Session, ids: set[str]) -> dict[str, str]:
    ids = {i for i in ids if i}
    return {u.id: u.display_name for u in db.scalars(select(User).where(User.id.in_(ids))).all()} if ids else {}


def as_dict(db: Session, t: WorkTask, user_id: str, today: date, names: Optional[dict] = None, counts: Optional[dict] = None,
            deals: Optional[dict] = None) -> dict:
    names = names if names is not None else _people(db, {t.author_id, *(t.assignee_ids or []), *(t.watcher_ids or [])})
    from .deadlines import effective, is_overdue
    overdue = bool(t.status in OPEN and is_overdue(t.due_on, t.due_time))
    d = (deals or {}).get(t.deal_id) if t.deal_id else None
    if t.deal_id and deals is None:
        dd = db.get(Deal, t.deal_id)
        d = {"id": dd.id, "number": dd.number, "client": dd.client.name if dd and dd.client else ""} if dd else None
    c = (counts or {}).get(t.id, (0, 0))
    roles = role_of(user_id, t)
    return {"id": t.id, "seq": t.seq, "title": t.title, "details": t.details, "kind": kind_of(t, user_id),
            "author_id": t.author_id, "author": names.get(t.author_id, ""),
            "assignee_ids": list(t.assignee_ids or []), "assignees": [names.get(i, "") for i in t.assignee_ids or []],
            "watcher_ids": list(t.watcher_ids or []), "watchers": [names.get(i, "") for i in t.watcher_ids or []],
            "project": t.project, "priority": t.priority, "priority_title": PRIORITIES.get(t.priority, t.priority),
            "status": t.status, "status_title": STATUSES.get(t.status, t.status),
            "due_on": t.due_on.isoformat() if t.due_on else None, "first_due_on": t.first_due_on.isoformat() if t.first_due_on else None,
            "due_time": t.due_time or "", "due_time_eff": effective(t.due_time) if t.due_on else "",
            "postpone_count": t.postpone_count, "overdue": overdue, "days_left": (t.due_on - today).days if t.due_on else None,
            "completed_at": t.completed_at.isoformat() if t.completed_at else None,
            "created_at": t.created_at.isoformat() if t.created_at else None, "estimate_minutes": t.estimate_minutes,
            "deal": d, "comments": c[0], "files": c[1],
            "can_edit": "author" in roles, "can_status": bool(roles & {"author", "assignee"}), "can_delete": "author" in roles,
            "assignment_id": t.assignment_id}


def comment(db: Session, t: WorkTask, author_id: Optional[str], body: str, label: str = "") -> WorkTaskComment:
    c = WorkTaskComment(task_id=t.id, author_id=author_id, author_label=label, body=body.strip())
    db.add(c)
    return c


def next_seq(db: Session) -> int:
    return int(db.scalar(select(func.coalesce(func.max(WorkTask.seq), 0))) or 0) + 1


def _check_people(db: Session, ids: list[str]) -> list[str]:
    ids = list(dict.fromkeys(i for i in ids if i))
    if ids:
        ok = {u.id for u in db.scalars(select(User).where(User.id.in_(ids), User.is_active.is_(True))).all()}
        bad = [i for i in ids if i not in ok]
        if bad:
            raise HTTPException(422, "Исполнитель не найден или отключён")
    return ids


def _check_deal(db: Session, user, deal_id: Optional[str]) -> Optional[str]:
    if not deal_id:
        return None
    from ..api.common import can_see_deal
    d = db.get(Deal, deal_id)
    if d is None or not can_see_deal(user, d):
        raise HTTPException(422, "Сделка не найдена")
    return d.id


def create(db: Session, user, data: dict) -> WorkTask:
    title = (data.get("title") or "").strip()
    if not title:
        raise HTTPException(422, "Введите название")
    from .deadlines import norm_time
    due = adjust_due(data.get("due_on"))
    t = WorkTask(due_time=norm_time(data.get("due_time")) if due else "", seq=next_seq(db), title=title[:500], details=(data.get("details") or "").strip(), author_id=user.id,
                 assignee_ids=[i for i in _check_people(db, data.get("assignee_ids") or []) if i != user.id] or [],
                 watcher_ids=_check_people(db, data.get("watcher_ids") or []), project=(data.get("project") or "").strip()[:255],
                 priority=data.get("priority") if data.get("priority") in PRIORITIES else "medium", status="new",
                 due_on=due, first_due_on=due, estimate_minutes=data.get("estimate_minutes"),
                 deal_id=_check_deal(db, user, data.get("deal_id")))
    db.add(t)
    db.flush()
    return t


def update(db: Session, user, t: WorkTask, data: dict) -> list[str]:
    """Возвращает список добавленных исполнителей (для уведомления)."""
    roles = role_of(user.id, t)
    allowed = AUTHOR_FIELDS if "author" in roles else ASSIGNEE_FIELDS if "assignee" in roles else set()
    extra = [k for k in data if k not in allowed]
    if extra:
        raise HTTPException(403, "Исполнитель может менять только статус и срок" if "assignee" in roles else "Нет прав на изменение задачи")
    if "status" in data and data["status"] != t.status:
        st = data["status"]
        if st not in STATUSES:
            raise HTTPException(422, "Неизвестный статус")
        if st == "cancelled" and "author" not in roles:
            raise HTTPException(403, "Отменить задачу может только автор")
        comment(db, t, user.id, f"Статус: {STATUSES[t.status]} → {STATUSES[st]}")
        t.status = st
        t.completed_at = now() if st == "done" else None
    if "due_on" in data or "due_time" in data:
        from .deadlines import deadline, label, norm_time
        new = adjust_due(data["due_on"]) if "due_on" in data else t.due_on
        new_time = (norm_time(data.get("due_time")) if "due_time" in data else (t.due_time or "")) if new else ""
        old_dl, new_dl = deadline(t.due_on, t.due_time), deadline(new, new_time)
        if new_dl != old_dl:
            reason = (data.get("postpone_reason") or "").strip()
            if old_dl and new_dl and new_dl > old_dl:
                if "author" not in roles and not reason:
                    raise HTTPException(422, "Укажите причину переноса срока")
                t.postpone_count += 1
                comment(db, t, user.id, f"Срок перенесён: {label(t.due_on, t.due_time)} → {label(new, new_time)}" + (f". Причина: {reason}" if reason else ""))
            elif old_dl or new_dl:
                comment(db, t, user.id, f"Срок: {label(t.due_on, t.due_time)} → {label(new, new_time)}" if old_dl and new_dl else
                        (f"Срок: {label(new, new_time)}" if new_dl else "Срок снят"))
            if t.first_due_on is None:
                t.first_due_on = new
            t.due_on = new
            t.due_time = new_time
    added: list[str] = []
    if "author" in roles:
        if "title" in data:
            title = (data["title"] or "").strip()
            if not title:
                raise HTTPException(422, "Введите название")
            t.title = title[:500]
        for k in ("details", "project"):
            if k in data:
                setattr(t, k, (data[k] or "").strip()[:255 if k == "project" else None])
        if "priority" in data and data["priority"] in PRIORITIES:
            t.priority = data["priority"]
        if "estimate_minutes" in data:
            t.estimate_minutes = data["estimate_minutes"]
        if "assignee_ids" in data:
            new_ids = [i for i in _check_people(db, data["assignee_ids"] or []) if i != t.author_id]
            added = [i for i in new_ids if i not in (t.assignee_ids or [])]
            t.assignee_ids = new_ids
        if "watcher_ids" in data:
            t.watcher_ids = _check_people(db, data["watcher_ids"] or [])
        if "deal_id" in data:
            t.deal_id = _check_deal(db, user, data["deal_id"])
    db.flush()
    return added


def list_for(db: Session, user, today: date, done_days: int = 60, deal_id: Optional[str] = None) -> list[dict]:
    q = visible_query(user.id)
    if deal_id:
        q = q.where(WorkTask.deal_id == deal_id, WorkTask.status != "cancelled")
    rows = visible_rows(db, user, q.order_by(WorkTask.due_on.is_(None), WorkTask.due_on, WorkTask.seq.desc()))
    if not deal_id:
        cutoff = now().timestamp() - done_days * 86400
        rows = [t for t in rows if t.status in OPEN or (t.completed_at or t.updated_at or now()).timestamp() >= cutoff]
    ids = [t.id for t in rows]
    counts: dict[str, tuple[int, int]] = {}
    if ids:
        cc = dict(db.execute(select(WorkTaskComment.task_id, func.count()).where(WorkTaskComment.task_id.in_(ids)).group_by(WorkTaskComment.task_id)).all())
        ff = dict(db.execute(select(WorkTaskFile.task_id, func.count()).where(WorkTaskFile.task_id.in_(ids), WorkTaskFile.removed_at.is_(None))
                             .group_by(WorkTaskFile.task_id)).all())
        counts = {i: (cc.get(i, 0), ff.get(i, 0)) for i in ids}
    names = _people(db, {x for t in rows for x in (t.author_id, *(t.assignee_ids or []), *(t.watcher_ids or []))})
    from ..api.common import can_see_deal
    deals = {}
    did = {t.deal_id for t in rows if t.deal_id}
    if did:
        for d in db.scalars(select(Deal).where(Deal.id.in_(did))).all():
            if can_see_deal(user, d):
                deals[d.id] = {"id": d.id, "number": d.number, "client": d.client.name if d.client else ""}
    return [as_dict(db, t, user.id, today, names, counts, deals) for t in rows]
