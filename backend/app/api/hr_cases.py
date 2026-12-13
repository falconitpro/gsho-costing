"""«Персонал», этап 1: кадровый и расчётный участок — дела, отсутствия, ведомости, календарь, рабочий день, закрытие месяца.

Ответы фильтруются на сервере: область работодателей (hr_core.allowed_employers), больничный — только с правом hr_sick,
сумма ведомости — отдельным запросом с правом hr_payroll и записью в журнал (без значения). Изменения — с версией записи (409
при расхождении) и необязательным заголовком Idempotency-Key (повтор запроса не создаёт дубль).
"""
from __future__ import annotations

import hashlib
import os
import tempfile
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from ..core.auth import CurrentUser, get_current_user
from ..core.clock import today
from ..core.roles import EDIT, READ
from ..db import get_db
from ..models import (AuditLog, HrAbsence, HrCase, HrCaseFile, HrEmployee, HrEmployment, HrPayrollSheet, HrSetting, HrVacationBalance,
                      LegalEntity, User)
from ..services import hr_cases as hcs
from ..services import hr_core as hc
from ..services import hr_period as hp
from ..services import hr_trips as ht
from ..services.deal_service import audit

router = APIRouter(prefix="/api/hr/ops", tags=["hr-ops"])


def _reader(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.can("hr_cases", READ):
        raise HTTPException(403, "Нет доступа к делам «Персонала»")
    return user


def _idem(user: CurrentUser, key: Optional[str]) -> Optional[str]:
    if not key:
        return None
    if len(key) > 48:
        raise HTTPException(400, "Idempotency-Key длиннее 48 символов")
    return f"{user.id[:12]}:{key}"


def _month(s: Optional[str]) -> date:
    if not s:
        return today().replace(day=1)
    try:
        y, m = s.split("-")[:2]
        return date(int(y), int(m), 1)
    except (ValueError, TypeError):
        raise HTTPException(422, "Месяц — в формате ГГГГ-ММ")


def _employer(db: Session, user, employer_id: str) -> LegalEntity:
    le = db.get(LegalEntity, employer_id)
    if le is None or not le.is_employer or not hc.in_scope(hcs.scope(db, user), le.id):
        raise HTTPException(404, "Работодатель не найден")
    return le


def _out(db: Session, user, c: HrCase, full: bool = True) -> dict:
    return hcs.case_out(db, user, c, today(), full=full)


# ------------------------------------------------------------------ дела

@router.get("/cases")
def list_cases(status: str = "open", kind: str = "", employer_id: str = "", employee_id: str = "", mine: bool = False, q: str = "",
               user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    qr = hcs.cases_query(db, user)
    if status in ("open", "done", "cancelled"):
        qr = qr.where(HrCase.status == status)
    if kind in hcs.TEMPLATES:
        qr = qr.where(HrCase.kind == kind)
    if employer_id:
        qr = qr.where(HrCase.employer_id == employer_id)
    if employee_id:
        qr = qr.where(HrCase.employee_id == employee_id)
    if mine:
        qr = qr.where(HrCase.owner_id == user.id)
    rows = db.scalars(qr.order_by(HrCase.due_on.is_(None), HrCase.due_on, HrCase.created_at.desc()).limit(500)).all()
    names: dict = {}
    out = [hcs.case_out(db, user, c, today(), names=names) for c in rows]
    if q.strip():
        ql = q.strip().lower()
        out = [x for x in out if ql in x["number"].lower() or ql in x["employee"].lower()]
    return {"items": out, "phases": hcs.PHASES, "templates": {k: {"title": v["title"], "version": v["version"]} for k, v in hcs.TEMPLATES.items()
                                                              if k != "sick" or hcs.can_sick(user)}}


@router.get("/cases/{case_id}")
def get_case(case_id: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    return _out(db, user, hcs.visible_case(db, user, case_id))


class AbsenceCaseIn(BaseModel):
    kind: str = Field(pattern="^(vacation|sick)$")
    employment_id: str
    date_from: date
    date_to: Optional[date] = None
    by_schedule: bool = True
    eln_no: str = Field("", max_length=64)
    owner_id: Optional[str] = None
    comment: str = Field("", max_length=4000)


@router.post("/cases/absence")
def create_absence_case(body: AbsenceCaseIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
                        db: Session = Depends(get_db)):
    c = hcs.open_absence_case(db, user, body.kind, body.employment_id, body.date_from, body.date_to, eln_no=body.eln_no,
                              by_schedule=body.by_schedule, owner_id=body.owner_id, idem_key=_idem(user, idempotency_key), comment=body.comment)
    audit(db, user.id, None, "hr_case", c.id, "create", after={"kind": "absence", "fields": ["date_from", "date_to"]})
    db.commit()
    return _out(db, user, c)


class SheetIn(BaseModel):
    employer_id: str
    period: date
    kind: str
    ext_no: str = Field(max_length=64)
    ext_date: date
    headcount: Optional[int] = Field(None, ge=0, le=100000)
    amount: Optional[float] = Field(None, ge=0)
    pay_due: Optional[date] = None
    owner_id: Optional[str] = None


@router.post("/cases/sheet")
def create_sheet_case(body: SheetIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
                      db: Session = Depends(get_db)):
    c = hcs.create_sheet_case(db, user, body.employer_id, body.period, body.kind, body.ext_no, body.ext_date, body.headcount, body.amount,
                              body.pay_due, body.owner_id, _idem(user, idempotency_key))
    audit(db, user.id, None, "hr_case", c.id, "create", after={"kind": "payroll_sheet", "fields": ["ext_no", "headcount"] + (["amount"] if body.amount is not None else [])})
    db.commit()
    return _out(db, user, c)


# ------------------------------------------------------------------ этап 2: командировки, авансовые отчёты, табели

class TripIn(BaseModel):
    employment_id: str
    date_from: date
    date_to: date
    destination: str = Field(max_length=255)
    purpose: str = Field(max_length=4000)
    owner_id: Optional[str] = None
    comment: str = Field("", max_length=4000)


@router.post("/cases/trip")
def create_trip_case(body: TripIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
                     db: Session = Depends(get_db)):
    c = ht.open_trip_case(db, user, body.employment_id, body.date_from, body.date_to, body.destination, body.purpose,
                          owner_id=body.owner_id, idem_key=_idem(user, idempotency_key), comment=body.comment)
    audit(db, user.id, None, "hr_case", c.id, "create", after={"kind": "trip", "fields": ["date_from", "date_to", "destination", "purpose"]})
    db.commit()
    return _out(db, user, c)


class ReportIn(BaseModel):
    employment_id: str
    basis: str = Field(max_length=4000)
    issued: Optional[float] = Field(None, ge=0)
    returned_on: Optional[date] = None
    owner_id: Optional[str] = None


@router.post("/cases/advance-report")
def create_report_case(body: ReportIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
                       db: Session = Depends(get_db)):
    """Авансовый отчёт без командировки (хозяйственные расходы и т. п.): основание обязательно."""
    c = ht.open_report_case(db, user, body.employment_id, body.basis, body.issued, body.returned_on or today(), owner_id=body.owner_id,
                            idem_key=_idem(user, idempotency_key))
    audit(db, user.id, None, "hr_case", c.id, "create", after={"kind": "advance_report", "fields": ["basis"] + (["issued"] if body.issued is not None else [])})
    db.commit()
    return _out(db, user, c)


class TimesheetIn(BaseModel):
    employer_id: str
    period: date
    schedule: str = Field(pattern="^(rotation|shift|salary)$")
    label: str = Field("", max_length=128)
    sender_id: Optional[str] = None
    employment_ids: list[str] = Field(default_factory=list, max_length=2000)
    owner_id: Optional[str] = None


@router.post("/cases/timesheet")
def create_timesheet_case(body: TimesheetIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
                          db: Session = Depends(get_db)):
    c = ht.open_timesheet_case(db, user, body.employer_id, body.period, body.schedule, body.label, body.sender_id, body.employment_ids,
                               owner_id=body.owner_id, idem_key=_idem(user, idempotency_key))
    audit(db, user.id, None, "hr_case", c.id, "create", after={"kind": "timesheet", "headcount": len(body.employment_ids)})
    db.commit()
    return _out(db, user, c)


@router.get("/timesheets/{employer_id}/{month}")
def timesheet_completeness(employer_id: str, month: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    """Комплектность табелей месяца по данным CRM: кто из работающих в месяце не вошёл ни в один табель."""
    _employer(db, user, employer_id)
    m = _month(month)
    r = ht.completeness(db, employer_id, m)
    staff = ht.expected_staff(db, employer_id, m)
    last = {}
    for s in sorted(r["sheets"], key=lambda s: s.created_at):
        last[s.schedule] = s.sender_id
    return {"month": m, "staff": [{"employment_id": x.id, "employee_id": x.employee_id,
                                   "employee": hc.full_name(db.get(HrEmployee, x.employee_id))} for x in staff],
            "missing": [x.id for x in r["missing"]], "sheets": [{"case_id": s.case_id, "schedule": s.schedule, "label": s.label,
                                                                 "headcount": len(s.employment_ids or []), "review_status": s.review_status}
                                                                for s in r["sheets"]],
            "schedules": ht.SCHEDULES}


class DocIn(BaseModel):
    version: Optional[int] = None
    kind: str = "other"
    title: str = Field("", max_length=255)


@router.post("/cases/{case_id}/docs")
def add_report_doc(case_id: str, body: DocIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    c = hcs.visible_case(db, user, case_id)
    d = ht.add_doc(db, user, c, body.version, body.kind, body.title)
    audit(db, user.id, None, "hr_case", c.id, "doc_add", after={"doc_id": d.id, "kind": d.kind})
    db.commit()
    return _out(db, user, c)


class DocUpd(BaseModel):
    version: Optional[int] = None
    state: str
    remark: str = Field("", max_length=4000)
    amount: Optional[float] = Field(None, ge=0)
    received_on: Optional[date] = None
    file_id: Optional[str] = None


@router.post("/docs/{doc_id}")
def update_report_doc(doc_id: str, body: DocUpd, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    from ..models import HrAdvanceDoc, HrAdvanceReport
    d = db.get(HrAdvanceDoc, doc_id)
    if d is None:
        raise HTTPException(404, "Документ не найден")
    r = db.get(HrAdvanceReport, d.report_id)
    c = hcs.visible_case(db, user, r.case_id)
    ht.update_doc(db, user, d, body.version, body.state, body.remark, body.amount, body.received_on, body.file_id)
    audit(db, user.id, None, "hr_case", c.id, "doc_update", after={"doc_id": d.id, "state": d.state, "amount": body.amount is not None})
    db.commit()
    return _out(db, user, c)


@router.get("/approvals")
def my_trip_approvals(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Мои согласования (командировки, строки графика отпусков, отпуска вне графика) — доступ к делам «Персонала» не нужен."""
    from ..services import hr_stage3
    return [{"type": "trip", **x} for x in ht.my_approvals(db, user)] + hr_stage3.my_approvals(db, user)


class DecisionIn(BaseModel):
    version: Optional[int] = None
    approve: bool
    comment: str = Field("", max_length=4000)


@router.post("/trips/{trip_id}/decision")
def trip_decision(trip_id: str, body: DecisionIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    from ..models import HrTrip
    t = db.get(HrTrip, trip_id)
    if t is None or not ht.is_approver(user, t):
        raise HTTPException(404, "Командировка не найдена")
    c = ht.decide(db, user, t, body.version, body.approve, body.comment, _idem(user, idempotency_key))
    audit(db, user.id, None, "hr_case", c.id, "trip_decision", after={"approve": body.approve})
    db.commit()
    return {"ok": True, "number": c.number, "step": c.step, "version": c.version}


class StepIn(BaseModel):
    version: Optional[int] = None
    ext_no: str = Field("", max_length=64)
    ext_date: Optional[date] = None
    comment: str = Field("", max_length=4000)
    result: Optional[str] = None
    handover_to: Optional[str] = None
    eln_no: str = Field("", max_length=64)
    amount: Optional[float] = Field(None, ge=0)
    sender_id: Optional[str] = None
    days: Optional[float] = Field(None, ge=0, le=1000)   # этап 3: остаток отпуска к компенсации
    option: Optional[str] = Field(None, max_length=16)   # этап 3: что выдано при увольнении / способ отправки в СФР
    # этап 5: трудовой договор и допсоглашение (условия оплаты — только в зашифрованное поле договора, не в историю)
    schedule: Optional[str] = Field(None, max_length=255)
    probation_months: Optional[int] = None
    term: Optional[str] = Field(None, max_length=16)
    term_until: Optional[date] = None
    changes: Optional[str] = Field(None, max_length=4000)
    pay: Optional[dict] = None
    employer_signed_on: Optional[date] = None
    employee_signed_on: Optional[date] = None


@router.post("/cases/{case_id}/steps/{code}")
def complete_step(case_id: str, code: str, body: StepIn, idempotency_key: Optional[str] = Header(None),
                  user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    c = hcs.visible_case(db, user, case_id)
    data = {k: v for k, v in {"result": body.result, "handover_to": body.handover_to, "eln_no": body.eln_no, "sender_id": body.sender_id,
                                  "option": body.option}.items() if v}
    if body.days is not None:
        data["days"] = body.days
    if body.amount is not None:
        data["amount"] = body.amount
    for f in ("schedule", "probation_months", "term", "term_until", "changes", "pay", "employer_signed_on", "employee_signed_on"):
        if getattr(body, f) is not None:
            data[f] = getattr(body, f)
    hcs.complete_step(db, user, c, code, body.version, body.ext_no, body.ext_date, body.comment, data, _idem(user, idempotency_key))
    audit(db, user.id, None, "hr_case", c.id, "step", after={"step": code, "amount": body.amount is not None})
    db.commit()
    return _out(db, user, c)


class VersionReason(BaseModel):
    version: Optional[int] = None
    reason: str = Field("", max_length=4000)
    to: Optional[date] = None


@router.post("/cases/{case_id}/cancel")
def cancel_case(case_id: str, body: VersionReason, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    c = hcs.visible_case(db, user, case_id)
    hcs.cancel_case(db, user, c, body.version, body.reason)
    audit(db, user.id, None, "hr_case", c.id, "cancel")
    db.commit()
    return _out(db, user, c)


@router.post("/cases/{case_id}/defer")
def defer_case(case_id: str, body: VersionReason, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    c = hcs.visible_case(db, user, case_id)
    if not body.to:
        raise HTTPException(422, "Укажите новую дату")
    hcs.defer_case(db, user, c, body.version, body.to, body.reason)
    audit(db, user.id, None, "hr_case", c.id, "defer")
    db.commit()
    return _out(db, user, c)


class AssignIn(BaseModel):
    version: Optional[int] = None
    owner_id: Optional[str] = None
    watcher_ids: Optional[list[str]] = None


@router.post("/cases/{case_id}/assign")
def assign_case(case_id: str, body: AssignIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    c = hcs.visible_case(db, user, case_id)
    hcs.assign_case(db, user, c, body.version, body.owner_id, body.watcher_ids)
    audit(db, user.id, None, "hr_case", c.id, "assign")
    db.commit()
    return _out(db, user, c)


@router.post("/cases/{case_id}/order")
def order_draft(case_id: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    c = hcs.visible_case(db, user, case_id)
    doc = hcs.make_order_draft(db, user, c)
    db.commit()
    return {"office_doc_id": doc.id, "case": _out(db, user, c)}


class TaskIn(BaseModel):
    assignee_id: str
    due_on: Optional[date] = None


@router.post("/cases/{case_id}/task")
def case_task(case_id: str, body: TaskIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    from ..services.deal_service import notify
    c = hcs.visible_case(db, user, case_id)
    t = hcs.make_task(db, user, c, body.assignee_id, body.due_on)
    if body.assignee_id != user.id:
        notify(db, None, body.assignee_id, "task_new", None, f"Новая задача: {t.title}", f"/tasks?task={t.id}", popup=True)
    db.commit()
    return {"task_id": t.id, "case": _out(db, user, c)}


@router.post("/cases/{case_id}/files")
def upload_case_file(case_id: str, step: str = Form(""), file: UploadFile = File(...), user: CurrentUser = Depends(_reader),
                     db: Session = Depends(get_db)):
    from .. import adapters
    from ..core.files import read_limited, safe_filename
    from ..services import hr_crypto
    c = hcs.visible_case(db, user, case_id)
    hcs.need(user, "hr_cases", EDIT, "Файлы к делу прикладывают сотрудники с правом «Дела и процессы: правка»")
    if c.sensitivity == "sick":
        hcs.need(user, "hr_sick", EDIT, "Файлы больничного прикладывает бухгалтер по заработной плате")
    if step and not hcs.step_def(c, step):
        raise HTTPException(422, "Шаг не найден")
    data = read_limited(file)
    name = safe_filename(file.filename, "file")
    ht.on_file(db, user, c, step, hashlib.sha256(data).hexdigest())
    f = HrCaseFile(case_id=c.id, step=step, file_name=name[:255], mime=(file.content_type or "")[:128], size=len(data),
                   sha256=hashlib.sha256(data).hexdigest(), uploaded_by=user.id)
    db.add(f)
    db.flush()
    sealed, kid = hr_crypto.seal_file(data, f"case|{f.id}")
    fd, path = tempfile.mkstemp(suffix=".enc")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(sealed)
        stored = adapters.storage().upload(path, f"Персонал/дела/{c.id}", "07_fact", f"{f.id}.enc")
    finally:
        os.unlink(path)
    f.storage_path, f.kid = stored.path, kid
    hcs.entry(db, c, user, "file", step=step, confirm="manual", data={"file_id": f.id})
    hcs.bump(c)
    audit(db, user.id, None, "hr_case", c.id, "file_upload", after={"step": step})
    db.commit()
    return _out(db, user, c)


@router.get("/files/{file_id}")
def get_case_file(file_id: str, download: bool = False, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    from .. import adapters
    from ..core.files import file_response
    from ..services import hr_crypto
    f = db.get(HrCaseFile, file_id)
    if f is None:
        raise HTTPException(404, "Файл не найден")
    hcs.visible_case(db, user, f.case_id)
    fd, enc = tempfile.mkstemp(suffix=".enc")
    os.close(fd)
    try:
        adapters.storage().download(f.storage_path, enc)
        with open(enc, "rb") as fh:
            data = hr_crypto.unseal_file(fh.read(), f.kid, f"case|{f.id}")
    finally:
        os.unlink(enc)
    fd, path = tempfile.mkstemp(suffix=os.path.splitext(f.file_name)[1])
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    db.add(AuditLog(user_id=user.id, deal_id=None, entity="hr_case", entity_id=f.case_id, action="file_view", before=None, after={"step": f.step}, comment=""))
    db.commit()
    return file_response(path, f.file_name, inline=not download, background=BackgroundTask(os.unlink, path))


# ------------------------------------------------------------------ ведомости

@router.get("/sheets")
def list_sheets(month: str = "", employer_id: str = "", user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    m = _month(month)
    q = select(HrPayrollSheet).where(HrPayrollSheet.period == m)
    sc = hcs.scope(db, user)
    if sc is not None:
        q = q.where(HrPayrollSheet.employer_id.in_(sc or {"-"}))
    if employer_id:
        q = q.where(HrPayrollSheet.employer_id == employer_id)
    names: dict = {}
    return [hcs.sheet_out(db, user, s, names) for s in db.scalars(q.order_by(HrPayrollSheet.ext_date))]


@router.get("/sheets/{sheet_id}/amount")
def sheet_amount(sheet_id: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    """Сумма ведомости — только с правом «Оплата труда»; просмотр — в журнал без значения."""
    from ..services import hr_crypto
    s = db.get(HrPayrollSheet, sheet_id)
    if s is None or not hc.in_scope(hcs.scope(db, user), s.employer_id):
        raise HTTPException(404, "Ведомость не найдена")
    if not user.can("hr_payroll", READ):
        raise HTTPException(403, "Сумму видят сотрудники с доступом к оплате труда")
    if not s.amount_enc:
        return {"amount": None}
    v = hr_crypto.unseal(s.amount_enc, s.kid, f"sheet|{s.id}")
    db.add(AuditLog(user_id=user.id, deal_id=None, entity="hr_payroll_sheet", entity_id=s.id, action="amount_view", before=None, after=None, comment=""))
    db.commit()
    return {"amount": f"{float(v):.2f}"}


# ------------------------------------------------------------------ отсутствия

@router.get("/absences")
def list_absences(month: str = "", employee_id: str = "", employer_id: str = "", user: CurrentUser = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    """Отсутствия видят и кадровое ядро (hr_core), и участок (hr_cases); больничный — только с hr_sick, иначе «Отсутствие»."""
    if not (user.can("hr_cases", READ) or user.can("hr_core", READ)):
        raise HTTPException(403, "Нет доступа к разделу «Персонал»")
    q = select(HrAbsence)
    sc = hcs.scope(db, user)
    if sc is not None:
        q = q.where(HrAbsence.employer_id.in_(sc or {"-"}))
    if employee_id:
        q = q.where(HrAbsence.employee_id == employee_id)
    if employer_id:
        q = q.where(HrAbsence.employer_id == employer_id)
    if month:
        m = _month(month)
        q = q.where(HrAbsence.date_from < hcs.next_month(m), or_(HrAbsence.date_to.is_(None), HrAbsence.date_to >= m))
    names: dict = {}
    return [hcs.absence_out(db, user, a, names=names) for a in db.scalars(q.order_by(HrAbsence.date_from.desc()).limit(1000))]


class OtherAbsenceIn(BaseModel):
    employment_id: str
    kind: str = Field(pattern="^(trip|other)$")
    date_from: date
    date_to: date
    comment: str = Field("", max_length=2000)


@router.post("/absences")
def create_absence(body: OtherAbsenceIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    """Командировка или другое отсутствие — без маршрута этапа 1 (маршрут командировки — этап 2)."""
    hcs.need(user, "hr_cases", EDIT)
    m, emp = hcs.employment_in_scope(db, user, body.employment_id)
    if body.date_to < body.date_from:
        raise HTTPException(422, "Дата окончания раньше даты начала")
    hcs.guard_open(db, m.employer_id, hcs.months_between(body.date_from, body.date_to))
    if hcs.overlapping(db, emp.id, body.date_from, body.date_to):
        raise HTTPException(409, "Пересекается с другим отсутствием сотрудника")
    a = HrAbsence(employer_id=m.employer_id, employee_id=emp.id, employment_id=m.id, kind=body.kind, date_from=body.date_from,
                  date_to=body.date_to, status="confirmed", created_by=user.id)
    db.add(a)
    db.flush()
    audit(db, user.id, None, "hr_absence", a.id, "create", after={"kind": body.kind})
    db.commit()
    return hcs.absence_out(db, user, a)


class AbsenceCancel(BaseModel):
    version: Optional[int] = None
    reason: str = Field("", max_length=2000)


@router.post("/absences/{absence_id}/cancel")
def cancel_absence(absence_id: str, body: AbsenceCancel, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    a = db.get(HrAbsence, absence_id)
    if a is None or not hc.in_scope(hcs.scope(db, user), a.employer_id) or (a.kind == "sick" and not hcs.can_sick(user)):
        raise HTTPException(404, "Отсутствие не найдено")
    if a.case_id:
        raise HTTPException(409, "Отсутствие ведётся делом — отмените дело с причиной")
    hcs.need(user, "hr_cases", EDIT)
    hcs.check_version(a, body.version)
    if not body.reason.strip():
        raise HTTPException(422, "Укажите причину отмены")
    hcs.guard_open(db, a.employer_id, hcs.months_between(a.date_from, a.date_to))
    a.status, a.cancel_reason = "cancelled", body.reason.strip()
    hcs.bump(a)
    audit(db, user.id, None, "hr_absence", a.id, "cancel")
    db.commit()
    return hcs.absence_out(db, user, a)


# ------------------------------------------------------------------ остаток отпуска (вручную из ЗУП)

class BalanceIn(BaseModel):
    employment_id: str
    days: float = Field(ge=-366, le=1000)
    as_of: date
    comment: str = Field("", max_length=2000)


@router.get("/employees/{employee_id}/overview")
def employee_overview(employee_id: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Вкладка «Обзор» карточки: остаток отпуска, ближайшие отсутствия, открытые дела — каждое по своему праву."""
    if not (user.can("hr_cases", READ) or user.can("hr_core", READ)):
        raise HTTPException(403, "Нет доступа к разделу «Персонал»")
    e = db.get(HrEmployee, employee_id)
    sc = hcs.scope(db, user)
    emps = [m for m in db.scalars(select(HrEmployment).where(HrEmployment.employee_id == employee_id)) if hc.in_scope(sc, m.employer_id)] if e else []
    if not emps:
        raise HTTPException(404, "Сотрудник не найден")
    names: dict = {}
    t = today()
    abs_rows = db.scalars(select(HrAbsence).where(HrAbsence.employee_id == employee_id, HrAbsence.status != "cancelled",
                                                  HrAbsence.employment_id.in_([m.id for m in emps]),
                                                  or_(HrAbsence.date_to.is_(None), HrAbsence.date_to >= t - timedelta(days=30)))
                          .order_by(HrAbsence.date_from)).all()
    out = {"employee_id": employee_id, "absences": [hcs.absence_out(db, user, a, e, names) for a in abs_rows],
           "balances": [{"employment_id": m.id, "employer_id": m.employer_id, "balance": hcs.balance_out(db, employee_id, m.id, names)}
                        for m in emps], "cases": [], "can_cases": user.can("hr_cases", READ)}
    out["now"] = next((a for a in out["absences"] if a["date_from"] <= t and (a["date_to"] is None or a["date_to"] >= t)), None)
    if user.can("hr_cases", READ):
        rows = db.scalars(hcs.cases_query(db, user).where(HrCase.employee_id == employee_id).order_by(HrCase.created_at.desc()).limit(50)).all()
        out["cases"] = [hcs.case_out(db, user, c, t, names=names) for c in rows]
    return out


@router.post("/employees/{employee_id}/vacation-balance")
def add_balance(employee_id: str, body: BalanceIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    hcs.need(user, "hr_cases", EDIT, "Остаток отпуска вносят сотрудники с правом «Дела и процессы: правка»")
    m, emp = hcs.employment_in_scope(db, user, body.employment_id)
    if emp.id != employee_id:
        raise HTTPException(404, "Трудовые отношения не найдены")
    if body.as_of > today():
        raise HTTPException(422, "Дата остатка — не позже сегодняшней")
    db.add(HrVacationBalance(employee_id=emp.id, employment_id=m.id, employer_id=m.employer_id, days=round(body.days, 2), as_of=body.as_of,
                             source="manual", comment=body.comment.strip(), recorded_by=user.id))
    audit(db, user.id, None, "hr_employee", emp.id, "vacation_balance", after={"fields": ["days", "as_of"]})
    db.commit()
    return hcs.balance_out(db, emp.id, m.id, {})


# ------------------------------------------------------------------ рабочий день и календарь

@router.get("/workday")
def workday(user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    t = today()
    names: dict = {}
    rows = db.scalars(hcs.cases_query(db, user).where(HrCase.status == "open")).all()
    items = [hcs.case_out(db, user, c, t, names=names) for c in rows]
    soon_to = t + timedelta(days=7)
    overdue = [x for x in items if x["overdue"]]
    today_ = [x for x in items if x["due_on"] == t]
    soon = [x for x in items if x["due_on"] and t < x["due_on"] <= soon_to]
    no_due = [x for x in items if not x["due_on"] and not x["deferred_to"]]
    mine = [x for x in items if x["owner_id"] == user.id]
    absent = db.scalars(select(HrAbsence).where(HrAbsence.status != "cancelled", HrAbsence.date_from <= t,
                                                or_(HrAbsence.date_to.is_(None), HrAbsence.date_to >= t))).all()
    sc = hcs.scope(db, user)
    absent = [hcs.absence_out(db, user, a, names=names) for a in absent if hc.in_scope(sc, a.employer_id)]
    month = t.replace(day=1)
    prev = (month - timedelta(days=1)).replace(day=1)
    key = lambda x: (x["due_on"] or date.max)  # noqa: E731
    return {"today": t, "counts": {"overdue": len(overdue), "today": len(today_), "soon": len(soon), "no_due": len(no_due), "mine": len(mine),
                                   "open": len(items), "absent": len(absent)},
            "overdue": sorted(overdue, key=key), "due_today": today_, "soon": sorted(soon, key=key), "no_due": no_due[:20],
            "absent_today": absent, "periods": {"current": month, "previous": prev, "items": hp.summary(db, user, prev)}}


@router.get("/calendar")
def calendar(month: str = "", employer_id: str = "", user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    """Сроки месяца: шаги дел, выплаты ведомостей, отсутствия, закрытие периода. Без срока — отдельным списком (не выдумываем дату)."""
    m = _month(month)
    end = hcs.next_month(m)
    t = today()
    names: dict = {}
    events = []
    q = hcs.cases_query(db, user).where(HrCase.status == "open")
    if employer_id:
        q = q.where(HrCase.employer_id == employer_id)
    no_due = []
    for c in db.scalars(q):
        x = hcs.case_out(db, user, c, t, names=names)
        if c.due_on and m <= c.due_on < end:
            events.append({"date": c.due_on, "type": "step", "title": f"{x['number']}: {x['step_title']}", "employee": x["employee"],
                           "case_id": c.id, "overdue": x["overdue"], "kind": c.kind, "employer_id": c.employer_id})
        elif not c.due_on and not c.deferred_to:
            no_due.append({"case_id": c.id, "title": f"{x['number']}: {x['step_title']}", "employee": x["employee"]})
    sq = select(HrPayrollSheet).where(HrPayrollSheet.pay_due >= m, HrPayrollSheet.pay_due < end, HrPayrollSheet.paid_status != "confirmed")
    sc = hcs.scope(db, user)
    for s in db.scalars(sq):
        if hc.in_scope(sc, s.employer_id) and (not employer_id or s.employer_id == employer_id):
            events.append({"date": s.pay_due, "type": "pay", "title": f"Выплата: {hcs.SHEET_KINDS[s.kind].lower()} № {s.ext_no}",
                           "case_id": s.case_id, "overdue": s.pay_due < t, "employer_id": s.employer_id})
    aq = select(HrAbsence).where(HrAbsence.status != "cancelled", HrAbsence.date_from < end, or_(HrAbsence.date_to.is_(None), HrAbsence.date_to >= m))
    absences = [hcs.absence_out(db, user, a, names=names) for a in db.scalars(aq)
                if hc.in_scope(sc, a.employer_id) and (not employer_id or a.employer_id == employer_id)]
    for le in db.scalars(select(LegalEntity).where(LegalEntity.is_employer.is_(True))):
        if not hc.in_scope(sc, le.id) or (employer_id and le.id != employer_id):
            continue
        prev = (m - timedelta(days=1)).replace(day=1)
        st = hp.checks(db, user, le.id, prev)
        if st["close_due"] and m <= st["close_due"] < end and st["state"] != "closed":
            events.append({"date": st["close_due"], "type": "close", "title": f"Закрытие {prev:%m.%Y}: {le.name}", "employer_id": le.id,
                           "overdue": st["close_due"] < t, "blockers": st["blockers"]})
    events.sort(key=lambda e: (e["date"], e["type"]))
    return {"month": m, "events": events, "absences": absences, "no_due": no_due,
            "workdays": [d for d in (m + timedelta(days=i) for i in range((end - m).days)) if hcs.CAL.is_workday(d)]}


# ------------------------------------------------------------------ закрытие месяца

@router.get("/periods/{employer_id}/{month}")
def period(employer_id: str, month: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    _employer(db, user, employer_id)
    return hp.checks(db, user, employer_id, _month(month))


class ConfirmIn(BaseModel):
    check: str
    revoke: bool = False
    ext_no: str = Field("", max_length=64)
    ext_date: Optional[date] = None
    comment: str = Field("", max_length=2000)


@router.post("/periods/{employer_id}/{month}/confirm")
def period_confirm(employer_id: str, month: str, body: ConfirmIn, idempotency_key: Optional[str] = Header(None),
                   user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    hcs.need(user, "hr_period_close", EDIT, "Подтверждения по закрытию месяца вносят сотрудники с правом закрытия периода")
    _employer(db, user, employer_id)
    hp.confirm(db, user, employer_id, _month(month), body.check, body.revoke, body.ext_no, body.ext_date, body.comment, _idem(user, idempotency_key))
    audit(db, user.id, None, "hr_period", employer_id, "revoke" if body.revoke else "confirm", after={"check": body.check, "month": month})
    db.commit()
    return hp.checks(db, user, employer_id, _month(month))


class PeriodAct(BaseModel):
    version: Optional[int] = None
    reason: str = Field("", max_length=2000)


@router.post("/periods/{employer_id}/{month}/close")
def period_close(employer_id: str, month: str, body: PeriodAct, idempotency_key: Optional[str] = Header(None),
                 user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    hcs.need(user, "hr_period_close", EDIT, "Закрывают месяц сотрудники с правом закрытия периода")
    _employer(db, user, employer_id)
    hp.close(db, user, employer_id, _month(month), body.version, _idem(user, idempotency_key))
    audit(db, user.id, None, "hr_period", employer_id, "close", after={"month": month})
    db.commit()
    return hp.checks(db, user, employer_id, _month(month))


@router.post("/periods/{employer_id}/{month}/reopen")
def period_reopen(employer_id: str, month: str, body: PeriodAct, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    hcs.need(user, "hr_period_reopen", EDIT, "Повторно открывают месяц ЗГД и ФД")
    _employer(db, user, employer_id)
    hp.reopen(db, user, employer_id, _month(month), body.version, body.reason)
    audit(db, user.id, None, "hr_period", employer_id, "reopen", after={"month": month}, comment=body.reason.strip())
    from ..services.deal_service import notify
    for u in db.scalars(select(User).where(User.is_active.is_(True))):
        from ..services.access_service import perms_for
        if u.id != user.id and perms_for(db, u).get("hr_period_close", 0) >= EDIT:
            notify(db, None, u.id, "hr_period_reopen", None, f"Расчётный месяц {month} открыт повторно: {body.reason.strip()[:200]}", f"/hr?tab=close&emp={employer_id}&m={month}")
    db.commit()
    return hp.checks(db, user, employer_id, _month(month))


# ------------------------------------------------------------------ настройки сроков (версии)

def _setting_out(db: Session, s: HrSetting, names: dict) -> dict:
    return {"id": s.id, "employer_id": s.employer_id, "key": s.key, "title": hcs.SETTINGS[s.key][0], "value": s.value, "valid_from": s.valid_from,
            "valid_to": s.valid_to, "source": s.source, "checked_on": s.checked_on, "comment": s.comment, "by": hcs._name(db, s.changed_by, names)}


@router.get("/settings")
def list_settings(user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    sc = hcs.scope(db, user)
    names: dict = {}
    rows = [s for s in db.scalars(select(HrSetting).order_by(HrSetting.key, HrSetting.valid_from.desc()))
            if s.employer_id is None or hc.in_scope(sc, s.employer_id)]
    return {"keys": [{"key": k, "title": v[0], "fields": v[1], "types": {f: t[0] for f, t in hcs.SETTING_TYPES.get(k, {}).items()}}
                     for k, v in hcs.SETTINGS.items()],
            "items": [_setting_out(db, s, names) for s in rows if s.key in hcs.SETTINGS]}


class SettingIn(BaseModel):
    employer_id: Optional[str] = None
    key: str
    value: dict
    valid_from: date
    source: str = Field(max_length=2000)
    checked_on: Optional[date] = None
    comment: str = Field("", max_length=2000)


@router.post("/settings")
def add_setting(body: SettingIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    hcs.need(user, "hr_period_close", EDIT, "Сроки настраивают сотрудники с правом закрытия периода")
    if body.employer_id:
        _employer(db, user, body.employer_id)
    elif hcs.scope(db, user) is not None:
        raise HTTPException(403, "Общую настройку для всех работодателей вносит сотрудник с доступом ко всем работодателям")
    s = hcs.add_setting(db, user, body.employer_id, body.key, body.value, body.valid_from, body.source, body.checked_on, body.comment)
    audit(db, user.id, None, "hr_setting", s.id, "create", after={"key": body.key, "valid_from": str(body.valid_from)})
    db.commit()
    return _setting_out(db, s, {})


@router.get("/people")
def people(user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    """Кого можно назначить ответственным, наблюдателем или исполнителем: сотрудники с доступом к делам (sick — и к больничным)."""
    from ..services.access_service import perms_for
    out = []
    for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)):
        p = perms_for(db, u)
        if p.get("hr_cases", 0) >= READ:
            out.append({"id": u.id, "name": u.display_name, "sick": p.get("hr_sick", 0) >= READ, "edit": p.get("hr_cases", 0) >= EDIT})
    return out
