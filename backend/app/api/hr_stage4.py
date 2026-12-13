"""«Персонал», этап 4: состав и получение ведомостей, НДФЛ, вычеты, исполнительные документы (сервис — services/hr_stage4.py).

Исполнительные документы — только с правом hr_writs: без него ответ 403 и ни одного поля документа; суммы и реквизиты —
в карточке документа (просмотр пишется в журнал без значений)."""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..db import get_db
from ..models import HrCase, HrNdflDeduction, HrNdflPeriod, HrPayrollSheet, HrWritMonth
from ..services import hr_cases as hcs
from ..services import hr_core as hc
from ..services import hr_stage4 as s4
from .hr_cases import _idem, _out, _reader

router = APIRouter(prefix="/api/hr/ops", tags=["hr-ops"])


def _sheet_case(db: Session, user, sheet_id: str) -> tuple[HrPayrollSheet, HrCase]:
    s = db.get(HrPayrollSheet, sheet_id)
    if s is None or not s.case_id:
        raise HTTPException(404, "Ведомость не найдена")
    return s, hcs.visible_case(db, user, s.case_id)


# ------------------------------------------------------------------ ведомости

class MembersIn(BaseModel):
    version: Optional[int] = None
    employment_ids: list[str] = Field(default_factory=list, max_length=2000)


@router.put("/sheets/{sheet_id}/members")
def set_members(sheet_id: str, body: MembersIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
                db: Session = Depends(get_db)):
    _, c = _sheet_case(db, user, sheet_id)
    c = s4.set_members(db, user, c, body.version, body.employment_ids, _idem(user, idempotency_key))
    db.commit()
    return _out(db, user, c)


class DupIn(BaseModel):
    version: Optional[int] = None
    employment_id: str
    reason: str = Field("", max_length=2000)


