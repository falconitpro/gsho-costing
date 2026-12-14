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
                manufacturer=s.get("manufacturer"),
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


def reply_title(db, task, pid):
    pos = db.get(Position, pid)
    if not pos or pos.deal_id != task.deal_id:
        return "Техника · проверьте привязку прежнего запроса"
    event = events(db, [task.deal_id]).get(pid)
    if not event or event["action"] != "sent":
        return "Техника · сверьте состояние запроса с журналом"
    rev = tc.latest(db, pid)
    s = rev.snapshot if rev else {}
    if (
        s.get("base") != tc.fingerprint(pos)
        or event["edition"] != s.get("edition")
        or event["recipient"] != s.get("recipient")
        or event.get("manufacturer", s.get("manufacturer")) != s.get("manufacturer")
    ):
        return f"Техника · прежний запрос R{event['edition']} ({event['factory']}). Сверить с текущей позицией {pos.designation}"
    return f"Техника · проверить ответ: {pos.designation} · {event['factory']} · R{event['edition']}"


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
            "manufacturer": s.get("manufacturer"),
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
        if cmd.action == "cancel" or record["end"] > record["due"]:
            record["cause"] = getattr(cmd, "cause", "")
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
    groups = Counter(
        r["category"]
        for r in rows
        if r.get("category") and r["state"] in {"review", "clarify"}
    )
    return {
        "causes": dict(groups),
        **{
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
        },
    }


def efficiency(log, day):
    """Только факты за окно. Не считать просмотр действием, отсутствие данных нулевым сроком."""
    from statistics import median
    from ..core.clock import msk_date

    starts, seen, waiting = {}, set(), {}
    preparation, response = [], []
    edits, reasons, suppliers = Counter(), Counter(), {}
    repeat = late = 0
    for at, entity, action, record, pid in log:
        date_at = msk_date(at)
        if not 0 <= (day - date_at).days < 28:
            continue
        r = record or {}
        if entity == "tech_case":
            if action == "setup":
                starts[pid] = date_at
            if action in {"requirements", "decision", "draft", "confirm", "split", "passport", "undo_decision"}:
                edits[action] += 1
            continue
        if not r.get("sent"):
            continue
        sent = date.fromisoformat(r["sent"])
        key = (pid, r.get("recipient"))
        if action == "sent":
            start = starts.pop(pid, None)
            if not 0 <= (day - sent).days < 28:
                continue
            if start and start <= sent:
                preparation.append((sent - start).days)
            repeat += int(key in seen)
            seen.add(key)
            waiting[pid] = r.get("due")
        elif action in {"received", "cancel"} and r.get("end"):
            waiting.pop(pid, None)
            end = date.fromisoformat(r["end"])
            if not 0 <= (day - end).days < 28 or end < sent:
                continue
            overdue = bool(r.get("due") and r["end"] > r["due"])
            if overdue or action == "cancel":
                reasons[r.get("cause") or "unknown"] += 1
            if action == "received":
                late += int(overdue)
                response.append((end - sent).days)
                suppliers.setdefault(r.get("recipient"), {"name": r.get("factory"), "days": []})["days"].append(response[-1])
    return dict(preparation=median(preparation) if preparation else None, prepared=len(preparation),
                response=median(response) if response else None, replies=len(response), late=late,
                repeat=repeat, edits=edits, reasons=reasons,
                waiting=sum(bool(v and v < day.isoformat()) for v in waiting.values()),
                factories=[dict(name=v["name"], count=len(v["days"]), median=median(v["days"]))
                           for v in suppliers.values()])


def followup(db, user, visible):
    """Портфель исполнения не входит в итоги открытых продаж."""
    from ..models import ExecutionStage
    from ..core.clock import msk_date
    from collections import defaultdict

    stamp = now()
    day = stamp.date()
    deals = {
        d.id: d
        for d in db.scalars(
            select(Deal)
            .where(
                Deal.deleted_at.is_(None),
                Deal.archived_at.is_(None),
                Deal.status.in_(
                    OPEN_STATUSES
                    | {DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION}
                ),
            )
            .options(selectinload(Deal.client))
        )
        if visible(user, d)
    }
    contract = [
        k
        for k, d in deals.items()
        if d.status in {DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION}
    ]
    stages = defaultdict(list)
    for stage in db.scalars(
        select(ExecutionStage).where(ExecutionStage.deal_id.in_(contract))
    ):
        stages[stage.deal_id].append(stage)
    managers = dict(
        db.execute(
            select(User.id, User.display_name).where(
                User.id.in_({d.manager_id for d in deals.values()})
            )
        ).all()
    )
    rows = []
    for did in contract:
        d = deals[did]
        pending = [s for s in stages[did] if not s.actual_on]
        due = sorted(
            (s.refined_on or s.planned_on, s.title)
            for s in pending
            if s.refined_on or s.planned_on
        )
        rows.append(
            dict(
                id=did,
                number=d.number,
                client=d.client.name,
                manager=managers.get(d.manager_id, ""),
                status=STATUS_TITLES[d.status],
                total=len(stages[did]),
                done=len(stages[did]) - len(pending),
                late=sum(dt < day for dt, _ in due),
                undated=len(pending) - len(due),
                due=due[0][0] if due else None,
                title=due[0][1] if due else "",
            )
        )
    rows.sort(key=lambda r: (not r["late"], r["due"] or date.max, r["number"]))
    periods = [
        dict(
            start=day - timedelta(days=i * 7 + 6),
            end=day - timedelta(days=i * 7),
            sent=0,
            received=0,
            cancel=0,
            revisions=0,
            release=0,
            completed=0,
        )
        for i in range(4)
    ]

    def add(dt, kind):
        if dt and 0 <= (day - dt).days < 28:
            periods[(day - dt).days // 7][kind] += 1

    for items in stages.values():
        for s in items:
            add(s.actual_on, "completed")
    log = db.execute(
        select(AuditLog.at, AuditLog.entity, AuditLog.action, AuditLog.after, AuditLog.entity_id).where(
            AuditLog.deal_id.in_(list(deals)),
            AuditLog.entity.in_(["tech_case", "tech_dispatch"]),
            AuditLog.at >= stamp - timedelta(days=28),
        ).order_by(AuditLog.id)
    ).all()
    for at, entity, action, record, _ in log:
        if entity == "tech_case":
            add(msk_date(at), "revisions")
        elif action in {"sent", "received", "cancel"}:
            dt = (record or {}).get("sent" if action == "sent" else "end")
            if dt:
                add(date.fromisoformat(dt), action)
    for at in db.scalars(
        select(TechnicalRelease.at).where(
            TechnicalRelease.deal_id.in_(list(deals)),
            TechnicalRelease.at >= stamp - timedelta(days=28),
        )
    ):
        add(msk_date(at), "release")
    return dict(at=stamp, contracts=rows, weeks=periods, scope=len(deals), efficiency=efficiency(log, day))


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
                    or event.get("manufacturer", s.get("manufacturer"))
                    != s.get("manufacturer")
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
