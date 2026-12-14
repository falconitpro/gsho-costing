"""Управленческая сводка. Отметка сотрудника не отправляет и не читает почту."""

from collections import Counter, OrderedDict
from datetime import date, timedelta
from threading import Lock

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from ..core.clock import now, today
from ..core.workflow import OPEN_STATUSES, STATUS_TITLES, DealStatus
from ..models import (
    AuditLog,
    Deal,
    Factory,
    Position,
    Task,
    TechnicalRelease,
    User,
)
from ..models import TechnicalRevision as Rev
from . import technical_case as tc
from .deal_service import audit
from .tech_preview import preview

# В памяти только сводные показатели неизменяемых редакций. Права, сроки,
# карточки, справочники, реквизиты сделки и журнал читаются при каждом обращении.
_summary = OrderedDict()
_lock = Lock()


def summaries(db, ids, heads, project, stamp):
    from sqlalchemy import String, cast, tuple_
    from sqlalchemy.dialects.postgresql import aggregate_order_by

    from ..models import LocalOption, PositionTechParam

    signatures = []
    for model in (PositionTechParam, LocalOption):
        value = model.id + ":" + cast(model.updated_at, String)
        checksum = func.md5(func.string_agg(value, aggregate_order_by(",", model.id)))
        signatures.append(
            dict(
                db.execute(
                    select(model.position_id, checksum)
                    .join(Position, Position.id == model.position_id)
                    .where(Position.deal_id.in_(ids))
                    .group_by(model.position_id)
                ).all()
            )
        )
    result, missing = {}, {}
    query = (
        select(Position, Rev.revision, Rev.at)
        .outerjoin(heads, heads.c.position_id == Position.id)
        .outerjoin(
            Rev, (Rev.position_id == Position.id) & (Rev.revision == heads.c.last)
        )
        .where(Position.deal_id.in_(ids))
        .order_by(Position.created_at, Position.id)
    )
    for p, revision, at in db.execute(query):
        info = {}
        result.setdefault(p.deal_id, []).append((p, revision, info))
        key = (
            p.id,
            revision,
            at,
            p.updated_at,
            *(m.get(p.id) for m in signatures),
            stamp.date(),
        )
        with _lock:
            if key in _summary:
                info.update(_summary[key])
                _summary.move_to_end(key)
                continue
        missing[p.id, revision] = (info, key, p)
    if missing:
        list(
            db.scalars(
                select(Position)
                .where(Position.id.in_([pid for pid, _ in missing]))
                .options(
                    selectinload(Position.tech_param_rows),
                    selectinload(Position.local_option_rows),
                )
            )
        )
        for rev in db.scalars(
            select(Rev)
            .where(
                tuple_(Rev.position_id, Rev.revision).in_(
                    [(pid, num) for pid, num in missing if num]
                )
            )
            .execution_options(yield_per=30)
        ):
            info, key, p = missing[rev.position_id, rev.revision]
            s = rev.snapshot
            if s["base"] != tc.fingerprint(p):
                continue
            info.update(
                recipient=s["recipient"],
                recipient_name=s["recipient_name"],
                edition=s["edition"],
                site=bool(tc.candidates(s)),
                counts=stats(project(s, tc.options(p), compact=True)["rows"], True),
            )
        for info, key, p in missing.values():
            if not info:
                info["counts"] = stats(preview(p), False)
            with _lock:
                _summary[key] = info.copy()
                if len(_summary) > 4096:
                    _summary.popitem(last=False)
    return result


def events(db, ids):
    result = {}
    if ids:
        for row in db.scalars(
            select(AuditLog)
            .where(AuditLog.deal_id.in_(ids), AuditLog.entity == "tech_dispatch")
            .order_by(AuditLog.id.desc())
        ):
            if row.entity_id not in result:
                result[row.entity_id] = dict(row.after, id=row.id, action=row.action)
    return result


def register(db, user, deal, pos, rev, cmd):
    old = events(db, [deal.id]).get(pos.id, {})
    tc.check(
        cmd.previous == old.get("id", 0), "Журнал изменился. Обновите сделку.", 409
    )
    tc.check(cmd.confirmed and cmd.day <= today(), "Подтвердите факт и дату события")
    sent = cmd.action == "sent"
    tc.check(sent != (old.get("action") == "sent"), "Проверьте состояние запроса", 409)
    block = "tech_reply:" + pos.id
    for t in db.scalars(
        select(Task)
        .where(Task.deal_id == deal.id, Task.block == block, Task.done_at.is_(None))
        .with_for_update()
    ):
        t.done_at = now()
    if sent:
        tc.check(cmd.due and cmd.day <= cmd.due, "Срок ответа не раньше отправки")
        s = rev.snapshot
        record = {
            "sent": cmd.day.isoformat(),
            "due": cmd.due.isoformat(),
            "revision": rev.revision,
            "recipient": s["recipient"],
            "factory": s["recipient_name"],
            "edition": s["edition"],
        }
        db.add(
            Task(
                deal_id=deal.id,
                block=block,
                assignee_id=deal.manager_id,
                role="manager",
                title=f"Техника · проверить ответ: {pos.model} · {s['recipient_name']}",
                due=cmd.due,
            )
        )
    else:
        tc.check(cmd.day >= date.fromisoformat(old["sent"]), "Дата раньше отправки")
        record = {k: v for k, v in old.items() if k not in ("id", "action", "author")}
        record.update(end=cmd.day.isoformat(), start_id=old["id"])
    record.update(author=user.display_name)
    audit(db, user.id, deal.id, "tech_dispatch", pos.id, cmd.action, after=record)
    db.flush()
    return events(db, [deal.id])[pos.id]


