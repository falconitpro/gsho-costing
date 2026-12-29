"""Личные выпуски полного пакета отчётов по закрытым месяцам и кварталам, только в CRM."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ...core import clock
from ...core.auth import CurrentUser
from ...core.roles import Role, effective_perms
from ...models import AccessRule, FinanceReportIssue as Issue, FinanceReportRun, NotificationLog, User
from ..access_service import user_overrides
from . import access, reports, turnover

log = logging.getLogger(__name__)
FIRST = datetime(2027, 1, 1, 9, tzinfo=clock.MSK)
RETRY = timedelta(minutes=15)
READ_GROUPS = ("fin_plan", "cost", "payment_terms", "factory_price_history", "intragroup_chain")


def _full(user: CurrentUser) -> bool:
    return turnover.can_view(user) and access.can_edit(user) and all(user.can(k) for k in READ_GROUPS)


def _recipient(db: Session, uid: str) -> CurrentUser | None:
    """Только собственные роли. Для архивных файлов проверяем матрицу без 30-секундного кэша."""
    u = db.get(User, uid, populate_existing=True)
    if not u or not u.is_active or not {Role.FD.value, Role.GD.value}.intersection(u.roles or []):
        return None
    roles = {Role(r) for r in u.roles}
    rules = {}
    for role, group, level in db.execute(select(AccessRule.role, AccessRule.field_group, AccessRule.level)):
        rules.setdefault(role, {})[group] = level
    actor = CurrentUser(u.id, u.email, u.display_name, roles, u.observer_scope or {},
                        effective_perms(roles, rules, user_overrides(db, uid)))
    return actor if _full(actor) and access.Visibility(db, actor).entities is None else None


def can_access(db: Session, user: CurrentUser) -> bool:
    return _full(user) and _recipient(db, user.id) is not None


def _schedule(now: datetime):
    at = FIRST
    while at <= now:
        day = clock.msk_date(at)
        yield at, "month", reports._month(day, -1), day - timedelta(days=1)
        if day.month % 3 == 1:
            yield at, "quarter", reports._month(day, -3), day - timedelta(days=1)
        at = datetime.combine(reports._month(day, 1), FIRST.timetz())


def _enqueue(db: Session, now: datetime) -> None:
    # Адресаты и отметка выпуска фиксируются одним коммитом, до тяжёлой генерации.
    existing = set(db.scalars(select(FinanceReportRun.scheduled_at)))
    slots = {}
    for at, kind, a, b in _schedule(now):
        if at not in existing:
            slots.setdefault(at, []).append((kind, a, b))
    if not slots:
        return
    ids = [uid for uid, roles in db.execute(select(User.id, User.roles).where(User.is_active.is_(True)))
           if {Role.FD.value, Role.GD.value}.intersection(roles or []) and _recipient(db, uid)]
    for at, periods in slots.items():
        claim = insert(FinanceReportRun).values(scheduled_at=at).on_conflict_do_nothing()
        if db.scalar(claim.returning(FinanceReportRun.scheduled_at)) is None:
            continue
        for kind, a, b in periods:
            for uid in ids:
                db.add(Issue(user_id=uid, period_kind=kind, date_from=a, date_to=b, scheduled_at=at))


def _publish(db: Session, row: Issue, user: CurrentUser, now: datetime) -> None:
    p = reports.Period(row.date_from, row.date_to)
    pack = reports.Reports(db, user, access.Visibility(db, user), p)
    kinds = list(reports.KINDS)
    warnings = [w["text"] for w in pack.warnings()]
    xlsx, _ = pack.xlsx(kinds)
    pdf, _ = pack.pdf(kinds)
    row.warnings, row.xlsx, row.pdf = warnings, xlsx, pdf
    row.status, row.generated_at, row.error_code = "ready", now, None
    # notify() отправляет также заместителям и во внешние каналы. Это только запись «Для сведения»:
    # событие в INFO_EVENTS исключено из утренней почтовой сводки.
    db.add(NotificationLog(user_id=user.id, event="finance_report_ready", channel="app", status="sent",
                           text=f"Финансовые отчёты: {p.title}. Excel и PDF готовы.",
                           link="/finance?tab=reports&archive=1", at=now))


def run_due(db: Session, now: datetime | None = None) -> int:
    """Вызывается минутным циклом с отдельной сессией. После остановки продолжает с незавершённых строк."""
    now = now or clock.now()
    if now < FIRST:
        return 0
    _enqueue(db, now)
    db.flush()
    due = (Issue.scheduled_at <= now, Issue.status != "ready",
           or_(Issue.last_attempt_at.is_(None), Issue.last_attempt_at <= now - RETRY))
    ids = db.scalars(select(Issue.id).where(*due).order_by(Issue.scheduled_at, Issue.id)).all()
    db.commit()
    count = 0
    for issue_id in ids:
        # Оба файла и предупреждения читают один снимок БД. Сбой одного адресата не отменяет остальные.
        with db.begin():
            db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            row = db.scalar(select(Issue).where(Issue.id == issue_id, *due).with_for_update(skip_locked=True)
                            .execution_options(populate_existing=True))
            if row is None:
                continue
            user = _recipient(db, row.user_id)
            if not user:
                continue
            row.attempts += 1
            row.last_attempt_at = now
            try:
                with db.begin_nested():
                    _publish(db, row, user, now)
            except Exception as exc:  # повтор после паузы, без сумм и персональных данных в журнале
                row.status, row.error_code = "failed", type(exc).__name__[:64]
                log.warning("finance report %s failed: %s", issue_id, row.error_code)
            else:
                count += 1
    return count
