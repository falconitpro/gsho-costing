"""«Персонал», этап 5: кадровый учёт — отметки ЗУП, договоры и допсоглашения, трудовые книжки, ЕФС-1, штатное расписание,
приказы по организации (сервис — services/hr_stage5.py). Все списки фильтруются на сервере по работодателям пользователя."""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser
from ..core.clock import today
from ..core.roles import EDIT
from ..db import get_db
from ..models import HrContract
from ..services import hr_cases as hcs
from ..services import hr_core as hc
from ..services import hr_stage5 as s5
from .hr_cases import _idem, _out, _reader

router = APIRouter(prefix="/api/hr/ops", tags=["hr-ops"])


def _month(s: str) -> Optional[date]:
    if not s:
        return None
    try:
        y, m = s.split("-")[:2]
        return date(int(y), int(m), 1)
    except Exception:
        raise HTTPException(422, "Месяц — ГГГГ-ММ")


@router.get("/personnel/meta")
def meta(user: CurrentUser = Depends(_reader)):
    return {"book_forms": s5.BOOK_FORMS, "book_bases": s5.BOOK_BASES, "move_kinds": {k: v for k, v in s5.MOVE_KINDS.items() if k != "form"},
            "book_states": s5.BOOK_STATES, "efs_kinds": s5.EFS_KINDS, "efs_status": s5.EFS_STATUS, "efs_channels": s5.EFS_CHANNELS,
            "order_topics": s5.ORDER_TOPICS, "terms": s5.TERMS, "contract_status": s5.CONTRACT_STATUS}


# ------------------------------------------------------------------ события и ЗУП

class ZupIn(BaseModel):
    doc_no: str = Field("", max_length=64)
    posted_on: Optional[date] = None
    zup_effective_from: Optional[date] = None
    comment: str = Field("", max_length=2000)
    cancels_id: Optional[str] = None


