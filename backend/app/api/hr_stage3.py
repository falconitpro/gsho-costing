"""«Персонал», этап 3: график отпусков, увольнения, требования СФР (сервис — services/hr_stage3.py)."""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..db import get_db
from ..models import HrCase, HrSfrItem, HrVacationPlanItem, HrVacationSchedule
from ..services import hr_cases as hcs
from ..services import hr_core as hc
from ..services import hr_stage3 as s3
from ..services.deal_service import audit
from .hr_cases import _idem, _out, _reader

router = APIRouter(prefix="/api/hr/ops", tags=["hr-ops"])


def _schedule(db: Session, user, schedule_id: str) -> tuple[HrVacationSchedule, HrCase]:
    s = db.get(HrVacationSchedule, schedule_id)
    if s is None:
        raise HTTPException(404, "График не найден")
    return s, hcs.visible_case(db, user, s.case_id)


def _item(db: Session, user, item_id: str) -> tuple[HrVacationPlanItem, HrVacationSchedule, HrCase]:
    i = db.get(HrVacationPlanItem, item_id)
    if i is None:
        raise HTTPException(404, "Строка графика не найдена")
    s, c = _schedule(db, user, i.schedule_id)
    return i, s, c


# ------------------------------------------------------------------ график отпусков

@router.get("/vacation-schedules")
def list_schedules(employer_id: str = "", year: int = 0, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    sc = hcs.scope(db, user)
    q = select(HrVacationSchedule).order_by(HrVacationSchedule.year.desc(), HrVacationSchedule.version_no.desc())
    if employer_id:
        q = q.where(HrVacationSchedule.employer_id == employer_id)
    if year:
        q = q.where(HrVacationSchedule.year == year)
    names: dict = {}
    rows = [s for s in db.scalars(q.limit(200)) if hc.in_scope(sc, s.employer_id)]
    return {"items": [s3.schedule_out(db, user, s, False, names) for s in rows], "statuses": s3.SCHEDULE_STATUS}


@router.get("/vacation-schedules/{schedule_id}")
def get_schedule(schedule_id: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    s, _ = _schedule(db, user, schedule_id)
    return s3.schedule_out(db, user, s, True, {})


class ScheduleIn(BaseModel):
    employer_id: str
    year: int
    owner_id: Optional[str] = None


@router.post("/vacation-schedules")
def create_schedule(body: ScheduleIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
                    db: Session = Depends(get_db)):
    c = s3.open_schedule_case(db, user, body.employer_id, body.year, _idem(user, idempotency_key), body.owner_id)
    audit(db, user.id, None, "hr_case", c.id, "create", after={"kind": "vacation_schedule", "year": body.year})
    db.commit()
    return _out(db, user, c)


class ReviseIn(BaseModel):
    version: Optional[int] = None
    reason: str = Field("", max_length=4000)


@router.post("/vacation-schedules/{schedule_id}/revise")
def revise(schedule_id: str, body: ReviseIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
           db: Session = Depends(get_db)):
    s, _ = _schedule(db, user, schedule_id)
    c = s3.revise_schedule(db, user, s, body.version, body.reason, _idem(user, idempotency_key))
    audit(db, user.id, None, "hr_case", c.id, "schedule_revise", after={"parent": s.id})
    db.commit()
    return _out(db, user, c)


class ExclusionIn(BaseModel):
    version: Optional[int] = None
    employment_id: str
    reason: str = Field("", max_length=500)


@router.post("/vacation-schedules/{schedule_id}/exclusion")
def exclusion(schedule_id: str, body: ExclusionIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    s, c = _schedule(db, user, schedule_id)
    s3.set_exclusion(db, user, s, body.version, body.employment_id, body.reason)
    db.commit()
    return s3.schedule_out(db, user, s, True, {})


class AckIn(BaseModel):
    version: Optional[int] = None
    employment_id: str
    ack_on: Optional[date] = None
    ack_ref: str = Field("", max_length=64)


@router.post("/vacation-schedules/{schedule_id}/ack")
def ack(schedule_id: str, body: AckIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    s, c = _schedule(db, user, schedule_id)
    s3.ack_employee(db, user, s, body.version, body.employment_id, body.ack_on, body.ack_ref)
    audit(db, user.id, None, "hr_case", c.id, "schedule_ack", after={"employment_id": body.employment_id})
    db.commit()
    return s3.schedule_out(db, user, s, True, {})


class PlanItemIn(BaseModel):
    version: Optional[int] = None
    employment_id: str = ""
    date_from: date
    date_to: date
    wish_from: Optional[date] = None
    wish_to: Optional[date] = None
    wish_note: Optional[str] = Field(None, max_length=2000)
    note: str = Field("", max_length=2000)


@router.post("/vacation-schedules/{schedule_id}/items")
def add_item(schedule_id: str, body: PlanItemIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    s, c = _schedule(db, user, schedule_id)
    s3.add_item(db, user, s, body.employment_id, body.date_from, body.date_to, body.wish_from, body.wish_to, body.wish_note or "", body.note)
    db.commit()
    return s3.schedule_out(db, user, s, True, {})


@router.patch("/vacation-plan/{item_id}")
def update_item(item_id: str, body: PlanItemIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    i, s, c = _item(db, user, item_id)
    s3.update_item(db, user, i, body.version, body.date_from, body.date_to, body.note, body.wish_from, body.wish_to, body.wish_note)
    db.commit()
    return s3.schedule_out(db, user, s, True, {})


class RemoveIn(BaseModel):
    version: Optional[int] = None
    reason: str = Field("", max_length=2000)


@router.post("/vacation-plan/{item_id}/remove")
def remove_item(item_id: str, body: RemoveIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    i, s, c = _item(db, user, item_id)
    s3.remove_item(db, user, i, body.version, body.reason)
    db.commit()
    return s3.schedule_out(db, user, s, True, {})


class ItemDecisionIn(BaseModel):
    version: Optional[int] = None
    approve: bool
    comment: str = Field("", max_length=2000)
    ext_no: str = Field("", max_length=64)
    ext_date: Optional[date] = None


@router.post("/vacation-plan/{item_id}/decision")
def item_decision(item_id: str, body: ItemDecisionIn, user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Согласующий (руководитель подразделения или ЗГД) решает по своей строке без доступа к делам «Персонала»."""
    i = db.get(HrVacationPlanItem, item_id)
    if i is None:
        raise HTTPException(404, "Строка графика не найдена")
    if not s3.is_item_approver(user, i):
        _item(db, user, item_id)   # не согласующий — только с доступом к делу
    s3.decide_item(db, user, i, body.version, body.approve, body.comment, body.ext_no, body.ext_date)
    s = db.get(HrVacationSchedule, i.schedule_id)
    audit(db, user.id, None, "hr_case", s.case_id, "plan_decision", after={"item_id": i.id, "approve": body.approve})
    db.commit()
    return {"ok": True, "version": i.version}


class DeviationIn(BaseModel):
    version: Optional[int] = None
    approve: bool
    comment: str = Field("", max_length=2000)


@router.post("/cases/{case_id}/deviation-decision")
def deviation_decision(case_id: str, body: DeviationIn, idempotency_key: Optional[str] = Header(None),
                       user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    """Отпуск вне утверждённого графика: решение руководителя подразделения (или ЗГД) в CRM."""
    c = db.get(HrCase, case_id)
    if c is None:
        raise HTTPException(404, "Дело не найдено")
    s3.decide_deviation(db, user, c, body.version, body.approve, body.comment, _idem(user, idempotency_key))
    audit(db, user.id, None, "hr_case", c.id, "deviation_decision", after={"approve": body.approve})
    db.commit()
    return {"ok": True, "version": c.version}


# ------------------------------------------------------------------ увольнения

class TerminationIn(BaseModel):
    event_id: str


@router.post("/terminations")
def create_termination(body: TerminationIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
                       db: Session = Depends(get_db)):
    c = s3.open_termination_case(db, user, body.event_id, idem_key=_idem(user, idempotency_key))
    audit(db, user.id, None, "hr_case", c.id, "create", after={"kind": "termination"})
    db.commit()
    return _out(db, user, c)


@router.get("/terminations/missing")
def terminations_missing(user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    return {"items": s3.missing_terminations(db, user)}


# ------------------------------------------------------------------ требования СФР

class SfrIn(BaseModel):
    employer_id: str
    kind: str = Field(pattern="^(docs|efs_fix|sick|other)$")
    req_no: str = Field(max_length=64)
    req_date: date
    channel: str = Field(pattern="^(tks|mail|personal)$")
    posted_on: Optional[date] = None
    received_on: Optional[date] = None
    subject: str = Field("", max_length=4000)
    items: list[str] = Field(default_factory=list, max_length=100)
    employee_id: Optional[str] = None
    owner_id: Optional[str] = None


@router.post("/sfr")
def create_sfr(body: SfrIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    c = s3.open_sfr_case(db, user, body.employer_id, body.kind, body.req_no, body.req_date, body.channel, body.posted_on, body.received_on,
                         body.subject, body.items, body.employee_id, body.owner_id, _idem(user, idempotency_key))
    audit(db, user.id, None, "hr_case", c.id, "create", after={"kind": "sfr_request", "sfr_kind": body.kind})
    db.commit()
    return _out(db, user, c)


class SfrItemIn(BaseModel):
    title: str = Field(max_length=255)


@router.post("/cases/{case_id}/sfr-items")
def add_sfr_item(case_id: str, body: SfrItemIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    c = hcs.visible_case(db, user, case_id)
    s3.add_sfr_item(db, user, c, body.title)
    db.commit()
    return _out(db, user, c)


class SfrItemUpd(BaseModel):
    version: Optional[int] = None
    state: str
    remark: str = Field("", max_length=2000)
    owner_id: Optional[str] = None
    file_id: Optional[str] = None


@router.patch("/sfr-items/{item_id}")
def update_sfr_item(item_id: str, body: SfrItemUpd, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    it = db.get(HrSfrItem, item_id)
    if it is None:
        raise HTTPException(404, "Позиция не найдена")
    from ..models import HrSfrRequest
    r = db.get(HrSfrRequest, it.request_id)
    c = hcs.visible_case(db, user, r.case_id)
    s3.update_sfr_item(db, user, it, body.version, body.state, body.remark, body.owner_id, body.file_id)
    db.commit()
    return _out(db, user, c)


class NoticeIn(BaseModel):
    version: Optional[int] = None
    notice_on: date
    extended_to: Optional[date] = None
    ref: str = Field("", max_length=64)
    comment: str = Field("", max_length=2000)


@router.post("/cases/{case_id}/sfr-notice")
def sfr_notice(case_id: str, body: NoticeIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    c = hcs.visible_case(db, user, case_id)
    s3.sfr_notice(db, user, c, body.version, body.notice_on, body.extended_to, body.ref, body.comment)
    audit(db, user.id, None, "hr_case", c.id, "sfr_notice", after={"extended": bool(body.extended_to)})
    db.commit()
    return _out(db, user, c)


@router.get("/vacation-plan")
def employee_plan(employee_id: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    """Плановые отпуска сотрудника по утверждённым графикам (для карточки сотрудника) — с контролем использования."""
    from ..core.clock import today
    sc = hcs.scope(db, user)
    out, names = [], {}
    rows = db.scalars(select(HrVacationPlanItem).join(HrVacationSchedule, HrVacationSchedule.id == HrVacationPlanItem.schedule_id)
                      .where(HrVacationPlanItem.employee_id == employee_id, HrVacationSchedule.status == "approved")
                      .order_by(HrVacationPlanItem.date_from)).all()
    for i in rows:
        s = db.get(HrVacationSchedule, i.schedule_id)
        if not hc.in_scope(sc, s.employer_id):
            continue
        out.append({**s3.item_out(db, i, names, today(), True), "schedule_id": s.id, "year": s.year, "version_no": s.version_no})
    return {"items": out}