@router.post("/sheets/{sheet_id}/dup-ok")
def dup_ok(sheet_id: str, body: DupIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    _, c = _sheet_case(db, user, sheet_id)
    c = s4.mark_dup_ok(db, user, c, body.version, body.employment_id, body.reason)
    db.commit()
    return _out(db, user, c)


@router.post("/sheets/{sheet_id}/received")
def received(sheet_id: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Подтверждение получения — получателем передачи; права на дела «Персонала» для этого не нужно."""
    s = db.get(HrPayrollSheet, sheet_id)
    if s is None:
        raise HTTPException(404, "Ведомость не найдена")
    s4.receive_sheet(db, user, s)
    db.commit()
    return {"ok": True}


@router.get("/handover-inbox")
def handover_inbox(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"items": s4.inbox(db, user)}


# ------------------------------------------------------------------ НДФЛ

class NdflIn(BaseModel):
    employer_id: str
    period: date
    half: int


@router.post("/ndfl")
def open_ndfl(body: NdflIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
              db: Session = Depends(get_db)):
    c = s4.open_ndfl(db, user, body.employer_id, body.period, body.half, _idem(user, idempotency_key))
    db.commit()
    return _out(db, user, c)


@router.get("/ndfl")
def list_ndfl(employer_id: str = "", year: int = 0, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    sc = hcs.scope(db, user)
    q = select(HrNdflPeriod).order_by(HrNdflPeriod.period.desc(), HrNdflPeriod.half.desc())
    if employer_id:
        q = q.where(HrNdflPeriod.employer_id == employer_id)
    if year:
        q = q.where(HrNdflPeriod.period >= date(year, 1, 1), HrNdflPeriod.period < date(year + 1, 1, 1))
    out = []
    for n in db.scalars(q.limit(240)):
        if not hc.in_scope(sc, n.employer_id):
            continue
        c = db.get(HrCase, n.case_id)
        out.append({**s4.ndfl_out(db, user, n), "number": c.number, "status": c.status, "step": c.step,
                    "step_title": (hcs.step_def(c, c.step) or {}).get("title", "") if c.step else "", "due_on": c.due_on,
                    "case_version": c.version})
    return {"items": out, "halves": s4.HALVES}


@router.get("/ndfl/{ndfl_id}/amount")
def ndfl_amount(ndfl_id: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    n = db.get(HrNdflPeriod, ndfl_id)
    if n is None or not hc.in_scope(hcs.scope(db, user), n.employer_id):
        raise HTTPException(404, "Период НДФЛ не найден")
    v = s4.ndfl_amount(db, user, n)
    db.commit()
    return {"amount": v}


# ------------------------------------------------------------------ вычеты

class DeductionIn(BaseModel):
    employment_id: str
    kind: str
    basis: str
    doc_no: str = Field("", max_length=64)
    doc_date: Optional[date] = None
    received_on: date
    from_month: date
    comment: str = Field("", max_length=2000)


class DeductionAct(BaseModel):
    version: Optional[int] = None
    ext_no: str = Field("", max_length=64)
    ext_date: Optional[date] = None
    comment: str = Field("", max_length=2000)


@router.get("/deductions")
def list_deductions(employer_id: str = "", employee_id: str = "", user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"items": s4.list_deductions(db, user, employer_id, employee_id), "kinds": s4.DED_KINDS, "bases": s4.DED_BASES}


@router.post("/deductions")
def create_deduction(body: DeductionIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    d = s4.create_deduction(db, user, body.employment_id, body.kind, body.basis, body.doc_no, body.doc_date, body.received_on,
                            body.from_month, body.comment, _idem(user, idempotency_key))
    db.commit()
    return s4._ded_out(db, d, {})


@router.post("/deductions/{ded_id}/{action}")
def act_deduction(ded_id: str, action: str, body: DeductionAct, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    d = db.get(HrNdflDeduction, ded_id)
    if d is None:
        raise HTTPException(404, "Вычет не найден")
    d = s4.update_deduction(db, user, d, body.version, action, body.ext_no, body.ext_date, body.comment)
    db.commit()
    return s4._ded_out(db, d, {})


# ------------------------------------------------------------------ исполнительные документы

def _meta() -> dict:
    return {"kinds": s4.WRIT_KINDS, "sources": s4.WRIT_SOURCES, "doc_kinds": s4.WRIT_DOCS, "methods": s4.WRIT_METHODS,
            "statuses": s4.WRIT_STATUS, "end_reasons": s4.END_REASONS, "priority": list(s4.PRIORITY)}


class WritIn(BaseModel):
    employment_id: str
    kind: str
    source: str
    doc_kind: str
    received_on: date
    method: str
    share_pct: Optional[float] = None
    keep_min: bool = False
    secret: dict[str, Any] = Field(default_factory=dict)


class WritPatch(BaseModel):
    version: Optional[int] = None
    method: Optional[str] = None
    share_pct: Optional[float] = None
    keep_min: Optional[bool] = None
    zup_ref: Optional[str] = Field(None, max_length=64)
    zup_on: Optional[date] = None
    secret: Optional[dict[str, Any]] = None


class MonthIn(BaseModel):
    period: date
    paid_on: Optional[date] = None
    income: str
    withheld: str
    diff_reason: str = Field("", max_length=2000)


class MonthPatch(BaseModel):
    version: Optional[int] = None
    paid_on: Optional[date] = None
    income: Optional[str] = None
    withheld: Optional[str] = None
    diff_reason: Optional[str] = Field(None, max_length=2000)
    transferred_on: Optional[date] = None
    transfer_ref: Optional[str] = Field(None, max_length=64)
    comment: str = Field("", max_length=2000)


class EndIn(BaseModel):
    version: Optional[int] = None
    reason: str
    ended_on: Optional[date] = None


class ReturnIn(BaseModel):
    version: Optional[int] = None
    returned_on: Optional[date] = None
    ref: str = Field("", max_length=64)
    comment: str = Field("", max_length=2000)


@router.get("/writs")
def list_writs(employer_id: str = "", employee_id: str = "", status: str = "", user: CurrentUser = Depends(get_current_user),
               db: Session = Depends(get_db)):
    return {"items": s4.list_writs(db, user, employer_id, employee_id, status), **_meta()}


@router.post("/writs")
def create_writ(body: WritIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(get_current_user),
                db: Session = Depends(get_db)):
    w = s4.create_writ(db, user, body.employment_id, body.model_dump(exclude={"employment_id"}), _idem(user, idempotency_key))
    db.commit()
    return s4.writ_out(db, user, w, False)


@router.get("/writs/{writ_id}")
def get_writ(writ_id: str, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    w = s4.writ_of(db, user, writ_id)
    out = s4.writ_out(db, user, w, True)
    db.commit()   # запись о просмотре
    return {**out, **_meta()}


@router.patch("/writs/{writ_id}")
def patch_writ(writ_id: str, body: WritPatch, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    w = s4.writ_of(db, user, writ_id)
    w = s4.update_writ(db, user, w, body.version, body.model_dump(exclude_unset=True, exclude={"version"}))
    db.commit()
    return s4.writ_out(db, user, w, False)


@router.post("/writs/{writ_id}/months")
def add_month(writ_id: str, body: MonthIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(get_current_user),
              db: Session = Depends(get_db)):
    w = s4.writ_of(db, user, writ_id)
    s4.add_month(db, user, w, body.period, body.paid_on, body.income, body.withheld, body.diff_reason, _idem(user, idempotency_key))
    db.commit()
    return s4.writ_out(db, user, w, False)


@router.patch("/writs/{writ_id}/months/{month_id}")
def patch_month(writ_id: str, month_id: str, body: MonthPatch, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    w = s4.writ_of(db, user, writ_id)
    m = db.get(HrWritMonth, month_id)
    if m is None or m.writ_id != w.id:
        raise HTTPException(404, "Запись не найдена")
    s4.update_month(db, user, w, m, body.version, body.model_dump(exclude_unset=True, exclude={"version"}))
    db.commit()
    return s4.writ_out(db, user, w, False)


@router.post("/writs/{writ_id}/end")
def end_writ(writ_id: str, body: EndIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    w = s4.writ_of(db, user, writ_id)
    s4.end_writ(db, user, w, body.version, body.reason, body.ended_on)
    db.commit()
    return s4.writ_out(db, user, w, False)


@router.post("/writs/{writ_id}/return")
def return_writ(writ_id: str, body: ReturnIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    w = s4.writ_of(db, user, writ_id)
    s4.return_writ(db, user, w, body.version, body.returned_on, body.ref, body.comment)
    db.commit()
    return s4.writ_out(db, user, w, False)