@router.get("/personnel/events")
def events(employer_id: str, month: str = "", employee_id: str = "", user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    return s5.events_register(db, user, employer_id, _month(month), employee_id)


@router.post("/personnel/events/{event_id}/zup")
def zup(event_id: str, body: ZupIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
        db: Session = Depends(get_db)):
    m = s5.zup_mark(db, user, event_id, body.doc_no, body.posted_on, body.zup_effective_from, body.comment, body.cancels_id,
                    _idem(user, idempotency_key))
    db.commit()
    ev = db.get(s5.HrEmployeeEvent, m.event_id)
    return next(r for r in s5.events_register(db, user, ev.employer_id, employee_id=ev.employee_id) if r["id"] == ev.id)


# ------------------------------------------------------------------ договоры

class ExistingIn(BaseModel):
    employment_id: str
    number: str = Field(..., max_length=64)
    doc_date: date
    schedule: str = Field("", max_length=255)
    employer_signed_on: Optional[date] = None
    employee_signed_on: Optional[date] = None
    pay: Optional[dict] = None


class OpenIn(BaseModel):
    event_id: str


@router.get("/personnel/contracts")
def contracts(employer_id: str, employee_id: str = "", status: str = "", user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    return {"items": s5.contracts_register(db, user, employer_id, employee_id, status),
            "missing": s5.missing_contracts(db, user, employer_id) if not employee_id else []}


@router.post("/personnel/contracts/open")
def open_contract(body: OpenIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
                  db: Session = Depends(get_db)):
    """Открыть дело договора / допсоглашения по событию вручную (если событие вносил сотрудник без права на дела)."""
    hcs.need(user, "hr_cases", EDIT, "Дела ведут сотрудники с правом «Дела и процессы: правка»")
    ev = s5._event(db, user, body.event_id)
    if ev.id in s5._dead(db, ev.employment_id):
        raise HTTPException(409, "Событие отменено")
    c = s5.open_contract_case(db, user, ev, _idem(user, idempotency_key))
    if c is None:
        raise HTTPException(422, "Договор открывается по приёму, допсоглашение — по переводу или изменению ставки")
    db.commit()
    return _out(db, user, c)


@router.post("/personnel/contracts/existing")
def existing_contract(body: ExistingIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
                      db: Session = Depends(get_db)):
    k = s5.add_existing_contract(db, user, body.employment_id, body.number, body.doc_date, body.schedule, body.employer_signed_on,
                                 body.employee_signed_on, body.pay, _idem(user, idempotency_key))
    db.commit()
    return s5.contract_out(db, user, k, {})


@router.get("/personnel/contracts/{contract_id}/pay")
def contract_pay(contract_id: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    k = db.get(HrContract, contract_id)
    if k is None or not hc.in_scope(hcs.scope(db, user), k.employer_id):
        raise HTTPException(404, "Договор не найден")
    v = s5.contract_pay(db, user, k)
    db.commit()
    return {"pay": v}


# ------------------------------------------------------------------ трудовые книжки

class BookIn(BaseModel):
    employee_id: str
    employer_id: str
    form: str
    basis: str = "application"
    basis_ref: str = Field("", max_length=128)
    chosen_on: Optional[date] = None
    storage: str = Field("", max_length=255)
    responsible_id: Optional[str] = None


class BookPatch(BaseModel):
    version: Optional[int] = None
    form: Optional[str] = None
    basis_ref: Optional[str] = Field(None, max_length=128)
    chosen_on: Optional[date] = None
    storage: Optional[str] = Field(None, max_length=255)
    responsible_id: Optional[str] = None


class MoveIn(BaseModel):
    kind: str
    on: date
    ref: str = Field("", max_length=128)
    storage: str = Field("", max_length=255)
    comment: str = Field("", max_length=2000)


class EntryIn(BaseModel):
    event_id: Optional[str] = None
    entry_no: str = Field("", max_length=16)
    entry_on: date
    text: str = Field(..., max_length=2000)
    cancels_id: Optional[str] = None


@router.get("/personnel/books")
def books(employer_id: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    return s5.books_register(db, user, employer_id)


@router.post("/personnel/books")
def create_book(body: BookIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    b = s5.set_book(db, user, body.employee_id, body.employer_id, body.form, body.basis, body.basis_ref, body.chosen_on, body.storage,
                    body.responsible_id)
    db.commit()
    return s5.book_detail(db, user, b.id)


@router.get("/personnel/books/{book_id}")
def get_book(book_id: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    return s5.book_detail(db, user, book_id)


@router.patch("/personnel/books/{book_id}")
def patch_book(book_id: str, body: BookPatch, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    s5.patch_book(db, user, book_id, body.version, body.model_dump(exclude_unset=True, exclude={"version"}))
    db.commit()
    return s5.book_detail(db, user, book_id)


@router.post("/personnel/books/{book_id}/moves")
def book_move(book_id: str, body: MoveIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
              db: Session = Depends(get_db)):
    s5.add_move(db, user, book_id, body.kind, body.on, body.ref, body.storage, body.comment, _idem(user, idempotency_key))
    db.commit()
    return s5.book_detail(db, user, book_id)


@router.post("/personnel/books/{book_id}/entries")
def book_entry(book_id: str, body: EntryIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
               db: Session = Depends(get_db)):
    s5.add_entry(db, user, book_id, body.event_id, body.entry_no, body.entry_on, body.text, body.cancels_id, _idem(user, idempotency_key))
    db.commit()
    return s5.book_detail(db, user, book_id)


# ------------------------------------------------------------------ ЕФС-1

class EfsAct(BaseModel):
    version: Optional[int] = None
    on: Optional[date] = None
    receipt_no: str = Field("", max_length=64)
    channel: str = Field("", max_length=16)
    error: str = Field("", max_length=2000)
    comment: str = Field("", max_length=2000)


@router.get("/personnel/efs")
def efs(employer_id: str, status: str = "", month: str = "", user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    return s5.efs_register(db, user, employer_id, status, _month(month))


@router.post("/personnel/efs/{item_id}/{action}")
def efs_act(item_id: str, action: str, body: EfsAct, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    i = s5.efs_act(db, user, item_id, action, body.version, body.on, body.receipt_no, body.channel, body.error, body.comment)
    db.commit()
    return s5.efs_out(db, i, {})


# ------------------------------------------------------------------ штатное расписание

class StaffCheckIn(BaseModel):
    employer_id: str
    on: Optional[date] = None
    staff_slot_id: Optional[str] = None
    position_id: Optional[str] = None
    department_id: Optional[str] = None
    rate: Optional[float] = None
    employment_id: str = ""


@router.get("/personnel/staffing")
def staffing(employer_id: str, on: Optional[date] = None, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    return s5.staffing_report(db, user, employer_id, on or today())


@router.post("/personnel/staffing/check")
def staffing_check(body: StaffCheckIn, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    """Предупреждение перед приёмом или переводом: несоответствия штатному расписанию (не запрет)."""
    s5._employer_ok(db, user, body.employer_id)
    return {"warnings": s5.staffing_check(db, body.employer_id, body.on or today(), body.staff_slot_id, body.position_id,
                                          body.department_id, body.rate, body.employment_id)}


# ------------------------------------------------------------------ приказы по организации

class OrgOrderIn(BaseModel):
    employer_id: str
    topic: str
    subject: str = Field("", max_length=512)
    effective_on: Optional[date] = None


@router.get("/personnel/org-orders")
def org_orders(employer_id: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    return s5.org_orders(db, user, employer_id)


@router.post("/personnel/org-orders")
def org_order(body: OrgOrderIn, idempotency_key: Optional[str] = Header(None), user: CurrentUser = Depends(_reader),
              db: Session = Depends(get_db)):
    s5.org_order_draft(db, user, body.employer_id, body.topic, body.subject, body.effective_on, _idem(user, idempotency_key))
    db.commit()
    return s5.org_orders(db, user, body.employer_id)


# ------------------------------------------------------------------ карточка сотрудника

@router.get("/personnel/employee/{employee_id}")
def employee_block(employee_id: str, user: CurrentUser = Depends(_reader), db: Session = Depends(get_db)):
    return s5.employee_block(db, user, employee_id)
