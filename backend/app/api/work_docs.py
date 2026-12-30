"""Внутренние документы: автор работает со своим проектом, не получая прав на журналы."""

from datetime import date
from decimal import Decimal
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy import select, or_
from ..services import work_links
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import Role
from ..db import get_db
from ..models import (
    OfficeDoc,
    OfficeDocType,
    OfficeRoute,
    User,
    LegalEntity,
    OfficeSigner,
)
from ..services import office as svc

router = APIRouter(prefix="/work")
Visibility = Literal["members", "extended", "secret"]


class AutoStep(BaseModel):
    user_id: str | None = None
    role: str | None = None
    title: str = Field("", max_length=120)


class AutoRoute(BaseModel):
    head: bool = True
    steps: list[AutoStep] = Field(default_factory=list, max_length=20)


class WorkType(BaseModel):
    code: str = Field(pattern=r"^[А-ЯЁA-Z0-9-]{1,16}$")
    name: str = Field(min_length=1, max_length=160)
    group_name: str = Field(min_length=1, max_length=80)
    base_kind: Literal["memo", "internal"]
    journal: str = Field(pattern=r"^[А-ЯЁA-Z0-9-]{1,16}$")
    template_body: str = ""
    required_fields: list[
        Literal[
            "recipient",
            "contract",
            "client",
            "deal_or_contract",
            "amount",
            "planned",
            "file",
        ]
    ] = []
    default_route_id: str | None = None
    auto_route: AutoRoute | None = None
    default_visibility: Visibility = "members"
    is_active: bool = True
    editors_only: bool = False
    sort_order: int = 0


@router.get("/types")
def types(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    draft_id: str = "",
):
    existing = editable(db, draft_id, user).doc_type_id if draft_id else None
    return [
        dict(id=t.id, **WorkType.model_validate(t, from_attributes=True).model_dump())
        for t in db.scalars(
            select(OfficeDocType).order_by(OfficeDocType.sort_order, OfficeDocType.name)
        )
        if user.can("office_signers", 2)
        or t.id == existing
        or (t.is_active and (not t.editors_only or user.can("office", 2)))
    ]


