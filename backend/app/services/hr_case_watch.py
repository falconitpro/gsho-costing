"""«Персонал», этап 1: напоминания о сроках шагов дел (фоновое задание, раз в час, в рабочие дни после 9:00 МСК).

За N рабочих дней до срока (настройка remind_days_before; не настроена — только в день срока) и после просрочки —
ответственному и наблюдателям дела, у которых есть доступ к делу. Текст нейтральный: для больничного — «отсутствие».
Каждое напоминание — один раз на срок: повтор узнаётся по журналу уведомлений (событие + ссылка со сроком).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calc.calendar import DEFAULT_CALENDAR as CAL
from ..models import HrCase, User
from . import hr_cases as hcs
from .hr_watch import _send

MSK = timezone(timedelta(hours=3))
EV_DUE, EV_OVERDUE, EV_ESCALATE = "hr_case_due", "hr_case_overdue", "hr_advance_escalated"


def _escalate_to(db: Session) -> set[str]:
    from .access_service import perms_for
    return {u.id for u in db.scalars(select(User).where(User.is_active.is_(True)))
            if perms_for(db, u).get("hr_imprest", 0) >= 2 and perms_for(db, u).get("hr_cases", 0) >= 1}


def _workdays_until(today, due) -> int:
    n, d = 0, today
    while d < due:
        d += timedelta(days=1)
        if CAL.is_workday(d):
            n += 1
    return n


def _recipients(db: Session, c: HrCase) -> set[str]:
    from .access_service import perms_for
    grp = "hr_sick" if c.sensitivity == "sick" else "hr_cases"
    out = set()
    for uid in {c.owner_id, *(c.watcher_ids or [])} - {None}:
        u = db.get(User, uid)
        if u is not None and u.is_active and perms_for(db, u).get(grp, 0) >= 1:
            out.add(uid)
    return out


def check(db: Session, now: Optional[datetime] = None) -> int:
    now = (now or datetime.now(timezone.utc)).astimezone(MSK)
    today = now.date()
    from . import hr_trips
    sent = hr_trips.auto_reports(db, today)   # авансовый отчёт после даты возвращения — и в выходные
    if not CAL.is_workday(today) or now.hour < 9:
        return sent
    for c in db.scalars(select(HrCase).where(HrCase.status == "open", HrCase.due_on.is_not(None))):
        sd = hcs.step_def(c, c.step) if c.step else None
        what = "отсутствие" if c.sensitivity == "sick" else (sd["title"] if sd else "")
        link = f"/hr?tab=cases&case={c.id}&due={c.due_on.isoformat()}&step={c.step}"
        if c.due_on < today:
            sent += _send(db, _recipients(db, c), EV_OVERDUE, f"Просрочен срок по делу {c.number} ({what}): {c.due_on:%d.%m.%Y}", link)
            if c.kind == "advance_report":   # эскалация: подотчёт не закрыт в срок — тем, кто отвечает за подотчётные суммы
                sent += _send(db, _escalate_to(db) - _recipients(db, c), EV_ESCALATE,
                              f"Авансовый отчёт {c.number} просрочен (срок {c.due_on:%d.%m.%Y}) — подотчёт не закрыт", link)
            continue
        before = hcs.setting_int(db, c.employer_id, "remind_days_before", "days", today) or 0
        if _workdays_until(today, c.due_on) <= before:
            sent += _send(db, _recipients(db, c), EV_DUE, f"Срок по делу {c.number} ({what}): {c.due_on:%d.%m.%Y}", link)
    return sent
