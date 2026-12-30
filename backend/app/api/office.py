"""Канцелярия (D-128): входящие и исходящие письма, приказы, распоряжения, служебные записки и другие внутренние документы.

Роль «Делопроизводитель» (офис-менеджер) и ЗГД регистрируют и назначают исполнителей (право «Канцелярия» — правка);
КД, ФД, юрист — видят журналы; исполнитель видит свои документы. Приказы по личному составу — отдельное право.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, or_, select
from sqlalchemy.orm import Session

from ..core.files import safe_filename
from ..core.auth import CurrentUser, get_current_user
from ..core.roles import ROLE_TITLES, Role
from ..core.config import get_settings
from ..core.files import file_response
from ..db import get_db
from ..models import Client, ClientContact, Deal, LegalEntity, OfficeDoc, OfficeDocType, OfficeRoute, OfficeSigner, User
from ..services import letterhead, office as svc, office_clients
from ..services import office_facsimile as fax
from ..services.deal_service import notify
from ..services.office_letter import letter_addressee
from .common import get_deal_or_404
from ..services.office_ai import state as office_ai_state
from ..core.clock import today as msk_today

class OfficeRouteHandler(APIRoute):
    """Ошибки полей Канцелярии в том же формате, что и прикладные проверки."""
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                error = exc.errors()[0]
                key = str(error["loc"][-1]) if error["loc"] else "body"
                field = {"entity_id": "юридическое лицо", "kind": "вид документа", "subject": "тема",
                         "signer_id": "подписант", "on": "дата", "signed_on": "дата подписания",
                         "ref_number": "номер письма", "ref_date": "дата письма", "file": "файл",
                         "full_name": "ФИО", "action": "действие", "body": "данные документа",
                         "executor_id": "исполнитель", "letter_executor_id": "исполнитель письма",
                         "to_position": "должность адресата", "to_name": "ФИО адресата", "address": "адрес", "contact": "контакт",
                         "counterparty": "контрагент", "channel": "канал", "text": "текст"}.get(key, key)
                reason = "Не заполнено обязательное поле" if error["type"] == "missing" else "Некорректное значение поля"
                raise HTTPException(422, f"{reason}: {field}") from exc

        return handle


router = APIRouter(prefix="/api/office", tags=["office"], route_class=OfficeRouteHandler)
from . import work_docs
from ..services import memo_route, work_revisions
router.include_router(work_docs.router)


def _files_dir(did: str) -> str:
    d = os.path.join(get_settings().storage_local_root, "_office", did)
    os.makedirs(d, exist_ok=True)
    return d


def _viewers(db: Session, ids: list[str]) -> list[str]:
    ids = list(dict.fromkeys(i for i in ids or [] if i))
    if ids and len(db.scalars(select(User.id).where(User.id.in_(ids))).all()) != len(ids):
        raise HTTPException(422, "Сотрудник для просмотра не найден")
    return ids


def _need_any(user: CurrentUser) -> None:
    if not (user.can("office") or user.can("office_hr")):
        # исполнитель документа видит его по ссылке (/api/office/docs/{id}), журналы — нет
        raise HTTPException(403, "Канцелярия доступна делопроизводителю, ЗГД, КД, ФД и юристу; исполнитель видит свои документы в «Что сделать»")


def _get(db: Session, did: str, user: CurrentUser, *, lock: bool = False) -> OfficeDoc:
    d = db.get(OfficeDoc, did, with_for_update=lock)
    if d is None or not svc.can_see(user, d):
        raise HTTPException(404, "Документ не найден")
    return d


class DocIn(BaseModel):
    entity_id: str
    kind: str
    viewer_ids: list[str] = Field(default_factory=list, max_length=100)   # D-209: кто ещё видит
    category: str = ""
    subject: str = Field("", max_length=512)
    summary: str = ""
    body: str = ""
    letter_type: str = ""
    channel: str = ""
    counterparty: str = Field("", max_length=255)
    contact: str = Field("", max_length=255)
    sender_number: str = Field("", max_length=64)
    sender_date: Optional[date] = None
    received_on: Optional[date] = None      # входящее: дата поступления = дата регистрации
    due_on: Optional[date] = None
    executor_id: Optional[str] = None
    co_executor_ids: list[str] = Field(default_factory=list)
    deal_ids: list[str] = Field(default_factory=list)
    deal_section: str = ""
    contract_id: Optional[str] = None
    claim_id: Optional[str] = None
    reply_to_id: Optional[str] = None
    client_id: Optional[str] = None          # D-336: пусто — по ИНН / названию из письма
    client_inn: str = Field("", max_length=12)   # ИНН отправителя из разбора письма ИИ
    allow_extra_reply: bool = False
    signer_id: Optional[str] = None
    ref_number: str = Field("", max_length=64)
    to_position: str = Field("", max_length=255)     # D-337: «кому» — должность в дательном падеже
    to_name: str = Field("", max_length=255)         # D-337: «кому» — «Петрову С.В.»
    letter_executor_id: Optional[str] = None         # D-337: исполнитель внизу письма (необязательно)
    ref_date: Optional[date] = None
    effective_on: Optional[date] = None
    note: str = ""
    urgent: bool = False
    confidential: bool = False
    needs_reply: Optional[bool] = None      # по умолчанию: запрос, претензия, рекламация, госорган — да; уведомление, прочее — нет
    pages: Optional[int] = Field(None, ge=0, le=10000)
    attachments_count: Optional[int] = Field(None, ge=0, le=10000)
    address: str = Field("", max_length=512)
    tracking: str = Field("", max_length=128)      # реквизит источника: e-mail отправителя, трек, № в ЭДО, кто передал


class DocPatch(BaseModel):
    signer_id: Optional[str] = None
    ref_number: Optional[str] = Field(None, max_length=64)
    to_position: Optional[str] = Field(None, max_length=255)
    to_name: Optional[str] = Field(None, max_length=255)
    letter_executor_id: Optional[str] = None
    ref_date: Optional[date] = None
    viewer_ids: Optional[list[str]] = None   # D-209: кто ещё видит
    subject: Optional[str] = Field(None, max_length=512)
    summary: Optional[str] = None
    body: Optional[str] = None
    letter_type: Optional[str] = None
    channel: Optional[str] = None
    counterparty: Optional[str] = Field(None, max_length=255)
    contact: Optional[str] = Field(None, max_length=255)
    sender_number: Optional[str] = None
    sender_date: Optional[date] = None
    deal_ids: Optional[list[str]] = None
    deal_section: Optional[str] = None
    contract_id: Optional[str] = None
    claim_id: Optional[str] = None
    client_id: Optional[str] = None          # D-336: null — снять привязку
    effective_on: Optional[date] = None
    note: Optional[str] = None
    urgent: Optional[bool] = None
    confidential: Optional[bool] = None
    needs_reply: Optional[bool] = None
    pages: Optional[int] = Field(None, ge=0, le=10000)
    attachments_count: Optional[int] = Field(None, ge=0, le=10000)
    address: Optional[str] = Field(None, max_length=512)
    tracking: Optional[str] = Field(None, max_length=128)
    delivered_on: Optional[date] = None
    due_on: Optional[date] = None


class CommentIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)


class AssignIn(BaseModel):
    executor_id: str
    co_executor_ids: list[str] = Field(default_factory=list)
    due_on: Optional[date] = None
    note: str = ""


class RegisterIn(BaseModel):
    on: Optional[date] = None


class SignIn(BaseModel):
    signer_id: Optional[str] = None
    method: str = "manual"
    signed_on: Optional[date] = None
    confirm: bool = False      # D-338: факсимиле на претензии или письме госоргану — после подтверждения
    bypass: bool = False       # D-340: ЗГД подписывает без (завершения) согласования
    bypass_reason: str = Field("", max_length=500)


class ActionIn(BaseModel):
    action: str                       # take | close | cancel | sent | delivered | in_force
    note: str = ""
    on: Optional[date] = None
    channel: str = ""


class SignerIn(BaseModel):
    entity_id: str
    full_name: str = Field(..., min_length=2, max_length=255)
    position: str = ""
    basis: str = ""
    poa_id: Optional[str] = None
    user_id: Optional[str] = None
    valid_from: Optional[date] = None
    valid_to: Optional[date] = None
    methods: list[str] = Field(default_factory=lambda: ["manual"])
    is_active: bool = True


def _letter_executor(db: Session, body) -> None:
    """D-337: исполнитель внизу письма — только у исходящего и только существующий пользователь."""
    uid = getattr(body, "letter_executor_id", None)
    if uid:
        if getattr(body, "kind", "out") != "out":
            raise HTTPException(422, "Исполнитель указывается только в исходящем письме")
        if db.get(User, uid) is None:
            raise HTTPException(422, "Исполнитель письма не найден")


def _check_refs(db: Session, body) -> None:
    for did in getattr(body, "deal_ids", None) or []:
        if db.get(Deal, did) is None:
            raise HTTPException(422, "Сделка не найдена")
    if getattr(body, "deal_section", None) and body.deal_section not in ("", "sale", "logistics", "service", "pricing", "legal", "execution", "finance"):
        raise HTTPException(422, "Неизвестный раздел сделки")
    if getattr(body, "letter_type", None) and body.letter_type not in svc.LETTER_TYPES:
        raise HTTPException(422, "Неизвестный вид письма")
    if getattr(body, "channel", None) and body.channel not in svc.CHANNELS:
        raise HTTPException(422, "Неизвестный способ поступления / отправки")
    from ..models import Contract, ContractClaim
    if getattr(body, "claim_id", None):
        cl = db.get(ContractClaim, body.claim_id)
        if cl is None:
            raise HTTPException(422, "Претензия не найдена")
        if not getattr(body, "contract_id", None):
            body.contract_id = cl.contract_id          # D-136: претензия → её договор
    if getattr(body, "contract_id", None):
        c = db.get(Contract, body.contract_id)
        if c is None:
            raise HTTPException(422, "Договор не найден")
        if hasattr(body, "deal_ids") and not (body.deal_ids or []) and (c.deal_id or c.deal_ids):
            body.deal_ids = [x for x in [c.deal_id, *(c.deal_ids or [])] if x][:1]   # договор → его сделка, если сделка не выбрана


def _assign_task(db: Session, doc: OfficeDoc, user: CurrentUser) -> None:
    """Исполнитель получает уведомление; документ стоит у него в «Что сделать» до исполнения (рабочее место читает office_docs)."""
    if not doc.executor_id:
        return
    deal_id = (doc.deal_ids or [None])[0]
    due = f", срок {doc.due_on:%d.%m.%Y}" if doc.due_on else ""
    notify(db, db.get(Deal, deal_id) if deal_id else None, doc.executor_id, "office_assigned", None,
           f"Канцелярия: вам назначено {doc.number or svc.KINDS[doc.kind].lower()} «{doc.subject}»{due}")


def _close_tasks(db: Session, doc: OfficeDoc) -> None:
    """Закрытый документ уходит из «Что сделать» сам (список строится по статусу); уведомления о назначении становятся прочитанными."""
    from ..models import NotificationLog
    from sqlalchemy import update
    if doc.executor_id:
        db.execute(update(NotificationLog).where(NotificationLog.user_id == doc.executor_id, NotificationLog.event == "office_assigned",
                                                 NotificationLog.read_at.is_(None), NotificationLog.text.contains(doc.subject[:60]))
                   .values(read_at=datetime.now(timezone.utc)))


@router.get("/meta")
def meta(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    ents = db.scalars(select(LegalEntity).where(LegalEntity.is_active.is_(True)).order_by(LegalEntity.code)).all()
    signers = db.scalars(select(OfficeSigner).order_by(OfficeSigner.full_name)).all()
    users = db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)).all()
    kinds = dict(svc.KINDS)
    return {
        "entities": [{"id": e.id, "code": e.code, "name": e.name, "prefix": svc.prefix_of(e)} for e in ents],
        "kinds": kinds, "order_categories": svc.ORDER_CATEGORIES, "internal_categories": svc.INTERNAL_CATEGORIES,
        "letter_types": svc.LETTER_TYPES, "channels": svc.CHANNELS, "channel_detail": svc.CHANNEL_DETAIL, "statuses": svc.STATUSES, "sign_methods": svc.SIGN_METHODS,
        "due_days": svc.DUE_DAYS,
        "signers": [{"id": s.id, "entity_id": s.entity_id, "full_name": s.full_name, "position": s.position, "basis": s.basis,
                     "valid_from": s.valid_from.isoformat() if s.valid_from else None, "valid_to": s.valid_to.isoformat() if s.valid_to else None,
                     "methods": s.methods or [], "is_active": s.is_active, "valid_today": svc.signer_ok(s, msk_today()),
                     "user_id": s.user_id, "has_facsimile": bool(s.facsimile),
                     "facsimile_at": (s.facsimile or {}).get("at"),
                     "can_facsimile": bool(s.facsimile) and "facsimile" in (s.methods or []) and (user.can("office_signers", 2) or user.id == s.user_id)}
                    for s in signers],
        "users": [{"id": u.id, "name": u.display_name} for u in users],
        "ai": office_ai_state(),
        "routes": [_route_view(r) for r in db.scalars(select(OfficeRoute).order_by(OfficeRoute.name)).all()],
        "roles": {r.value: t for r, t in ROLE_TITLES.items()},
        "can_edit": user.can("office", 2), "can_hr": user.can("office_hr"), "can_signers": user.can("office_signers", 2),
        "can_bypass": user.has(Role.GD),   # D-340: подпись без согласования — только ЗГД
    }


@router.get("/docs")
def list_docs(kind: Optional[str] = None, entity_id: Optional[str] = None, status: Optional[str] = None, q: Optional[str] = None,
              overdue: bool = False, mine: bool = False, deal_id: Optional[str] = None, year: Optional[int] = None,
              db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if not mine:
        _need_any(user)
    stmt = select(OfficeDoc)
    if kind:
        stmt = stmt.where(OfficeDoc.kind.in_(kind.split(",")))
    if entity_id:
        stmt = stmt.where(OfficeDoc.entity_id == entity_id)
    if status:
        stmt = stmt.where(OfficeDoc.status.in_(status.split(",")))
    if year:
        stmt = stmt.where(OfficeDoc.year == year)
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(OfficeDoc.number.ilike(like), OfficeDoc.subject.ilike(like), OfficeDoc.counterparty.ilike(like),
                              OfficeDoc.summary.ilike(like), OfficeDoc.sender_number.ilike(like), OfficeDoc.body.ilike(like),   # D-138: текст письма
                              OfficeDoc.tracking.ilike(like), OfficeDoc.note.ilike(like), cast(OfficeDoc.files, String).ilike(like)))   # реквизит, отметка, имена вложений
    rows = db.scalars(stmt.order_by(OfficeDoc.created_at.desc()).limit(500)).all()
    rows = [d for d in rows if svc.can_see(user, d)]
    if mine:
        rows = [d for d in rows if user.id in (d.executor_id, d.created_by, d.reviewer_id) or user.id in (d.co_executor_ids or []) or svc.in_route(d, user)]
    if deal_id:
        rows = [d for d in rows if deal_id in (d.deal_ids or [])]
    if overdue:
        today = msk_today()
        rows = [d for d in rows if d.due_on and d.due_on < today and svc.is_open(d)]
    uids = {uid for d in rows for uid in (d.executor_id, d.reviewer_id) if uid}
    uids.update(uid for d in rows for step in (d.approval or {}).get("steps", [])
                for uid in (step.get("user_id"), step.get("by")) if uid)
    users = {u.id: u for u in db.scalars(select(User).where(User.id.in_(uids))).all()} if uids else {}
    signers = {s.id: s for s in db.scalars(select(OfficeSigner).where(OfficeSigner.id.in_({d.signer_id for d in rows if d.signer_id})))}
    entities = {e.id: e for e in db.scalars(select(LegalEntity).where(LegalEntity.id.in_({d.entity_id for d in rows})))}
    # По обе стороны связи могут быть документы за пределами отфильтрованного журнала.
    incoming = {d.id for d in rows if d.kind == "in"}
    parents = {d.reply_to_id for d in rows if d.kind == "out" and d.reply_to_id}
    parent_numbers, replies = {}, {}
    if incoming or parents:
        linked = select(OfficeDoc).where(or_(OfficeDoc.id.in_(parents), OfficeDoc.reply_to_id.in_(incoming))).order_by(OfficeDoc.created_at)
        for related in db.scalars(linked):
            if not svc.can_see(user, related):
                continue
            if related.kind == "in":
                parent_numbers[related.id] = related.number
            elif related.kind == "out" and related.status != "cancelled":
                replies.setdefault(related.reply_to_id, []).append(related.number or "черновик")
    items = [{**svc.serialize(db, d, user, users, signers=signers, entities=entities),
              "reply_to_number": parent_numbers.get(d.reply_to_id), "reply_numbers": replies.get(d.id, [])} for d in rows]
    today = msk_today()
    return {"items": items, "counts": {
        "in_open": sum(1 for d in rows if d.kind == "in" and d.status in svc.OPEN),
        "overdue": sum(1 for d in rows if d.due_on and d.due_on < today and svc.is_open(d)),
        "drafts": sum(1 for d in rows if d.status == "draft"),
    }}


def _signer(db: Session, sid: Optional[str], entity_id: str, on: date, when: str) -> OfficeSigner:
    if not sid:
        raise HTTPException(422, "Выберите подписанта")
    s = db.get(OfficeSigner, sid)
    if not s or s.entity_id != entity_id:
        raise HTTPException(422, "Подписант не найден у этого юр. лица")
    if not svc.signer_ok(s, on):
        raise HTTPException(422, f"Полномочия подписанта не действуют на {when}")
    return s


def _reply_context(db: Session, parent: OfficeDoc, user: CurrentUser) -> list[OfficeDoc]:
    if parent.kind != "in":
        raise HTTPException(422, "Ответ готовится только на входящее письмо")
    if not (svc.is_editor(user, parent) or user.id == parent.executor_id or user.id in (parent.co_executor_ids or [])):
        raise HTTPException(403, "Подготовить ответ может исполнитель входящего, делопроизводитель или ЗГД")
    if parent.status == "cancelled":
        raise HTTPException(422, "Входящее отменено")
    return list(db.scalars(select(OfficeDoc).where(OfficeDoc.reply_to_id == parent.id, OfficeDoc.kind == "out",
                                                   OfficeDoc.status != "cancelled").order_by(OfficeDoc.created_at)))


def _reply_warning(replies: list[OfficeDoc], user: CurrentUser) -> str:
    seen = [r for r in replies if svc.can_see(user, r)]
    numbers = [r.number for r in seen if r.number]
    parts = []
    if numbers:
        parts.append(("ответ " if len(numbers) == 1 else "ответы ") + ", ".join(numbers))
    projects = sum(1 for r in seen if not r.number)
    if projects:
        parts.append("проект ответа" if projects == 1 else f"проекты ответа ({projects})")
    return "У входящего уже есть " + (" и ".join(parts) if parts else "ответ")


class AddresseeIn(BaseModel):
    contact: str = Field("", max_length=255)


@router.post("/addressee")
def addressee(body: AddresseeIn, user: CurrentUser = Depends(get_current_user)):
    """D-337: подсказка «кому» по контакту — должность и ФИО в дательном падеже; человек проверяет и правит в форме."""
    to_position, to_name = letter_addressee(body.contact)
    return {"to_position": to_position, "to_name": to_name}


@router.get("/docs/{did}/reply-draft")
def reply_draft(did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    parent = _get(db, did, user)
    replies = _reply_context(db, parent, user)
    warnings = [_reply_warning(replies, user)] if replies else []
    if parent.status == "closed":
        warnings.append("Входящее закрыто" + (f" {parent.closed_on:%d.%m.%Y}" if parent.closed_on else ""))
    number, dt = svc.reply_reference(parent)
    line = f"На № {number}" + (f" от {dt:%d.%m.%Y}" if dt else "") if number else ""
    today = msk_today()
    signers = [{"id": s.id, "full_name": s.full_name, "position": s.position, "valid_today": svc.signer_ok(s, today)}
               for s in db.scalars(select(OfficeSigner).where(OfficeSigner.entity_id == parent.entity_id).order_by(OfficeSigner.full_name))]
    valid = [s["id"] for s in signers if s["valid_today"]]
    to_position, to_name = letter_addressee(parent.contact)
    return {"entity_id": parent.entity_id, "counterparty": parent.counterparty, "contact": parent.contact,
            "to_position": to_position, "to_name": to_name,
            "address": parent.address, "subject": re.sub(r"^(?:(?:ответ\s+на\b\s*:?|re:)\s*)+", "", parent.subject.strip(), flags=re.I),
            "ref_number": parent.sender_number.strip(), "ref_date": parent.sender_date, "ref_line": line,
            "deal_ids": parent.deal_ids, "confidential": parent.confidential,
            "signer_id": valid[0] if len(valid) == 1 else None, "signers": signers,
            "existing_replies": [{"id": r.id, "number": r.number, "status": r.status, "subject": r.subject}
                                 for r in replies if svc.can_see(user, r)],
            "parent_closed": parent.status == "closed", "warnings": warnings}


def _incoming_text(db: Session, parent: OfficeDoc, user: CurrentUser) -> tuple[str, int]:
    """Текст входящего для ИИ: текст карточки и файлы, иначе — распознавание скана (D-230). Возвращает текст и число страниц скана."""
    from ..services import ai_gateway as gw
    from ..services import office_ai as oa
    text = "\n\n".join(x for x in (parent.body, oa.file_text(parent, _files_dir(parent.id))) if x).strip()
    if len(text) >= 40:
        return text, 0
    imgs = oa.scan_images(_files_dir(parent.id))
    if not imgs:
        raise HTTPException(409, "У входящего нет текста и скана — ИИ нечего прочитать")
    text = oa.ocr(gw.llm_for(db, user.id, "office_ocr"), imgs)
    if len(text.strip()) < 40:
        raise HTTPException(409, "Скан входящего не распознан — ИИ нечего прочитать")
    return text, len(imgs)


class ReplyTextIn(BaseModel):
    hint: str = Field("", max_length=2000)            # что ответить — указание исполнителя
    counterparty: str = Field("", max_length=255)
    contact: str = Field("", max_length=255)
    subject: str = Field("", max_length=500)


@router.post("/docs/{did}/reply-ai/text")
def reply_ai_text(did: str, body: ReplyTextIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-335: черновик текста ответа на входящее по его содержанию и указанию исполнителя. Ничего не сохраняет."""
    import time
    from ..adapters.llm import LLMNotConfigured, LLMProviderError
    from ..services import ai_gateway as gw
    from ..services import office_ai as oa
    parent = _get(db, did, user)
    _reply_context(db, parent, user)
    if not oa.state()["enabled"]:
        raise HTTPException(409, "ИИ для писем не подключён")
    oa._guard(db, parent, user.id)
    started, llm = time.monotonic(), None
    try:
        text, _ = _incoming_text(db, parent, user)
        out, warn, holes, llm = oa.draft_reply(text, counterparty=body.counterparty or parent.counterparty, contact=body.contact or parent.contact,
                                               subject=body.subject or parent.subject, hint=body.hint, facts=oa.deal_facts(db, parent.deal_ids),
                                               llm=gw.llm_for(db, user.id, "office_draft"))
    except gw.AiBlocked as e:
        raise HTTPException(409, str(e))
    except (LLMProviderError, LLMNotConfigured, ValueError) as e:
        oa.log_call(db, user.id, parent, "draft", llm, started, False, type(e).__name__)
        db.commit()
        raise HTTPException(502, f"ИИ не ответил: {str(e)[:300]}")
    oa.log_call(db, user.id, parent, "draft", llm, started, True)
    db.commit()
    return {"body": out, "warnings": warn, "placeholders": holes, "model": getattr(llm, "model", ""),
            "note": "Черновик ИИ — проверьте факты и заполните поля в квадратных скобках"}


