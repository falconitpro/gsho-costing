"""Одна задача на сотрудника и сделку. Источник состава — текущие карты."""
from collections import defaultdict
from datetime import date, datetime, timezone

from sqlalchemy import select, update

from ..core.auth import CurrentUser
from ..core.workflow import DealStatus
from ..core.roles import Role, effective_perms
from ..models import AccessUserOverride, Deal, NotificationLog, Position, Task, User
from . import access_service, technical_case as tc

BLOCK = "tech_register"
OPEN = {DealStatus.DRAFT, DealStatus.REWORK, DealStatus.LOGISTICS_CALC, DealStatus.SERVICE_CALC, DealStatus.CALC_READY}


def link(did):
    return f"/deals/{did}?tab=technique&register=mine"


def people(db, deal, visible):
    now = datetime.now(timezone.utc)
    overrides = {o.user_id: int(o.level) for o in db.scalars(select(AccessUserOverride).where(
        AccessUserOverride.field_group == "tech_params")) if not o.valid_to or o.valid_to >= now}
    rules = access_service.rules(db)
    result = {}
    for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name, User.id)):
        roles = {Role(r) for r in u.roles or []}
        if not roles - {Role.OBSERVER, Role.ADMIN}:
            continue
        extra = {"tech_params": overrides[u.id]} if u.id in overrides else {}
        actor = CurrentUser(id=u.id, display_name=u.display_name, email=u.email, roles=roles,
                            observer_scope={}, perms=effective_perms(roles, rules, extra))
        if actor.can("tech_params") and Role.OBSERVER not in roles and visible(actor, deal):
            result[u.id] = u.display_name
    return result


def notice(db, task, text, event="tech_register"):
    url = link(task.deal_id)
    if task.block.startswith("tech_reply:"):
        url = f"/deals/{task.deal_id}?tab=technique&machine={task.block.split(':')[1]}"
        event = "tech_reply_late"
    db.add(NotificationLog(user_id=task.assignee_id, deal_id=task.deal_id, channel="app", status="sent",
                           event=event, popup=True, text=text, link=url))


def clear_notices(db, did, uid):
    now = datetime.now(timezone.utc)
    db.execute(update(NotificationLog).where(NotificationLog.deal_id == did, NotificationLog.user_id == uid,
               NotificationLog.event.in_(["tech_register", "tech_late"]), NotificationLog.read_at.is_(None))
               .values(read_at=now, popup_closed_at=now, status="read"))


def transition(db, deal, previous):
    if (previous in OPEN) == (deal.status in OPEN):
        return
    if db.scalar(select(Task.id).where(Task.deal_id == deal.id, Task.block == BLOCK).limit(1)):
        sync(db, deal)


def sync(db, deal, existing_only=False):
    if existing_only and not db.scalar(select(Task.id).where(Task.deal_id == deal.id, Task.block == BLOCK,
                                                             Task.done_at.is_(None)).limit(1)):
        return
    db.scalar(select(Deal.id).where(Deal.id == deal.id).with_for_update())
    db.flush()
    active = db.scalars(select(Task).where(Task.deal_id == deal.id, Task.block == BLOCK,
                                           Task.done_at.is_(None)).with_for_update()).all()
    groups = defaultdict(list)
    positions = db.scalars(select(Position).where(Position.deal_id == deal.id)) if deal.status in OPEN else ()
    for pos in positions:
        rev = tc.latest(db, pos.id)
        if not rev or rev.snapshot["base"] != tc.fingerprint(pos):
            continue
        for row in rev.snapshot["rows"].values():
            t = row.get("tracking") or {}
            if t.get("assignee_id") and t.get("due") and t.get("stage") != "done" and row.get("requirement"):
                groups[t["assignee_id"]].append(date.fromisoformat(t["due"]))
    now = datetime.now(timezone.utc)
    kept = {}
    for task in active:
        uid = task.assignee_id
        if uid not in groups or uid in kept:
            task.done_at = now
            clear_notices(db, deal.id, uid)
        else:
            kept[uid] = task
    for uid, dates in groups.items():
        owner = db.get(User, uid)
        if not owner or not owner.is_active or not owner.roles:
            continue
        title = f"Техника · выполнить обязательства: {len(dates)}"
        due = min(dates)
        task = kept.get(uid)
        if not task:
            task = Task(deal_id=deal.id, block=BLOCK, role=owner.roles[0], assignee_id=uid, due=due, title=title)
            db.add(task)
            notice(db, task, f"{deal.number}: {title}. Ближайший срок: {due:%d.%m.%Y}")
        else:
            if due != task.due:
                clear_notices(db, deal.id, uid)
                task.overdue_notified = False
                notice(db, task, f"{deal.number}: изменился ближайший срок обязательств: {due:%d.%m.%Y}")
            task.title, task.due = title, due
