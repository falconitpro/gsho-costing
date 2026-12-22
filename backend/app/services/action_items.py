"""Read-only projection. Domain endpoints remain the only writers."""
from sqlalchemy import select
from ..core.task_policy import visible_open_tasks, requires_decision
from ..models import Assignment, WorkTask
from . import assignments as asg, work_tasks as wt


def collect(db, user, today, office_rows):
    rows = {}

    def add(source, id_, title, url, action, status, due=None, priority="normal",
            owner_id=None, updated_at=None, can_act=True, extra="", discriminator=""):
        key = f"{source}:{id_}" + (f":{discriminator}" if discriminator else "")
        rows[key] = {"key": key, "source_type": source, "source_id": id_, "title": title,
                     "target_link": url, "required_action": action, "status": status,
                     "owner_id": owner_id, "due_at": due.isoformat() if due else None,
                     "overdue": bool(due and due < today), "priority": priority,
                     "can_act": can_act, "updated_at": updated_at.isoformat() if updated_at else None,
                     "source_version": updated_at.isoformat() if updated_at else None, "context": extra}

    for t, d in visible_open_tasks(db, user):
        block = t.block.partition(":")[0]
        url = f"/deals/{d.id}"
        if block == "tech_register":
            from .tech_tasks import link
            url = link(d.id)
        elif block == "tech_reply":
            url += f"?tab=technique&machine={t.block.partition(':')[2]}"
        add("task", t.id, t.display_title, url, "Решение в карточке" if requires_decision(t.block) else "Выполнить",
            "open", t.due, "high" if t.due <= today else "normal", t.assignee_id, t.updated_at,
            extra=d.number)
    for t in wt.visible_rows(db, user, wt.visible_query(user.id).where(WorkTask.status.in_(wt.OPEN))):
        if user.id not in (t.assignee_ids or []) and not (t.author_id == user.id and not t.assignee_ids):
            continue
        add("work_task", t.id, t.title, f"/tasks?t={t.id}", "Открыть задачу", t.status, t.due_on,
            t.priority, user.id, t.updated_at, extra=f"№{t.seq}")
    for a in db.scalars(asg.visible_query(user).where(Assignment.status.in_(asg.OPEN))):
        allowed = asg.allowed(user, a)
        primary = next((x for x in ("approve", "accept", "unblock", "start", "submit", "delegate") if x in allowed), None)
        if not primary:
            continue
        add("assignment", a.id, a.title, f"/assignments?open={a.id}", asg.ACTION_VERBS[primary].capitalize(),
            a.status, a.due_on, a.priority, a.executor_id or a.assignee_id, a.updated_at, extra=a.number)
    for d in office_rows:
        add("office", d["id"], d["subject"], f"/office?doc={d['id']}", d["verb"], "open",
            d["due_on"], owner_id=user.id, extra=d["number"], discriminator=d["verb"])
    return sorted(rows.values(), key=lambda r: (not r["overdue"], r["priority"] != "critical",
                                               r["priority"] not in ("high", "urgent"), r["due_at"] or "9999",
                                               r["key"]))