@router.put("/types/{tid}")
def save_type(
    tid: str,
    body: WorkType,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if not user.can("office_signers", 2):
        raise HTTPException(403, "Нет прав на справочник")
    t = (
        OfficeDocType()
        if tid == "new"
        else db.get(OfficeDocType, tid, with_for_update=True)
    )
    if not t:
        raise HTTPException(404, "Вид не найден")
    if body.default_route_id:
        route = db.get(OfficeRoute, body.default_route_id)
        if (
            not route
            or not route.is_active
            or (route.kinds and body.base_kind not in route.kinds)
        ):
            raise HTTPException(422, "Выберите действующий маршрут для этого вида")
    if (
        not body.name.strip()
        or not body.group_name.strip()
        or body.journal in ("ВХ", "ИСХ", "РП")
        or body.journal.startswith("ПР-")
    ):
        raise HTTPException(422, "Проверьте название, группу и журнал")
    if (
        t.id
        and (body.base_kind, body.journal, body.code)
        != (t.base_kind, t.journal, t.code)
        and db.scalar(select(OfficeDoc.id).where(OfficeDoc.doc_type_id == tid).limit(1))
    ):
        raise HTTPException(
            409, "У используемого вида код, журнал и группа нумерации не меняются"
        )
    if body.auto_route:
        if body.base_kind != "memo":
            raise HTTPException(422, "Согласующие по виду задаются только запискам")
        for step in body.auto_route.steps:
            person = db.get(User, step.user_id) if step.user_id else None
            if bool(step.user_id) == bool(step.role):
                raise HTTPException(422, "В шаге укажите сотрудника или роль")
            if step.user_id and not (person and person.is_active):
                raise HTTPException(422, "Согласующий не найден или отключён")
            if step.role and step.role not in {r.value for r in Role}:
                raise HTTPException(422, "Неизвестная роль")
        if not body.auto_route.head and not body.auto_route.steps:
            raise HTTPException(422, "Добавьте согласующего или шаг руководителя")
    values = body.model_dump()
    if "auto_route" not in body.model_fields_set and body.base_kind == "memo":
        del values["auto_route"]  # прежняя страница без этого поля маршрут не стирает
    for k, v in values.items():
        setattr(t, k, v)
    db.add(t)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Код уже занят")
    return types(db, user)


class Finance(BaseModel):
    vat: Decimal | None = Field(None, ge=0, max_digits=20, decimal_places=2)
    article: str = ""
    planned: date | None = None
    reason: str = ""
    deal: str = ""


class Ref(BaseModel):
    kind: Literal["client", "factory", "contract", "claim", "deal"]
    id: str


@router.get("/lookup")
def lookup(
    kind: str,
    q: str = "",
    oid: str = "",
    client: str = "",
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if oid:
        return work_links.suggest(db, user, kind, oid)
    model = work_links.MODELS.get(kind)
    if not model:
        raise HTTPException(422, "Неизвестный объект")
    fields = {
        "contract": ["number", "cp_name", "title", "cp_number"],
        "claim": ["number", "demand"],
        "deal": ["number", "site"],
        "client": ["name", "inn"],
    }.get(kind, ["name"])
    stmt = (
        select(model)
        .where(or_(*(getattr(model, f).ilike("%" + q.strip() + "%") for f in fields)))
        .order_by(model.created_at.desc())
    )
    if client and kind == "deal":
        stmt = stmt.where(model.client_id == client)
    if client and kind == "contract":
        stmt = stmt.where(model.cp_kind == "client", model.cp_id == client)
    rows = []
    for obj in db.scalars(stmt.execution_options(yield_per=100)):
        row = work_links.item(db, user, kind, obj)
        if row:
            rows.append(row)
        if len(rows) >= 30:
            break
    return rows


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc_type_id: str
    entity_id: str
    recipient_id: str | None = None
    signer_id: str | None = None
    subject: str = Field("", max_length=512)
    body: str = ""
    urgent: bool = False
    visibility: Visibility = "members"
    viewer_ids: list[str] = []
    amount: Decimal | None = Field(None, ge=0, max_digits=20, decimal_places=2)
    currency: str = Field("RUB", pattern="^[A-Z]{3}$")
    financial_details: Finance = Finance()
    stamp: str = ""
    links: list[Ref] = Field(default_factory=list, max_length=100)


def editable(db, did, user):
    doc = db.get(OfficeDoc, did, with_for_update=True)
    if not doc or not doc.doc_type_id or not svc.can_see(user, doc):
        raise HTTPException(404, "Документ не найден")
    if doc.status != "draft":
        raise HTTPException(409, "Изменять можно только черновик")
    if doc.created_by != user.id and not svc.is_editor(user, doc):
        raise HTTPException(403, "Править может автор или делопроизводитель")
    return doc


@router.put("/draft/{did}")
def save_draft(
    did: str,
    body: Draft,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    fresh = did == "new"
    if fresh and not user.can("work_create", 2):
        raise HTTPException(403, "Нет права создания")
    doc = (
        OfficeDoc(created_by=user.id, status="draft")
        if fresh
        else editable(db, did, user)
    )
    if not fresh and body.stamp != doc.updated_at.isoformat():
        raise HTTPException(409, "Документ изменён. Откройте его заново")
    if not fresh:
        for link in work_links.read(db, doc):
            work_links.resolve(db, user, link.object_type, link.object_id)
    t = db.get(OfficeDocType, body.doc_type_id)
    if not t or (
        fresh and (not t.is_active or (t.editors_only and not user.can("office", 2)))
    ):
        raise HTTPException(422, "Вид недоступен")
    if not fresh and (doc.doc_type_id != t.id or doc.entity_id != body.entity_id):
        raise HTTPException(
            409, "Нельзя изменить организацию или вид сохранённого проекта"
        )
    entity = db.get(LegalEntity, body.entity_id)
    if not entity or not entity.is_active:
        raise HTTPException(422, "Выберите организацию")
    if t.base_kind == "memo":
        body.signer_id = None   # D-354: записку подтверждает автор
    if body.signer_id:
        signer = db.get(OfficeSigner, body.signer_id)
        if not signer or not signer.is_active or signer.entity_id != entity.id:
            raise HTTPException(422, "Проверьте подписанта")
    viewers = (
        [] if body.visibility == "members" else list(dict.fromkeys(body.viewer_ids))
    )
    ids = set(viewers + ([body.recipient_id] if body.recipient_id else []))
    if (
        ids
        and set(
            db.scalars(
                select(User.id).where(User.id.in_(ids), User.is_active.is_(True))
            )
        )
        != ids
    ):
        raise HTTPException(422, "Проверьте адресата и участников")
    if fresh:
        doc.department = str(
            (db.get(User, user.id).contacts or {}).get("department") or ""
        )[:255]
        doc.kind = t.base_kind
        doc.category = {
            "work-11": "protocol",
            "work-12": "act",
            "work-13": "regulation",
            "work-14": "instruction",
        }.get(t.id, "")
        db.add(doc)
    if not fresh and (
        doc.visibility != body.visibility
        or doc.viewer_ids != viewers
        or doc.recipient_id != body.recipient_id
    ):
        svc.hist(
            doc,
            user.id,
            "access_changed",
            body.visibility + ": " + ", ".join([body.recipient_id or "", *viewers]),
        )
    for key in (
        "entity_id",
        "doc_type_id",
        "recipient_id",
        "signer_id",
        "body",
        "urgent",
        "visibility",
        "amount",
        "currency",
    ):
        setattr(doc, key, getattr(body, key))
    doc.subject = body.subject.strip()
    doc.viewer_ids, doc.confidential = viewers, body.visibility == "secret"
    if body.financial_details.vat is not None and (
        body.amount is None or body.financial_details.vat > body.amount
    ):
        raise HTTPException(422, "НДС не может превышать сумму документа")
    doc.financial_details = body.financial_details.model_dump(mode="json")
    svc.hist(doc, user.id, "created" if fresh else "edited", t.name)
    db.flush()
    work_links.replace(db, doc, body.links, user)
    db.commit()
    return svc.serialize(db, doc, user, full=True)


@router.delete("/draft/{did}/files/{fid}")
def exclude(
    did: str,
    fid: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    doc = editable(db, did, user)
    item = next((f for f in doc.files if f["id"] == fid), None)
    if not item:
        raise HTTPException(404, "Файл не найден")
    doc.files = [f for f in doc.files if f["id"] != fid]
    svc.hist(doc, user.id, "file_removed", item["name"])
    db.commit()  # физическая копия остаётся у предыдущих редакций
    return svc.serialize(db, doc, user, full=True)


@router.get("/register")
def register(
    q: str = "",
    view: str = "",
    obj: str = "",
    author: str = "",
    recipient: str = "",
    approver: str = "",
    entity: str = "",
    kind: str = "",
    status: str = "",
    department: str = "",
    urgent: bool = False,
    start: date | None = None,
    end: date | None = None,
    offset: int = 0,
    compact: bool = False,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    from ..models import OfficeDocLink
    from sqlalchemy import cast, Date, String

    stmt = select(OfficeDoc).where(OfficeDoc.kind.in_(("memo", "internal")))
    if obj:
        k, _, oid = obj.partition(":")
        work_links.resolve(db, user, k, oid)
        linked = select(OfficeDocLink.doc_id).where(
            OfficeDocLink.object_type == k, OfficeDocLink.object_id == oid
        )
        legacy = {
            "contract": OfficeDoc.contract_id == oid,
            "client": OfficeDoc.client_id == oid,
            "claim": OfficeDoc.claim_id == oid,
            "deal": cast(OfficeDoc.deal_ids, String).contains('"' + oid + '"'),
        }
        stmt = stmt.where(or_(OfficeDoc.id.in_(linked), legacy.get(k, False)))
    if q.strip():
        part = "%" + q.strip() + "%"
        stmt = stmt.where(
            or_(
                *(
                    f.ilike(part)
                    for f in (
                        OfficeDoc.number,
                        OfficeDoc.id,
                        OfficeDoc.subject,
                        OfficeDoc.counterparty,
                        OfficeDoc.body,
                        OfficeDoc.summary,
                        cast(OfficeDoc.files, String),
                    )
                )
            )
        )
    if view in ("mine", "draft", "returned"):
        author = user.id
    if view in ("draft", "returned"):
        status = "draft"
    if view == "approve":
        status = "approval"
    for col, value in (
        (OfficeDoc.created_by, author),
        (OfficeDoc.recipient_id, recipient),
        (OfficeDoc.entity_id, entity),
        (OfficeDoc.doc_type_id, kind),
        (OfficeDoc.status, status),
    ):
        if value:
            stmt = stmt.where(col == value)
    if department:
        stmt = stmt.where(OfficeDoc.department.ilike("%" + department + "%"))
    if urgent:
        stmt = stmt.where(OfficeDoc.urgent.is_(True))
    if start:
        stmt = stmt.where(cast(OfficeDoc.created_at, Date) >= start)
    if end:
        stmt = stmt.where(cast(OfficeDoc.created_at, Date) <= end)
    items = []
    size = 5 if compact else 40
    for doc in db.scalars(
        stmt.order_by(OfficeDoc.created_at.desc(), OfficeDoc.id).execution_options(
            yield_per=100
        )
    ):
        if not svc.can_see(user, doc):
            continue
        steps = (doc.approval or {}).get("steps", [])
        returned = doc.status == "draft" and any(
            x.get("status") == "rejected" for x in steps
        )
        if approver and not any(
            approver in (x.get("user_id"), x.get("by")) for x in steps
        ):
            continue
        if view == "returned" and not returned:
            continue
        if view == "approve" and not svc.is_approver(db, doc, user):
            continue
        if view == "control" and not (
            doc.created_by == user.id
            and doc.status in ("approval", "approved", "in_work")
        ):
            continue
        if offset > 0:
            offset -= 1
            continue
        owner = db.get(User, doc.created_by) if doc.created_by else None
        title = (
            db.get(OfficeDocType, doc.doc_type_id).name
            if doc.doc_type_id
            else svc.KINDS[doc.kind]
        )
        items.append(
            dict(
                id=doc.id,
                kind_title=title,
                author=owner.display_name if owner else "",
                subject=doc.subject,
                number=doc.number or "Проект № " + doc.id[:8],
                created_at=doc.created_at,
                urgent=doc.urgent,
                counterparty=doc.counterparty,
                status_title="На доработке"
                if returned
                else svc.status_title(doc),
            )
        )
        if len(items) > size:
            break
    return dict(
        items=items[:size], more=len(items) > size, create=user.can("work_create", 2)
    )
