"""«Персонал», этап 2: командировки, авансовые отчёты подотчётных лиц, табели учёта рабочего времени.

Те же правила, что у дел этапа 1 (services/hr_cases.py): маршрут по версии шаблона, шаги закрываются на сервере по порядку,
история — только добавление, версия записи (409), Idempotency-Key. Новые сущности — только ссылки на существующие:
- даты командировки — отсутствие hr_absences (kind=trip): пересечения с отпуском, больничным и другой командировкой → 409;
- приказ — черновик в Канцелярии; выплата подотчёта и расчёт по авансовому отчёту — обязательства в Финансах
  (finance_obligations: source_type hr_trip / hr_advance_report, одна строка на источник);
- суммы (подотчёт, суточные, документы отчёта) — зашифрованы; видят и вносят только с правом hr_imprest («Подотчётные суммы»);
- регистрация отчёта и даты командировки в ЗУП / учётной системе — «подтверждено вручную» (интеграций нет).
Согласует командировку руководитель подразделения из оргструктуры (его пользователь CRM), если его нет — ЗГД.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calc.calendar import DEFAULT_CALENDAR as CAL
from ..core.clock import today as msk_today
from ..core.roles import EDIT, READ
from ..models import (HrAbsence, HrAdvanceDoc, HrAdvanceReport, HrCase, HrCaseFile, HrDepartment, HrEmployee, HrEmployment,
                      HrTimesheet, HrTrip, User)
from . import hr_cases as hcs
from . import hr_core as hc

DOC_KINDS = {"ticket": "Билет", "boarding": "Посадочный талон", "receipt": "Кассовый чек", "hotel": "Проживание", "other": "Другой документ"}
DOC_STATES = {"expected": "ожидается", "received": "получен", "ok": "проверен", "issues": "замечание", "dropped": "не требуется"}
DEFAULT_DOCS = ("ticket", "boarding", "hotel", "receipt")
SCHEDULES = {"rotation": "Вахта", "shift": "Сменный график", "salary": "Оклад (пятидневка)"}
RESULTS = {"refund": "к возврату сотрудником", "extra": "к доплате сотруднику", "zero": "без остатка"}
NEEDS = ("approve", "advance", "return", "docs", "docs_check", "settle", "file", "ts_review")


def can_money(user, level: int = READ) -> bool:
    return user.can("hr_imprest", level)


def _seal(v: Optional[float], aad: str) -> str:
    """Сумма → «kid:шифротекст»: у каждой суммы свой идентификатор ключа (ротация ключа не ломает соседние поля)."""
    from . import hr_crypto
    if v is None:
        return ""
    text, kid = hr_crypto.seal(round(float(v), 2), aad)
    return f"{kid}:{text}"


def _unseal(text: str, aad: str) -> Optional[Decimal]:
    from . import hr_crypto
    if not text:
        return None
    kid, _, body = text.partition(":")
    return Decimal(str(hr_crypto.unseal(body, kid, aad))).quantize(Decimal("0.01"))


def _money(v) -> Optional[float]:
    if v in (None, ""):
        return None
    try:
        x = round(float(v), 2)
    except (TypeError, ValueError):
        raise HTTPException(422, "Сумма — число")
    if not 0 <= x <= 100_000_000:
        raise HTTPException(422, "Недопустимая сумма")
    return x


# ------------------------------------------------------------------ согласующий

def gd_users(db: Session) -> list[User]:
    return [u for u in db.scalars(select(User).where(User.is_active.is_(True))) if "gd" in (u.roles or [])]


def find_approver(db: Session, m: HrEmployment, emp: HrEmployee, on: date) -> tuple[Optional[str], str]:
    """Руководитель подразделения на дату начала (по кадровым событиям); сам себе не согласует — тогда ЗГД."""
    asg = hc.assignment_on(hc.events_of(db, [m.id]).get(m.id, []), on)
    dep = db.get(HrDepartment, asg.get("department_id")) if asg.get("department_id") else None
    if dep is not None and dep.head_employee_id and dep.head_employee_id != emp.id:
        head = db.get(HrEmployee, dep.head_employee_id)
        if head is not None and head.user_id:
            u = db.get(User, head.user_id)
            if u is not None and u.is_active:
                return u.id, f"руководитель подразделения «{dep.name}»"
    g = [u for u in gd_users(db) if u.id != emp.user_id]
    return (g[0].id if g else None), "ЗГД (руководитель подразделения не указан в оргструктуре)"


def is_approver(user, trip: HrTrip) -> bool:
    from ..core.roles import Role
    return user.id == trip.approver_id or user.has(Role.GD)


# ------------------------------------------------------------------ сроки

def report_due(db: Session, employer_id: str, returned_on: date) -> Optional[date]:
    n = hcs.setting_int(db, employer_id, "advance_report_days", "days", returned_on)
    if n is None:
        return None
    d, k = returned_on, 0
    while k < n:
        d += timedelta(days=1)
        if CAL.is_workday(d):
            k += 1
    return d


def timesheet_due(db: Session, employer_id: str, period: date) -> Optional[date]:
    day = hcs.setting_int(db, employer_id, "timesheet_receive_day", "day", period)
    if not day:
        return None
    nm = hcs.next_month(period)
    return nm.replace(day=min(day, (hcs.next_month(nm) - nm).days))


def step_due(db: Session, c: HrCase, code: str) -> Optional[date]:
    if c.kind == "trip":
        a = db.get(HrAbsence, c.absence_id)
        if code in ("request", "approve", "order", "ack", "advance"):
            return a.date_from - timedelta(days=1)   # до отъезда — без настройки: иначе командировка без приказа и денег
        if code == "zup":
            return a.date_to
        if code == "return":
            return a.date_to
        return None
    if c.kind == "advance_report":
        r = db.scalar(select(HrAdvanceReport).where(HrAdvanceReport.case_id == c.id))
        if r is not None and r.returned_on and code in ("docs", "check", "register"):
            return report_due(db, c.employer_id, r.returned_on)
        return None
    if c.kind == "timesheet":
        if code in ("receive", "review"):
            return timesheet_due(db, c.employer_id, c.period)
        return None
    return None


# ------------------------------------------------------------------ командировка: создание

def weekend_days(d1: date, d2: date) -> list[date]:
    out, d = [], d1
    while d <= d2:
        if not CAL.is_workday(d):
            out.append(d)
        d += timedelta(days=1)
    return out


def open_trip_case(db: Session, user, employment_id: str, date_from: date, date_to: date, destination: str, purpose: str,
                   owner_id: Optional[str] = None, idem_key: Optional[str] = None, comment: str = "") -> HrCase:
    if (c := hcs.existing(db, idem_key)) is not None:
        return c
    hcs.need(user, "hr_cases", EDIT, "Командировки оформляют сотрудники с правом «Дела и процессы: правка»")
    if not destination.strip() or not purpose.strip():
        raise HTTPException(422, "Укажите направление и цель командировки")
    if not date_to or date_to < date_from:
        raise HTTPException(422, "Укажите даты командировки: окончание не раньше начала")
    m, emp = hcs.employment_in_scope(db, user, employment_id)
    if date_from < m.start_date or (m.end_date and date_to > m.end_date):
        raise HTTPException(422, "Даты вне периода трудовых отношений")
    hcs.guard_open(db, m.employer_id, hcs.months_between(date_from, date_to))
    clash = hcs.overlapping(db, emp.id, date_from, date_to)
    if clash:
        raise HTTPException(409, "Пересекается с другим отсутствием сотрудника (отпуск, больничный или командировка) — проверьте даты")
    a = HrAbsence(employer_id=m.employer_id, employee_id=emp.id, employment_id=m.id, kind="trip", date_from=date_from, date_to=date_to,
                  status="planned", by_schedule=False, created_by=user.id)
    db.add(a)
    db.flush()
    c = hcs._create_case(db, user, "trip", m.employer_id, idem_key, employee_id=emp.id, employment_id=m.id, absence_id=a.id,
                         period=hcs.month_of(date_from), owner_id=owner_id)
    a.case_id = c.id
    approver, why = find_approver(db, m, emp, date_from)
    t = HrTrip(case_id=c.id, absence_id=a.id, employer_id=m.employer_id, employee_id=emp.id, destination=destination.strip()[:255],
               purpose=purpose.strip()[:4000], approver_id=approver)
    db.add(t)
    db.flush()
    hcs.entry(db, c, user, "comment", confirm="crm", data={"approver": why}, comment=f"Согласует: {why}")
    if comment.strip():
        hcs.entry(db, c, user, "comment", comment=comment)
    hcs.refresh_due(db, c)
    if approver:
        from .deal_service import notify
        notify(db, None, approver, "hr_trip_approve", None, f"Согласуйте командировку {c.number}: {hc.full_name(emp)}, {destination.strip()}",
               f"/hr?tab=cases&case={c.id}")
    return c


def trip_of(db: Session, c: HrCase) -> HrTrip:
    t = db.scalar(select(HrTrip).where(HrTrip.case_id == c.id))
    if t is None:
        raise HTTPException(404, "Командировка не найдена")
    return t


def per_diem(db: Session, t: HrTrip, a: HrAbsence) -> Optional[dict]:
    rate = hcs.setting_int(db, t.employer_id, "per_diem_rub", "rub", a.date_from)
    if rate is None:
        return None
    days = ((a.date_to or a.date_from) - a.date_from).days + 1
    return {"rate": rate, "days": days, "total": rate * days}


def my_approvals(db: Session, user) -> list[dict]:
    """Командировки, которые ждут согласования этого пользователя (руководителю не нужен доступ к делам «Персонала»)."""
    out = []
    for t in db.scalars(select(HrTrip).where(HrTrip.approved_at.is_(None))):
        c = db.get(HrCase, t.case_id)
        if c is None or c.status != "open" or c.step != "approve" or not is_approver(user, t):
            continue
        a = db.get(HrAbsence, t.absence_id)
        e = db.get(HrEmployee, t.employee_id)
        out.append({"trip_id": t.id, "case_id": c.id, "number": c.number, "employee": hc.full_name(e), "destination": t.destination,
                    "purpose": t.purpose, "date_from": a.date_from, "date_to": a.date_to, "version": c.version})
    return out


def decide(db: Session, user, t: HrTrip, version: Optional[int], approve: bool, comment: str, idem_key: Optional[str]) -> HrCase:
    """Решение согласующего в CRM: согласовать — шаг закрыт (в CRM); отказать — дело остаётся на шаге с причиной."""
    from ..models import HrCaseEntry
    c = db.get(HrCase, t.case_id)
    if idem_key and db.scalar(select(HrCaseEntry.id).where(HrCaseEntry.idem_key == idem_key)):
        return c
    if not is_approver(user, t):
        raise HTTPException(403, "Согласует руководитель подразделения сотрудника или ЗГД")
    hcs.check_version(c, version)
    if c.status != "open" or c.step != "approve":
        raise HTTPException(409, "Командировка не ждёт согласования")
    a = db.get(HrAbsence, c.absence_id)
    hcs.guard_open(db, c.employer_id, hcs.months_between(a.date_from, a.date_to))
    if not approve:
        if not comment.strip():
            raise HTTPException(422, "Укажите причину отказа")
        hcs.entry(db, c, user, "comment", step="approve", confirm="crm", data={"decision": "rejected"}, comment=comment, idem_key=idem_key)
        hcs.bump(c)
        return c
    if hcs.overlapping(db, c.employee_id, a.date_from, a.date_to, skip_id=a.id):
        raise HTTPException(409, "Даты пересекаются с другим отсутствием сотрудника")
    t.approved_at = datetime.now(timezone.utc)
    hcs.bump(t)
    hcs.entry(db, c, user, "step", step="approve", confirm="crm", ext_date=msk_today(), data={"decision": "approved", "approver_is_actor": True},
              comment=comment, idem_key=idem_key)
    hcs.advance(db, user, c)
    return c


# ------------------------------------------------------------------ финансы

def sync_trip_obligation(db: Session, user, t: HrTrip, active: bool = True) -> None:
    """Выплата подотчёта — одно обязательство «к оплате» в существующих Финансах. Повтор с той же суммой ничего не меняет."""
    from .finance.obligations import LineSpec, project_lines
    amount = _unseal(t.advance_enc, f"trip|{t.id}")
    specs = []
    if amount and amount > 0 and active:
        c = db.get(HrCase, t.case_id)
        emp = db.get(HrEmployee, t.employee_id)
        fields = {"deal_id": None, "contract_id": None, "legal_entity_id": t.employer_id, "counterparty_kind": "employee",
                  "counterparty_id": t.employee_id, "counterparty_name_snapshot": hc.full_name(emp)[:255], "direction": "out",
                  "nature": "operational", "title": f"Подотчёт: командировка {c.number}"[:255], "event_code": "hr_trip_advance",
                  "source_line_no": 1, "legal_due_on": t.advance_on, "legal_due_text": "выдача под отчёт до отъезда",
                  "event_on": t.advance_on, "event_is_fact": False, "forecast_on": t.advance_on}
        rev = hashlib.sha256(json.dumps({"a": str(amount), "d": str(t.advance_on)}, sort_keys=True).encode()).hexdigest()
        specs.append(LineSpec(key="advance", revision=rev, amount=amount, currency="RUB", fields=fields, basis={"hr_case": c.number}))
    st = project_lines(db, "hr_trip", t.id, specs, user.id if user else None, None, "командировка отменена или подотчёт не выдаётся")
    from ..models import FinanceObligation
    o = db.scalar(select(FinanceObligation).where(FinanceObligation.source_type == "hr_trip", FinanceObligation.source_id == t.id))
    t.finance_obligation_id = o.id if o else None
    return st


def sync_report_obligation(db: Session, user, r: HrAdvanceReport, due: Optional[date], active: bool = True) -> None:
    from .finance.obligations import LineSpec, project_lines
    specs = []
    issued = _unseal(r.issued_enc, f"advrep|{r.id}") or Decimal("0")
    spent = _unseal(r.spent_enc, f"advrep|{r.id}") or Decimal("0")
    diff = spent - issued
    if active and diff != 0:
        c = db.get(HrCase, r.case_id)
        emp = db.get(HrEmployee, r.employee_id)
        extra = diff > 0
        fields = {"deal_id": None, "contract_id": None, "legal_entity_id": r.employer_id, "counterparty_kind": "employee",
                  "counterparty_id": r.employee_id, "counterparty_name_snapshot": hc.full_name(emp)[:255],
                  "direction": "out" if extra else "in", "nature": "operational",
                  "title": f"Авансовый отчёт {c.number}: {'доплата сотруднику' if extra else 'возврат подотчёта'}"[:255],
                  "event_code": "hr_advance_report", "source_line_no": 1, "legal_due_on": due, "legal_due_text": "по авансовому отчёту",
                  "event_on": due, "event_is_fact": False, "forecast_on": due}
        rev = hashlib.sha256(json.dumps({"a": str(diff), "d": str(due)}, sort_keys=True).encode()).hexdigest()
        specs.append(LineSpec(key="settle", revision=rev, amount=abs(diff), currency="RUB", fields=fields, basis={"hr_case": c.number}))
    project_lines(db, "hr_advance_report", r.id, specs, user.id if user else None, None, "авансовый отчёт отменён или без остатка")


# ------------------------------------------------------------------ авансовый отчёт

def open_report_case(db: Session, user, employment_id: str, basis: str, issued: Optional[float], returned_on: Optional[date],
                     trip: Optional[HrTrip] = None, owner_id: Optional[str] = None, idem_key: Optional[str] = None,
                     auto: bool = False) -> HrCase:
    """Отчёт по командировке создаётся сам (после возвращения); без командировки — вручную, с основанием выдачи."""
    if (c := hcs.existing(db, idem_key)) is not None:
        return c
    if not auto:
        hcs.need(user, "hr_cases", EDIT, "Авансовые отчёты ведут сотрудники с правом «Дела и процессы: правка»")
    if issued is not None and not auto and not can_money(user, EDIT):
        raise HTTPException(403, "Подотчётную сумму вносит сотрудник с правом «Подотчётные суммы: правка»")
    m = db.get(HrEmployment, employment_id)
    if not auto:
        m, _ = hcs.employment_in_scope(db, user, employment_id)
    if trip is None and not basis.strip():
        raise HTTPException(422, "Укажите основание: на что выдан подотчёт")
    on = returned_on or msk_today()
    c = hcs._create_case(db, user, "advance_report", m.employer_id, idem_key, employee_id=m.employee_id, employment_id=m.id,
                         period=hcs.month_of(on), owner_id=owner_id or (db.get(HrCase, trip.case_id).owner_id if trip else None))
    r = HrAdvanceReport(case_id=c.id, trip_id=trip.id if trip else None, employer_id=m.employer_id, employee_id=m.employee_id,
                        basis=(basis or (f"Командировка: {trip.destination}" if trip else "")).strip()[:4000], returned_on=returned_on)
    db.add(r)
    db.flush()
    if trip is not None:
        adv = _unseal(trip.advance_enc, f"trip|{trip.id}")
        issued = float(adv) if adv is not None else issued
        trip.report_case_id = c.id
    if issued is not None:
        r.issued_enc = _seal(issued, f"advrep|{r.id}")
    for k in (DEFAULT_DOCS if trip else ("receipt",)):
        db.add(HrAdvanceDoc(report_id=r.id, kind=k, title=DOC_KINDS[k]))
    db.flush()
    hcs.entry(db, c, user, "comment", confirm="crm", data={"auto": auto, "trip_case": db.get(HrCase, trip.case_id).number if trip else ""},
              comment="Создан автоматически после даты возвращения из командировки" if auto else "")
    hcs.refresh_due(db, c)
    return c


def report_of(db: Session, c: HrCase) -> HrAdvanceReport:
    r = db.scalar(select(HrAdvanceReport).where(HrAdvanceReport.case_id == c.id))
    if r is None:
        raise HTTPException(404, "Авансовый отчёт не найден")
    return r


def _docs(db: Session, r: HrAdvanceReport) -> list[HrAdvanceDoc]:
    return list(db.scalars(select(HrAdvanceDoc).where(HrAdvanceDoc.report_id == r.id).order_by(HrAdvanceDoc.created_at, HrAdvanceDoc.id)))


def add_doc(db: Session, user, c: HrCase, version: Optional[int], kind: str, title: str) -> HrAdvanceDoc:
    hcs.need(user, "hr_cases", EDIT)
    hcs.check_version(c, version)
    if c.kind != "advance_report" or c.status != "open":
        raise HTTPException(409, "Документы добавляются в открытый авансовый отчёт")
    if kind not in DOC_KINDS:
        raise HTTPException(422, "Вид документа — из списка")
    r = report_of(db, c)
    d = HrAdvanceDoc(report_id=r.id, kind=kind, title=(title.strip() or DOC_KINDS[kind])[:255])
    db.add(d)
    db.flush()
    hcs.entry(db, c, user, "doc", data={"doc_id": d.id, "kind": kind, "title": d.title, "state": "expected"})
    hcs.bump(c)
    return d


def update_doc(db: Session, user, d: HrAdvanceDoc, version: Optional[int], state: str, remark: str, amount, received_on: Optional[date],
               file_id: Optional[str]) -> HrAdvanceDoc:
    hcs.need(user, "hr_cases", EDIT)
    hcs.check_version(d, version)
    r = db.get(HrAdvanceReport, d.report_id)
    c = db.get(HrCase, r.case_id)
    if c.status != "open":
        raise HTTPException(409, "Авансовый отчёт закрыт")
    if state not in DOC_STATES:
        raise HTTPException(422, "Состояние документа — из списка")
    if state in ("issues", "dropped") and not remark.strip():
        raise HTTPException(422, "Укажите замечание или причину, почему документ не требуется")
    if state == "ok" and d.state == "expected":
        raise HTTPException(409, "Сначала отметьте, что документ получен")
    fields = ["state"]
    if amount not in (None, ""):
        if not can_money(user, EDIT):
            raise HTTPException(403, "Сумму документа вносит сотрудник с правом «Подотчётные суммы: правка»")
        d.amount_enc = _seal(_money(amount), f"advdoc|{d.id}")
        fields.append("amount")
    if file_id:
        f = db.get(HrCaseFile, file_id)
        if f is None or f.case_id != c.id:
            raise HTTPException(422, "Файл — из файлов этого дела")
        d.file_id = file_id
        fields.append("file")
    prev = d.state
    d.state, d.remark = state, remark.strip()[:4000]
    if state == "received" and not d.received_on:
        d.received_on = received_on or msk_today()
    hcs.bump(d)
    hcs.entry(db, c, user, "doc", data={"doc_id": d.id, "title": d.title, "from": prev, "state": state, "fields": fields}, comment=remark)
    hcs.bump(c)
    return d


def _spent(r: HrAdvanceReport, docs: list[HrAdvanceDoc]) -> Decimal:
    total = Decimal("0")
    for d in docs:
        if d.state == "ok" and d.amount_enc:
            total += _unseal(d.amount_enc, f"advdoc|{d.id}") or 0
    return total


# ------------------------------------------------------------------ табель

def open_timesheet_case(db: Session, user, employer_id: str, period: date, schedule: str, label: str, sender_id: Optional[str],
                        employment_ids: list[str], owner_id: Optional[str] = None, idem_key: Optional[str] = None) -> HrCase:
    if (c := hcs.existing(db, idem_key)) is not None:
        return c
    hcs.need(user, "hr_cases", EDIT, "Табели регистрируют сотрудники с правом «Дела и процессы: правка»")
    if schedule not in SCHEDULES:
        raise HTTPException(422, "Порядок работы — из списка")
    if not hc.in_scope(hcs.scope(db, user), employer_id):
        raise HTTPException(404, "Работодатель не найден")
    period = hcs.month_of(period)
    hcs.guard_open(db, employer_id, [period])
    if db.scalar(select(HrTimesheet.id).where(HrTimesheet.employer_id == employer_id, HrTimesheet.period == period,
                                              HrTimesheet.schedule == schedule, HrTimesheet.label == label.strip()[:128])):
        raise HTTPException(409, "Табель за этот месяц с таким порядком работы и участком уже зарегистрирован")
    if not sender_id:
        s = hcs.setting(db, employer_id, "timesheet_sender", period)
        sender_id = (s.value or {}).get(schedule) if s else None
    if sender_id and db.get(User, sender_id) is None:
        raise HTTPException(422, "Отправитель — пользователь CRM")
    ids = list(dict.fromkeys(employment_ids or []))
    for mid in ids:
        m = db.get(HrEmployment, mid)
        if m is None or m.employer_id != employer_id:
            raise HTTPException(422, "Состав табеля — сотрудники этого работодателя")
    ts = HrTimesheet(employer_id=employer_id, period=period, schedule=schedule, label=label.strip()[:128], sender_id=sender_id,
                     employment_ids=ids, case_id="-")
    c = hcs._create_case(db, user, "timesheet", employer_id, idem_key, period=period, owner_id=owner_id)
    ts.case_id = c.id
    db.add(ts)
    db.flush()
    hcs.refresh_due(db, c)
    return c


def timesheet_of(db: Session, c: HrCase) -> HrTimesheet:
    ts = db.scalar(select(HrTimesheet).where(HrTimesheet.case_id == c.id))
    if ts is None:
        raise HTTPException(404, "Табель не найден")
    return ts


def expected_staff(db: Session, employer_id: str, period: date) -> list[HrEmployment]:
    end = hcs.next_month(period) - timedelta(days=1)
    return list(db.scalars(select(HrEmployment).where(HrEmployment.employer_id == employer_id, HrEmployment.start_date <= end)
                           .where((HrEmployment.end_date.is_(None)) | (HrEmployment.end_date >= period))))


def completeness(db: Session, employer_id: str, period: date) -> dict:
    """Комплектность табелей месяца по данным CRM: кто из работающих в месяце не попал ни в один зарегистрированный табель."""
    sheets = db.scalars(select(HrTimesheet).where(HrTimesheet.employer_id == employer_id, HrTimesheet.period == period)).all()
    covered = {mid for s in sheets for mid in (s.employment_ids or [])}
    staff = expected_staff(db, employer_id, period)
    missing = [m for m in staff if m.id not in covered]
    return {"sheets": sheets, "missing": missing, "staff": len(staff)}


# ------------------------------------------------------------------ шаги

def on_step(db: Session, user, c: HrCase, code: str, need_: str, ext_no: str, ext_date: Optional[date], comment: str, data: dict,
            files: bool, idem_key: Optional[str]):
    """Проверки и побочные эффекты новых видов шагов. Возвращает (confirm, ext_no, ext_date, data, fields, stop)."""
    confirm, fields = "manual", []
    if need_ == "approve":
        t = trip_of(db, c)
        a = db.get(HrAbsence, c.absence_id)
        if hcs.overlapping(db, c.employee_id, a.date_from, a.date_to, skip_id=a.id):
            raise HTTPException(409, "Даты пересекаются с другим отсутствием сотрудника")
        if is_approver(user, t):
            confirm, ext_date = "crm", ext_date or msk_today()
        elif not ext_date or not (ext_no or files):
            raise HTTPException(422, "Согласование вносит руководитель сам; иначе — дата и номер служебной записки (или скан)")
        t.approved_at = datetime.now(timezone.utc)
        hcs.bump(t)
        data = {**data, "approver_is_actor": confirm == "crm"}
    elif need_ == "advance":
        t = trip_of(db, c)
        a = db.get(HrAbsence, c.absence_id)
        amount = _money(data.pop("amount", None))
        if amount is not None and not can_money(user, EDIT):
            raise HTTPException(403, "Подотчётную сумму вносит сотрудник с правом «Подотчётные суммы: правка»")
        if amount is None and not comment.strip():
            raise HTTPException(422, "Укажите сумму под отчёт или в комментарии — почему подотчёт не выдаётся")
        if amount and not ext_date:
            raise HTTPException(422, "Укажите дату выдачи под отчёт")
        pd = per_diem(db, t, a)
        if pd:
            t.per_diem_enc = _seal(pd["total"], f"trip|{t.id}|pd")
            fields.append("per_diem")
        if amount is not None:
            t.advance_enc = _seal(amount, f"trip|{t.id}")
            t.advance_on = ext_date
            fields.append("amount")
            sync_trip_obligation(db, user, t)
            confirm = "crm"
            data = {**data, "finance_obligation_id": t.finance_obligation_id}
        hcs.bump(t)
    elif need_ == "return":
        t = trip_of(db, c)
        a = db.get(HrAbsence, c.absence_id)
        if not ext_date:
            raise HTTPException(422, "Укажите дату возвращения")
        if ext_date < a.date_from:
            raise HTTPException(422, "Дата возвращения раньше начала командировки")
        if ext_date != a.date_to:
            if hcs.overlapping(db, c.employee_id, a.date_from, ext_date, skip_id=a.id):
                raise HTTPException(409, "Новые даты пересекаются с другим отсутствием сотрудника")
            hcs.guard_open(db, c.employer_id, hcs.months_between(a.date_from, ext_date))
            data = {**data, "planned_to": str(a.date_to)}
            a.date_to = ext_date
            hcs.bump(a)
            fields.append("date_to")
        t.returned_on = ext_date
        hcs.bump(t)
        if t.report_case_id:   # уже создан автоматически — уточняем дату, от которой считается срок
            rc = db.get(HrCase, t.report_case_id)
            r = report_of(db, rc)
            if r.returned_on != ext_date:
                r.returned_on = ext_date
                hcs.bump(r)
                hcs.refresh_due(db, rc)
        else:
            open_report_case(db, user, c.employment_id, "", None, ext_date, trip=t, auto=True)
    elif need_ == "docs":
        r = report_of(db, c)
        docs = _docs(db, r)
        if not docs:
            raise HTTPException(422, "Добавьте ожидаемые документы")
        wait = [d for d in docs if d.state == "expected"]
        if wait:
            raise HTTPException(409, f"Не получено документов: {len(wait)} — отметьте получение или «не требуется» с причиной")
        confirm = "crm"
    elif need_ == "docs_check":
        r = report_of(db, c)
        docs = _docs(db, r)
        bad = [d for d in docs if d.state in ("issues", "received", "expected")]
        if bad:
            raise HTTPException(409, f"Документов без проверки или с замечаниями: {len(bad)}")
        spent = _spent(r, docs)
        r.spent_enc = _seal(float(spent), f"advrep|{r.id}")
        r.result = _result(db, r, spent)
        hcs.bump(r)
        confirm = "crm"
        data = {**data, "result": r.result}
    elif need_ == "settle":
        r = report_of(db, c)
        if r.result != "zero" and not ext_date:
            raise HTTPException(422, "Укажите дату возврата или доплаты")
        sync_report_obligation(db, user, r, ext_date)
        confirm = "crm" if r.result != "zero" else "manual"
        ext_date = ext_date or msk_today()
    elif need_ == "file":
        ts = timesheet_of(db, c)
        if not files:
            raise HTTPException(422, "Приложите файл табеля")
        if not ts.sender_id and not data.get("sender_id"):
            raise HTTPException(422, "Укажите, от кого получен табель")
        if data.get("sender_id"):
            ts.sender_id = data.pop("sender_id")
        confirm = "crm"
        data = {**data, "files": ts.files_count}
    elif need_ == "ts_review":
        ts = timesheet_of(db, c)
        res = data.get("result")
        if res not in ("ok", "issues"):
            raise HTTPException(422, "Укажите результат проверки: без расхождений или есть расхождения")
        if res == "issues":
            if not comment.strip():
                raise HTTPException(422, "Опишите расхождения")
            ts.review_status = "issues"
            hcs.bump(ts)
            hcs.entry(db, c, user, "comment", step=code, comment=comment, data={"review": "issues"}, idem_key=idem_key)
            hcs.bump(c)
            return confirm, ext_no, ext_date, data, fields, True
        ts.review_status = "ok"
        hcs.bump(ts)
        confirm = "crm"
    return confirm, ext_no, ext_date, data, fields, False


def _result(db: Session, r: HrAdvanceReport, spent: Decimal) -> str:
    issued = _unseal(r.issued_enc, f"advrep|{r.id}") if r.issued_enc else Decimal("0")
    issued = issued or Decimal("0")
    return "zero" if spent == issued else "extra" if spent > issued else "refund"


def on_cancel(db: Session, user, c: HrCase) -> None:
    if c.kind == "trip":
        t = trip_of(db, c)
        if t.report_case_id:
            rc = db.get(HrCase, t.report_case_id)
            if rc is not None and rc.status != "cancelled":
                raise HTTPException(409, f"По командировке уже есть авансовый отчёт {rc.number} — сначала закройте или отмените его")
        sync_trip_obligation(db, user, t, active=False)
    if c.kind == "advance_report":
        sync_report_obligation(db, user, report_of(db, c), None, active=False)


def on_file(db: Session, user, c: HrCase, step: str, sha256: str) -> None:
    """Табель: каждый новый файл — новая версия; тот же файл повторно не принимается; после сверки — сверка заново."""
    if c.kind != "timesheet":
        return
    if c.status != "open":
        raise HTTPException(409, "Табель уже внесён в ЗУП — исправленный табель зарегистрируйте новым делом")
    if db.scalar(select(HrCaseFile.id).where(HrCaseFile.case_id == c.id, HrCaseFile.sha256 == sha256, HrCaseFile.archived.is_(False))):
        raise HTTPException(409, "Этот файл уже загружен — новая версия табеля должна отличаться")
    ts = timesheet_of(db, c)
    ts.files_count = int(ts.files_count or 0) + 1
    if ts.review_status != "pending":
        ts.review_status = "pending"   # новая версия — проверка заново
    if "review" in hcs.done_codes(db, c):
        hcs.entry(db, c, user, "reopen", step="review", confirm="crm", comment="Загружена новая версия табеля — сверка заново")
        c.step = "review"
        hcs.refresh_due(db, c)
    hcs.bump(ts)


# ------------------------------------------------------------------ вывод

def extra_out(db: Session, user, c: HrCase, full: bool, names: dict) -> dict:
    money = can_money(user)
    if c.kind == "trip":
        t = trip_of(db, c)
        a = db.get(HrAbsence, c.absence_id)
        out = {"id": t.id, "destination": t.destination, "purpose": t.purpose, "approver": hcs._name(db, t.approver_id, names),
               "approver_id": t.approver_id, "approved_at": t.approved_at, "can_approve": is_approver(user, t),
               "advance_on": t.advance_on, "has_advance": bool(t.advance_enc), "money_visible": money, "returned_on": t.returned_on,
               "report_case_id": t.report_case_id, "finance_obligation_id": t.finance_obligation_id, "version": t.version,
               "days": ((a.date_to or a.date_from) - a.date_from).days + 1,
               "weekend_days": [d.isoformat() for d in weekend_days(a.date_from, a.date_to or a.date_from)]}
        if t.report_case_id:
            rc = db.get(HrCase, t.report_case_id)
            out["report_number"] = rc.number if rc else ""
        if money and full:
            adv = _unseal(t.advance_enc, f"trip|{t.id}")
            pd = _unseal(t.per_diem_enc, f"trip|{t.id}|pd")
            out.update({"advance": f"{adv:.2f}" if adv is not None else None, "per_diem": f"{pd:.2f}" if pd is not None else None,
                        "per_diem_calc": per_diem(db, t, a)})
        return {"trip": out}
    if c.kind == "advance_report":
        r = report_of(db, c)
        docs = _docs(db, r)
        out = {"id": r.id, "basis": r.basis, "trip_id": r.trip_id, "returned_on": r.returned_on, "result": r.result,
               "result_label": RESULTS.get(r.result, ""), "money_visible": money, "version": r.version,
               "docs_total": len(docs), "docs_waiting": sum(1 for d in docs if d.state == "expected"),
               "docs_issues": sum(1 for d in docs if d.state == "issues")}
        if r.trip_id:
            t = db.get(HrTrip, r.trip_id)
            tc = db.get(HrCase, t.case_id) if t else None
            out.update({"trip_case_id": tc.id if tc else None, "trip_number": tc.number if tc else ""})
        if full:
            out["docs"] = [{"id": d.id, "kind": d.kind, "kind_label": DOC_KINDS.get(d.kind, d.kind), "title": d.title, "state": d.state,
                            "state_label": DOC_STATES[d.state], "remark": d.remark, "received_on": d.received_on, "file_id": d.file_id,
                            "has_amount": bool(d.amount_enc), "version": d.version,
                            **({"amount": f"{_unseal(d.amount_enc, f'advdoc|{d.id}'):.2f}" if d.amount_enc else None} if money else {})}
                           for d in docs]
            if money:
                issued = _unseal(r.issued_enc, f"advrep|{r.id}")
                spent = _unseal(r.spent_enc, f"advrep|{r.id}") if r.spent_enc else _spent(r, docs)
                out.update({"issued": f"{issued:.2f}" if issued is not None else None, "spent": f"{spent:.2f}",
                            "balance": f"{(spent - (issued or 0)):.2f}"})
        return {"report": out}
    if c.kind == "timesheet":
        ts = timesheet_of(db, c)
        out = {"id": ts.id, "schedule": ts.schedule, "schedule_label": SCHEDULES[ts.schedule], "label": ts.label,
               "sender_id": ts.sender_id, "sender": hcs._name(db, ts.sender_id, names), "employment_ids": ts.employment_ids or [],
               "headcount": len(ts.employment_ids or []), "files_count": ts.files_count, "review_status": ts.review_status,
               "version": ts.version}
        if full:
            emps = []
            for mid in ts.employment_ids or []:
                m = db.get(HrEmployment, mid)
                e = db.get(HrEmployee, m.employee_id) if m else None
                emps.append({"employment_id": mid, "employee_id": e.id if e else None, "employee": hc.full_name(e) if e else ""})
            out["staff"] = emps
        return {"timesheet": out}
    return {}


# ------------------------------------------------------------------ фон: авансовый отчёт после даты возвращения

def auto_reports(db: Session, today: date) -> int:
    """Командировка закончилась по плану, а возвращение не отмечено — отчёт создаётся сам, срок — от плановой даты."""
    n = 0
    rows = db.scalars(select(HrTrip).where(HrTrip.report_case_id.is_(None))).all()
    for t in rows:
        c = db.get(HrCase, t.case_id)
        a = db.get(HrAbsence, t.absence_id)
        if c is None or c.status == "cancelled" or a is None or a.status == "cancelled" or not a.date_to or a.date_to >= today:
            continue
        open_report_case(db, None, c.employment_id, "", None, a.date_to, trip=t, auto=True)
        n += 1
    return n
