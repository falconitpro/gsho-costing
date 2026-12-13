"""«Персонал», этап 3: график отпусков, увольнение (окончательный расчёт и компенсация отпуска), требования СФР.

Те же правила, что у дел этапов 1–2 (services/hr_cases.py): маршрут по версии шаблона, шаги закрываются на сервере по порядку,
история — только добавление, версия записи (409), Idempotency-Key, сроки — версиями настроек (без настройки — «срок не настроен»).

График отпусков — версия на год (hr_vacation_schedules) с частями отпуска сотрудников (hr_vacation_plan_items). Утверждённая
версия не меняется: изменение — новая версия с причиной и автором, своим приказом и ознакомлением тех, кого оно касается.
Приказ — черновик в Канцелярии, лист ознакомления назначается при подписании тем, у кого есть вход в CRM; у остальных
ознакомление вносится вручную. Отпуск сверяется с утверждённым графиком на шаге «Проверка остатка и дат»: вне графика —
только с согласованием руководителя подразделения (или ЗГД) в CRM либо по служебной записке (подтверждено вручную).

Увольнение — дело HR-У по кадровому событию terminate (событие не меняется). Остаток отпуска к компенсации — из ЗУП вручную,
сумма окончательного расчёта — зашифрована (право «Оплата труда»), выплата — обязательство в Финансах (source_type=hr_termination).

Требование СФР — дело HR-С: позиции запрошенного, ответ (файл), отправка и квитанция — разные статусы. Требование по пособиям
(вид sick) — чувствительное: видят только бухгалтер по зарплате, ЗГД и ФД. Интеграций с СФР и ЗУП нет — всё внешнее «вручную».
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calc.calendar import DEFAULT_CALENDAR as CAL, FIXED_HOLIDAYS
from ..core.clock import today as msk_today
from ..core.roles import EDIT, READ
from ..models import (HrAbsence, HrCase, HrCaseEntry, HrCaseFile, HrCaseLink, HrEmployee, HrEmployeeEvent, HrEmployment, HrEventOrder,
                      HrSfrItem, HrSfrRequest, HrTermination, HrVacationBalance, HrVacationPlanItem, HrVacationSchedule, OfficeDoc, User)
from . import hr_cases as hcs
from . import hr_core as hc

NEEDS = ("vs_wishes", "vs_draft", "vs_approve", "vs_ack", "term_order", "term_balance", "term_pay", "term_book",
         "sfr_items", "sfr_answer", "sfr_send", "sfr_receipt")
SCHEDULE_STATUS = {"draft": "проект", "approved": "утверждён", "superseded": "заменён новой версией", "cancelled": "отменён"}
BOOK_KINDS = {"paper": "трудовая книжка", "std": "СТД-Р (сведения о трудовой деятельности)", "both": "трудовая книжка и СТД-Р"}
SFR_KINDS = {"docs": "Представление документов", "efs_fix": "Пояснения / исправления ЕФС-1", "sick": "Пособия и ЭЛН", "other": "Другое"}
SFR_CHANNELS = {"tks": "ТКС (электронно)", "mail": "заказное письмо", "personal": "лично под подпись"}
SFR_ANSWER = {"none": "не готов", "ready": "ответ готов, не отправлен", "sent": "отправлен, квитанции нет", "accepted": "принят СФР",
              "rejected": "не принят — готовится заново"}
SFR_ITEM_STATES = {"expected": "готовится", "ready": "готово", "dropped": "не требуется"}
MIN_PART = 14   # ст. 125 ТК: хотя бы одна часть отпуска — не менее 14 календарных дней


def _workdays_after(d: date, n: int) -> date:
    return CAL.add_working_days(d, n)


def vacation_days(d1: date, d2: date) -> int:
    """Календарные дни отпуска без нерабочих праздничных (ст. 120 ТК)."""
    n, d = 0, d1
    while d <= d2:
        if (d.month, d.day) not in FIXED_HOLIDAYS:   # переносы выходных дни отпуска не уменьшают
            n += 1
        d += timedelta(days=1)
    return n


# ================================================================== график отпусков

def schedule_of(db: Session, c: HrCase) -> HrVacationSchedule:
    s = db.scalar(select(HrVacationSchedule).where(HrVacationSchedule.case_id == c.id))
    if s is None:
        raise HTTPException(404, "График не найден")
    return s


def approved_schedule(db: Session, employer_id: str, year: int) -> Optional[HrVacationSchedule]:
    return db.scalar(select(HrVacationSchedule).where(HrVacationSchedule.employer_id == employer_id, HrVacationSchedule.year == year,
                                                      HrVacationSchedule.status == "approved"))


def items_of(db: Session, s: HrVacationSchedule) -> list[HrVacationPlanItem]:
    return list(db.scalars(select(HrVacationPlanItem).where(HrVacationPlanItem.schedule_id == s.id)
                           .order_by(HrVacationPlanItem.date_from, HrVacationPlanItem.id)))


def staff_of_year(db: Session, employer_id: str, year: int) -> list[HrEmployment]:
    y1, y2 = date(year, 1, 1), date(year, 12, 31)
    return list(db.scalars(select(HrEmployment).where(HrEmployment.employer_id == employer_id, HrEmployment.start_date <= y2)
                           .where((HrEmployment.end_date.is_(None)) | (HrEmployment.end_date >= y1))))


def schedule_due(db: Session, s: HrVacationSchedule, code: str) -> Optional[date]:
    if s.version_no == 1:
        n = hcs.setting_int(db, s.employer_id, "vacation_schedule_days_before_year", "days", date(s.year - 1, 12, 1))
        if code == "ack":
            return date(s.year, 1, 1) - timedelta(days=1)   # ознакомить до начала года, на который утверждён график
        # «не позднее чем за две недели до наступления календарного года»: для 14 дней — 17 декабря
        return date(s.year, 1, 1) - timedelta(days=n + 1) if n is not None else None
    # изменение графика: успеть до извещения о самой ранней изменённой части (ст. 123 ТК)
    changed = [i for i in items_of(db, s) if not _same_as_origin(db, i)]
    if not changed:
        return None
    first = min(i.date_from for i in changed)
    n = hcs.setting_int(db, s.employer_id, "vacation_notice_days_before", "days", first)
    return first - timedelta(days=n) if n is not None else None


def _origin(db: Session, i: HrVacationPlanItem) -> Optional[HrVacationPlanItem]:
    return db.get(HrVacationPlanItem, i.origin_id) if i.origin_id else None


def _same_as_origin(db: Session, i: HrVacationPlanItem) -> bool:
    o = _origin(db, i)
    return o is not None and o.date_from == i.date_from and o.date_to == i.date_to


def open_schedule_case(db: Session, user, employer_id: str, year: int, idem_key: Optional[str] = None, owner_id: Optional[str] = None) -> HrCase:
    if (c := hcs.existing(db, idem_key)) is not None:
        return c
    hcs.need(user, "hr_cases", EDIT, "График отпусков ведут сотрудники с правом «Дела и процессы: правка»")
    if not hc.in_scope(hcs.scope(db, user), employer_id):
        raise HTTPException(404, "Работодатель не найден")
    if not 2000 <= int(year) <= 2100:
        raise HTTPException(422, "Недопустимый год")
    live = db.scalar(select(HrVacationSchedule.id).where(HrVacationSchedule.employer_id == employer_id, HrVacationSchedule.year == year,
                                                         HrVacationSchedule.status != "cancelled"))
    if live:
        raise HTTPException(409, f"График на {year} год уже есть — изменения вносятся новой версией утверждённого графика")
    c = hcs._create_case(db, user, "vacation_schedule", employer_id, idem_key, owner_id=owner_id)
    s = HrVacationSchedule(case_id=c.id, employer_id=employer_id, year=year, version_no=_next_version(db, employer_id, year),
                           created_by=user.id, exclusions={})
    db.add(s)
    db.flush()
    hcs.refresh_due(db, c)
    return c


def _next_version(db: Session, employer_id: str, year: int) -> int:
    rows = db.scalars(select(HrVacationSchedule.version_no).where(HrVacationSchedule.employer_id == employer_id,
                                                                  HrVacationSchedule.year == year)).all()
    return max(rows or [0]) + 1


def revise_schedule(db: Session, user, s: HrVacationSchedule, version: Optional[int], reason: str, idem_key: Optional[str] = None) -> HrCase:
    """Изменение утверждённого графика — новая версия: части копируются (с прежними согласованием и ознакомлением),
    изменённые части согласуются и доводятся до сотрудника заново. Прежняя версия остаётся действующей до приказа."""
    if (c := hcs.existing(db, idem_key)) is not None:
        return c
    hcs.need(user, "hr_cases", EDIT, "График отпусков ведут сотрудники с правом «Дела и процессы: правка»")
    hcs.check_version(s, version)
    if s.status != "approved":
        raise HTTPException(409, "Новая версия создаётся от утверждённого графика")
    if not reason.strip():
        raise HTTPException(422, "Укажите причину изменения графика")
    if db.scalar(select(HrVacationSchedule.id).where(HrVacationSchedule.parent_id == s.id, HrVacationSchedule.status == "draft")):
        raise HTTPException(409, "Изменение этого графика уже готовится — продолжите его")
    c = hcs._create_case(db, user, "vacation_schedule", s.employer_id, idem_key)
    n = HrVacationSchedule(case_id=c.id, employer_id=s.employer_id, year=s.year, version_no=_next_version(db, s.employer_id, s.year),
                           parent_id=s.id, reason=reason.strip()[:4000], created_by=user.id, exclusions=dict(s.exclusions or {}))
    db.add(n)
    db.flush()
    for i in items_of(db, s):
        db.add(HrVacationPlanItem(schedule_id=n.id, employee_id=i.employee_id, employment_id=i.employment_id, wish_from=i.wish_from,
                                  wish_to=i.wish_to, wish_note=i.wish_note, date_from=i.date_from, date_to=i.date_to, days=i.days, note=i.note,
                                  origin_id=i.id, approver_id=i.approver_id, approved_at=i.approved_at, approved_by=i.approved_by,
                                  approve_confirm=i.approve_confirm, ack_on=i.ack_on, ack_confirm=i.ack_confirm, ack_ref=i.ack_ref))
    db.flush()
    hcs.entry(db, c, user, "comment", confirm="crm", data={"parent_version": s.version_no, "version": n.version_no}, comment=f"Изменение графика: {reason.strip()}")
    hcs.entry(db, c, user, "step", step="wishes", confirm="crm", data={"revision": True},
              comment=f"Изменение утверждённого графика (версия {s.version_no}) — пожелания не собираются")
    hcs.advance(db, user, c)
    return c


def _editable(db: Session, s: HrVacationSchedule) -> HrCase:
    c = db.get(HrCase, s.case_id)
    if s.status != "draft" or c.status != "open" or c.step not in ("wishes", "draft", "approve"):
        raise HTTPException(409, "Части отпуска меняются до приказа; утверждённый график — только новой версией с причиной")
    return c


def _check_item(db: Session, s: HrVacationSchedule, m: HrEmployment, d1: date, d2: date, skip_id: str = "") -> None:
    if not d1 or not d2 or d2 < d1:
        raise HTTPException(422, "Укажите даты: окончание не раньше начала")
    if d1.year != s.year or d2.year != s.year:
        raise HTTPException(422, f"Даты — в {s.year} году (переходящий отпуск разбейте на части по годам)")
    if d1 < m.start_date or (m.end_date and d2 > m.end_date):
        raise HTTPException(422, "Даты вне периода трудовых отношений")
    for i in db.scalars(select(HrVacationPlanItem).where(HrVacationPlanItem.schedule_id == s.id, HrVacationPlanItem.employee_id == m.employee_id)):
        if i.id != skip_id and i.date_from <= d2 and i.date_to >= d1:
            raise HTTPException(409, f"Пересекается с другой частью отпуска сотрудника ({i.date_from:%d.%m}–{i.date_to:%d.%m})")


def add_item(db: Session, user, s: HrVacationSchedule, employment_id: str, date_from: date, date_to: date, wish_from: Optional[date],
             wish_to: Optional[date], wish_note: str, note: str) -> HrVacationPlanItem:
    hcs.need(user, "hr_cases", EDIT)
    c = _editable(db, s)
    m, emp = hcs.employment_in_scope(db, user, employment_id)
    if m.employer_id != s.employer_id:
        raise HTTPException(422, "Сотрудник другого работодателя")
    _check_item(db, s, m, date_from, date_to)
    from .hr_trips import find_approver
    approver, why = find_approver(db, m, emp, date_from)
    i = HrVacationPlanItem(schedule_id=s.id, employee_id=emp.id, employment_id=m.id, wish_from=wish_from, wish_to=wish_to,
                           wish_note=wish_note.strip()[:2000], date_from=date_from, date_to=date_to, days=vacation_days(date_from, date_to),
                           note=note.strip()[:2000], approver_id=approver)
    db.add(i)
    db.flush()
    (s.exclusions or {}).pop(m.id, None)
    hcs.entry(db, c, user, "comment", step=c.step, confirm="crm", data={"plan_item": i.id, "employee": hc.full_name(emp), "from": str(date_from),
                                                                        "to": str(date_to), "approver": why},
              comment=f"Часть отпуска: {hc.full_name(emp)}, {date_from:%d.%m.%Y}–{date_to:%d.%m.%Y}")
    hcs.bump(s)
    hcs.bump(c)
    return i


def update_item(db: Session, user, i: HrVacationPlanItem, version: Optional[int], date_from: date, date_to: date, note: str,
                wish_from: Optional[date] = None, wish_to: Optional[date] = None, wish_note: Optional[str] = None) -> HrVacationPlanItem:
    hcs.need(user, "hr_cases", EDIT)
    hcs.check_version(i, version)
    s = db.get(HrVacationSchedule, i.schedule_id)
    c = _editable(db, s)
    m = db.get(HrEmployment, i.employment_id)
    _check_item(db, s, m, date_from, date_to, skip_id=i.id)
    prev = (i.date_from, i.date_to)
    i.date_from, i.date_to, i.days, i.note = date_from, date_to, vacation_days(date_from, date_to), note.strip()[:2000]
    if wish_from is not None or wish_to is not None:
        i.wish_from, i.wish_to = wish_from, wish_to
    if wish_note is not None:
        i.wish_note = wish_note.strip()[:2000]
    if prev != (date_from, date_to):   # новые даты — согласование и ознакомление заново
        i.approved_at, i.approved_by, i.approve_confirm, i.reject_comment = None, None, "", ""
        i.ack_on, i.ack_confirm, i.ack_ref = None, "", ""
        if c.step == "approve":
            from .deal_service import notify
            if i.approver_id:
                notify(db, None, i.approver_id, "hr_vacation_plan_approve", None, f"Согласуйте изменённые даты отпуска в графике {c.number}",
                       "/hr?tab=day")
    hcs.bump(i)
    hcs.entry(db, c, user, "comment", step=c.step, confirm="crm", data={"plan_item": i.id, "from": str(prev[0]), "to": str(prev[1]),
                                                                        "new_from": str(date_from), "new_to": str(date_to)},
              comment=f"Даты части отпуска: {prev[0]:%d.%m}–{prev[1]:%d.%m} → {date_from:%d.%m}–{date_to:%d.%m}")
    hcs.bump(s)
    hcs.bump(c)
    return i


def remove_item(db: Session, user, i: HrVacationPlanItem, version: Optional[int], reason: str) -> None:
    hcs.need(user, "hr_cases", EDIT)
    hcs.check_version(i, version)
    s = db.get(HrVacationSchedule, i.schedule_id)
    c = _editable(db, s)
    if not reason.strip():
        raise HTTPException(422, "Укажите причину")
    emp = db.get(HrEmployee, i.employee_id)
    hcs.entry(db, c, user, "comment", step=c.step, confirm="crm", data={"plan_item_removed": i.id, "from": str(i.date_from), "to": str(i.date_to)},
              comment=f"Часть отпуска убрана из проекта: {hc.full_name(emp)}, {i.date_from:%d.%m}–{i.date_to:%d.%m}. {reason.strip()}")
    db.delete(i)
    hcs.bump(s)
    hcs.bump(c)


def set_exclusion(db: Session, user, s: HrVacationSchedule, version: Optional[int], employment_id: str, reason: str) -> None:
    """Сотрудник не включается в график (декрет, увольнение до отпуска, принят в конце года) — только с причиной."""
    hcs.need(user, "hr_cases", EDIT)
    hcs.check_version(s, version)
    c = _editable(db, s)
    m, emp = hcs.employment_in_scope(db, user, employment_id)
    if m.employer_id != s.employer_id:
        raise HTTPException(422, "Сотрудник другого работодателя")
    ex = dict(s.exclusions or {})
    if reason.strip():
        if db.scalar(select(HrVacationPlanItem.id).where(HrVacationPlanItem.schedule_id == s.id, HrVacationPlanItem.employment_id == m.id)):
            raise HTTPException(409, "У сотрудника уже есть части отпуска в графике")
        ex[m.id] = reason.strip()[:500]
    else:
        ex.pop(m.id, None)
    s.exclusions = ex
    hcs.bump(s)
    hcs.entry(db, c, user, "comment", step=c.step, confirm="crm", data={"exclusion": m.id, "on": bool(reason.strip())},
              comment=(f"Не включается в график: {hc.full_name(emp)} — {reason.strip()}" if reason.strip() else f"Снова в графике: {hc.full_name(emp)}"))
    hcs.bump(c)


def is_item_approver(user, i: HrVacationPlanItem) -> bool:
    from ..core.roles import Role
    return user.id == i.approver_id or user.has(Role.GD)


def decide_item(db: Session, user, i: HrVacationPlanItem, version: Optional[int], approve: bool, comment: str, ext_no: str = "",
                ext_date: Optional[date] = None) -> HrVacationPlanItem:
    """Согласование строки графика: согласующий — в CRM; бухгалтер за него — только с номером и датой записки (вручную)."""
    hcs.check_version(i, version)
    s = db.get(HrVacationSchedule, i.schedule_id)
    c = db.get(HrCase, s.case_id)
    if s.status != "draft" or c.status != "open" or c.step != "approve":
        raise HTTPException(409, "График не ждёт согласования")
    actor = is_item_approver(user, i)
    if not actor:
        if not user.can("hr_cases", EDIT):
            raise HTTPException(403, "Согласует руководитель подразделения сотрудника или ЗГД")
        if not (ext_no.strip() and ext_date):
            raise HTTPException(422, "Согласование за руководителя — с номером и датой служебной записки")
    emp = db.get(HrEmployee, i.employee_id)
    if not approve:
        if not comment.strip():
            raise HTTPException(422, "Укажите причину отказа")
        i.reject_comment = comment.strip()[:2000]
        i.approved_at = None
        hcs.entry(db, c, user, "comment", step="approve", confirm="crm" if actor else "manual", ext_no=ext_no, ext_date=ext_date,
                  data={"plan_item": i.id, "decision": "rejected"}, comment=f"Не согласовано: {hc.full_name(emp)} — {comment.strip()}")
        from .deal_service import notify
        if c.owner_id and c.owner_id != user.id:
            notify(db, None, c.owner_id, "hr_vacation_plan_rejected", None, f"График {c.number}: даты {hc.full_name(emp)} не согласованы",
                   f"/hr?tab=cases&case={c.id}")
    else:
        i.approved_at, i.approved_by, i.approve_confirm, i.reject_comment = datetime.now(timezone.utc), user.id, "crm" if actor else "manual", ""
        hcs.entry(db, c, user, "comment", step="approve", confirm=i.approve_confirm, ext_no=ext_no, ext_date=ext_date,
                  data={"plan_item": i.id, "decision": "approved"}, comment=f"Согласовано: {hc.full_name(emp)}, {i.date_from:%d.%m}–{i.date_to:%d.%m}")
    hcs.bump(i)
    hcs.bump(c)
    return i


def ack_employee(db: Session, user, s: HrVacationSchedule, version: Optional[int], employment_id: str, ack_on: Optional[date], ref: str) -> int:
    """Ознакомление с графиком без входа в CRM: дата и способ (бумага, ЭКДО) — подтверждено вручную."""
    hcs.need(user, "hr_cases", EDIT)
    hcs.check_version(s, version)
    c = db.get(HrCase, s.case_id)
    if c.status != "open" or c.step != "ack":
        raise HTTPException(409, "Ознакомление вносится на шаге «Ознакомление сотрудников с графиком»")
    if not ack_on or not ref.strip():
        raise HTTPException(422, "Укажите дату ознакомления и способ или номер (лист ознакомления, ЭКДО)")
    if s.approved_on and ack_on < s.approved_on:
        raise HTTPException(422, "Дата ознакомления раньше подписания приказа")
    rows = [i for i in items_of(db, s) if i.employment_id == employment_id and not i.ack_on]
    if not rows:
        raise HTTPException(409, "У сотрудника нет частей, ожидающих ознакомления")
    for i in rows:
        i.ack_on, i.ack_confirm, i.ack_ref = ack_on, "manual", ref.strip()[:64]
        hcs.bump(i)
    emp = db.get(HrEmployee, rows[0].employee_id)
    hcs.entry(db, c, user, "comment", step="ack", confirm="manual", ext_no=ref.strip()[:64], ext_date=ack_on,
              data={"ack": employment_id, "items": len(rows)}, comment=f"Ознакомлен с графиком: {hc.full_name(emp)}")
    hcs.bump(s)
    hcs.bump(c)
    return len(rows)


def sync_acks(db: Session, s: HrVacationSchedule) -> int:
    """Отметки листа ознакомления Канцелярии (у кого есть вход в CRM) → ознакомление в графике «в CRM»."""
    if not s.office_doc_id:
        return 0
    doc = db.get(OfficeDoc, s.office_doc_id)
    acked = {}
    for a in (doc.acks or []) if doc else []:
        if a.get("acked_at"):
            acked[a["user_id"]] = a["acked_at"]
    n = 0
    for i in items_of(db, s):
        if i.ack_on:
            continue
        e = db.get(HrEmployee, i.employee_id)
        if e.user_id and e.user_id in acked:
            i.ack_on, i.ack_confirm, i.ack_ref = datetime.fromisoformat(acked[e.user_id]).date(), "crm", (doc.number or "")[:64]
            hcs.bump(i)
            n += 1
    return n


def _needs_ack(db: Session, s: HrVacationSchedule) -> list[HrVacationPlanItem]:
    return [i for i in items_of(db, s) if not i.ack_on]


def schedule_order_draft(db: Session, user, c: HrCase) -> OfficeDoc:
    from ..api.hr_orders import _office_hr_editors
    from . import office as office_svc
    from .deal_service import audit, notify
    s = schedule_of(db, c)
    for ln in db.scalars(select(HrCaseLink).where(HrCaseLink.case_id == c.id, HrCaseLink.kind == "office_doc")):
        d = db.get(OfficeDoc, ln.target_id)
        if d is not None and d.status != "cancelled":
            raise HTTPException(409, f"Приказ уже есть: {d.number or 'черновик'} — откройте его в Канцелярии")
    items = items_of(db, s)
    if not items:
        raise HTTPException(409, "В графике нет ни одной части отпуска")
    changed = [i for i in items if not _same_as_origin(db, i)] if s.parent_id else items
    lines = []
    for i in changed:
        e = db.get(HrEmployee, i.employee_id)
        lines.append(f"{hc.full_name(e)} ({e.personnel_no or 'б/н'}): {i.date_from:%d.%m.%Y} – {i.date_to:%d.%m.%Y}, {i.days} календ. дн.")
    if s.parent_id:
        parent = db.get(HrVacationSchedule, s.parent_id)
        subject = f"О внесении изменений в график отпусков на {s.year} год"
        body = (f"Внести изменения в график отпусков на {s.year} год (версия {parent.version_no}).\nПричина: {s.reason}.\n"
                f"Новые даты отпусков:\n" + "\n".join(lines) + "\nОзнакомить работников с изменениями под подпись.")
    else:
        subject = f"Об утверждении графика отпусков на {s.year} год"
        body = (f"Утвердить график отпусков на {s.year} год (приложение — {len(items)} строк).\n" + "\n".join(lines)
                + "\nОзнакомить работников с графиком под подпись. Контроль — бухгалтер по заработной плате.")
    acks = []
    for i in changed:
        e = db.get(HrEmployee, i.employee_id)
        if e.user_id and e.user_id not in acks:
            acks.append(e.user_id)
    doc = OfficeDoc(entity_id=c.employer_id, kind="order", category="hr", subject=subject[:512],
                    summary=f"Сформирован в «Персонале» по делу {c.number}", body=body, effective_on=date(s.year, 1, 1) if not s.parent_id else None,
                    status="draft", created_by=user.id, files=[], history=[], comments=[], pay_restricted=False, viewer_ids=[], planned_acks=acks)
    db.add(doc)
    db.flush()
    office_svc.hist(doc, user.id, "created", f"из «Персонала», дело {c.number}; ознакомить в CRM: {len(acks)}")
    db.add(HrCaseLink(case_id=c.id, kind="office_doc", target_id=doc.id, created_by=user.id))
    hcs.entry(db, c, user, "link", step="order", confirm="crm", data={"office_doc_id": doc.id, "planned_acks": len(acks)})
    audit(db, user.id, None, "hr_case", c.id, "order_draft", after={"office_doc_id": doc.id})
    for uid in _office_hr_editors(db, exclude=user.id):
        notify(db, None, uid, "office_hr_order", None, f"Приказ по личному составу на регистрацию: {subject}", f"/office?doc={doc.id}")
    hcs.bump(c)
    return doc


def schedule_approved(db: Session, user, c: HrCase, office_doc_id: Optional[str], signed_on: Optional[date]) -> None:
    """Приказ подписан: версия — утверждённая, прежняя — «заменена новой версией» (остаётся в истории)."""
    s = schedule_of(db, c)
    s.status, s.office_doc_id, s.approved_on = "approved", office_doc_id, signed_on or msk_today()
    if s.parent_id:
        p = db.get(HrVacationSchedule, s.parent_id)
        if p.status == "approved":
            p.status = "superseded"
            hcs.bump(p)
    hcs.bump(s)
    sync_acks(db, s)


# ------------------------------------------------------------------ сверка отпуска с графиком

def plan_match(db: Session, a: HrAbsence) -> tuple[Optional[HrVacationSchedule], Optional[HrVacationPlanItem]]:
    s = approved_schedule(db, a.employer_id, a.date_from.year)
    if s is None:
        return None, None
    for i in items_of(db, s):
        if i.employment_id == a.employment_id and i.date_from <= a.date_from and a.date_to and a.date_to <= i.date_to:
            return s, i
    return s, None


def deviation_state(db: Session, c: HrCase) -> Optional[str]:
    """Последнее решение руководителя по отклонению от графика: approved | rejected | None."""
    st = None
    for e in db.scalars(select(HrCaseEntry).where(HrCaseEntry.case_id == c.id).order_by(HrCaseEntry.at, HrCaseEntry.id)):
        d = (e.data or {}).get("deviation")
        if d in ("approved", "rejected"):
            st = d
    return st


def vacation_approver(db: Session, c: HrCase) -> tuple[Optional[str], str]:
    from .hr_trips import find_approver
    m = db.get(HrEmployment, c.employment_id)
    a = db.get(HrAbsence, c.absence_id)
    return find_approver(db, m, db.get(HrEmployee, c.employee_id), a.date_from)


def is_vacation_approver(db: Session, user, c: HrCase) -> bool:
    from ..core.roles import Role
    return user.has(Role.GD) or user.id == vacation_approver(db, c)[0]


def vacation_schedule_check(db: Session, user, c: HrCase, a: HrAbsence, ext_no: str, ext_date: Optional[date], files: bool, confirm: str,
                            data: dict) -> tuple[str, dict]:
    s, item = plan_match(db, a)
    if s is None:
        return confirm, {**data, "schedule": "none"}
    if item is not None:
        if not a.by_schedule:
            a.by_schedule = True
            hcs.bump(a)
        return confirm, {**data, "schedule": "match", "plan_item": item.id, "schedule_version": s.version_no}
    if a.by_schedule:
        a.by_schedule = False   # даты не совпали с графиком — отпуск вне графика
        hcs.bump(a)
    dev = deviation_state(db, c)
    base = {**data, "schedule": "deviation", "schedule_version": s.version_no}
    if dev == "approved":
        return confirm, {**base, "deviation": "approved_before"}
    if is_vacation_approver(db, user, c):
        return confirm, {**base, "deviation": "approved", "approver_is_actor": True}
    if ext_no and ext_date:
        return "manual", {**base, "deviation": "approved", "memo": True}
    raise HTTPException(409, f"Отпуск вне утверждённого графика на {a.date_from.year} год (версия {s.version_no}) — нужно согласование "
                             "руководителя: он согласует в CRM, либо укажите номер и дату служебной записки")


def decide_deviation(db: Session, user, c: HrCase, version: Optional[int], approve: bool, comment: str, idem_key: Optional[str]) -> HrCase:
    if idem_key and db.scalar(select(HrCaseEntry.id).where(HrCaseEntry.idem_key == idem_key)):
        return c
    if c.kind != "vacation" or not is_vacation_approver(db, user, c):
        raise HTTPException(404, "Дело не найдено")
    hcs.check_version(c, version)
    a = db.get(HrAbsence, c.absence_id)
    if c.status != "open" or c.step not in ("request", "check") or plan_match(db, a) [0] is None or plan_match(db, a)[1] is not None:
        raise HTTPException(409, "Отпуск не ждёт согласования отклонения от графика")
    if not approve and not comment.strip():
        raise HTTPException(422, "Укажите причину отказа")
    hcs.entry(db, c, user, "comment", step=c.step, confirm="crm", data={"deviation": "approved" if approve else "rejected", "approver_is_actor": True},
              comment=comment or ("Отпуск вне графика согласован" if approve else ""), idem_key=idem_key)
    hcs.bump(c)
    if not approve and c.owner_id and c.owner_id != user.id:
        from .deal_service import notify
        notify(db, None, c.owner_id, "hr_vacation_deviation_rejected", None, f"{c.number}: отпуск вне графика не согласован", f"/hr?tab=cases&case={c.id}")
    return c


# ================================================================== увольнение

def termination_of(db: Session, c: HrCase) -> HrTermination:
    t = db.scalar(select(HrTermination).where(HrTermination.case_id == c.id))
    if t is None:
        raise HTTPException(404, "Увольнение не найдено")
    return t


def open_termination_case(db: Session, user, event_id: str, auto: bool = False, idem_key: Optional[str] = None) -> HrCase:
    if (c := hcs.existing(db, idem_key)) is not None:
        return c
    if not auto:
        hcs.need(user, "hr_cases", EDIT, "Дела ведут сотрудники с правом «Дела и процессы: правка»")
    ev = db.get(HrEmployeeEvent, event_id)
    if ev is None or ev.kind != "terminate":
        raise HTTPException(404, "Событие увольнения не найдено")
    m = db.get(HrEmployment, ev.employment_id)
    if not auto and not hc.in_scope(hcs.scope(db, user), m.employer_id):
        raise HTTPException(404, "Событие увольнения не найдено")
    if ev.id in hc.cancelled_ids(hc.events_of(db, [m.id])[m.id]):
        raise HTTPException(409, "Увольнение отменено")
    t = db.scalar(select(HrTermination).where(HrTermination.event_id == ev.id))
    if t is not None:
        old = db.get(HrCase, t.case_id)
        if old.status != "cancelled":
            if auto:
                return old
            raise HTTPException(409, f"По этому увольнению уже есть дело {old.number}")
    c = hcs._create_case(db, user, "termination", m.employer_id, idem_key, employee_id=m.employee_id, employment_id=m.id,
                         period=hcs.month_of(ev.effective_from))
    db.add(HrTermination(case_id=c.id, event_id=ev.id, employer_id=m.employer_id, employee_id=m.employee_id, employment_id=m.id,
                         last_day=ev.effective_from))
    db.flush()
    if auto:
        hcs.entry(db, c, user, "comment", confirm="crm", comment="Дело открыто автоматически по событию увольнения в кадрах")
    hcs.refresh_due(db, c)
    return c


def cancel_for_event(db: Session, user, event_id: str, reason: str) -> Optional[HrCase]:
    """Увольнение отменено в кадрах — открытое дело отменяется с той же причиной (завершённое не трогаем)."""
    t = db.scalar(select(HrTermination).where(HrTermination.event_id == event_id))
    if t is None:
        return None
    c = db.get(HrCase, t.case_id)
    if c.status != "open":
        return None
    sync_term_obligation(db, user, t, active=False)
    c.status, c.step, c.due_on, c.closed_at = "cancelled", "", None, datetime.now(timezone.utc)
    hcs.entry(db, c, user, "cancel", confirm="crm", comment=f"Увольнение отменено в кадрах: {reason.strip()}")
    hcs.bump(c)
    return c


def missing_terminations(db: Session, user) -> list[dict]:
    """Действующие увольнения без дела (например, из импорта ЗУП) — чтобы окончательный расчёт не потерялся."""
    sc = hcs.scope(db, user)
    have = set(db.scalars(select(HrTermination.event_id).join(HrCase, HrCase.id == HrTermination.case_id)
                          .where(HrCase.status != "cancelled")).all())
    out = []
    since = msk_today() - timedelta(days=120)
    for ev in db.scalars(select(HrEmployeeEvent).where(HrEmployeeEvent.kind == "terminate", HrEmployeeEvent.effective_from >= since)):
        if ev.id in have:
            continue
        m = db.get(HrEmployment, ev.employment_id)
        if m is None or not hc.in_scope(sc, m.employer_id) or ev.id in hc.cancelled_ids(hc.events_of(db, [m.id])[m.id]):
            continue
        out.append({"event_id": ev.id, "employee": hc.full_name(db.get(HrEmployee, m.employee_id)), "last_day": ev.effective_from,
                    "employer_id": m.employer_id})
    return sorted(out, key=lambda x: x["last_day"])


def _live_order(db: Session, event_id: str) -> Optional[OfficeDoc]:
    for ln in db.scalars(select(HrEventOrder).where(HrEventOrder.event_id == event_id).order_by(HrEventOrder.created_at.desc())):
        d = db.get(OfficeDoc, ln.office_doc_id)
        if d is not None and d.status != "cancelled":
            return d
    return None


def _seal(v: Optional[float], aad: str) -> str:
    from .hr_trips import _seal as seal
    return seal(v, aad)


def _unseal(text: str, aad: str):
    from .hr_trips import _unseal as unseal
    return unseal(text, aad)


def sync_term_obligation(db: Session, user, t: HrTermination, active: bool = True) -> None:
    from ..models import FinanceObligation
    from .finance.obligations import LineSpec, project_lines
    amount = _unseal(t.amount_enc, f"term|{t.id}") if t.amount_enc else None
    specs = []
    if amount and amount > 0 and active:
        c = db.get(HrCase, t.case_id)
        emp = db.get(HrEmployee, t.employee_id)
        fields = {"deal_id": None, "contract_id": None, "legal_entity_id": t.employer_id, "counterparty_kind": "employee",
                  "counterparty_id": t.employee_id, "counterparty_name_snapshot": hc.full_name(emp)[:255], "direction": "out",
                  "nature": "operational", "title": f"Окончательный расчёт при увольнении: {c.number}"[:255], "event_code": "hr_termination_pay",
                  "source_line_no": 1, "legal_due_on": t.last_day, "legal_due_text": "в день увольнения (ст. 140 ТК)",
                  "event_on": t.paid_on or t.last_day, "event_is_fact": bool(t.paid_on), "forecast_on": t.paid_on or t.last_day}
        rev = hashlib.sha256(json.dumps({"a": str(amount), "d": str(t.paid_on)}, sort_keys=True).encode()).hexdigest()
        specs.append(LineSpec(key="final", revision=rev, amount=amount, currency="RUB", fields=fields, basis={"hr_case": c.number}))
    project_lines(db, "hr_termination", t.id, specs, user.id if user else None, None, "увольнение отменено")
    o = db.scalar(select(FinanceObligation).where(FinanceObligation.source_type == "hr_termination", FinanceObligation.source_id == t.id))
    t.finance_obligation_id = o.id if o else None


# ================================================================== требования СФР

def sfr_of(db: Session, c: HrCase) -> HrSfrRequest:
    r = db.scalar(select(HrSfrRequest).where(HrSfrRequest.case_id == c.id))
    if r is None:
        raise HTTPException(404, "Требование не найдено")
    return r


def sfr_received(db: Session, employer_id: str, channel: str, posted_on: Optional[date], received_on: Optional[date]) -> Optional[date]:
    if received_on:
        return received_on
    if channel == "mail" and posted_on:
        n = hcs.setting_int(db, employer_id, "sfr_mail_workdays", "days", posted_on)
        return _workdays_after(posted_on, n) if n is not None else None
    return None


def sfr_due(db: Session, r: HrSfrRequest) -> Optional[date]:
    if r.extended_to:
        return r.extended_to
    n = hcs.setting_int(db, r.employer_id, "sfr_answer_workdays", r.kind, r.received_on)
    return _workdays_after(r.received_on, n) if n is not None else None


def sfr_notice_due(db: Session, r: HrSfrRequest) -> Optional[date]:
    n = hcs.setting_int(db, r.employer_id, "sfr_notice_workdays", "days", r.received_on)
    return _workdays_after(r.received_on, n) if n is not None else None


def open_sfr_case(db: Session, user, employer_id: str, kind: str, req_no: str, req_date: date, channel: str, posted_on: Optional[date],
                  received_on: Optional[date], subject: str, items: list[str], employee_id: Optional[str] = None,
                  owner_id: Optional[str] = None, idem_key: Optional[str] = None) -> HrCase:
    if (c := hcs.existing(db, idem_key)) is not None:
        return c
    hcs.need(user, "hr_cases", EDIT, "Требования СФР ведут сотрудники с правом «Дела и процессы: правка»")
    if kind not in SFR_KINDS or channel not in SFR_CHANNELS:
        raise HTTPException(422, "Вид требования и способ получения — из списка")
    if kind == "sick":
        hcs.need(user, "hr_sick", EDIT, "Требования по пособиям ведёт бухгалтер по заработной плате")
    if not hc.in_scope(hcs.scope(db, user), employer_id):
        raise HTTPException(404, "Работодатель не найден")
    if not req_no.strip() or not req_date:
        raise HTTPException(422, "Укажите номер и дату требования")
    rec = sfr_received(db, employer_id, channel, posted_on, received_on)
    if rec is None:
        raise HTTPException(422, "Укажите дату получения (для заказного письма — дату отправки и настройку «считается полученным»)")
    if rec < req_date:
        raise HTTPException(422, "Дата получения раньше даты требования")
    if db.scalar(select(HrSfrRequest.id).where(HrSfrRequest.employer_id == employer_id, HrSfrRequest.req_no == req_no.strip(),
                                               HrSfrRequest.req_date == req_date)):
        raise HTTPException(409, "Требование с таким номером и датой уже зарегистрировано")
    titles = [x.strip()[:255] for x in items or [] if x and x.strip()]
    if not titles:
        raise HTTPException(422, "Перечислите, что запрошено (хотя бы одну позицию)")
    if employee_id:
        e = db.get(HrEmployee, employee_id)
        if e is None:
            raise HTTPException(422, "Сотрудник не найден")
    c = hcs._create_case(db, user, "sfr_request", employer_id, idem_key, employee_id=employee_id, owner_id=owner_id)
    if kind == "sick":
        c.sensitivity = "sick"   # требование по пособиям — видят только бухгалтер по зарплате, ЗГД и ФД
    r = HrSfrRequest(case_id=c.id, employer_id=employer_id, kind=kind, req_no=req_no.strip()[:64], req_date=req_date, channel=channel,
                     posted_on=posted_on, received_on=rec, subject=subject.strip()[:4000], employee_id=employee_id)
    db.add(r)
    db.flush()
    for t in titles:
        db.add(HrSfrItem(request_id=r.id, title=t))
    db.flush()
    hcs.entry(db, c, user, "comment", confirm="manual", ext_no=r.req_no, ext_date=req_date,
              data={"received_on": str(rec), "channel": channel, "items": len(titles), "received_calc": not received_on},
              comment=f"Требование зарегистрировано: получено {rec:%d.%m.%Y}" + (" (расчётно — заказное письмо)" if not received_on else ""))
    hcs.refresh_due(db, c)
    return c


def add_sfr_item(db: Session, user, c: HrCase, title: str) -> HrSfrItem:
    hcs.need(user, "hr_cases", EDIT)
    if c.status != "open" or c.step not in ("collect", "answer"):
        raise HTTPException(409, "Позиции добавляются, пока ответ не отправлен")
    if not title.strip():
        raise HTTPException(422, "Укажите, что запрошено")
    r = sfr_of(db, c)
    it = HrSfrItem(request_id=r.id, title=title.strip()[:255])
    db.add(it)
    db.flush()
    hcs.entry(db, c, user, "doc", data={"sfr_item": it.id, "title": it.title, "state": "expected"})
    if c.step == "answer":   # новая позиция после сбора — сбор заново
        hcs.entry(db, c, user, "reopen", step="collect", confirm="crm", comment="Добавлена позиция требования — сбор документов заново")
        c.step = "collect"
        hcs.refresh_due(db, c)
    hcs.bump(c)
    return it


def update_sfr_item(db: Session, user, it: HrSfrItem, version: Optional[int], state: str, remark: str, owner_id: Optional[str],
                    file_id: Optional[str]) -> HrSfrItem:
    hcs.need(user, "hr_cases", EDIT)
    hcs.check_version(it, version)
    r = db.get(HrSfrRequest, it.request_id)
    c = db.get(HrCase, r.case_id)
    if c.sensitivity == "sick":
        hcs.need(user, "hr_sick", EDIT, "Требования по пособиям ведёт бухгалтер по заработной плате")
    if c.status != "open" or c.step not in ("collect", "answer"):
        raise HTTPException(409, "Позиции меняются, пока ответ не отправлен")
    if state not in SFR_ITEM_STATES:
        raise HTTPException(422, "Состояние позиции — из списка")
    if state == "dropped" and not remark.strip():
        raise HTTPException(422, "Укажите, почему позиция не требуется")
    if file_id:
        f = db.get(HrCaseFile, file_id)
        if f is None or f.case_id != c.id:
            raise HTTPException(422, "Файл — из файлов этого дела")
        it.file_id = file_id
    if state == "ready" and not (it.file_id or remark.strip()):
        raise HTTPException(422, "«Готово» — с файлом из дела или пояснением, где документ")
    if owner_id:
        u = db.get(User, owner_id)
        if u is None or not u.is_active:
            raise HTTPException(422, "Ответственный — пользователь CRM")
        it.owner_id = owner_id
    prev = it.state
    it.state, it.remark = state, remark.strip()[:2000]
    hcs.bump(it)
    hcs.entry(db, c, user, "doc", data={"sfr_item": it.id, "title": it.title, "from": prev, "state": state}, comment=remark)
    hcs.bump(c)
    return it


def sfr_notice(db: Session, user, c: HrCase, version: Optional[int], notice_on: date, extended_to: Optional[date], ref: str, comment: str) -> HrCase:
    """Уведомление о невозможности представить в срок (и новый срок, если СФР его установил) — подтверждено вручную."""
    hcs.need(user, "hr_cases", EDIT)
    hcs.check_version(c, version)
    r = sfr_of(db, c)
    if c.status != "open" or c.step not in ("collect", "answer", "send"):
        raise HTTPException(409, "Уведомление вносится до отправки ответа")
    if not notice_on:
        raise HTTPException(422, "Укажите дату уведомления")
    if extended_to and extended_to <= r.received_on:
        raise HTTPException(422, "Новый срок — позже даты получения")
    late = sfr_notice_due(db, r)
    r.notice_on, r.extended_to = notice_on, extended_to or r.extended_to
    hcs.bump(r)
    hcs.entry(db, c, user, "comment", step=c.step, confirm="manual", ext_no=ref.strip()[:64], ext_date=notice_on,
              data={"notice": True, "extended_to": str(extended_to) if extended_to else None, "late": bool(late and notice_on > late)},
              comment=comment or "Уведомление о невозможности представить документы в срок")
    hcs.refresh_due(db, c)
    hcs.bump(c)
    return c


# ================================================================== шаги, сроки, вывод

def step_due(db: Session, c: HrCase, code: str) -> Optional[date]:
    if c.kind == "vacation_schedule":
        return schedule_due(db, schedule_of(db, c), code)
    if c.kind == "termination":
        t = termination_of(db, c)
        if code == "efs":
            if not t.order_signed_on:
                return None
            n = hcs.setting_int(db, c.employer_id, "termination_efs_workdays", "days", t.order_signed_on)
            return _workdays_after(t.order_signed_on, n) if n is not None else None
        if code in ("basis", "order", "balance", "zup", "pay", "book"):
            return t.last_day   # день увольнения — сам срок по закону (ст. 84.1, 140 ТК), без настройки
        return None
    if c.kind == "sfr_request":
        r = sfr_of(db, c)
        if code in ("collect", "answer", "send"):
            return sfr_due(db, r)
        return None
    return None


def on_step(db: Session, user, c: HrCase, code: str, need_: str, ext_no: str, ext_date: Optional[date], comment: str, data: dict,
            files: bool, idem_key: Optional[str]):
    confirm, fields = "manual", []
    if need_ == "vs_wishes":
        s = schedule_of(db, c)
        have = {i.employment_id for i in items_of(db, s)} | set((s.exclusions or {}).keys())
        missing = [m for m in staff_of_year(db, s.employer_id, s.year) if m.id not in have]
        if missing and not comment.strip():
            raise HTTPException(409, f"Без пожеланий и без причины: {len(missing)} сотр. — внесите пожелания, исключите с причиной "
                                     "или закройте шаг с комментарием (пожелания не поступили)")
        confirm, data = "crm", {**data, "missing": len(missing)}
    elif need_ == "vs_draft":
        s = schedule_of(db, c)
        items = items_of(db, s)
        by_emp: dict[str, list[HrVacationPlanItem]] = {}
        for i in items:
            by_emp.setdefault(i.employment_id, []).append(i)
        staff = staff_of_year(db, s.employer_id, s.year)
        gone = {i.employment_id for i in items} - {m.id for m in staff}
        if gone:
            raise HTTPException(409, f"Части отпуска у сотрудников, которые не работают в {s.year} году (увольнение): {len(gone)} сотр. — уберите их")
        missing = [m for m in staff if m.id not in by_emp and m.id not in (s.exclusions or {})]
        if missing:
            raise HTTPException(409, f"Не запланирован отпуск: {len(missing)} сотр. — внесите даты или исключите с причиной")
        short = [k for k, v in by_emp.items() if max(i.days for i in v) < MIN_PART]
        if short and not comment.strip():
            raise HTTPException(422, f"Нет части не менее {MIN_PART} дней (ст. 125 ТК): {len(short)} сотр. — укажите основание в комментарии")
        confirm, data = "crm", {**data, "items": len(items), "employees": len(by_emp), "short": len(short)}
    elif need_ == "vs_approve":
        s = schedule_of(db, c)
        items = items_of(db, s)
        gone = {i.employment_id for i in items} - {m.id for m in staff_of_year(db, s.employer_id, s.year)}
        if gone:
            raise HTTPException(409, f"Части отпуска у сотрудников, которые не работают в {s.year} году (увольнение): {len(gone)} сотр. — уберите их")
        wait = [i for i in items if not i.approved_at]
        if wait:
            raise HTTPException(409, f"Не согласовано строк: {len(wait)} — согласуют руководители в CRM (или за них — по служебной записке)")
        confirm = "crm"
    elif need_ == "vs_ack":
        s = schedule_of(db, c)
        sync_acks(db, s)
        wait = _needs_ack(db, s)
        if wait and not comment.strip():
            raise HTTPException(409, f"Не ознакомлены: {len(wait)} — отметьте ознакомление или укажите причину в комментарии")
        confirm = "crm" if not wait else "manual"
        data = {**data, "not_acked": len(wait)}
    elif need_ == "term_order":
        t = termination_of(db, c)
        d = _live_order(db, t.event_id)
        if d is None:
            raise HTTPException(409, "Приказ об увольнении не сформирован — сформируйте его на карточке сотрудника (Кадры → событие увольнения)")
        if d.status not in hcs.SIGNED:
            raise HTTPException(409, "Приказ в Канцелярии ещё не подписан — шаг закроется после подписания")
        if not any(ln.target_id == d.id for ln in db.scalars(select(HrCaseLink).where(HrCaseLink.case_id == c.id))):
            db.add(HrCaseLink(case_id=c.id, kind="office_doc", target_id=d.id, created_by=user.id))
        t.order_signed_on = d.signed_on or d.reg_date or msk_today()
        hcs.bump(t)
        confirm, ext_no, ext_date = "crm", d.number or "", t.order_signed_on
        data = {**data, "office_doc_id": d.id}
    elif need_ == "term_balance":
        t = termination_of(db, c)
        try:
            days = round(float(data.pop("days")), 2)
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, "Укажите остаток неиспользованного отпуска из ЗУП (0 — если нет)")
        if not 0 <= days <= 1000:
            raise HTTPException(422, "Недопустимый остаток")
        as_of = ext_date or t.last_day
        t.comp_days, t.comp_as_of = days, as_of
        hcs.bump(t)
        db.add(HrVacationBalance(employee_id=t.employee_id, employment_id=t.employment_id, employer_id=t.employer_id, days=days, as_of=as_of,
                                 source="manual", comment=f"на день увольнения, дело {c.number}", recorded_by=user.id))
        ext_date = as_of
        data = {**data, "comp_days": days}
        fields.append("comp_days")
    elif need_ == "term_pay":
        t = termination_of(db, c)
        if not ext_date:
            raise HTTPException(422, "Укажите дату выплаты окончательного расчёта")
        if ext_date > t.last_day and not comment.strip():
            raise HTTPException(422, "Выплата позже дня увольнения (ст. 140 ТК) — укажите причину в комментарии")
        amount = data.pop("amount", None)
        if amount is not None:
            if not user.can("hr_payroll", EDIT):
                raise HTTPException(403, "Сумму окончательного расчёта вносит сотрудник с правом «Оплата труда: правка»")
            from .hr_trips import _money
            t.amount_enc = _seal(_money(amount), f"term|{t.id}")
            fields.append("amount")
        t.paid_on = ext_date
        hcs.bump(t)
        sync_term_obligation(db, user, t)
        data = {**data, "late": ext_date > t.last_day, "finance_obligation_id": t.finance_obligation_id}
    elif need_ == "term_book":
        t = termination_of(db, c)
        kind = data.pop("option", None)
        if kind not in BOOK_KINDS:
            raise HTTPException(422, "Укажите, что выдано: трудовая книжка, СТД-Р или оба")
        if not ext_date:
            raise HTTPException(422, "Укажите дату выдачи")
        if ext_date > t.last_day and not comment.strip():
            raise HTTPException(422, "Выдача позже дня увольнения — укажите причину (например, уведомление о направлении по почте)")
        t.book_kind, t.book_on = kind, ext_date
        hcs.bump(t)
        data = {**data, "book_kind": kind, "late": ext_date > t.last_day}
    elif need_ == "sfr_items":
        r = sfr_of(db, c)
        items = _sfr_items(db, r)
        wait = [i for i in items if i.state == "expected"]
        if wait:
            raise HTTPException(409, f"Не готово позиций: {len(wait)} — отметьте «готово» или «не требуется» с причиной")
        confirm = "crm"
    elif need_ == "sfr_answer":
        r = sfr_of(db, c)
        if not files:
            raise HTTPException(422, "Приложите файл ответа на этом шаге")
        r.answer_status = "ready"
        hcs.bump(r)
        confirm = "crm"
    elif need_ == "sfr_send":
        r = sfr_of(db, c)
        method = data.pop("option", None)
        if method not in SFR_CHANNELS:
            raise HTTPException(422, "Укажите способ отправки")
        if not ext_date:
            raise HTTPException(422, "Укажите дату отправки")
        due = sfr_due(db, r)
        if due and ext_date > due and not comment.strip():
            raise HTTPException(422, "Отправка позже срока — укажите причину (уведомление о невозможности представить в срок вносится отдельно)")
        r.answer_status, r.sent_on, r.send_method = "sent", ext_date, method
        hcs.bump(r)
        data = {**data, "method": method, "late": bool(due and ext_date > due)}
    elif need_ == "sfr_receipt":
        r = sfr_of(db, c)
        res = data.get("result")
        if res not in ("accepted", "rejected"):
            raise HTTPException(422, "Укажите результат: принято или не принято")
        if res == "rejected":
            if not comment.strip():
                raise HTTPException(422, "Укажите причину, по которой СФР не принял ответ")
            r.answer_status = "rejected"
            hcs.bump(r)
            hcs.entry(db, c, user, "comment", step=code, confirm="manual", ext_no=ext_no, ext_date=ext_date, data={"receipt": "rejected"},
                      comment=comment, idem_key=idem_key)
            for st in ("send", "answer"):
                hcs.entry(db, c, user, "reopen", step=st, confirm="crm", comment="СФР не принял ответ — ответ готовится заново")
            c.step = "answer"
            hcs.refresh_due(db, c)
            hcs.bump(c)
            return confirm, ext_no, ext_date, data, fields, True
        if not ext_no or not ext_date:
            raise HTTPException(422, "Укажите номер и дату квитанции о приёме")
        r.answer_status, r.receipt_no, r.receipt_on = "accepted", ext_no[:64], ext_date
        hcs.bump(r)
    return confirm, ext_no, ext_date, data, fields, False


def on_cancel(db: Session, user, c: HrCase) -> None:
    if c.kind == "vacation_schedule":
        s = schedule_of(db, c)
        if s.status == "approved":
            raise HTTPException(409, "Утверждённый график не отменяется — изменения вносятся новой версией")
        s.status = "cancelled"
        hcs.bump(s)
    if c.kind == "termination":
        sync_term_obligation(db, user, termination_of(db, c), active=False)


def _sfr_items(db: Session, r: HrSfrRequest) -> list[HrSfrItem]:
    return list(db.scalars(select(HrSfrItem).where(HrSfrItem.request_id == r.id).order_by(HrSfrItem.created_at, HrSfrItem.id)))


def usage(db: Session, i: HrVacationPlanItem, today: date) -> dict:
    """Контроль использования части графика: оформлен ли отпуск делом, использован ли, пора ли известить сотрудника."""
    rows = db.scalars(select(HrAbsence).where(HrAbsence.employment_id == i.employment_id, HrAbsence.kind == "vacation",
                                              HrAbsence.status != "cancelled", HrAbsence.date_from <= i.date_to,
                                              HrAbsence.date_to >= i.date_from)).all()
    s = db.get(HrVacationSchedule, i.schedule_id)
    n = hcs.setting_int(db, s.employer_id, "vacation_notice_days_before", "days", i.date_from)
    notice_due = i.date_from - timedelta(days=n) if n is not None else None
    if rows:
        used = sum((min(a.date_to, i.date_to) - max(a.date_from, i.date_from)).days + 1 for a in rows)
        done = all(a.zup_posted_on for a in rows) and max(a.date_to for a in rows) < today
        return {"state": "used" if done else "booked", "label": "использован" if done else "оформляется делом", "case_ids": [a.case_id for a in rows if a.case_id],
                "days_booked": used, "notice_due": notice_due}
    if i.date_to < today:
        return {"state": "missed", "label": "не использован", "case_ids": [], "notice_due": notice_due}
    late = bool(notice_due and today > notice_due)
    soon = bool(notice_due and not late and (notice_due - today).days <= 7)
    return {"state": "late" if late else "soon" if soon else "planned",
            "label": "срок извещения прошёл — оформите отпуск" if late else "пора известить сотрудника" if soon else "запланирован",
            "case_ids": [], "notice_due": notice_due}


def item_out(db: Session, i: HrVacationPlanItem, names: dict, today: date, with_usage: bool) -> dict:
    e = db.get(HrEmployee, i.employee_id)
    o = _origin(db, i)
    out = {"id": i.id, "employee_id": i.employee_id, "employee": hc.full_name(e), "personnel_no": e.personnel_no, "employment_id": i.employment_id,
           "wish_from": i.wish_from, "wish_to": i.wish_to, "wish_note": i.wish_note, "date_from": i.date_from, "date_to": i.date_to, "days": i.days,
           "note": i.note, "approver": hcs._name(db, i.approver_id, names) or "ЗГД", "approver_id": i.approver_id, "approved_at": i.approved_at,
           "approved_by": hcs._name(db, i.approved_by, names), "approve_confirm": i.approve_confirm,
           "approve_confirm_label": hcs.CONFIRM.get(i.approve_confirm, ""), "reject_comment": i.reject_comment, "ack_on": i.ack_on,
           "ack_confirm": i.ack_confirm, "ack_confirm_label": hcs.CONFIRM.get(i.ack_confirm, ""), "ack_ref": i.ack_ref, "has_login": bool(e.user_id),
           "changed": o is None or (o.date_from, o.date_to) != (i.date_from, i.date_to) if i.origin_id else None,
           "was": {"date_from": o.date_from, "date_to": o.date_to} if o is not None and (o.date_from, o.date_to) != (i.date_from, i.date_to) else None,
           "version": i.version}
    if with_usage:
        out["usage"] = usage(db, i, today)
    return out


def schedule_out(db: Session, user, s: HrVacationSchedule, full: bool, names: dict) -> dict:
    today = msk_today()
    c = db.get(HrCase, s.case_id)
    items = items_of(db, s)
    out = {"id": s.id, "case_id": s.case_id, "number": c.number, "year": s.year, "version_no": s.version_no, "status": s.status,
           "status_label": SCHEDULE_STATUS[s.status], "reason": s.reason, "parent_id": s.parent_id, "approved_on": s.approved_on,
           "office_doc_id": s.office_doc_id, "items_total": len(items), "approved_items": sum(1 for i in items if i.approved_at),
           "acked_items": sum(1 for i in items if i.ack_on), "version": s.version, "author": hcs._name(db, s.created_by, names),
           "created_at": s.created_at, "can_edit": s.status == "draft" and c.status == "open" and c.step in ("wishes", "draft", "approve")}
    if s.office_doc_id:
        d = db.get(OfficeDoc, s.office_doc_id)
        out["order"] = {"number": d.number, "signed_on": d.signed_on, "status": d.status} if d else None
    if full:
        staff = staff_of_year(db, s.employer_id, s.year)
        ids = {m.id for m in staff}
        out["items"] = [{**item_out(db, i, names, today, s.status == "approved"), "outside": i.employment_id not in ids,
                         "i_approve": is_item_approver(user, i)} for i in items]
        have = {i.employment_id for i in items}
        out["staff"] = [{"employment_id": m.id, "employee_id": m.employee_id, "employee": hc.full_name(db.get(HrEmployee, m.employee_id)),
                         "in_schedule": m.id in have, "excluded": (s.exclusions or {}).get(m.id, "")} for m in staff]
        if s.status == "approved":
            out["deviations"] = deviations(db, user, s, names)
    return out


def deviations(db: Session, user, s: HrVacationSchedule, names: dict) -> list[dict]:
    """Отпуска года вне утверждённого графика (по датам) — с отметкой, согласовано ли отклонение."""
    out = []
    for a in db.scalars(select(HrAbsence).where(HrAbsence.employer_id == s.employer_id, HrAbsence.kind == "vacation", HrAbsence.status != "cancelled",
                                                HrAbsence.date_from >= date(s.year, 1, 1), HrAbsence.date_from <= date(s.year, 12, 31))):
        _, item = plan_match(db, a)
        if item is not None:
            continue
        c = db.get(HrCase, a.case_id) if a.case_id else None
        out.append({"absence_id": a.id, "employee": hc.full_name(db.get(HrEmployee, a.employee_id)), "date_from": a.date_from, "date_to": a.date_to,
                    "case_id": c.id if c else None, "number": c.number if c else "",
                    "approved": bool(c and (deviation_state(db, c) == "approved" or "check" in hcs.done_codes(db, c)))})
    return out


def extra_out(db: Session, user, c: HrCase, full: bool, names: dict) -> dict:
    if c.kind == "vacation_schedule":
        return {"schedule": schedule_out(db, user, schedule_of(db, c), full, names)}
    if c.kind == "termination":
        t = termination_of(db, c)
        d = _live_order(db, t.event_id)
        out = {"id": t.id, "event_id": t.event_id, "last_day": t.last_day, "comp_days": float(t.comp_days) if t.comp_days is not None else None,
               "comp_as_of": t.comp_as_of, "order_signed_on": t.order_signed_on, "paid_on": t.paid_on, "book_kind": t.book_kind,
               "book_label": BOOK_KINDS.get(t.book_kind, ""), "book_on": t.book_on, "has_amount": bool(t.amount_enc),
               "money_visible": user.can("hr_payroll", READ), "finance_obligation_id": t.finance_obligation_id, "version": t.version,
               "order": {"id": d.id, "number": d.number, "status": d.status, "signed": d.status in hcs.SIGNED} if d else None,
               "efs_due": step_due(db, c, "efs"), "paid_late": bool(t.paid_on and t.paid_on > t.last_day),
               "book_late": bool(t.book_on and t.book_on > t.last_day)}
        if full and out["money_visible"] and t.amount_enc:
            v = _unseal(t.amount_enc, f"term|{t.id}")
            out["amount"] = f"{v:.2f}"
        return {"termination": out}
    if c.kind == "sfr_request":
        r = sfr_of(db, c)
        items = _sfr_items(db, r)
        out = {"id": r.id, "kind": r.kind, "kind_label": SFR_KINDS[r.kind], "req_no": r.req_no, "req_date": r.req_date, "channel": r.channel,
               "channel_label": SFR_CHANNELS[r.channel], "posted_on": r.posted_on, "received_on": r.received_on, "subject": r.subject,
               "due": sfr_due(db, r), "notice_due": sfr_notice_due(db, r), "notice_on": r.notice_on, "extended_to": r.extended_to,
               "answer_status": r.answer_status, "answer_label": SFR_ANSWER[r.answer_status], "sent_on": r.sent_on,
               "send_method": r.send_method, "receipt_no": r.receipt_no, "receipt_on": r.receipt_on, "version": r.version,
               "items_total": len(items), "items_waiting": sum(1 for i in items if i.state == "expected")}
        if full:
            out["items"] = [{"id": i.id, "title": i.title, "state": i.state, "state_label": SFR_ITEM_STATES[i.state], "remark": i.remark,
                             "owner_id": i.owner_id, "owner": hcs._name(db, i.owner_id, names), "file_id": i.file_id, "version": i.version}
                            for i in items]
        return {"sfr": out}
    return {}


def my_approvals(db: Session, user) -> list[dict]:
    """Согласования этапа 3 для руководителя: строки графика отпусков и отпуска вне графика (доступ к делам не нужен)."""
    out = []
    for s in db.scalars(select(HrVacationSchedule).where(HrVacationSchedule.status == "draft")):
        c = db.get(HrCase, s.case_id)
        if c.status != "open" or c.step != "approve":
            continue
        for i in items_of(db, s):
            if i.approved_at or not is_item_approver(user, i):
                continue
            e = db.get(HrEmployee, i.employee_id)
            out.append({"type": "schedule", "item_id": i.id, "case_id": c.id, "number": c.number, "employee": hc.full_name(e),
                        "date_from": i.date_from, "date_to": i.date_to, "days": i.days, "wish_from": i.wish_from, "wish_to": i.wish_to,
                        "reject_comment": i.reject_comment, "year": s.year, "version": i.version})
    for c in db.scalars(select(HrCase).where(HrCase.kind == "vacation", HrCase.status == "open", HrCase.step.in_(("request", "check")))):
        a = db.get(HrAbsence, c.absence_id)
        s, item = plan_match(db, a)
        if s is None or item is not None or deviation_state(db, c) == "approved" or not is_vacation_approver(db, user, c):
            continue
        out.append({"type": "vacation", "case_id": c.id, "number": c.number, "employee": hc.full_name(db.get(HrEmployee, c.employee_id)),
                    "date_from": a.date_from, "date_to": a.date_to, "days": vacation_days(a.date_from, a.date_to), "year": s.year,
                    "rejected": deviation_state(db, c) == "rejected", "version": c.version})
    return out
