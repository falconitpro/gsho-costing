"""D-352: новые типы машин и смена типа после начала техпроработки — заявки, решение только ЗГД; отчёт по прежним сделкам."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import Role
from ..db import get_db
from ..models import Attachment, ClientRequest, ClientRequestItem, Deal, MachineSection, MachineType, MachineTypeRequest, Position, User
from ..services import machine_binding as mb
from .common import can_see_deal, get_deal_or_404, serialize

router = APIRouter(prefix="/api", tags=["machine-types"])


def gd_only(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.has(Role.GD):
        raise HTTPException(403, "Типы машин утверждает ЗГД")
    return user


def _out(db: Session, r: MachineTypeRequest, user: CurrentUser) -> dict:
    who = lambda i: (u.display_name if i and (u := db.get(User, i)) else "")   # noqa: E731
    deal = db.get(Deal, r.deal_id) if r.deal_id else None
    p = db.get(Position, r.position_id) if r.position_id else None
    sec = db.get(MachineSection, r.section_id) if r.section_id else None
    att = db.get(Attachment, r.attachment_id) if r.attachment_id else None
    return {**serialize(r), "requested_by_name": who(r.requested_by), "decided_by_name": who(r.decided_by), "deal_number": deal.number if deal else "",
            "position": (p.designation or p.model) if p else "", "client_type_text": p.client_type_text if p else "",
            "section_name": sec.name if sec else "", "attachment_name": att.file_name if att else "", "attachment_url": f"/api/files/{att.storage_path}" if att else "",
            "similar": [x for x in mb.similar(db, r.name) if x["id"] != r.type_id] if r.kind == "new" and r.status == "pending" and user.has(Role.GD) else [],
            "can_decide": user.has(Role.GD) and r.status == "pending", "can_edit": r.status == "returned" and (r.requested_by == user.id or user.has(Role.GD))}


@router.get("/machine-type-requests")
def list_requests(deal_id: str = "", status: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    q = select(MachineTypeRequest).order_by(MachineTypeRequest.created_at.desc()).limit(200)
    if deal_id:
        get_deal_or_404(db, deal_id, user)
        q = q.where(MachineTypeRequest.deal_id == deal_id)
    elif not user.has(Role.GD):
        q = q.where(MachineTypeRequest.requested_by == user.id)
    if status == "open":
        q = q.where(MachineTypeRequest.status.in_(mb.OPEN))
    elif status:
        q = q.where(MachineTypeRequest.status == status)
    return [_out(db, r, user) for r in db.scalars(q).all()]


@router.get("/machine-type-requests/similar")
def similar(name: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return mb.similar(db, name)


@router.get("/machine-type-requests/legacy-deals")
def legacy_deals(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Прежние сделки, где тип не совпадает с каталогом. Ничего не меняет."""
    rows = mb.legacy_report(db)
    return [r for r in rows if can_see_deal(user, db.get(Deal, r["deal_id"]))]


class RequestIn(BaseModel):
    name: str = Field(max_length=255)
    section_id: str
    name_zh: str = Field(default="", max_length=255)
    purpose: str = Field(default="", max_length=2000)
    justification: str = Field(default="", max_length=2000)
    deal_id: Optional[str] = None
    position_id: Optional[str] = None
    item_id: Optional[str] = None            # строка запроса клиента
    attachment_id: Optional[str] = None      # файл ТЗ сделки
    confirm_new: bool = False                # похожие типы просмотрены