@router.post("/docs/{did}/reply-ai")
def reply_ai(did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-334: «Заполнить по письму» — ИИ читает входящее (текст, файл или скан) и предлагает адресата ответа, контакт, адрес,
    «На № … от …»; организацию сверяет со справочником клиентов. Ничего не сохраняет: поля формы применяет человек."""
    import time
    from ..adapters.llm import LLMNotConfigured, LLMProviderError
    from ..services import ai_gateway as gw
    from ..services import office_ai as oa
    parent = _get(db, did, user)
    _reply_context(db, parent, user)
    if not oa.state()["enabled"]:
        raise HTTPException(409, "ИИ для писем не подключён")
    oa._guard(db, parent, user.id)
    started, llm, pages = time.monotonic(), None, 0
    try:
        text, pages = _incoming_text(db, parent, user)
        res, llm = oa.analyze(text[:oa.MAX_CHARS], {"counterparty": parent.counterparty, "subject": parent.subject,
                                                    "reg_date": str(parent.reg_date or "")}, llm=gw.llm_for(db, user.id, "office_analyze"))
    except gw.AiBlocked as e:
        raise HTTPException(409, str(e))
    except (LLMProviderError, LLMNotConfigured, ValueError) as e:
        oa.log_call(db, user.id, parent, "reply_fill", llm, started, False, type(e).__name__)
        db.commit()
        raise HTTPException(502, f"ИИ не ответил: {str(e)[:300]}")
    oa.log_call(db, user.id, parent, "reply_fill", llm, started, True)
    db.commit()
    return {**oa.reply_suggestions(db, parent, res.get("card") or {}), "recognized_pages": pages,
            "model": getattr(llm, "model", ""), "note": "Предложение ИИ — проверьте с письмом перед сохранением"}


@router.post("/docs", status_code=201)
def create_doc(body: DocIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if body.kind not in svc.KINDS:
        raise HTTPException(422, "Неизвестный вид документа")
    if db.get(LegalEntity, body.entity_id) is None:
        raise HTTPException(422, "Юр. лицо не найдено")
    if body.kind == "order" and body.category not in svc.ORDER_CATEGORIES:
        raise HTTPException(422, "Укажите вид приказа: по основной деятельности, по личному составу или по АХВ")
    # Сериализуем проверку дублей и создание ответа на одном входящем.
    parent = db.get(OfficeDoc, body.reply_to_id, with_for_update=True) if body.reply_to_id else None
    if body.reply_to_id and (parent is None or not svc.can_see(user, parent)):
        raise HTTPException(422, "Документ, на который отвечаете, не найден")
    if parent:
        if body.kind != "out":
            raise HTTPException(422, "Ответом может быть только исходящее письмо")
        replies = _reply_context(db, parent, user)
        if body.entity_id != parent.entity_id:
            raise HTTPException(422, "Ответ готовится от того же юр. лица, которое получило входящее")
        if not body.allow_extra_reply:
            if replies:
                raise HTTPException(409, _reply_warning(replies, user) + " — подтвердите подготовку ещё одного ответа")
            if parent.status == "closed":
                raise HTTPException(409, "Входящее уже закрыто — подтвердите подготовку ответа")
        if "contact" not in body.model_fields_set:
            body.contact = parent.contact
        if "confidential" not in body.model_fields_set:
            body.confidential = parent.confidential
        if not body.ref_number.strip():
            body.ref_number, body.ref_date = svc.reply_reference(parent)
        elif "ref_date" not in body.model_fields_set and body.ref_number.strip() == parent.sender_number.strip():
            body.ref_date = parent.sender_date
    hr = body.kind == "order" and body.category == "hr"
    may = user.can("office_hr", 2) if hr else user.can("office", 2)
    if not may and not parent:
        raise HTTPException(403, "Регистрирует делопроизводитель или ЗГД; исполнитель входящего может подготовить ответ")
    if body.signer_id:
        if body.kind == "in":
            raise HTTPException(422, "Входящее не подписывается")
        _signer(db, body.signer_id, body.entity_id, msk_today(), "сегодня")
    _check_refs(db, body)
    _letter_executor(db, body)
    if not body.subject.strip():
        raise HTTPException(422, "Укажите тему (заголовок) документа")
    if body.kind == "in" and not body.channel:
        raise HTTPException(422, "Укажите источник поступления письма (электронная почта, ЭДО, почта, курьер, нарочно…)")
    if body.kind == "in" and body.letter_type == "gov" and not body.due_on:
        raise HTTPException(422, "Для запроса госоргана укажите срок ответа из письма")
    doc = OfficeDoc(entity_id=body.entity_id, kind=body.kind, category=body.category, subject=body.subject.strip(), summary=body.summary,
                    signer_id=body.signer_id or None, ref_number=body.ref_number.strip(), ref_date=body.ref_date,
                    to_position=" ".join(body.to_position.split()), to_name=" ".join(body.to_name.split()),
                    letter_executor_id=body.letter_executor_id or None,
                    body=body.body, letter_type=body.letter_type, channel=body.channel, counterparty=body.counterparty or (parent.counterparty if parent else ""),
                    contact=body.contact, sender_number=body.sender_number, sender_date=body.sender_date, deal_ids=list(dict.fromkeys(body.deal_ids or (parent.deal_ids if parent else []))),
                    deal_section=body.deal_section or (parent.deal_section if parent else ""), contract_id=body.contract_id or (parent.contract_id if parent else None),
                    claim_id=body.claim_id or (parent.claim_id if parent else None), reply_to_id=body.reply_to_id, effective_on=body.effective_on,
                    note=body.note, urgent=body.urgent, confidential=body.confidential, pages=body.pages, attachments_count=body.attachments_count,
                    address=body.address or (parent.address if parent else ""), tracking=body.tracking.strip(),
                    needs_reply=body.needs_reply if body.needs_reply is not None else (body.letter_type in ("request", "claim", "complaint", "gov", "")),
                    status="draft", created_by=user.id, files=[], history=[], comments=[], viewer_ids=_viewers(db, body.viewer_ids))
    if body.client_id:
        if db.get(Client, body.client_id) is None:
            raise HTTPException(422, "Клиент не найден")
        doc.client_id = body.client_id
    db.add(doc)
    db.flush()
    svc.hist(doc, user.id, "created")
    if body.kind == "in":   # входящее регистрируется сразу: номер, дата поступления, срок ответа
        svc.allocate_number(db, doc, body.received_on or msk_today())
        doc.status = "registered"
        doc.due_on = (body.due_on or svc.default_due(body.letter_type, doc.reg_date)) if doc.needs_reply else None
        svc.hist(doc, user.id, "registered", doc.number)
        if body.executor_id:   # исполнитель получит письмо, когда будет приложен скан (D-129)
            if db.get(User, body.executor_id) is None:
                raise HTTPException(422, "Исполнитель не найден")
            doc.executor_id, doc.co_executor_ids = body.executor_id, body.co_executor_ids
        svc.post_to_deals(db, doc, user.id)
    office_clients.sync(db, doc, user.id, body.client_inn.strip())
    db.commit()
    return svc.serialize(db, doc, user, full=True)


@router.get("/clients/{client_id}/docs")
def client_docs(client_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-336: переписка клиента для его карточки — только письма, которые пользователь видит в канцелярии."""
    if db.get(Client, client_id) is None:
        raise HTTPException(404, "Клиент не найден")
    rows = [d for d in db.scalars(select(OfficeDoc).where(OfficeDoc.client_id == client_id, OfficeDoc.kind.in_(("in", "out")))
                                  .order_by(OfficeDoc.created_at.desc()).limit(300)) if svc.can_see(user, d)]
    numbers = {d.id: d.number for d in rows}
    contacts = {c.id: c.full_name for c in db.scalars(select(ClientContact).where(ClientContact.id.in_({d.contact_id for d in rows if d.contact_id})))}
    return {"items": [{"id": d.id, "kind": d.kind, "number": d.number, "reg_date": d.reg_date.isoformat() if d.reg_date else None,
                       "status": d.status, "status_title": svc.STATUSES.get(d.status, d.status), "subject": d.subject,
                       "sender_number": d.sender_number, "sender_date": d.sender_date.isoformat() if d.sender_date else None,
                       "contact": contacts.get(d.contact_id or "", d.contact), "reply_to_id": d.reply_to_id,
                       "reply_to_number": numbers.get(d.reply_to_id or "", ""),
                       "due_on": d.due_on.isoformat() if d.due_on else None, "overdue": bool(d.due_on and d.due_on < msk_today() and svc.is_open(d))}
                      for d in rows]}


@router.get("/docs/{did}")
def get_doc(did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return svc.serialize(db, _get(db, did, user), user, full=True)


@router.patch("/docs/{did}")
def patch_doc(did: str, body: DocPatch, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    doc = _get(db, did, user, lock=True)
    if not (svc.is_editor(user, doc) or (doc.created_by == user.id and doc.status == "draft")):
        if doc.created_by == user.id and doc.status in ("approval", "approved"):
            raise HTTPException(409, "Документ на согласовании — чтобы сменить подписанта, отзовите его" if "signer_id" in body.model_fields_set
                                else "Документ на согласовании (или согласован) — чтобы изменить текст, отзовите его с согласования")
        raise HTTPException(403, "Править может делопроизводитель, ЗГД или автор черновика")
    fields = body.model_fields_set
    if doc.doc_type_id and (doc.status != "draft" or fields - {"signer_id", "note"}):
        raise HTTPException(409, "Изменяйте реквизиты через форму внутреннего документа в черновике")
    if doc.status == "superseded" and fields - {"note"}:
        raise HTTPException(409, "Документ заменён новой версией и не меняется — можно только примечание")
    if "signer_id" in fields:
        if doc.kind == "in":
            raise HTTPException(422, "Входящее не подписывается")
        if doc.status in ("approval", "approved"):
            raise HTTPException(409, "Документ на согласовании — чтобы сменить подписанта, отзовите его")
        if doc.status != "draft" and not (doc.kind == "out" and doc.status == "registered"):
            raise HTTPException(409, "Нельзя изменить подписанта после подписания или отмены")
        if body.signer_id:
            _signer(db, body.signer_id, doc.entity_id, msk_today(), "сегодня")
        elif doc.status != "draft":
            raise HTTPException(409, "Снять подписанта можно только в черновике")
        else:
            body.signer_id = None
    if doc.kind == "out" and fields & {"subject", "body", "counterparty", "contact", "address", "ref_number", "ref_date",
                                       "to_position", "to_name", "letter_executor_id"}:
        if doc.status != "draft":
            raise HTTPException(409, "Текст, адресата и реквизиты можно изменить только в черновике")
        if "subject" in fields and not (body.subject or "").strip():
            raise HTTPException(422, "Укажите тему документа")
    if doc.status in ("signed", "sent", "in_force") and any(v is not None for k, v in body.model_dump().items() if k in ("subject", "body")):
        raise HTTPException(409, "Подписанный документ не меняется — подготовьте новый")
    if doc.status in ("approval", "approved") and any(v is not None for k, v in body.model_dump().items() if k in ("subject", "body", "summary")):
        raise HTTPException(409, "Документ на согласовании (или согласован) — чтобы изменить текст, отзовите его с согласования")
    _check_refs(db, body)
    _letter_executor(db, body)
    data = body.model_dump(exclude_unset=True)
    for key in ("ref_number", "counterparty", "contact", "address", "body", "to_position", "to_name"):
        if key in data and data[key] is None:
            data[key] = ""
    for key in ("to_position", "to_name"):
        if key in data:
            data[key] = " ".join(data[key].split())
    if "letter_executor_id" in data:
        data["letter_executor_id"] = data["letter_executor_id"] or None
    if doc.kind == "in" and "channel" in data and not data["channel"]:
        raise HTTPException(422, "Источник поступления — обязательный реквизит входящего")
    if "tracking" in data:
        data["tracking"] = (data["tracking"] or "").strip()
    if "viewer_ids" in data:
        data["viewer_ids"] = _viewers(db, data["viewer_ids"] or [])
        if doc.pay_restricted:
            from ..services.hr_orders_access import pay_viewers_ok
            pay_viewers_ok(db, data["viewer_ids"])
    if "client_id" in data:
        if data["client_id"] and db.get(Client, data["client_id"]) is None:
            raise HTTPException(422, "Клиент не найден")
        if data["client_id"] != doc.client_id:
            doc.contact_id = None
    for k, v in data.items():
        setattr(doc, k, v)
    svc.hist(doc, user.id, "edited", ", ".join(sorted(data)))
    if "counterparty" in data and "client_id" not in data and not doc.client_id:
        office_clients.link(db, doc, user.id)
    if data.keys() & {"client_id", "counterparty", "contact", "address"}:
        office_clients.ensure_contact(db, doc, user.id)
    if doc.kind == "in" and doc.client_id and "client_id" in data:   # ответы без клиента — к тому же клиенту
        for r in db.scalars(select(OfficeDoc).where(OfficeDoc.reply_to_id == doc.id, OfficeDoc.client_id.is_(None))):
            office_clients.sync(db, r, user.id)
    db.commit()
    return svc.serialize(db, doc, user, full=True)


@router.post("/docs/{did}/assign")
def assign(did: str, body: AssignIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    doc = _get(db, did, user)
    if not svc.is_editor(user, doc):
        raise HTTPException(403, "Исполнителя назначает делопроизводитель или ЗГД")
    if doc.status in ("closed", "cancelled"):
        raise HTTPException(409, "Документ закрыт")
    if db.get(User, body.executor_id) is None:
        raise HTTPException(422, "Исполнитель не найден")
    if doc.kind == "in" and not svc.has_scan(doc):
        raise HTTPException(409, "Сначала приложите скан или исходный файл письма")
    doc.executor_id, doc.co_executor_ids = body.executor_id, [u for u in body.co_executor_ids if u != body.executor_id]
    if body.due_on:
        doc.due_on = body.due_on
    if doc.kind != "out" and doc.status in ("registered", "assigned", "in_work"):
        doc.status = "assigned"
    svc.hist(doc, user.id, "assigned", body.note)
    _assign_task(db, doc, user)
    db.commit()
    return svc.serialize(db, doc, user, full=True)


@router.post("/docs/{did}/action")
def action(did: str, body: ActionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    doc = _get(db, did, user, lock=True)
    if doc.status == "superseded":
        raise HTTPException(409, "Документ заменён новой версией — действия выполняются в актуальной версии")
    ed = svc.is_editor(user, doc)
    ex = user.id == doc.executor_id or user.id in (doc.co_executor_ids or [])
    on = body.on or msk_today()
    if body.action == "take":
        if not ex or doc.kind == "out" or doc.status not in ("assigned", "registered"):
            raise HTTPException(409, "Взять в работу может исполнитель назначенного документа")
        doc.status = "in_work"
    elif body.action == "close":
        if not (ed or ex) or not svc.is_open(doc):
            raise HTTPException(409, "Закрыть можно документ в работе")
        if doc.kind == "in" and doc.needs_reply and not body.note.strip():
            raise HTTPException(422, "Укажите, как исполнено (например, «ответ не требуется: …» или «ответ дан по телефону»)")
        if doc.kind == "in" and not svc.has_scan(doc):
            raise HTTPException(409, "Сначала приложите скан или исходный файл письма")
        doc.status, doc.closed_on, doc.close_note = "closed", on, body.note.strip() or ("к сведению" if doc.kind == "in" else "исполнено")
        _close_tasks(db, doc)
    elif body.action == "cancel":
        if not ed:
            raise HTTPException(403, "Отменить может делопроизводитель или ЗГД")
        if not body.note.strip():
            raise HTTPException(422, "Укажите причину отмены")
        doc.status, doc.close_note, doc.closed_on = "cancelled", body.note.strip(), on
        _close_tasks(db, doc)
    elif body.action == "sent":
        if doc.kind != "out" or doc.status != "signed":
            raise HTTPException(409, "Отправить можно подписанное исходящее")
        if not (ed or user.id == doc.created_by):
            raise HTTPException(403)
        if not any(f.get("kind") == "scan" for f in doc.files or []):
            raise HTTPException(409, "Приложите скан подписанного письма (кнопка «+ скан»), без него отметить отправку нельзя")
        if body.channel:
            if body.channel not in svc.CHANNELS:
                raise HTTPException(422, "Неизвестный способ отправки")
            doc.channel = body.channel
        if not doc.channel:
            raise HTTPException(422, "Укажите способ отправки (электронная почта, ЭДО, почта, курьер…)")
        doc.status, doc.sent_on = "sent", on
        parent = db.get(OfficeDoc, doc.reply_to_id, with_for_update=True) if doc.reply_to_id else None
        if parent is not None and parent.kind == "in" and svc.is_open(parent):
            parent.status, parent.closed_on, parent.close_note = "closed", on, f"ответ {doc.number} от {on:%d.%m.%Y}"
            svc.hist(parent, user.id, "closed", parent.close_note)
            _close_tasks(db, parent)
        svc.post_to_deals(db, doc, user.id)
    elif body.action == "delivered":
        if doc.kind != "out" or doc.status != "sent":
            raise HTTPException(409, "Отметить вручение можно отправленное исходящее")
        doc.delivered_on = on
    elif body.action == "in_force":
        if doc.kind not in ("order", "directive", "memo", "internal") or doc.status != "signed":
            raise HTTPException(409, "Ввести в действие можно подписанный приказ, распоряжение или внутренний документ")
        if not ed:
            raise HTTPException(403)
        doc.status, doc.effective_on = "in_force", doc.effective_on or on
    else:
        raise HTTPException(422, "Неизвестное действие")
    svc.hist(doc, user.id, body.action, body.note)
    db.commit()
    return svc.serialize(db, doc, user, full=True)


def _assign_planned_acks(db: Session, doc: OfficeDoc, by: str) -> None:
    """D-209: кого ознакомить, выбрали при формировании — назначается при подписании."""
    if doc.kind not in ACKABLE or not doc.planned_acks:
        return
    have = {a["user_id"] for a in doc.acks or []}
    now = datetime.now(timezone.utc).isoformat()
    active = {u.id for u in db.scalars(select(User).where(User.id.in_(doc.planned_acks), User.is_active.is_(True)))}
    from ..services.hr_orders_access import check_pay_acks
    check_pay_acks(db, doc, active - have)
    new = [{"user_id": i, "by": by, "at": now, "acked_at": None, "reminded": []} for i in doc.planned_acks if i in active and i not in have]
    doc.acks = [*(doc.acks or []), *new]
    deal = db.get(Deal, doc.deal_ids[0]) if doc.deal_ids else None
    for a in new:
        notify(db, deal, a["user_id"], "office_ack", None, "Вам назначено ознакомление с кадровым документом" if doc.pay_restricted else f"Канцелярия: ознакомьтесь — {doc.number} «{doc.subject}»")
    if new:
        svc.hist(doc, by, "acks_assigned", f"+{len(new)} (выбраны при формировании)")


def _ready_for_number(db: Session, doc: OfficeDoc, bypass: bool = False) -> None:
    if doc.status == "approval":
        raise HTTPException(409, "Документ на согласовании")
    if doc.status == "cancelled":
        raise HTTPException(409, "Документ отменён")
    # У кадровых приказов номер может быть присвоен ещё в черновике через /hr/orders.
    if doc.status not in ("draft", "approved") or (doc.kind == "out" and doc.number):
        raise HTTPException(409, "Документ уже зарегистрирован")
    if doc.status == "draft" and not bypass and svc.approval_required(db, doc):
        raise HTTPException(409, "Для этого документа согласование обязательно — отправьте его по типовой схеме или по своему маршруту")
    if not doc.subject.strip():
        raise HTTPException(422, "Укажите тему документа")


def _check_dates(db: Session, doc: OfficeDoc, on: date, *, signing: bool = False) -> None:
    today = msk_today()
    if on > today:
        raise HTTPException(422, "Дата подписания не может быть в будущем" if signing else "Дата регистрации не может быть в будущем")
    if on.year < today.year:
        raise HTTPException(422, "Подписание прошлым годом закрыто" if signing else "Регистрация прошлым годом закрыта")
    if doc.reg_date and on < doc.reg_date:
        raise HTTPException(422, "Дата подписания не может быть раньше даты регистрации")
    if doc.reply_to_id:
        parent = db.get(OfficeDoc, doc.reply_to_id)
        if parent and parent.reg_date and on < parent.reg_date:
            raise HTTPException(422, f"Ответ не может быть {'подписан' if signing else 'зарегистрирован'} раньше входящего ({parent.number} от {parent.reg_date:%d.%m.%Y})")


@router.post("/docs/{did}/register")
def register(did: str, body: RegisterIn = RegisterIn(), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    doc = _get(db, did, user, lock=True)
    if doc.kind != "out":
        raise HTTPException(409, "Зарегистрировать перед подписанием можно только исходящее письмо")
    if not svc.is_editor(user, doc):
        raise HTTPException(403, "Регистрирует делопроизводитель или ЗГД")
    _ready_for_number(db, doc)
    on = body.on or msk_today()
    _check_dates(db, doc, on)
    _signer(db, doc.signer_id, doc.entity_id, on, "дату регистрации")
    svc.allocate_number(db, doc, on)
    doc.status = "registered"
    svc.hist(doc, user.id, "registered", doc.number)
    db.commit()
    return svc.serialize(db, doc, user, full=True)


_FACSIMILE_CAUTION = {"claim": "претензию", "complaint": "рекламацию", "gov": "письмо госоргану"}


def _facsimile_allowed(db: Session, doc: OfficeDoc, s: OfficeSigner, user: CurrentUser, confirm: bool) -> None:
    """D-338: факсимиле ставит только сам подписант или ЗГД; только исходящее на бланке; изображение загружено."""
    if not (user.id == s.user_id or user.can("office_signers", 2)):
        raise HTTPException(403, "Факсимиле ставит сам подписант или ЗГД")
    if doc.kind != "out" or not letterhead.is_ru(db, doc.entity_id):
        raise HTTPException(422, "Факсимиле ставится только на исходящие письма на бланке ООО «Берг-Хаус»")
    if not s.facsimile or not os.path.isfile(fax.signer_path(s.id)):
        raise HTTPException(422, "У подписанта не загружено факсимиле — его загружает ЗГД в справочнике подписантов")
    parent = db.get(OfficeDoc, doc.reply_to_id) if doc.reply_to_id else None
    kind = next((t for t in (doc.letter_type, parent.letter_type if parent else "") if t in _FACSIMILE_CAUTION), "")
    if kind and not confirm:
        raise HTTPException(409, f"Это ответ на {_FACSIMILE_CAUTION[kind]} — для таких писем надёжнее подпись от руки со сканом. Поставить факсимиле?")


def _freeze_facsimile_letter(db: Session, doc: OfficeDoc, s: OfficeSigner, user: CurrentUser) -> None:
    """Закрепляет подписанный экземпляр: копия факсимиле и PDF письма в папке письма; PDF — подписанный файл (вместо скана)."""
    from ..services.office_letter import build_letter_docx, docx_to_pdf, letter_filename
    d = _files_dir(doc.id)
    fax.freeze(s.id, d)
    work = tempfile.mkdtemp(prefix="office-fax-")
    try:
        pdf = docx_to_pdf(build_letter_docx(db, doc, os.path.join(work, "letter.docx"), d), work)
        fid = uuid.uuid4().hex
        name = letter_filename(doc, "pdf").replace(".pdf", "_факсимиле.pdf")
        dst = os.path.join(d, f"{fid}__{name}")
        shutil.copyfile(pdf, dst)
        raw = open(dst, "rb").read()
    except RuntimeError:
        frozen_copy = fax.frozen(d)
        if frozen_copy:
            os.unlink(frozen_copy)
        raise HTTPException(503, "Не удалось сформировать PDF с факсимиле — письмо не подписано, повторите позже")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    doc.files = [*(doc.files or []), {"id": fid, "name": name, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "kind": "scan",
                                      "facsimile": True, "at": datetime.now(timezone.utc).isoformat(), "by": user.id}]


class VersionIn(BaseModel):
    mode: str = Field(..., pattern="^(replace|supplement)$")
    reason: str = Field(..., max_length=2000)


_VERSION_COPY = ("entity_id", "kind", "category", "subject", "summary", "body", "letter_type", "channel", "counterparty", "contact",
                 "address", "deal_section", "contract_id", "claim_id", "reply_to_id", "client_id", "contact_id", "ref_number", "ref_date",
                 "signer_id", "to_position", "to_name", "letter_executor_id", "urgent", "confidential", "needs_reply", "pages",
                 "attachments_count", "pay_restricted", "executor_id", "reviewer_id",
                 "doc_type_id", "recipient_id", "department", "visibility", "amount", "currency", "financial_details")


@router.post("/docs/{did}/version", status_code=201)
def new_version(did: str, body: VersionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-339: новая версия документа — черновик-копия с номером «<номер>/N» после регистрации.
    «Взамен» — прежняя версия получит статус «заменено» при подписании новой; «дополнение» — прежняя действует.
    Номер не расходует счётчик журнала; прежние версии остаются в журнале и архиве без изменений."""
    doc = _get(db, did, user, lock=True)
    if doc.kind not in svc.VERSIONABLE:
        raise HTTPException(422, "Версии выпускаются для исходящих, приказов, распоряжений, служебных записок и внутренних документов")
    if doc.kind == "order" and doc.category == "hr":
        raise HTTPException(409, "Кадровый приказ меняется через «Персонал»: исправьте кадровое событие и сформируйте приказ заново")
    if not (svc.is_editor(user, doc) or user.id == doc.created_by):
        raise HTTPException(403, "Новую версию выпускает автор, делопроизводитель или ЗГД")
    if not doc.number or doc.status not in svc.VERSION_FROM:
        raise HTTPException(409, "Новую версию можно выпустить у зарегистрированного или подписанного документа"
                            if doc.status != "superseded" else "Эта версия уже заменена — выпускайте новую от актуальной")
    reason = " ".join(body.reason.split())
    if len(reason) < 3:
        raise HTTPException(422, "Укажите причину изменения")
    root = db.get(OfficeDoc, svc.version_root_id(doc), with_for_update=True)
    chain = svc.version_chain(db, doc)
    pending = next((v for v in chain if (v.version or 1) > 1 and v.status in svc.VERSION_PENDING and not v.signed_on), None)
    if pending is not None:
        raise HTTPException(409, f"Уже готовится версия /{pending.version} — завершите или удалите её черновик")
    ver = max(v.version or 1 for v in chain) + 1
    new = OfficeDoc(**{k: getattr(doc, k) for k in _VERSION_COPY}, deal_ids=list(doc.deal_ids or []), co_executor_ids=list(doc.co_executor_ids or []),
                    viewer_ids=list(doc.viewer_ids or []), planned_acks=list(doc.planned_acks or []),
                    version=ver, version_of_id=root.id, prev_version_id=doc.id, version_mode=body.mode, version_reason=reason,
                    status="draft", created_by=user.id, files=[], history=[], comments=[], acks=[], resolutions=[], approval={}, alerts={})
    db.add(new)
    db.flush()
    src, dst = _files_dir(doc.id), _files_dir(new.id)
    if doc.doc_type_id:
        from ..services.work_links import read, OfficeDocLink
        for ref in read(db, doc):
            db.add(OfficeDocLink(doc_id=new.id, object_type=ref.object_type, object_id=ref.object_id,
                                 is_primary=ref.is_primary, created_by=user.id))
    files = []
    for f in doc.files or []:   # приложения переходят в новую версию; сканы и подписанные PDF остаются у своей версии
        if f.get("kind") != "attachment" and not (doc.doc_type_id and f.get("kind") == "original"):
            continue
        old = os.path.join(src, f"{f['id']}__{f['name']}")
        if os.path.isfile(old):
            fid = uuid.uuid4().hex
            shutil.copyfile(old, os.path.join(dst, f"{fid}__{f['name']}"))
            files.append({**f, "id": fid, "at": datetime.now(timezone.utc).isoformat(), "by": user.id})
    new.files = files
    mode = svc.VERSION_MODES[body.mode]
    svc.hist(new, user.id, "version_created", f"/{ver} ({mode}) от {doc.number}: {reason}")
    svc.hist(doc, user.id, "version_started", f"/{ver} ({mode}): {reason}")
    db.commit()
    return svc.serialize(db, new, user, full=True)


def _apply_version(db: Session, doc: OfficeDoc, user: CurrentUser, on: date) -> None:
    """При подписании новой версии: «взамен» — прежняя получает статус «заменено»; «дополнение» — только отметка."""
    if not doc.prev_version_id:
        return
    prev = db.get(OfficeDoc, doc.prev_version_id, with_for_update=True)
    if prev is None:
        return
    if doc.version_mode == "replace" and prev.status not in ("cancelled", "superseded"):
        prev.status, prev.superseded_by_id = "superseded", doc.id
        prev.closed_on, prev.close_note = on, f"заменено версией {doc.number} от {on:%d.%m.%Y}: {doc.version_reason}"
        svc.hist(prev, user.id, "superseded", doc.number)
        _close_tasks(db, prev)
    else:
        svc.hist(prev, user.id, "supplemented", f"{doc.number}: {doc.version_reason}")


def _bypass_approval(db: Session, doc: OfficeDoc, user: CurrentUser, reason: str) -> None:
    """D-340: ЗГД подписывает без согласования. Полученные решения сохраняются; шаги без ответа закрываются отметкой
    «не потребовалось» (не «согласовано»), не успевшие согласующие получают уведомление. Причина необязательна."""
    if not user.has(Role.GD):
        raise HTTPException(403, "Подписать без согласования может только ЗГД")
    if doc.kind == "order" and doc.category == "hr":
        raise HTTPException(409, "Кадровый приказ подписывается через «Персонал»")
    if doc.status not in ("approval", "draft", "approved"):
        return
    reason = " ".join((reason or "").split())
    now = datetime.now(timezone.utc).isoformat()
    a = dict(doc.approval or {})
    steps = [dict(x) for x in a.get("steps") or []]
    skipped = [st for st in steps if st.get("status") in ("pending", "waiting")] if doc.status == "approval" else []
    notified = set()
    for st in skipped:
        was = st["status"]
        st.update({"status": "skipped", "by": user.id, "at": now, "comment": reason})
        if was == "pending":   # кого уже просили — сообщить, что решение не нужно
            notified.update(svc.step_people(db, st))
    if steps:
        a["steps"] = steps
    a["bypassed"] = {"by": user.id, "at": now, "reason": reason, "skipped": len(skipped), "status": doc.status}
    doc.approval = a
    if doc.status == "approval":
        doc.status = "approved"
    deal = db.get(Deal, (doc.deal_ids or [None])[0]) if doc.deal_ids else None
    from ..models import NotificationLog
    from sqlalchemy import update
    for uid in notified - {user.id}:
        db.execute(update(NotificationLog).where(NotificationLog.user_id == uid, NotificationLog.event == "office_approval",
                                                 NotificationLog.read_at.is_(None), NotificationLog.text.contains(doc.subject[:60]))
                   .values(read_at=datetime.now(timezone.utc)))
        notify(db, deal, uid, "office_approval_result", None,
               f"Канцелярия: «{doc.subject}» подписан ЗГД без согласования — ваше решение не требуется{': ' + reason[:120] if reason else ''}")
    svc.hist(doc, user.id, "approval_bypassed",
             (f"без ответа: {len(skipped)} шаг(ов)" if skipped else "согласование не проводилось") + (f"; {reason}" if reason else ""))


@router.post("/docs/{did}/sign")
def sign(did: str, body: SignIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Подпись и номер: исходящее, приказ, распоряжение, служебная записка, внутренний документ.
    «Собственноручно» — отметка и скан; «факсимиле» (D-338) — сам подписант или ЗГД, PDF закрепляется; ЭЦП — следующим этапом."""
    doc = _get(db, did, user, lock=True)
    if doc.kind == "in":
        raise HTTPException(409, "Входящее не подписывается")
    if doc.status in ("signed", "sent", "in_force"):
        raise HTTPException(409, "Документ уже подписан")
    if doc.status == "superseded":
        raise HTTPException(409, "Документ заменён новой версией")
    if svc.is_memo(doc) and doc.status == "draft" and not body.bypass:
        raise HTTPException(409, "Записка получает номер после последней визы — отправьте её на согласование")
    if doc.doc_type_id:
        if doc.status == "draft":
            work_revisions.freeze(db, doc, user, "Подписание")
        elif doc.status in ("approval", "approved") and doc.signer_id and body.signer_id and body.signer_id != doc.signer_id:
            raise HTTPException(409, "Для смены подписанта отзовите документ")
    if body.bypass:
        _bypass_approval(db, doc, user, body.bypass_reason)
    if not (doc.kind == "out" and doc.status == "registered"):
        if doc.kind == "out" and not svc.is_editor(user, doc):
            raise HTTPException(403, "Регистрирует делопроизводитель или ЗГД")
        _ready_for_number(db, doc, bypass=body.bypass)
    on = body.signed_on or msk_today()
    if doc.kind == "out":
        _check_dates(db, doc, on, signing=True)
    s = _signer(db, body.signer_id or doc.signer_id, doc.entity_id, on, "дату подписания")
    if body.method not in svc.SIGN_METHODS or body.method not in (s.methods or ["manual"]):
        raise HTTPException(422, "Этот способ подписи для подписанта не разрешён")
    if body.method == "eds":
        raise HTTPException(409, "Электронная подпись подключается следующим этапом — пока «собственноручно» со сканом или факсимиле")
    if body.method == "facsimile":
        _facsimile_allowed(db, doc, s, user, body.confirm)
    elif not (svc.is_editor(user, doc) or user.id == s.user_id):
        raise HTTPException(403, "Отметить подписание может делопроизводитель, ЗГД или сам подписант")
    if not doc.subject.strip():
        raise HTTPException(422, "Укажите тему документа")
    if not doc.number:
        svc.allocate_number(db, doc, on)
        if doc.kind == "out":
            svc.hist(doc, user.id, "registered", doc.number)
    doc.signer_id, doc.signed_on, doc.sign_method, doc.status = s.id, on, body.method, "signed"
    if body.method == "facsimile":
        _freeze_facsimile_letter(db, doc, s, user)
    svc.hist(doc, user.id, "signed", f"{doc.number}: {s.full_name}, {svc.SIGN_METHODS[body.method]}")
    _apply_version(db, doc, user, on)
    _assign_planned_acks(db, doc, user.id)
    db.commit()
    return svc.serialize(db, doc, user, full=True)


@router.post("/docs/{did}/files", status_code=201)
async def upload(did: str, file: UploadFile = File(...), kind: str = Form("attachment"), db: Session = Depends(get_db),
                 user: CurrentUser = Depends(get_current_user)):
    """Скан, исходное письмо, приложение (антивирус — общий вход загрузок)."""
    doc = _get(db, did, user, lock=True)
    if not (svc.is_editor(user, doc) or user.id == doc.created_by or user.id == doc.executor_id):
        raise HTTPException(403)
    if kind not in ("original", "scan", "attachment", "draft"):
        raise HTTPException(422, "Неизвестный вид файла")
    if doc.doc_type_id and doc.status != "draft" and not (
            doc.status in ("signed", "in_force") and kind in ("scan", "attachment")):
        raise HTTPException(409, "Состав редакции зафиксирован. Для изменений отзовите документ")
    fid = uuid.uuid4().hex
    name = safe_filename(file.filename, "file").replace("/", "-")[:200] or "file"
    path = os.path.join(_files_dir(doc.id), f"{fid}__{name}")
    h = hashlib.sha256()
    size = 0
    with open(path, "wb") as f:
        while chunk := await file.read(1 << 20):
            h.update(chunk)
            size += len(chunk)
            f.write(chunk)
    doc.files = [*(doc.files or []), {"id": fid, "name": name, "size": size, "sha256": h.hexdigest(), "kind": kind,
                                      "at": datetime.now(timezone.utc).isoformat(), "by": user.id}]
    svc.hist(doc, user.id, "file_added", name)
    if doc.kind == "in" and doc.status == "registered" and doc.executor_id and svc.has_scan(doc):   # скан приложен — письмо уходит исполнителю
        doc.status = "assigned"
        svc.hist(doc, user.id, "assigned", doc.executor_id)
        _assign_task(db, doc, user)
    db.commit()
    return svc.serialize(db, doc, user, full=True)


class LetterChoice(BaseModel):
    variant: letterhead.Variant


@router.get("/letterhead")
def current_letterhead(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _signers_admin(user)
    return {"variant": letterhead.active(db)}


@router.put("/letterhead")
def set_letterhead(body: LetterChoice, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _signers_admin(user)
    letterhead.change(db, body.variant, user.id)
    return {"variant": body.variant}


@router.get("/letterhead.docx")
def download_letterhead(variant: Optional[letterhead.Variant] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    selected = variant or letterhead.active(db)
    response = file_response(str(letterhead.FILES[selected]), f"Бланк_Берг-Хаус_{selected}.docx", inline=False)
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.get("/docs/{did}/letter.docx")
def download_letter_docx(did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Выгрузка письма Канцелярии на фирменном бланке."""
    from ..services.office_letter import build_letter_docx, letter_filename
    doc = _get(db, did, user)
    if doc.kind != "out" or not letterhead.is_ru(db, doc.entity_id):
        raise HTTPException(422, "Бланк доступен только для исходящих писем ООО «Берг-Хаус»")
    fd, tmp_path = tempfile.mkstemp(suffix=".docx")
    os.close(fd)
    try:
        build_letter_docx(db, doc, tmp_path, _files_dir(doc.id))
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    return file_response(
        tmp_path,
        letter_filename(doc),
        inline=False,
        background=BackgroundTask(lambda p=tmp_path: os.path.exists(p) and os.unlink(p)),
    )


@router.get("/docs/{did}/letter.pdf")
def download_letter_pdf(did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Письмо Канцелярии на фирменном бланке в PDF (DOCX → PDF через LibreOffice)."""
    from ..services.office_letter import build_letter_docx, docx_to_pdf, letter_filename
    doc = _get(db, did, user)
    if doc.kind != "out" or not letterhead.is_ru(db, doc.entity_id):
        raise HTTPException(422, "Бланк доступен только для исходящих писем ООО «Берг-Хаус»")
    signed = next((f for f in (doc.files or []) if f.get("facsimile")), None)
    if signed and doc.sign_method == "facsimile":   # D-338: подписанный факсимиле экземпляр — закреплённый файл, не пересборка
        d = _files_dir(doc.id)
        path = next((os.path.join(d, x) for x in os.listdir(d) if x.startswith(signed["id"])), None)
        if path:
            return file_response(path, signed["name"], inline=False)
    work = tempfile.mkdtemp(prefix="office-letter-")
    try:
        src = build_letter_docx(db, doc, os.path.join(work, "letter.docx"), _files_dir(doc.id))
        pdf = docx_to_pdf(src, work)
    except RuntimeError:
        shutil.rmtree(work, ignore_errors=True)
        raise HTTPException(503, "Не удалось сформировать PDF")
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return file_response(pdf, letter_filename(doc, "pdf"), inline=False,
                         background=BackgroundTask(lambda p=work: shutil.rmtree(p, ignore_errors=True)))


@router.get("/docs/{did}/work.pdf")
def print_work(did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from fastapi import Response
    doc = _get(db,did,user)
    if not doc.doc_type_id:
        raise HTTPException(404, "Нет печатной формы")
    try:
        raw = work_revisions.pdf(db,doc,user)
    except RuntimeError:
        raise HTTPException(503, "Не удалось сформировать PDF")
    return Response(raw, media_type="application/pdf", headers={"Cache-Control":"private, no-store"})


@router.get("/docs/{did}/revisions")
def revision_list(did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    doc = _get(db,did,user)
    return [dict(no=r.revision_no,at=r.created_at,by=r.created_by,reason=r.reason,
                 **{k:r.snapshot.get(k) for k in ("subject","body","amount","currency","files","financial_details","recipient_id")})
            for r in work_revisions.revisions(db,doc)]


@router.get("/docs/{did}/revisions/{no}/files/{fid}")
def revision_file(did: str, no: int, fid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    doc = _get(db,did,user)
    f = next((f for r in work_revisions.revisions(db, doc) if r.revision_no == no
              for f in r.snapshot["files"] if f["id"] == fid), None)
    if not f:
        raise HTTPException(404, "Файл редакции не найден")
    path = os.path.join(_files_dir(did), f["id"]+"__"+f["name"])
    if not os.path.isfile(path):
        raise HTTPException(404, "Файл редакции отсутствует")
    return file_response(path, f["name"])


@router.get("/docs/{did}/files/{fid}")
def download(did: str, fid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    doc = _get(db, did, user)
    f = next((x for x in (doc.files or []) if x["id"] == fid), None)
    if f is None:
        raise HTTPException(404, "Файл не найден")
    d = _files_dir(doc.id)
    path = next((os.path.join(d, x) for x in os.listdir(d) if x.startswith(fid)), None)
    if not path:
        raise HTTPException(404, "Файл не найден на сервере")
    return file_response(path, f["name"], inline=True)


# ---------------------------------------------------------------- подписанты и коды юр. лиц (ЗГД)

def _signers_admin(user: CurrentUser) -> None:
    if not user.can("office_signers", 2):
        raise HTTPException(403, "Подписантов ведёт ЗГД")


@router.post("/signers", status_code=201)
def add_signer(body: SignerIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _signers_admin(user)
    if db.get(LegalEntity, body.entity_id) is None:
        raise HTTPException(422, "Юр. лицо не найдено")
    if any(m not in svc.SIGN_METHODS for m in body.methods):
        raise HTTPException(422, "Неизвестный способ подписи")
    s = OfficeSigner(**body.model_dump(), created_by=user.id)
    db.add(s)
    db.commit()
    return meta(db, user)


@router.patch("/signers/{sid}")
def edit_signer(sid: str, body: SignerIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _signers_admin(user)
    s = db.get(OfficeSigner, sid)
    if s is None:
        raise HTTPException(404)
    for k, v in body.model_dump().items():
        setattr(s, k, v)
    db.commit()
    return meta(db, user)


def _signer_or_404(db: Session, sid: str) -> OfficeSigner:
    s = db.get(OfficeSigner, sid)
    if s is None:
        raise HTTPException(404, "Подписант не найден")
    return s


def _signer_hist(s: OfficeSigner, user: CurrentUser, action: str, note: str = "") -> None:
    s.history = [*(s.history or []), {"at": datetime.now(timezone.utc).isoformat(), "by": user.id, "action": action, "note": note}]


@router.post("/signers/{sid}/facsimile")
async def upload_facsimile(sid: str, file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-338: факсимиле подписанта загружает и меняет ЗГД (PNG/JPEG до 1 МБ; антивирус — общий вход загрузок)."""
    _signers_admin(user)
    s = _signer_or_404(db, sid)
    raw = await file.read(fax.MAX_BYTES + 1)
    try:
        png, w, h = fax.normalize(raw)
    except fax.FacsimileError as e:
        raise HTTPException(422, str(e))
    replaced = bool(s.facsimile)
    sha = fax.store(s.id, png)
    s.facsimile = {"sha256": sha, "size": len(png), "width": w, "height": h, "at": datetime.now(timezone.utc).isoformat(), "by": user.id}
    if "facsimile" not in (s.methods or []):
        s.methods = [*(s.methods or []), "facsimile"]
    _signer_hist(s, user, "facsimile_replaced" if replaced else "facsimile_added", sha[:12])
    db.commit()
    return meta(db, user)


@router.get("/signers/{sid}/facsimile.png")
def get_facsimile(sid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Предпросмотр факсимиле — только ЗГД и сам подписант."""
    s = _signer_or_404(db, sid)
    if not (user.can("office_signers", 2) or user.id == s.user_id):
        raise HTTPException(403, "Факсимиле видят ЗГД и сам подписант")
    path = fax.signer_path(s.id)
    if not s.facsimile or not os.path.isfile(path):
        raise HTTPException(404, "Факсимиле не загружено")
    r = file_response(path, "facsimile.png", inline=True)
    r.headers["Cache-Control"] = "private, no-store"
    return r


@router.delete("/signers/{sid}/facsimile")
def delete_facsimile(sid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Удаление факсимиле: уже подписанные письма не меняются — у них своя закреплённая копия."""
    _signers_admin(user)
    s = _signer_or_404(db, sid)
    if s.facsimile:
        fax.remove(s.id)
        s.facsimile = {}
        s.methods = [m for m in (s.methods or []) if m != "facsimile"]
        _signer_hist(s, user, "facsimile_removed")
        db.commit()
    return meta(db, user)


@router.delete("/docs/{did}")
def delete_draft(did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Удаление черновика исходящего письма или записки: без номера, не на согласовании; удаляет автор, делопроизводитель или ЗГД.
    Отметка остаётся в истории входящего, на которое готовился ответ."""
    doc = _get(db, did, user, lock=True)
    if doc.kind != "out" and not doc.prev_version_id and not svc.is_memo(doc):
        raise HTTPException(422, "Удалить можно только черновик исходящего письма, служебной записки или новой версии документа")
    if doc.doc_type_id and doc.revision_no:
        raise HTTPException(409, "Нельзя удалить историю отправленных редакций")
    if doc.status != "draft" or (doc.number or "").strip():
        raise HTTPException(409, "Удалить можно только черновик без номера — зарегистрированное письмо отменяется с причиной")
    if not (svc.is_editor(user, doc) or doc.created_by == user.id):
        raise HTTPException(403, "Удалить черновик может автор, делопроизводитель или ЗГД")
    parent = db.get(OfficeDoc, doc.reply_to_id) if doc.reply_to_id else None
    if parent is not None:
        svc.hist(parent, user.id, "reply_draft_deleted", (doc.subject or "").strip()[:200])
    prev = db.get(OfficeDoc, doc.prev_version_id) if doc.prev_version_id else None
    if prev is not None:   # D-339: черновик версии удалён — прежняя версия не меняется
        svc.hist(prev, user.id, "version_draft_deleted", f"/{doc.version}")
    folder = os.path.join(get_settings().storage_local_root, "_office", doc.id)
    db.delete(doc)
    db.commit()
    shutil.rmtree(folder, ignore_errors=True)
    return {"deleted": did, "reply_to_id": doc.reply_to_id}


class PrefixIn(BaseModel):
    doc_prefix: str = Field(..., min_length=1, max_length=8)


@router.patch("/entities/{eid}")
def set_prefix(eid: str, body: PrefixIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _signers_admin(user)
    e = db.get(LegalEntity, eid)
    if e is None:
        raise HTTPException(404)
    e.doc_prefix = body.doc_prefix.strip().upper()
    db.commit()
    return meta(db, user)



# ---------------------------------------------------------------- согласование перед подписанием (D-129)

class StepIn(BaseModel):
    user_id: Optional[str] = None
    role: Optional[str] = None
    title: str = ""


class RouteIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    kinds: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    entity_id: Optional[str] = None
    mode: str = "seq"
    steps: list[StepIn] = Field(..., min_length=1, max_length=20)
    required: bool = False
    is_active: bool = True


class StartIn(BaseModel):
    route_id: Optional[str] = None        # типовая схема; без неё — ручной маршрут из steps
    mode: str = "seq"
    steps: list[StepIn] = Field(default_factory=list, max_length=20)
    note: str = ""


class DecideIn(BaseModel):
    decision: str                         # approve | reject
    comment: str = ""


def _route_view(r: OfficeRoute) -> dict:
    return {"id": r.id, "name": r.name, "kinds": r.kinds or [], "categories": r.categories or [], "entity_id": r.entity_id, "mode": r.mode,
            "steps": r.steps or [], "required": r.required, "is_active": r.is_active}


def _check_steps(db: Session, steps: list[StepIn], mode: str) -> list[dict]:
    if mode not in ("seq", "par"):
        raise HTTPException(422, "Порядок: по очереди или одновременно")
    if not steps:
        raise HTTPException(422, "Добавьте хотя бы одного согласующего")
    roles = {r.value for r in Role}
    out = []
    for st in steps:
        if bool(st.user_id) == bool(st.role):
            raise HTTPException(422, "В шаге укажите сотрудника или роль")
        if st.user_id and (db.get(User, st.user_id) is None or not db.get(User, st.user_id).is_active):
            raise HTTPException(422, "Согласующий не найден или отключён")
        if st.role and st.role not in roles:
            raise HTTPException(422, "Неизвестная роль")
        out.append(st.model_dump())
    return out


@router.post("/routes", status_code=201)
def add_route(body: RouteIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _signers_admin(user)
    if any(k not in svc.APPROVABLE for k in body.kinds):
        raise HTTPException(422, "Согласуются исходящие, приказы, распоряжения, служебные и внутренние документы")
    steps = _check_steps(db, body.steps, body.mode)
    db.add(OfficeRoute(name=body.name.strip(), kinds=body.kinds, categories=body.categories, entity_id=body.entity_id, mode=body.mode,
                       steps=steps, required=body.required, is_active=body.is_active, created_by=user.id))
    db.commit()
    return meta(db, user)


@router.patch("/routes/{rid}")
def edit_route(rid: str, body: RouteIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _signers_admin(user)
    r = db.get(OfficeRoute, rid)
    if r is None:
        raise HTTPException(404)
    steps = _check_steps(db, body.steps, body.mode)
    r.name, r.kinds, r.categories, r.entity_id, r.mode, r.steps, r.required, r.is_active = (
        body.name.strip(), body.kinds, body.categories, body.entity_id, body.mode, steps, body.required, body.is_active)
    db.commit()
    return meta(db, user)


def _notify_step(db: Session, doc: OfficeDoc, st: dict) -> None:
    deal_id = (doc.deal_ids or [None])[0]
    for uid in svc.step_people(db, st):
        if svc.is_memo(doc) and uid == doc.created_by:
            continue
        notify(db, db.get(Deal, deal_id) if deal_id else None, uid, "office_approval", None,
               f"Канцелярия: на согласование — {svc.KINDS[doc.kind].lower()} «{doc.subject}»")


def _required_scheme(db: Session, doc: OfficeDoc) -> Optional[OfficeRoute]:
    """Обязательная типовая схема дополняет маршрут по виду: предпочтение вида, иначе первая."""
    rows = [r for r in svc.routes_for(db, doc) if r.required]
    preferred = db.get(OfficeDocType, doc.doc_type_id).default_route_id
    return next((r for r in rows if r.id == preferred), rows[0] if rows else None)


@router.get("/docs/{did}/approval/preview")
def preview_approval(did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-355: кто согласует записку — до отправки, с пояснениями."""
    doc = _get(db, did, user)
    if not svc.is_memo(doc) or doc.created_by != user.id or doc.status != "draft":
        raise HTTPException(409, "Маршрут показывается автору черновика записки")
    auto = db.get(OfficeDocType, doc.doc_type_id).auto_route
    scheme = _required_scheme(db, doc) if auto else None
    return memo_route.preview(db, doc, scheme.steps if scheme else ())


@router.post("/docs/{did}/approval")
def start_approval(did: str, body: StartIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Отправить черновик на согласование: по типовой схеме или по своему маршруту (сотрудники и роли, по очереди или одновременно)."""
    doc = _get(db, did, user, lock=True)
    if doc.kind not in svc.APPROVABLE:
        raise HTTPException(409, "Входящее не согласуется")
    if doc.status != "draft":
        raise HTTPException(409, "Отправить на согласование можно черновик")
    if not (svc.is_editor(user, doc) or user.id == doc.created_by):
        raise HTTPException(403, "Отправить на согласование может автор, делопроизводитель или ЗГД")
    if not doc.subject.strip():
        raise HTTPException(422, "Укажите тему документа")
    memo = svc.is_memo(doc)
    auto = memo and bool(db.get(OfficeDocType, doc.doc_type_id).auto_route)
    if auto:                          # D-355: согласующих определяет вид записки, автор может только добавить своих
        r = _required_scheme(db, doc)
        body.route_id = r.id if r else None
        steps, mode, name, extra = [StepIn(**x) for x in r.steps] if r else [], "seq", "По виду записки", body.steps
    elif body.route_id:
        r = db.get(OfficeRoute, body.route_id)
        if r is None or not r.is_active or r not in svc.routes_for(db, doc):
            raise HTTPException(422, "Типовая схема не подходит этому документу")
        steps, mode, name = [StepIn(**x) for x in r.steps], r.mode, r.name
        extra = body.steps            # к типовой схеме можно добавить согласующих
    else:
        steps, mode, name, extra = body.steps, body.mode, "Свой маршрут", []
    steps = _check_steps(db, [*steps, *extra], mode) if not auto or steps or extra else []
    if memo:   # D-354: отправка = подтверждение автора; подписант записке не нужен
        if user.id != doc.created_by:
            raise HTTPException(403, "Записку подтверждает и отправляет её автор")
        route = memo_route.build(db, doc, steps)
        steps = route["steps"]
        if not steps:
            raise HTTPException(422, "Добавьте согласующего, кроме автора записки")
        doc.signer_id = None
        svc.hist(doc, user.id, "author_confirmed", "; ".join(route["notes"]))
    if doc.doc_type_id:
        required = [r.id for r in svc.routes_for(db,doc) if r.required]
        if required and body.route_id not in required:
            raise HTTPException(422, "Выберите обязательную схему согласования")
        work_revisions.freeze(db, doc, user, name)
    prev = doc.approval or {}
    doc.approval = {"route_id": body.route_id, "name": name, "mode": mode, "round": int(prev.get("round", 0)) + 1,
                    "started_at": datetime.now(timezone.utc).isoformat(), "started_by": user.id, "steps": svc.start_steps(steps, mode),
                    "rounds": [*(prev.get("rounds") or []), *([{k: prev[k] for k in ("name", "round", "steps") if k in prev}] if prev.get("steps") else [])]}
    if memo:
        if mode == "par" and route["gd"] and len(steps) > 1:   # ЗГД — после остальных
            doc.approval["steps"][-1]["status"] = "waiting"
        doc.approval = {**doc.approval, "author_confirmed": {"by": user.id, "at": doc.approval["started_at"]}}
    doc.status = "approval"
    svc.hist(doc, user.id, "approval_started", f"{name}: {len(steps)} шаг(ов), {'по очереди' if mode == 'seq' else 'одновременно'}{'; ' + body.note if body.note else ''}")
    for st in svc.active_steps(doc):
        _notify_step(db, doc, st)
    db.commit()
    return svc.serialize(db, doc, user, full=True)


def _register_memo(db: Session, doc: OfficeDoc, user: CurrentUser) -> None:
    """D-354: последняя виза получена — записка регистрируется сама, подпись — подтверждение автора при отправке."""
    on = msk_today()
    svc.allocate_number(db, doc, on)
    doc.signed_on, doc.sign_method, doc.status = on, svc.AUTHOR_SIGN, "signed"
    svc.hist(doc, None, "registered", doc.number)
    _apply_version(db, doc, user, on)
    _assign_planned_acks(db, doc, user.id)


@router.post("/docs/{did}/approval/decide")
def decide(did: str, body: DecideIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    doc = db.get(OfficeDoc, did, with_for_update=True)
    if doc is None:
        raise HTTPException(404, "Документ не найден")
    st = svc.is_approver(db, doc, user)
    if st is None:
        raise HTTPException(403, "Сейчас не ваша очередь согласовывать этот документ")
    if body.decision not in ("approve", "reject"):
        raise HTTPException(422, "Решение: согласовать или отклонить")
    if body.decision == "reject" and not body.comment.strip():
        raise HTTPException(422, "Напишите, что исправить")
    a = dict(doc.approval)
    steps = [dict(x) for x in a["steps"]]
    me = next(x for x in steps if x["id"] == st["id"])
    me.update({"status": "approved" if body.decision == "approve" else "rejected", "by": user.id, "comment": body.comment.strip(),
               "at": datetime.now(timezone.utc).isoformat()})
    a["steps"] = steps
    doc.approval = a
    author = doc.approval.get("started_by") or doc.created_by
    deal = db.get(Deal, (doc.deal_ids or [None])[0]) if doc.deal_ids else None
    if body.decision == "reject":          # отказ — документ возвращается автору в черновик
        doc.status = "draft"
        svc.hist(doc, user.id, "approval_rejected", body.comment.strip())
        if author and author != user.id:
            notify(db, deal, author, "office_approval_result", None, f"Канцелярия: «{doc.subject}» отклонён — {user.display_name}: {body.comment.strip()[:160]}")
    else:
        svc.hist(doc, user.id, "approval_approved", body.comment.strip())
        if svc.advance(doc):
            doc.status = "approved"
            auto = svc.is_memo(doc) and bool(doc.approval.get("author_confirmed"))
            svc.hist(doc, None, "approved", "" if auto else "все согласовали — можно подписывать")
            if auto:
                _register_memo(db, doc, user)
                notify(db, deal, doc.created_by, "office_approval_result", None, f"Канцелярия: «{doc.subject}» согласована, номер {doc.number}")
            elif author and author != user.id:
                notify(db, deal, author, "office_approval_result", None, f"Канцелярия: «{doc.subject}» согласован — можно подписывать")
        else:
            for nxt in svc.active_steps(doc):
                if next(x for x in steps if x["id"] == nxt["id"])["status"] == "waiting":   # очередь только что дошла
                    _notify_step(db, doc, nxt)
    db.commit()
    return svc.serialize(db, doc, user, full=True)


@router.post("/docs/{did}/approval/recall")
def recall(did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Отозвать с согласования (изменить текст) — документ снова черновик, решения сохраняются в истории маршрута."""
    doc = _get(db, did, user, lock=True)
    if doc.status not in ("approval", "approved"):
        raise HTTPException(409, "Документ не на согласовании")
    if not (svc.is_editor(user, doc) or user.id == (doc.approval or {}).get("started_by") or user.id == doc.created_by):
        raise HTTPException(403)
    doc.status = "draft"
    svc.hist(doc, user.id, "approval_recalled")
    db.commit()
    return svc.serialize(db, doc, user, full=True)



@router.post("/docs/{did}/comments", status_code=201)
def add_comment(did: str, body: CommentIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Комментарий к документу: исполнитель, согласующие, делопроизводитель — пояснения, вопросы, решения."""
    doc = _get(db, did, user)
    doc.comments = [*(doc.comments or []), {"id": uuid.uuid4().hex[:12], "by": user.id, "text": body.text.strip(), "at": datetime.now(timezone.utc).isoformat()}]
    db.commit()
    return svc.serialize(db, doc, user, full=True)



# ---------------------------------------------------------------- рассмотрение и резолюция (D-130)

class ReviewIn(BaseModel):
    reviewer_id: str
    note: str = ""


class ResolutionIn(BaseModel):
    kind: str = "execute"                 # execute — к исполнению | info — к сведению | file — в дело
    text: str = Field("", max_length=2000)
    executor_id: Optional[str] = None
    co_executor_ids: list[str] = Field(default_factory=list)
    due_on: Optional[date] = None


class ReturnIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=2000)   # «не мой вопрос — прошу передать …», «прошу продлить срок до …»
    new_due: Optional[date] = None


@router.post("/docs/{did}/review")
def send_to_review(did: str, body: ReviewIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Делопроизводитель передаёт входящее на рассмотрение руководителю (ЗГД, КД, ФД…); тот накладывает резолюцию."""
    doc = _get(db, did, user)
    if doc.kind != "in":
        raise HTTPException(409, "На рассмотрение передаётся входящее")
    if not svc.is_editor(user, doc):
        raise HTTPException(403, "На рассмотрение передаёт делопроизводитель или ЗГД")
    if doc.status not in ("registered", "assigned", "review"):
        raise HTTPException(409, "Письмо уже в работе или закрыто")
    if not svc.has_scan(doc):
        raise HTTPException(409, "Сначала приложите скан или исходный файл письма")
    rv = db.get(User, body.reviewer_id)
    if rv is None or not rv.is_active:
        raise HTTPException(422, "Руководитель не найден")
    doc.reviewer_id, doc.status = rv.id, "review"
    svc.hist(doc, user.id, "to_review", f"{rv.display_name}{'; ' + body.note if body.note else ''}")
    deal = db.get(Deal, doc.deal_ids[0]) if doc.deal_ids else None
    notify(db, deal, rv.id, "office_review", None, f"Канцелярия: на рассмотрение — {doc.number} «{doc.subject}»" + (f", срок ответа {doc.due_on:%d.%m.%Y}" if doc.due_on else ""))
    db.commit()
    return svc.serialize(db, doc, user, full=True)


@router.post("/docs/{did}/resolution")
def resolution(did: str, body: ResolutionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Резолюция: исполнитель (ответственный), соисполнители, срок и указание; или «к сведению» / «в дело» — письмо закрывается."""
    doc = _get(db, did, user)
    if doc.kind != "in":
        raise HTTPException(409, "Резолюция накладывается на входящее")
    if not (user.id == doc.reviewer_id or user.can("office_signers", 2)):
        raise HTTPException(403, "Резолюцию накладывает руководитель, которому письмо передано на рассмотрение, или ЗГД")
    if doc.status not in ("review", "registered", "assigned", "in_work"):
        raise HTTPException(409, "Письмо закрыто")
    if body.kind not in svc.RESOLUTION_KINDS:
        raise HTTPException(422, "Резолюция: к исполнению, к сведению или в дело")
    if not svc.has_scan(doc):
        raise HTTPException(409, "Сначала приложите скан или исходный файл письма")
    today = msk_today()
    rec = {"id": uuid.uuid4().hex[:12], "by": user.id, "at": datetime.now(timezone.utc).isoformat(), "kind": body.kind, "text": body.text.strip(),
           "executor_id": None, "co": [], "due_on": None}
    if body.kind == "execute":
        ex = db.get(User, body.executor_id) if body.executor_id else None
        if ex is None or not ex.is_active:
            raise HTTPException(422, "Укажите исполнителя (ответственного)")
        due = body.due_on or doc.due_on or svc.default_due(doc.letter_type, today) or today
        if due < today:
            raise HTTPException(422, "Срок исполнения — не раньше сегодняшнего дня")
        rec.update({"executor_id": ex.id, "co": [u for u in body.co_executor_ids if u != ex.id], "due_on": due.isoformat()})
        doc.executor_id, doc.co_executor_ids, doc.due_on, doc.status = ex.id, rec["co"], due, "assigned"
        doc.resolutions = [*(doc.resolutions or []), rec]
        _assign_task(db, doc, user)
        for cid in rec["co"]:
            notify(db, db.get(Deal, doc.deal_ids[0]) if doc.deal_ids else None, cid, "office_assigned", None,
                   f"Канцелярия: вы соисполнитель — {doc.number} «{doc.subject}», срок {due:%d.%m.%Y}")
    else:
        doc.resolutions = [*(doc.resolutions or []), rec]
        doc.status, doc.closed_on = "closed", today
        doc.close_note = f"{svc.RESOLUTION_KINDS[body.kind]}" + (f": {body.text.strip()}" if body.text.strip() else "")
        _close_tasks(db, doc)
    svc.hist(doc, user.id, "resolution", f"{svc.RESOLUTION_KINDS[body.kind]}{': ' + body.text.strip() if body.text.strip() else ''}")
    db.commit()
    return svc.serialize(db, doc, user, full=True)


@router.post("/docs/{did}/return")
def return_to_review(did: str, body: ReturnIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Исполнитель возвращает письмо руководителю: «не мой вопрос» или «прошу продлить срок» — руководитель накладывает новую резолюцию."""
    doc = _get(db, did, user)
    if user.id != doc.executor_id:
        raise HTTPException(403, "Вернуть может ответственный исполнитель")
    if doc.status not in ("assigned", "in_work"):
        raise HTTPException(409, "Письмо не в работе")
    back_to = doc.reviewer_id
    if not back_to:   # письмо назначено без рассмотрения — возвращается делопроизводителю
        doc.status = "registered"
    else:
        doc.status = "review"
    note = body.reason.strip() + (f" (прошу срок до {body.new_due:%d.%m.%Y})" if body.new_due else "")
    doc.comments = [*(doc.comments or []), {"id": uuid.uuid4().hex[:12], "by": user.id, "text": f"Возврат: {note}", "at": datetime.now(timezone.utc).isoformat()}]
    svc.hist(doc, user.id, "returned", note)
    _close_tasks(db, doc)
    deal = db.get(Deal, doc.deal_ids[0]) if doc.deal_ids else None
    targets = [back_to] if back_to else [u.id for u in db.scalars(select(User).where(User.is_active.is_(True))).all() if "clerk" in (u.roles or [])]
    for t in targets:
        notify(db, deal, t, "office_review", None, f"Канцелярия: {user.display_name} вернул {doc.number} «{doc.subject}» — {note[:160]}")
    db.commit()
    return svc.serialize(db, doc, user, full=True)



# ---------------------------------------------------------------- контроль сроков и выгрузка журнала (D-133)

@router.get("/control")
def control(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Панель «на контроле»: по исполнителям — в работе, срок сегодня, просрочено; за 30 дней — закрыто и сколько в срок."""
    _need_any(user)
    from ..services.office_watch import control as build
    data = build(db)
    for r in data["items"]:   # конфиденциальные и приказы по ЛС — без темы, если их не видно этому сотруднику
        r["late_docs"] = [x if svc.can_see(user, db.get(OfficeDoc, x["id"])) else {**x, "subject": "(конфиденциально)"} for x in r["late_docs"]]
    return data


EXPORT_COLS = [("number", "№"), ("reg_date", "Дата регистрации"), ("entity", "Юр. лицо"), ("kind_title", "Вид"), ("letter_type", "Вид письма"),
               ("channel", "Источник / способ"), ("tracking", "Реквизит источника"), ("counterparty", "Контрагент"), ("sender_number", "Исх. № отправителя"),
               ("sender_date", "от"), ("subject", "Тема"), ("summary", "Кратко"), ("reviewer", "Рассматривает"), ("executor", "Исполнитель"),
               ("due_on", "Срок"), ("status_title", "Статус"), ("overdue", "Просрочено"), ("signer", "Подписал"), ("signed_on", "Дата подписи"),
               ("sent_on", "Отправлено"), ("closed_on", "Закрыто"), ("close_note", "Исполнение"), ("deals", "Сделки"), ("urgent", "Срочно")]


@router.get("/export")
def export_journal(kind: Optional[str] = None, date_from: Optional[date] = None, date_to: Optional[date] = None, status: Optional[str] = None,
                   entity_id: Optional[str] = None, q: Optional[str] = None, overdue: bool = False,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Журнал в Excel с теми же правами, что и экран: конфиденциальные и приказы по ЛС — только тем, кому они видны. Выгрузка — в журнале."""
    import io
    from urllib.parse import quote
    from fastapi.responses import Response
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    _need_any(user)
    stmt = select(OfficeDoc)
    kinds = [k for k in (kind or "").split(",") if k]
    if kinds:
        if any(k not in svc.KINDS for k in kinds):
            raise HTTPException(422, "Неизвестный вид документа")
        stmt = stmt.where(OfficeDoc.kind.in_(kinds))
    if entity_id:
        stmt = stmt.where(OfficeDoc.entity_id == entity_id)
    if status:
        stmt = stmt.where(OfficeDoc.status.in_(status.split(",")))
    if date_from:
        stmt = stmt.where(or_(OfficeDoc.reg_date >= date_from, OfficeDoc.reg_date.is_(None) & (OfficeDoc.created_at >= datetime.combine(date_from, datetime.min.time(), timezone.utc))))
    if date_to:
        stmt = stmt.where(or_(OfficeDoc.reg_date <= date_to, OfficeDoc.reg_date.is_(None)))
    if q and q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(OfficeDoc.number.ilike(like), OfficeDoc.subject.ilike(like), OfficeDoc.counterparty.ilike(like)))
    rows = [d for d in db.scalars(stmt.order_by(OfficeDoc.reg_date.asc().nulls_last(), OfficeDoc.number)).all() if svc.can_see(user, d)]
    if overdue:
        rows = [d for d in rows if d.due_on and d.due_on < msk_today() and svc.is_open(d)]
    wb = Workbook()
    ws = wb.active
    ws.title = "Журнал"
    title = "Журнал Канцелярии" + (f": {', '.join(svc.KINDS[k].lower() for k in kinds)}" if kinds else "")
    period = f"{date_from:%d.%m.%Y} — {date_to:%d.%m.%Y}" if date_from and date_to else (f"с {date_from:%d.%m.%Y}" if date_from else f"по {date_to:%d.%m.%Y}" if date_to else "за всё время")
    ws.append([title, "", "", f"Период: {period}", "", "", f"Выгружено {datetime.now():%d.%m.%Y %H:%M}, {user.display_name}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append([t for _, t in EXPORT_COLS])
    for c in ws[3]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="EEEEEE")
        c.alignment = Alignment(wrap_text=True, vertical="top")
    rev = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    for d in rows:
        v = svc.serialize(db, d, user)
        v["letter_type"] = svc.LETTER_TYPES.get(d.letter_type, "") if d.letter_type else (svc.ORDER_CATEGORIES.get(d.category, "") if d.kind == "order" else "")
        v["channel"] = svc.CHANNELS.get(d.channel, d.channel) if d.channel else ""
        v["reviewer"] = rev.get(d.reviewer_id or "", "")
        v["deals"] = ", ".join(x.number for x in (db.get(Deal, i) for i in d.deal_ids or []) if x is not None)
        v["overdue"] = "да" if v["overdue"] else ""
        v["urgent"] = "да" if d.urgent else ""
        out = []
        for k, _ in EXPORT_COLS:
            x = v.get(k)
            if k in ("reg_date", "sender_date", "due_on", "signed_on", "sent_on", "closed_on") and x:
                x = date.fromisoformat(x)
            out.append(x if x not in (None,) else "")
        ws.append(out)
        if v["overdue"]:
            for c in ws[ws.max_row]:
                c.fill = PatternFill("solid", fgColor="FDECEC")
    for i, (k, t) in enumerate(EXPORT_COLS, start=1):
        ws.column_dimensions[get_column_letter(i)].width = 40 if k in ("subject", "summary", "close_note") else 16
        for row in ws.iter_rows(min_row=4, min_col=i, max_col=i):
            for c in row:
                if k in ("reg_date", "sender_date", "due_on", "signed_on", "sent_on", "closed_on"):
                    c.number_format = "DD.MM.YYYY"
                c.alignment = Alignment(wrap_text=k in ("subject", "summary", "close_note"), vertical="top")
    ws.freeze_panes = "B4"
    ws.auto_filter.ref = f"A3:{get_column_letter(len(EXPORT_COLS))}{max(ws.max_row, 3)}"
    buf = io.BytesIO()
    wb.save(buf)
    filters = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in
               {"kind": kind, "date_from": date_from, "date_to": date_to, "status": status, "entity_id": entity_id, "q": q, "overdue": overdue}.items() if v}
    from ..core.download_audit import note
    note(kind="export", entity_type="office_journal", row_count=len(rows), filters=filters)
    from ..services.deal_service import audit as _audit
    _audit(db, user.id, None, "office_export", "journal", "export", after={"rows": len(rows), "filters": filters})
    db.commit()
    name = f"Журнал_Канцелярии_{msk_today():%Y-%m-%d}.xlsx"
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})



# ---------------------------------------------------------------- ИИ для писем (D-134)

class AiIn(BaseModel):
    action: str                         # analyze | edit | check | translate | draft
    mode: str = "business"              # edit: business | softer | firmer | shorter | grammar
    lang: str = "en"                    # translate: en | zh
    text: Optional[str] = Field(None, max_length=60000)   # свой текст (например выделенный фрагмент); пусто — текст документа


@router.post("/ai/prefill")
async def ai_prefill(file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-233: регистрация входящего — ИИ читает выбранный скан (PDF, фото, .eml, .docx) до регистрации и предлагает реквизиты
    для формы: отправитель, исх. № и дата, тема, вид, кратко, срок. Ничего не сохраняется: поля заполняет форма, регистрирует человек."""
    import tempfile
    import time
    from types import SimpleNamespace
    from ..adapters.llm import LLMNotConfigured, LLMProviderError
    from ..services import ai_gateway as gw
    from ..services import office_ai as oa
    if not user.can("office", 2):
        raise HTTPException(403, "Входящие регистрирует делопроизводитель")
    if not oa.state()["enabled"]:
        raise HTTPException(409, "ИИ для писем не подключён")
    d = tempfile.mkdtemp()
    started, llm, pages = time.monotonic(), None, 0
    try:
        name = safe_filename(file.filename, "scan").replace("/", "-")[:200] or "scan"
        with open(os.path.join(d, f"f1__{name}"), "wb") as fh:
            while chunk := await file.read(1 << 20):
                fh.write(chunk)
        stub = SimpleNamespace(files=[{"id": "f1", "name": name, "kind": "scan"}])
        text = oa.file_text(stub, d).strip()
        if len(text) < 40:
            imgs = oa.scan_images(d)
            if not imgs:
                raise HTTPException(409, "Файл не читается: нужен PDF, фото, .eml или Word (.doc, .docx)")
            text, pages = oa.ocr(gw.llm_for(db, user.id, "office_ocr"), imgs), len(imgs)
            if len(text.strip()) < 40:
                raise HTTPException(409, "Скан не распознан — заполните поля вручную")
        res, llm = oa.analyze(text[:oa.MAX_CHARS], {}, llm=gw.llm_for(db, user.id, "office_analyze"))
    except gw.AiBlocked as e:
        raise HTTPException(409, str(e))
    except (LLMProviderError, LLMNotConfigured, ValueError) as e:
        raise HTTPException(502, f"ИИ не ответил: {str(e)[:300]}")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    from ..services.deal_service import audit
    audit(db, user.id, None, "office_ai", "prefill", "prefill", after={"model": getattr(llm, "model", ""), "ok": True, "ms": int((time.monotonic() - started) * 1000), "pages": pages})
    db.commit()
    keep = ("summary", "letter_type", "due_on", "due_quote", "needs_reply", "card")
    return {**{k: res.get(k) for k in keep}, "recognized_pages": pages, "model": getattr(llm, "model", ""),
            "note": "Предложение ИИ — проверьте поля перед регистрацией"}


@router.post("/docs/{did}/ai")
def ai(did: str, body: AiIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """ИИ предлагает — человек принимает. Ничего в документе не меняется, пока пользователь не нажмёт «Применить»."""
    import time
    from ..adapters.llm import LLMNotConfigured, LLMProviderError
    from ..services import office_ai as oa
    doc = _get(db, did, user)
    if not (svc.is_editor(user, doc) or user.id in (doc.created_by, doc.executor_id, doc.reviewer_id) or user.id in (doc.co_executor_ids or [])
            or svc.in_route(doc, user)):
        raise HTTPException(403, "ИИ доступен делопроизводителю, автору, исполнителю, руководителю и согласующим документа")
    oa._guard(db, doc, user.id)
    from ..services import ai_gateway as gw   # D-230: модель и провайдер задачи, остановка, лимиты, бюджет, маскирование — шлюз ИИ
    if not oa.state()["enabled"]:
        raise HTTPException(409, "ИИ для писем не подключён: владелец задаёт ключ Yandex AI Studio на сервере (deploy/production/ai-setup.sh)")
    task = f"office_{body.action}"
    if body.action == "translate" and body.lang == "zh":
        task = "office_translate_zh"          # D-236: китайский — своя задача (по умолчанию Kimi), английский — Qwen3.6

    def _gw(t: str):
        try:
            return gw.llm_for(db, user.id, t)
        except gw.AiBlocked as e:
            raise HTTPException(409, str(e))
    started, llm, ocr_text, ocr_pages = time.monotonic(), None, "", 0
    try:
        if body.action == "analyze":
            if doc.kind != "in":
                raise HTTPException(409, "Разбор — для входящих писем")
            text = (body.text or "").strip() or "\n\n".join(x for x in (doc.body, oa.file_text(doc, _files_dir(doc.id))) if x).strip()
            if len(text) < 40:   # D-230: скан или фото без текстового слоя — распознаём мультимодальной моделью
                imgs = oa.scan_images(_files_dir(doc.id))
                if not imgs:
                    raise HTTPException(409, "Нет текста письма: приложите скан, фото, PDF или .eml либо вставьте текст в поле «Текст письма»")
                ocr_llm = _gw("office_ocr")
                ocr_text, ocr_pages = oa.ocr(ocr_llm, imgs), len(imgs)
                text = ocr_text
                if len(text) < 40:
                    raise HTTPException(409, "Скан не распознан: текст не читается. Вставьте текст письма вручную")
            res, llm = oa.analyze(text[:oa.MAX_CHARS], {"counterparty": doc.counterparty, "subject": doc.subject, "reg_date": str(doc.reg_date or "")}, llm=_gw(task))
            out = {"action": "analyze", **res, **({"recognized_text": ocr_text, "recognized_pages": ocr_pages} if ocr_text else {})}
        elif body.action == "edit":
            text = (body.text or doc.body or "").strip()
            if len(text) < 20:
                raise HTTPException(409, "Нет текста для правки")
            new, warn, llm = oa.edit(text[:oa.MAX_CHARS], body.mode, svc.KINDS.get(doc.kind, ""), llm=_gw(task))
            out = {"action": "edit", "mode": body.mode, "before": text, "after": new, "warnings": warn}
        elif body.action == "check":
            if doc.kind not in svc.APPROVABLE or not (doc.body or "").strip():
                raise HTTPException(409, "Проверка — для проекта исходящего с текстом")
            parent = db.get(OfficeDoc, doc.reply_to_id) if doc.reply_to_id else None
            ptext = ""
            if parent is not None and not parent.confidential:
                ptext = "\n\n".join(x for x in (parent.summary, parent.body, oa.file_text(parent, _files_dir(parent.id))) if x)
            res, llm = oa.check(db, doc, ptext, llm=_gw(task))
            out = {"action": "check", "with_parent": bool(ptext), **res}
        elif body.action == "draft":   # D-335: черновик текста ответа по входящему для уже созданного проекта
            parent = db.get(OfficeDoc, doc.reply_to_id) if doc.reply_to_id else None
            if doc.kind != "out" or doc.status != "draft" or parent is None or not svc.can_see(user, parent):
                raise HTTPException(409, "Черновик текста — для проекта ответа на входящее")
            oa._guard(db, parent, user.id)
            ptext, _ = _incoming_text(db, parent, user)
            new, warn, _holes, llm = oa.draft_reply(ptext, counterparty=doc.counterparty, contact=doc.contact, subject=doc.subject,
                                                    hint=body.text or "", facts=oa.deal_facts(db, doc.deal_ids or parent.deal_ids), llm=_gw(task))
            out = {"action": "edit", "mode": "draft", "before": doc.body or "", "after": new, "warnings": warn}
        elif body.action == "translate":
            text = (body.text or doc.body or "").strip()
            if len(text) < 5:
                raise HTTPException(409, "Нет текста для перевода")
            new, warn, llm = oa.translate(text[:oa.MAX_CHARS], body.lang, llm=_gw(task))
            out = {"action": "translate", "lang": body.lang, "before": text, "after": new, "warnings": warn}
        else:
            raise HTTPException(422, "Действие: analyze, edit, check, translate, draft")
    except gw.AiBlocked as e:   # остановка, лимит, бюджет, провайдер не подключён — без обращения к модели
        raise HTTPException(409, str(e))
    except (LLMProviderError, LLMNotConfigured, ValueError) as e:
        oa.log_call(db, user.id, doc, body.action, llm, started, False, type(e).__name__)
        db.commit()
        raise HTTPException(502, f"ИИ не ответил: {str(e)[:300]}")
    oa.log_call(db, user.id, doc, body.action, llm, started, True)
    db.commit()
    out["model"] = getattr(llm, "model", "")
    out["note"] = "Предложение ИИ — проверьте перед применением"
    return out



# ---------------------------------------------------------------- связи с юр. блоком, «Оформить письмом» (D-136, D-137)

@router.get("/lookup")
def lookup(q: str = "", what: str = "contract", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Подбор договора или претензии для письма: номер, наименование, контрагент. Только для сотрудников Канцелярии."""
    _need_any(user)
    from ..models import Contract, ContractClaim
    like = f"%{q.strip()}%"
    if what == "claim":
        rows = db.scalars(select(ContractClaim).where(or_(ContractClaim.number.ilike(like), ContractClaim.demand.ilike(like)) if q.strip() else True)
                          .order_by(ContractClaim.created_at.desc()).limit(20)).all()
        out = []
        for cl in rows:
            c = db.get(Contract, cl.contract_id)
            out.append({"id": cl.id, "label": f"{cl.number or 'черновик'} · {'исходящая' if cl.direction == 'outgoing' else 'входящая'} · по договору {c.number if c else '—'}",
                        "contract_id": cl.contract_id})
        return out
    rows = db.scalars(select(Contract).where(Contract.deleted_at.is_(None) if hasattr(Contract, "deleted_at") else True)
                      .where(or_(Contract.number.ilike(like), Contract.title.ilike(like), Contract.cp_name.ilike(like), Contract.cp_number.ilike(like)) if q.strip() else True)
                      .order_by(Contract.created_at.desc()).limit(20)).all()
    return [{"id": c.id, "label": f"{c.number or 'проект'} · {c.cp_name or ''} · {c.title or ''}".strip(" ·"), "deal_id": c.deal_id} for c in rows]


@router.get("/linked")
def linked(contract_id: Optional[str] = None, claim_id: Optional[str] = None, deal_id: Optional[str] = None,
           db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Письма, привязанные к договору, претензии или сделке — для карточек юр. блока. Видны только документы, доступные сотруднику."""
    if not (contract_id or claim_id or deal_id):
        raise HTTPException(422, "Укажите договор, претензию или сделку")
    stmt = select(OfficeDoc).where(OfficeDoc.kind.in_(("in", "out")))
    if claim_id:
        stmt = stmt.where(OfficeDoc.claim_id == claim_id)
    elif contract_id:
        stmt = stmt.where(OfficeDoc.contract_id == contract_id)
    rows = db.scalars(stmt.order_by(OfficeDoc.created_at.desc())).all()
    if deal_id:
        rows = [d for d in db.scalars(select(OfficeDoc).where(OfficeDoc.kind.in_(("in", "out")))).all() if deal_id in (d.deal_ids or [])]
    return [{"id": d.id, "kind": d.kind, "number": d.number, "reg_date": d.reg_date.isoformat() if d.reg_date else None, "subject": d.subject,
             "counterparty": d.counterparty, "status": d.status, "status_title": svc.STATUSES.get(d.status, d.status)}
            for d in rows if svc.can_see(user, d) and d.status != "cancelled"]


class FromFeedIn(BaseModel):
    message_id: str
    entity_id: Optional[str] = None


@router.post("/docs/from-feed", status_code=201)
def from_feed(body: FromFeedIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Оформить письмом»: из сообщения в ленте сделки — черновик исходящего: текст, сделка и раздел, адресат, договор, вложения.
    Черновик видит автор; номер присваивается при подписании, как у любого исходящего."""
    import shutil
    from ..adapters import storage
    from ..core.config import get_settings
    from ..models import Attachment, Contract, FeedEntry
    from ..services import deal_feed
    e = db.get(FeedEntry, body.message_id)
    if e is None or e.deleted_at or e.kind not in deal_feed.MESSAGE_KINDS:
        raise HTTPException(404, "Сообщение не найдено")
    deal = get_deal_or_404(db, e.deal_id, user)      # видимость сделки — по общим правилам
    if deal_feed.entry_section(e) not in deal_feed.visible_sections(user):
        raise HTTPException(404, "Сообщение не найдено")
    if not (user.can("office", 2) or deal_feed.can_write(user, deal_feed.entry_section(e))):
        raise HTTPException(403, "Оформить письмом может участник сделки с правом писать в этот раздел")
    ent = db.get(LegalEntity, body.entity_id) if body.entity_id else None
    if ent is None:
        ent = db.scalar(select(LegalEntity).where(LegalEntity.code == "ru")) or db.scalar(select(LegalEntity))
    contract = db.scalar(select(Contract).where(Contract.deal_id == deal.id, Contract.kind == "client").order_by(Contract.created_at.desc())) \
        if hasattr(Contract, "kind") else None
    client = getattr(deal, "client", None)
    text = (e.body or "").strip()
    subject = (e.subject or "").strip() or (text.split("\n", 1)[0][:120] if text else f"Письмо по сделке {deal.number}")
    doc = OfficeDoc(entity_id=ent.id, kind="out", subject=subject, body=text, counterparty=e.counterparty or (client.name if client else ""),
                    deal_ids=[deal.id], deal_section=deal_feed.entry_section(e) if deal_feed.entry_section(e) != "pricing" else "",
                    contract_id=contract.id if contract else None, status="draft", created_by=user.id, files=[], history=[], comments=[],
                    note=f"Из ленты сделки {deal.number}, сообщение от {e.at:%d.%m.%Y %H:%M}" if e.at else f"Из ленты сделки {deal.number}")
    db.add(doc)
    db.flush()
    st = storage(get_settings())
    for aid in e.attachment_ids or []:
        a = db.get(Attachment, aid)
        if a is None:
            continue
        fid = uuid.uuid4().hex
        dst = os.path.join(_files_dir(doc.id), f"{fid}{os.path.splitext(a.file_name)[1].lower()}")
        try:
            st.download(a.storage_path, dst)
        except Exception:   # noqa: BLE001 — файл недоступен: письмо создаётся без него, в комментарии отметка
            doc.comments = [*(doc.comments or []), {"id": uuid.uuid4().hex[:12], "by": user.id, "text": f"Вложение «{a.file_name}» не скопировано — приложите вручную",
                                                    "at": datetime.now(timezone.utc).isoformat()}]
            continue
        doc.files = [*(doc.files or []), {"id": fid, "name": a.file_name, "size": os.path.getsize(dst), "kind": "attachment", "by": user.id,
                                          "at": datetime.now(timezone.utc).isoformat()}]
    svc.hist(doc, user.id, "from_feed", f"сделка {deal.number}")
    db.commit()
    return svc.serialize(db, doc, user, full=True)


# ---------------------------------------------------------------- ознакомление с приказами (D-140)

ACKABLE = ("order", "directive", "internal", "memo")


class AckAssignIn(BaseModel):
    user_ids: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    everyone: bool = False


@router.post("/docs/{did}/acks")
def assign_acks(did: str, body: AckAssignIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Назначить ознакомление: сотрудники, роли или все. Сотрудник получает задачу «Ознакомиться» и видит документ."""
    doc = _get(db, did, user, lock=True)
    if doc.kind not in ACKABLE:
        raise HTTPException(409, "Ознакомление — для приказов, распоряжений и внутренних документов")
    if not svc.is_editor(user, doc):
        raise HTTPException(403, "Назначает делопроизводитель или ЗГД")
    if doc.status not in ("signed", "in_force"):
        raise HTTPException(409, "Ознакомить можно с подписанным документом")
    people = db.scalars(select(User).where(User.is_active.is_(True))).all()
    ids = {u.id for u in people if body.everyone or u.id in body.user_ids or set(u.roles or []) & set(body.roles)}
    ids -= {"system"}
    if not ids:
        raise HTTPException(422, "Выберите сотрудников, роли или «все сотрудники»")
    have = {a["user_id"] for a in doc.acks or []}
    now = datetime.now(timezone.utc).isoformat()
    from ..services.hr_orders_access import check_pay_acks
    check_pay_acks(db, doc, ids - have)
    new = [{"user_id": i, "by": user.id, "at": now, "acked_at": None, "reminded": []} for i in sorted(ids - have)]
    doc.acks = [*(doc.acks or []), *new]
    deal = db.get(Deal, doc.deal_ids[0]) if doc.deal_ids else None
    for a in new:
        notify(db, deal, a["user_id"], "office_ack", None, "Вам назначено ознакомление с кадровым документом" if doc.pay_restricted else f"Канцелярия: ознакомьтесь — {doc.number} «{doc.subject}»")
    svc.hist(doc, user.id, "acks_assigned", f"+{len(new)}")
    db.commit()
    return svc.serialize(db, doc, user, full=True)


@router.delete("/docs/{did}/acks/{uid}")
def remove_ack(did: str, uid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    doc = _get(db, did, user, lock=True)
    if not svc.is_editor(user, doc):
        raise HTTPException(403)
    a = svc.acked_by(doc, uid)
    if a is None:
        raise HTTPException(404)
    if a.get("acked_at"):
        raise HTTPException(409, "Сотрудник уже ознакомился — отметку не снять")
    doc.acks = [x for x in doc.acks or [] if x["user_id"] != uid]
    svc.hist(doc, user.id, "ack_removed", uid)
    db.commit()
    return svc.serialize(db, doc, user, full=True)


@router.post("/docs/{did}/ack")
def acknowledge(did: str, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Ознакомлен»: отметка с датой и временем; снять её нельзя."""
    from ..models import OfficeAckProof
    doc = _get(db, did, user, lock=True)
    if doc.status not in ("signed", "in_force"):
        raise HTTPException(409, "Документ уже не действует. Проверьте текущую версию.")
    a = svc.acked_by(doc, user.id) if doc is not None else None
    if doc is None or a is None:
        raise HTTPException(404, "Ознакомление вам не назначено")
    if not a.get("acked_at"):
        now = datetime.now(timezone.utc)
        hashes = {f["id"]: f["sha256"] for f in doc.files or [] if f.get("id") and f.get("sha256")}
        snapshot = [doc.id, doc.version, doc.number, doc.subject, doc.body, doc.summary, hashes]
        digest = hashlib.sha256(json.dumps(snapshot, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        db.add(OfficeAckProof(doc_id=doc.id, user_id=user.id, version=doc.version, document_hash=digest,
                              files=hashes, assigned_at=datetime.fromisoformat(a["at"]), confirmed_at=now))
        doc.acks = [{**x, "acked_at": now.isoformat(), "ip": request.client.host if request.client else "",
                     "document_hash": digest, "version": doc.version}
                    if x["user_id"] == user.id else x for x in doc.acks or []]
        svc.hist(doc, user.id, "acked", user.display_name)
        db.commit()
    return svc.serialize(db, doc, user, full=True)