def stats(rows, active):
    counts = Counter()
    for r in rows:
        if r.get("internal") or r["state"] == "internal":
            continue
        counts["lines"] += 1
        q = (r.get("question") or (None,))[0]
        if q in ("major", "minor", "assess"):
            counts["approval"] += 1
        elif q == "factory" or not q and not active:
            counts["factory"] += 1
        elif q:
            counts["mine"] += 1
        if r.get("state") == "diff":
            counts["deviations"] += 1
        if r.get("state") == "review":
            counts["review"] += 1
        if r.get("requirement") and r.get("state") in (
            "similar",
            "match",
            "diff",
            "fact",
        ):
            counts["compared"] += 1
        if r.get("offer"):
            counts["offer"] += 1
        if r.get("contract"):
            counts["contract"] += 1
        if (r.get("decision") or {}).get("kind") == "local" and not r.get("offer"):
            counts["options"] += 1
        if (r.get("answer") or {}).get("confirmed"):
            counts["confirmed"] += 1
        t = r.get("tracking") or {}
        if t.get("due") and t.get("stage") != "done" and t["due"] < today().isoformat():
            counts["overdue"] += 1
    return {
        k: counts[k]
        for k in (
            "lines",
            "mine",
            "factory",
            "approval",
            "deviations",
            "confirmed",
            "offer",
            "contract",
            "options",
            "overdue",
            "compared",
            "review",
        )
    }


def report(db, user, visible, heads, project):
    from ..core.clock import msk_date

    stamp = now()
    deals = [
        d
        for d in db.scalars(
            select(Deal)
            .where(
                Deal.deleted_at.is_(None),
                Deal.archived_at.is_(None),
                Deal.status.in_(OPEN_STATUSES | {DealStatus.CONTRACT, DealStatus.WON}),
            )
            .options(selectinload(Deal.client))
            .order_by(Deal.number.desc())
        )
        if visible(user, d)
    ]
    ids = [d.id for d in deals]
    managers = dict(
        db.execute(
            select(User.id, User.display_name).where(
                User.id.in_({d.manager_id for d in deals})
            )
        ).all()
    )
    factories = dict(db.execute(select(Factory.id, Factory.name)).all())
    log = events(db, ids)
    issued = dict(
        db.execute(
            select(TechnicalRelease.deal_id, func.max(TechnicalRelease.at))
            .where(TechnicalRelease.deal_id.in_(ids))
            .group_by(TechnicalRelease.deal_id)
        ).all()
    )
    prepared = set(
        db.scalars(
            select(AuditLog.entity_id).where(
                AuditLog.entity == "tech_questions",
                AuditLog.action == "factory",
                AuditLog.deal_id.in_(ids),
            )
        )
    )
    groups = summaries(db, ids, heads, project, stamp)
    items = []
    for d in deals:
        due = d.kp_due if d.status in OPEN_STATUSES - {DealStatus.KP_SENT} else None
        late = bool(
            due
            and (
                due < stamp.date()
                or due == stamp.date()
                and d.kp_due_time
                and d.kp_due_time < stamp.strftime("%H:%M")
            )
        )
        shared = {
            "id": d.id,
            "number": d.number,
            "client": d.client.name,
            "manager": managers.get(d.manager_id, ""),
            "stage": STATUS_TITLES[d.status],
            "kp": due,
            "time": d.kp_due_time if due else "",
            "released": msk_date(issued.get(d.id)),
            "late": late,
            "soon": bool(due and not late and due <= stamp.date() + timedelta(days=2)),
        }
        for idx, (p, rev, s) in enumerate(groups.get(d.id, [(None, None, {})]), 1):
            active = "recipient" in s
            counts = s["counts"] if p else stats([], False)
            event = log.get(p.id) if p else None
            different = bool(
                event
                and (
                    not active
                    or event["recipient"] != s["recipient"]
                    or event["edition"] != s["edition"]
                )
            )
            if different and event["action"] != "sent":
                event = None
            pending = event and event["action"] == "sent"
            fact = s.get("recipient_name") or (
                factories.get(p.factory_id) if p else None
            )
            items.append(
                dict(
                    **shared,
                    **counts,
                    model=p.model or p.machine_type if p else "Нет позиций",
                    pid=p.id if p else "",
                    index=idx,
                    qty=p.qty if p else 0,
                    target=fact or "Не выбран",
                    card="active" if active else "stale" if rev else "missing",
                    dispatch=event,
                    prepared=bool(p and p.id in prepared),
                    replyLate=bool(pending and event["due"] < stamp.date().isoformat()),
                    changed=bool(pending and different),
                    site=bool(s.get("site")),
                    age=(stamp.date() - msk_date(d.created_at)).days,
                )
            )
    return {"at": stamp.isoformat(), "items": items}