@router.post("/machine-type-requests", status_code=201)
def create(body: RequestIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = pos = item = None
    if (body.position_id or body.item_id or body.attachment_id) and not body.deal_id:
        raise HTTPException(422, "Укажите сделку")
    if not (body.purpose.strip() and body.justification.strip()):
        raise HTTPException(422, "Укажите назначение и обоснование")
    if body.deal_id:
        deal = get_deal_or_404(db, body.deal_id, user)
        from .tech_params import _can_edit
        _can_edit(user, deal)
        pos = db.get(Position, body.position_id) if body.position_id else None
        if body.position_id and (pos is None or pos.deal_id != deal.id):
            raise HTTPException(404, "Позиция не найдена")
        item = db.get(ClientRequestItem, body.item_id) if body.item_id else None
        if body.item_id:
            req = db.get(ClientRequest, item.request_id) if item else None
            if req is None or req.deal_id != deal.id or req.status != "draft":
                raise HTTPException(404, "Строка запроса не найдена")
            pos = pos or (db.get(Position, item.position_id) if item.position_id else None)
        att = db.get(Attachment, body.attachment_id) if body.attachment_id else None
        if body.attachment_id and (att is None or att.deal_id != deal.id):
            raise HTTPException(404, "Файл сделки не найден")
    near = mb.similar(db, body.name)
    exact = next((x for x in near if x["name"].lower() == mb.clean(body.name).lower()), None)
    if near and not exact and not body.confirm_new:
        raise HTTPException(409, {"message": "В каталоге есть похожие типы", "similar": near})
    t, r = mb.propose(db, user, body.name, body.section_id, name_zh=body.name_zh, purpose=body.purpose, justification=body.justification,
                      deal=deal, position=pos, attachment_id=body.attachment_id)
    if item is not None:
        from ..services.client_request import FLAG_TYPE
        item.machine_type = t.name
        item.flags = [f for f in item.flags or [] if f != FLAG_TYPE]
    db.commit()
    return _out(db, r, user)


def _request(db: Session, rid: str) -> MachineTypeRequest:
    r = db.get(MachineTypeRequest, rid, with_for_update=True, populate_existing=True)
    if r is None:
        raise HTTPException(404, "Заявка не найдена")
    return r


class DecisionIn(BaseModel):
    name: str = ""
    name_zh: str = ""
    section_id: Optional[str] = None
    machine_type_id: str = ""
    comment: str = Field(default="", max_length=2000)


@router.post("/machine-type-requests/{rid}/{action}")
def act(rid: str, action: str, body: DecisionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(gd_only)):
    r = _request(db, rid)
    if action == "approve":
        mb.approve(db, r, user, body.name, body.section_id, body.name_zh, body.comment)
    elif action == "replace":
        mb.replace(db, r, user, body.machine_type_id, body.comment)
    elif action == "return":
        mb.send_back(db, r, user, body.comment)
    elif action == "reject":
        mb.reject(db, r, user, body.comment)
    else:
        raise HTTPException(404)
    db.commit()
    return _out(db, r, user)


class ResubmitIn(BaseModel):
    name: str = Field(default="", max_length=255)
    section_id: Optional[str] = None
    purpose: str = Field(default="", max_length=2000)
    justification: str = Field(default="", max_length=2000)


@router.put("/machine-type-requests/{rid}")
def resubmit(rid: str, body: ResubmitIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    r = _request(db, rid)
    if r.requested_by != user.id and not user.has(Role.GD):
        raise HTTPException(403, "Заявку дорабатывает её автор")
    mb.resubmit(db, r, body.name, body.section_id, body.purpose, body.justification)
    db.commit()
    return _out(db, r, user)


class TypeIn(BaseModel):
    machine_type_id: str
    reason: str = Field(default="", max_length=2000)


@router.post("/deals/{deal_id}/positions/{pos_id}/machine-type")
def change_type(deal_id: str, pos_id: str, body: TypeIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Выбрать или сменить тип позиции. После начала техпроработки — заявка ЗГД с основанием."""
    deal = get_deal_or_404(db, deal_id, user)
    if deal.archived_at:
        raise HTTPException(409, "Архивная сделка доступна только для просмотра")
    if not (user.manages(deal) or user.has(Role.CD, Role.GD)):
        raise HTTPException(403, "Тип машины меняет менеджер сделки, КД или ЗГД")
    p = db.get(Position, pos_id, with_for_update=True, populate_existing=True)
    if p is None or p.deal_id != deal.id:
        raise HTTPException(404, "Позиция не найдена")
    r = mb.change(db, p, mb.choose(db, None, body.machine_type_id), user, body.reason)
    db.commit()
    return {"position": serialize(p), "request": _out(db, r, user) if r else None}
