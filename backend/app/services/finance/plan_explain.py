"""D-286: финансовое планирование, этап 4 — отклонения от плана и объяснения ответственных («блок ответов»).

- После закрытия месяца (с 1-го числа) по утверждённому плану года считается отклонение факта от плана по каждому показателю и направлению.
- Если факт ниже плана больше порога (черновик предложения, вопрос 6: 10 % и 3 млн ₽ за месяц), ответственному создаётся запрос
  объяснения со сроком до 5-го числа. Ответственный по умолчанию: контрактация и выручка ГШО и запчастей — КД, выручка сервиса —
  руководитель сервиса, поступления — ФД (первый активный сотрудник роли; если роли нет — ЗГД).
- Автоматическая часть разложения: «сдвиг сроков» — доставки ГШО, запланированные на этот месяц и не выполненные.
- Ответ: причина из списка, комментарий, ожидаемая новая дата и сумма, мера. ЗГД принимает или возвращает с вопросом.
- Просрочка ответа — одно уведомление ЗГД; на пульте — сигнал «не дано объяснение отклонения».
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.roles import Role
from ...models import FinPlanExplanation, FinPlanVersion, User
from ...core.clock import today as msk_today
from ..deal_service import audit, notify
from . import plan as fp
from .money import ZERO, dec, s

THRESHOLD_PCT = Decimal("10")   # утверждено владельцем 05.12 (вопрос 6): 10 % и 3 млн ₽, срок — 5-е число
THRESHOLD_RUB = Decimal("3000000")
REASONS = {"volume": "меньше сделок или машин", "price": "цена и скидки", "fx": "курс валюты", "shift": "сдвиг сроков (уехало в следующий месяц)",
           "lost": "сделка сорвалась (проиграна, отменена)", "other": "другое"}
RESPONSIBLE_ROLE = {("contracting", "gsho"): "cd", ("contracting", "parts"): "cd", ("revenue", "gsho"): "cd", ("revenue", "parts"): "cd",
                    ("revenue", "service"): "service_head", ("receipts", "gsho"): "fd", ("receipts", "parts"): "fd", ("receipts", "service"): "fd"}
STATUS_TITLES = {"requested": "ждёт объяснения", "answered": "объяснено — на проверке ЗГД", "accepted": "принято", "returned": "возвращено с вопросом"}


def _role_user(db: Session, role: str) -> Optional[User]:
    us = [u for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.created_at)).all() if role in (u.roles or [])]
    return us[0] if us else None


def _system_user(db: Session):
    from ...core.auth import CurrentUser
    from ...core.roles import Role
    from ..access_service import acting_for, perms_for
    u = _role_user(db, "gd")
    if u is None:
        return None
    return CurrentUser(id=u.id, email=u.email, display_name=u.display_name, roles={Role(r) for r in u.roles if r in Role._value2member_map_},
                       observer_scope=u.observer_scope or {}, perms=perms_for(db, u), acting_for=acting_for(db, u))


def _shift(db: Session, user, year: int, month: int, today: date) -> Decimal:
    """Сдвиг сроков: доставки ГШО с плановой (уточнённой) датой в этом месяце, факта нет."""
    total = ZERO
    for x in fp.portfolio_rows(db, user, today):
        if x["line"] == "gsho" and x["on"] and x["on"].year == year and x["on"].month == month and x["amount"] is not None:
            total += x["amount"]
    return total


def check(db: Session, today: Optional[date] = None) -> int:
    """Фоновое задание: запросы объяснений за прошлый месяц и напоминание ЗГД о просрочке. Повтор безопасен."""
    today = today or msk_today()
    y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    v = db.scalar(select(FinPlanVersion).where(FinPlanVersion.year == y, FinPlanVersion.status == "approved").limit(1))
    created = 0
    user = _system_user(db) if v is not None and _LAST_RUN.get("on") != today else None
    if v is not None and user is not None:
        _LAST_RUN["on"] = today
        rep = fp.report(db, user, y, today)
        due = date(today.year, today.month, 5) if today.day <= 5 else today
        for metric, mt in rep["metrics"].items():
            for ln in mt["lines"]:
                plan, fact = dec(ln["plan"][m - 1]), dec(ln["fact"][m - 1]) or ZERO
                if not plan:
                    continue
                dev = fact - plan
                if dev >= 0 or (-dev) < THRESHOLD_RUB or (-dev) / plan * 100 < THRESHOLD_PCT:
                    continue
                if db.scalar(select(FinPlanExplanation.id).where(FinPlanExplanation.year == y, FinPlanExplanation.month == m,
                                                                 FinPlanExplanation.metric == metric, FinPlanExplanation.line == ln["line"])):
                    continue
                resp = _role_user(db, RESPONSIBLE_ROLE.get((metric, ln["line"]), "gd")) or _role_user(db, "gd")
                factors = {"shift": s(_shift(db, user, y, m, today))} if (metric, ln["line"]) == ("revenue", "gsho") else {}
                e = FinPlanExplanation(year=y, month=m, metric=metric, line=ln["line"], plan=plan, fact=fact, factors=factors,
                                       responsible_id=resp.id if resp else None, due_on=due)
                db.add(e)
                db.flush()
                created += 1
                if resp:
                    notify(db, None, resp.id, "fin_plan_explain", None,
                           f"Объясните отклонение: {fp.METRICS[metric]} · {fp.LINES[ln['line']]} за {fp.MONTHS[m - 1]} {y} — факт {_mln(fact)} из плана {_mln(plan)} "
                           f"({float(dev / plan * 100):.0f} %). Срок — до {due:%d.%m}.", link=f"/plan?view=explain&id={e.id}")
    # просрочка ответа — одно уведомление ЗГД
    gd = _role_user(db, "gd")
    for e in db.scalars(select(FinPlanExplanation).where(FinPlanExplanation.status.in_(("requested", "returned")), FinPlanExplanation.due_on < today)).all():
        if (e.factors or {}).get("overdue_notified") or gd is None:
            continue
        e.factors = {**(e.factors or {}), "overdue_notified": today.isoformat()}
        who = db.get(User, e.responsible_id).display_name if e.responsible_id and db.get(User, e.responsible_id) else "ответственный не назначен"
        notify(db, None, gd.id, "fin_plan_explain", None,
               f"Не дано объяснение отклонения: {fp.METRICS[e.metric]} · {fp.LINES[e.line]} за {fp.MONTHS[e.month - 1]} {e.year} — {who}, срок был {e.due_on:%d.%m}.",
               link=f"/plan?view=explain&id={e.id}")
    return created


_LAST_RUN: dict = {}   # запросы создаются один раз в день (процесс фоновых заданий); просрочка — каждый цикл


def _mln(v: Decimal) -> str:
    return f"{float(v) / 1e6:.1f} млн ₽".replace(".", ",")


def can_answer(user, e: FinPlanExplanation) -> bool:
    return e.responsible_id == user.id or e.responsible_id in (user.acting_for or set()) or user.can("fin_plan", 2)


def dto(db: Session, e: FinPlanExplanation, user) -> dict:
    nm = lambda uid: (db.get(User, uid).display_name if uid and db.get(User, uid) else "")   # noqa: E731
    plan, fact = dec(e.plan), dec(e.fact)
    return {"id": e.id, "year": e.year, "month": e.month, "month_title": f"{fp.MONTHS[e.month - 1]} {e.year}", "metric": e.metric, "metric_title": fp.METRICS.get(e.metric, e.metric),
            "line": e.line, "line_title": fp.LINES.get(e.line, e.line), "plan": s(plan), "fact": s(fact), "deviation": s(fact - plan),
            "deviation_pct": float(round((fact - plan) / plan * 100, 1)) if plan else None, "factors": {k: v for k, v in (e.factors or {}).items() if k != "overdue_notified"},
            "responsible": nm(e.responsible_id), "responsible_id": e.responsible_id, "due_on": e.due_on.isoformat(), "overdue": e.status in ("requested", "returned") and e.due_on < msk_today(),
            "status": e.status, "status_title": STATUS_TITLES[e.status], "reason_code": e.reason_code, "reason_title": REASONS.get(e.reason_code, ""),
            "comment": e.comment, "expected_on": e.expected_on.isoformat() if e.expected_on else None, "expected_amount": s(dec(e.expected_amount)) if e.expected_amount is not None else None,
            "measure": e.measure, "answered_by": nm(e.answered_by), "answered_at": e.answered_at.isoformat() if e.answered_at else None,
            "reviewed_by": nm(e.reviewed_by), "review_comment": e.review_comment,
            "can_answer": e.status in ("requested", "returned") and can_answer(user, e), "can_review": e.status == "answered" and user.has(Role.GD)}


def answer(db: Session, user, e: FinPlanExplanation, reason_code: str, comment: str, expected_on: Optional[date], expected_amount, measure: str) -> FinPlanExplanation:
    if e.status not in ("requested", "returned"):
        raise HTTPException(409, "Объяснение уже дано")
    if not can_answer(user, e):
        raise HTTPException(403, "Объясняет ответственный")
    if reason_code not in REASONS:
        raise HTTPException(422, "Выберите причину")
    if len(comment.strip()) < 10:
        raise HTTPException(422, "Опишите причину подробнее (не короче 10 символов)")
    e.reason_code, e.comment, e.expected_on, e.measure = reason_code, comment.strip(), expected_on, measure.strip()
    e.expected_amount = dec(expected_amount) if expected_amount not in (None, "") else None
    e.status, e.answered_by, e.answered_at = "answered", user.id, datetime.now(timezone.utc)
    audit(db, user.id, None, "fin_plan_explanation", e.id, "answer", after={"reason": reason_code})
    gd = _role_user(db, "gd")
    if gd and gd.id != user.id:
        notify(db, None, gd.id, "fin_plan_explain", None, f"Дано объяснение отклонения: {fp.METRICS[e.metric]} · {fp.LINES[e.line]} за {fp.MONTHS[e.month - 1]} {e.year} — "
               f"{REASONS[reason_code]}.", link=f"/plan?view=explain&id={e.id}")
    return e


def review(db: Session, user, e: FinPlanExplanation, accept: bool, comment: str) -> FinPlanExplanation:
    if e.status != "answered":
        raise HTTPException(409, "Проверить можно только данное объяснение")
    if not accept and len(comment.strip()) < 5:
        raise HTTPException(422, "Напишите, что уточнить")
    e.status = "accepted" if accept else "returned"
    e.reviewed_by, e.reviewed_at, e.review_comment = user.id, datetime.now(timezone.utc), comment.strip()
    audit(db, user.id, None, "fin_plan_explanation", e.id, "accept" if accept else "return", after={"comment": e.review_comment})
    if e.responsible_id and not accept:
        notify(db, None, e.responsible_id, "fin_plan_explain", None, f"ЗГД вернул объяснение отклонения ({fp.METRICS[e.metric]} · {fp.LINES[e.line]} за "
               f"{fp.MONTHS[e.month - 1]} {e.year}): {e.review_comment}", link=f"/plan?view=explain&id={e.id}")
    return e


def overdue_for_cockpit(db: Session, today: date) -> list[FinPlanExplanation]:
    return list(db.scalars(select(FinPlanExplanation).where(FinPlanExplanation.status.in_(("requested", "returned")), FinPlanExplanation.due_on < today)).all())
