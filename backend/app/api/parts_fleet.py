"""Запчасти, шаг 7: парк машин клиентов, наработка, ТО-комплекты, напоминания о ТО и заявка на комплект в один клик."""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.files import file_response
from ..core.roles import EDIT, READ, Role
from ..db import get_db
from ..models import (Client, ClientMachine, MachineDocument, Deal, EquipmentModel, Factory, MachineHours, MachineReminder, MaintenanceKit, OtherMachineModel, Part,
                      PartApplicability, PartRequest, Position, User, ClientSite, MachineParty)
from ..services import settings_service
from ..services.deal_service import audit, notify
from ..services import fleet_parties as fp
from ..services.parts_fleet import avg_per_day, due_date, hours_now, kit_lines, next_to
from ..services.parts_requests import match_lines, next_number, norm_article
from .common import serialize
from ..services.applicability import serial_in_range
from .parts_requests import _payload as request_payload, _recalc
from ..core.clock import msk_date, today as msk_today

router = APIRouter(prefix="/api/parts/fleet", tags=["parts-fleet"])
# D-186 (K-3): права парка — группа «Клиенты: парк и владение» (client_fleet); стартовые уровни совпадают с прежним списком ролей.
# Инженер видит машины по своим нарядам — с I-1, до тех пор доступа нет.


def _engineer_only(user: CurrentUser) -> bool:
    """D-257: решение владельца 04.12.2026 — парк вносят и инженеры, ограничение «только по своим нарядам» для парка снято."""
    return False


def _reader(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.can("client_fleet", READ) or _engineer_only(user):
        raise HTTPException(403, "Нет доступа к парку машин")
    return user


def _editor(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.can("client_fleet", EDIT) or _engineer_only(user):
        raise HTTPException(403, "Парк машин ведут сервис, инженеры, менеджеры, КД, ЗГД, офис-менеджер и логист")
    return user


def _model_title(db: Session, m: ClientMachine) -> tuple[str, str]:
    if m.equipment_model_id:
        em = db.get(EquipmentModel, m.equipment_model_id)
        f = db.get(Factory, em.factory_id) if em else None
        return (m.manufacturer or (em.trademark if em and em.trademark else (f.short_name or f.name) if f else "")), (m.model or (em.model if em else ""))
    if m.other_model_id:
        om = db.get(OtherMachineModel, m.other_model_id)
        return (m.manufacturer or (om.manufacturer if om else "")), (m.model or (om.model if om else ""))
    return m.manufacturer, m.model


def _kits_for(db: Session, m: ClientMachine) -> list[MaintenanceKit]:
    conds = []
    if m.equipment_model_id:
        conds.append(MaintenanceKit.equipment_model_id == m.equipment_model_id)
    if m.other_model_id:
        conds.append(MaintenanceKit.other_model_id == m.other_model_id)
    if not conds:
        return []
    return db.scalars(select(MaintenanceKit).where(or_(*conds), MaintenanceKit.active.is_(True)).order_by(MaintenanceKit.interval_hours)).all()


def _forecast(db: Session, m: ClientMachine, today: Optional[date] = None) -> dict:
    today = today or msk_today()
    rd = [(h.on, h.hours) for h in db.scalars(select(MachineHours).where(MachineHours.machine_id == m.id).order_by(MachineHours.on)).all()]
    per_day = avg_per_day(rd, m.commissioned_on, m.hours_per_day)
    now = hours_now(rd, per_day, today)
    kits = kits_for_machine(db, m)
    out = {"per_day": per_day, "hours_now": now, "last_reading": {"on": rd[-1][0], "hours": rd[-1][1]} if rd else None, "next": None}
    if now is not None and kits:
        nt = next_to(now, [{"id": k.id, "interval_hours": k.interval_hours, "name": k.name} for k in kits])
        if nt:
            out["next"] = {"to_hours": nt[0], "kits": [{"id": k["id"], "name": k["name"], "interval_hours": k["interval_hours"]} for k in nt[1]],
                           "due_on": due_date(now, nt[0], per_day, today)}
    return out


def _manager_id(db: Session, m: ClientMachine) -> Optional[str]:
    deal = db.get(Deal, m.deal_id) if m.deal_id else None
    cl = db.get(Client, m.client_id)
    return (cl.manager_id if cl and cl.manager_id else None) or (deal.manager_id if deal else None)


def _payload(db: Session, m: ClientMachine, full: bool = False) -> dict:
    d = serialize(m)
    cl = db.get(Client, m.client_id)
    deal = db.get(Deal, m.deal_id) if m.deal_id else None
    d["manufacturer"], d["model"] = _model_title(db, m)
    d["client_name"], d["deal_number"] = cl.name if cl else "", deal.number if deal else ""
    d["forecast"] = _forecast(db, m)
    site_obj = db.get(ClientSite, m.site_id) if m.site_id else None   # D-182: площадка из справочника, иначе — прежний текст
    d["site_name"] = site_obj.name if site_obj else m.site
    d["origin_title"] = ORIGINS.get(m.origin or "unknown", "")
    if full and m.equipment_model_id:   # D-264: основная картинка модели из каталога — в паспорте машины
        from ..services.catalog_service import main_image_url
        d["model_image_url"] = main_image_url(db.get(EquipmentModel, m.equipment_model_id))
    from ..services import fleet_passport as fpp   # D-257: гарантии и «светофор»
    today = msk_today()
    d["warranty"] = fpp.warranties(m, d["forecast"]["hours_now"], today)
    d["open_cases"] = fpp.open_cases(db, m.id)
    d["to_plan"] = fpp.maintenance_plan(db, m, kits_for_machine(db, m), d["forecast"], today)   # D-259
    d["light"] = fpp.light(d["warranty"], d["forecast"], d["open_cases"], today, d["to_plan"])
    if m.factory_id:
        f = db.get(Factory, m.factory_id)
        d["factory_name"] = (f.short_name or f.name) if f else ""
    resp = db.get(User, m.responsible_id) if m.responsible_id else None
    d["responsible_name"] = resp.display_name if resp else ""
    d["op_status_title"] = fpp.OP_STATUSES.get(m.op_status or "unknown", "")
    d["data_source_title"] = fpp.DATA_SOURCES.get(m.data_source or "manual", "")
    from ..models import MachineEvent
    has_hist = db.scalar(select(MachineEvent.id).where(MachineEvent.machine_id == m.id, MachineEvent.voided_at.is_(None)).limit(1)) is not None \
        or db.scalar(select(MachineDocument.id).where(MachineDocument.machine_id == m.id, MachineDocument.active.is_(True)).limit(1)) is not None
    d["completeness"] = fpp.completeness(m, d["forecast"]["last_reading"] is not None, has_hist)
    if full:
        d["parties"] = _parties_payload(db, m)
        d["readings"] = [serialize(h) for h in db.scalars(select(MachineHours).where(MachineHours.machine_id == m.id).order_by(MachineHours.on.desc())).all()]
        d["kits"] = [serialize(k) for k in kits_for_machine(db, m)]
        d["reminders"] = [serialize(r) for r in db.scalars(select(MachineReminder).where(MachineReminder.machine_id == m.id)
                                                            .order_by(MachineReminder.to_hours.desc())).all()]
        d["requests"] = [{"id": r.id, "number": r.number, "created_at": r.created_at} for r in
                         db.scalars(select(PartRequest).where(PartRequest.machine_id == m.id).order_by(PartRequest.created_at.desc())).all()]
    return d


def _parties_payload(db: Session, m: ClientMachine) -> list[dict]:
    fp.ensure_primary(db, m)
    rows = fp.parties(db, m.id)
    names = dict(db.execute(select(Client.id, Client.name).where(Client.id.in_({p.client_id for p in rows}))).all()) if rows else {}
    today = msk_today()
    return [{**serialize(p), "client_name": names.get(p.client_id, ""), "role_title": fp.ROLES.get(p.role, p.role),
             "active": p.valid_to is None or p.valid_to >= today} for p in rows]


# ------------------------------------------------------------------ парк

@router.get("/machines")
def machines(client_id: str = "", q: str = "", due_days: Optional[int] = None, site_id: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Парк: фильтр по клиенту и строке поиска; due_days — только машины с ТО в ближайшие N дней."""
    stmt = select(ClientMachine).where(ClientMachine.active.is_(True)).order_by(ClientMachine.created_at.desc())
    roles_of: dict[str, list[str]] = {}
    if client_id:   # D-186: машины, где клиент — главный или любая действующая сторона (собственник, лизингодатель, эксплуатант)
        via = db.execute(select(MachineParty.machine_id, MachineParty.role).where(MachineParty.client_id == client_id, fp.active())).all()
        for mid_, role in via:
            roles_of.setdefault(mid_, []).append(role)
        stmt = stmt.where(or_(ClientMachine.client_id == client_id, ClientMachine.id.in_(list(roles_of) or [""])))
    if site_id:
        stmt = stmt.where(ClientMachine.site_id == site_id)
    out = []
    for m in db.scalars(stmt).all():
        d = _payload(db, m)
        if client_id:
            d["client_roles"] = [fp.ROLES.get(r, r) for r in roles_of.get(m.id, [])]
            d["client_is_main"] = m.client_id == client_id
        if q and q.lower() not in " ".join([d["client_name"], d["manufacturer"], d["model"], m.serial, m.site, d["deal_number"]]).lower():
            continue
        nx = d["forecast"]["next"]
        if due_days is not None and not (nx and nx["due_on"] and (nx["due_on"] - msk_today()).days <= due_days):
            continue
        out.append(d)
    return out


ORIGINS = {"berghaus": "Поставка BERGHAUS", "third_party": "Чужая поставка", "rental": "Аренда", "other": "Другое", "unknown": "Не указано"}


class MachineIn(BaseModel):
    client_id: str
    equipment_model_id: Optional[str] = None
    other_manufacturer: str = ""          # модель другого производителя — заводится в справочник автоматически
    other_model: str = ""
    machine_type: str = ""
    serial: str = ""
    commissioned_on: Optional[date] = None
    site: str = ""
    hours_per_day: Optional[float] = Field(default=None, ge=0)
    comment: str = ""
    active: bool = True
    site_id: Optional[str] = None         # D-182: площадка клиента из справочника
    origin: str = Field(default="unknown", pattern="^(berghaus|third_party|rental|other|unknown)$")
    warranty_until: Optional[date] = None
    # D-257: поставка и две гарантии (клиенту и от завода)
    delivered_on: Optional[date] = None
    warranty_basis: str = Field(default="delivery", pattern="^(delivery|commissioning)$")
    warranty_months: Optional[int] = Field(default=12, ge=0, le=240)
    warranty_hours: Optional[float] = Field(default=None, ge=0)
    fw_same: bool = True
    fw_basis: str = Field(default="delivery", pattern="^(delivery|commissioning)$")
    fw_months: Optional[int] = Field(default=12, ge=0, le=240)
    fw_hours: Optional[float] = Field(default=None, ge=0)
    fw_until: Optional[date] = None
    factory_id: Optional[str] = None
    responsible_id: Optional[str] = None
    op_status: str = Field(default="unknown", pattern="^(working|idle|repair|reserve|decommissioned|unknown)$")
    data_source: str = Field(default="manual", pattern="^(contract|shipping|act|deal|client|manual|import)$")
    year_made: Optional[int] = Field(default=None, ge=1950, le=2100)
    warranty_doc: str = Field(default="", max_length=300)


WARRANTY_FIELDS = ("delivered_on", "warranty_basis", "warranty_months", "warranty_hours", "fw_same", "fw_basis", "fw_months", "fw_hours", "fw_until", "factory_id",
                   "responsible_id", "op_status", "data_source", "year_made", "warranty_doc")
# изменение условий гарантии снимает отметку «сверено с договором» — сверять нужно заново (утверждено 04.12)
WARRANTY_TERMS = ("delivered_on", "commissioned_on", "warranty_basis", "warranty_months", "warranty_hours", "warranty_until", "fw_same", "fw_basis", "fw_months", "fw_hours", "fw_until")


def _apply(db: Session, m: ClientMachine, body: MachineIn) -> None:
    before_terms = tuple(getattr(m, k, None) for k in WARRANTY_TERMS)
    _apply_fields(db, m, body)
    if m.warranty_confirmed and tuple(getattr(m, k, None) for k in WARRANTY_TERMS) != before_terms:
        m.warranty_confirmed, m.warranty_confirmed_by, m.warranty_confirmed_at = False, None, None


def _apply_fields(db: Session, m: ClientMachine, body: MachineIn) -> None:
    if db.get(Client, body.client_id) is None:
        raise HTTPException(422, "Выберите клиента")
    if m.id and m.client_id and m.client_id != body.client_id:
        fp.transfer_client(db, m, body.client_id)   # D-186: смена клиента = передача машины, прежняя сторона уходит в историю
    m.client_id = body.client_id
    if body.equipment_model_id:
        if db.get(EquipmentModel, body.equipment_model_id) is None:
            raise HTTPException(422, "Модель не найдена в каталоге ГШО")
        m.equipment_model_id, m.other_model_id = body.equipment_model_id, None
    elif body.other_manufacturer.strip() and body.other_model.strip():
        om = db.scalars(select(OtherMachineModel).where(OtherMachineModel.manufacturer.ilike(body.other_manufacturer.strip()),
                                                        OtherMachineModel.model.ilike(body.other_model.strip()))).first()
        if om is None:
            om = OtherMachineModel(manufacturer=body.other_manufacturer.strip(), model=body.other_model.strip(), machine_type=body.machine_type.strip())
            db.add(om)
            db.flush()
        m.other_model_id, m.equipment_model_id = om.id, None
        m.manufacturer, m.model = om.manufacturer, om.model
    elif not m.equipment_model_id and not m.other_model_id:
        raise HTTPException(422, "Укажите модель: из каталога ГШО или производителя и модель")
    for k in ("serial", "commissioned_on", "hours_per_day", "comment", "active"):
        setattr(m, k, getattr(body, k))
    sent = body.model_fields_set
    if "site_id" in sent:
        if body.site_id:
            site = db.get(ClientSite, body.site_id)
            if site is None or site.client_id != body.client_id or not site.is_active:
                raise HTTPException(422, "Площадка не найдена, в архиве или принадлежит другому клиенту")
            m.site_id, m.site = site.id, site.name
        else:
            m.site_id, m.site = None, body.site
    else:
        # прежний вид передаёт только текст: совпадает с названием привязанной площадки — связь сохраняется
        linked = db.get(ClientSite, m.site_id) if m.site_id else None
        m.site = body.site
        if linked and (linked.client_id != body.client_id or body.site.strip().lower() != linked.name.strip().lower()):
            m.site_id = None
    if "origin" in sent:
        m.origin = body.origin
    if "warranty_until" in sent:
        m.warranty_until = body.warranty_until
    for k in WARRANTY_FIELDS:   # D-257: прежние экраны этих полей не передают — значения не затираются
        if k in sent:
            if k == "factory_id" and body.factory_id and db.get(Factory, body.factory_id) is None:
                raise HTTPException(422, "Завод не найден")
            if k == "responsible_id" and body.responsible_id:
                u = db.get(User, body.responsible_id)
                if u is None or not u.is_active:
                    raise HTTPException(422, "Ответственный не найден или отключён")
            setattr(m, k, getattr(body, k))


@router.post("/machines", status_code=201)
def create_machine(body: MachineIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    m = ClientMachine(created_by=user.id)
    _apply(db, m, body)
    db.add(m)
    db.flush()
    fp.ensure_primary(db, m)
    audit(db, user.id, None, "client_machine", m.id, "create", None, {"client": m.client_id, "serial": m.serial})
    db.commit()
    return _payload(db, m, True)


def _m_or_404(db: Session, mid: str) -> ClientMachine:
    m = db.get(ClientMachine, mid)
    if m is None:
        raise HTTPException(404, "Машина не найдена")
    return m


@router.get("/machines/{mid}")
def machine(mid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    return _payload(db, _m_or_404(db, mid), True)


def _machine_units(db: Session, m: ClientMachine) -> list:
    from ..models import AcceptanceUnit
    q = select(AcceptanceUnit).where(AcceptanceUnit.machine_id == m.id)
    units = db.scalars(q).all()
    if not units and m.deal_id and m.position_id:
        units = db.scalars(select(AcceptanceUnit).where(AcceptanceUnit.deal_id == m.deal_id, AcceptanceUnit.position_id == m.position_id,
                                                        AcceptanceUnit.unit_no == m.unit_no)).all()
    return units


@router.get("/machines/{mid}/documents")
def machine_documents(mid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Документы машины: приложенные при приёмке (паспорт, руководство, сертификаты, протоколы, акт), фото / видео и документы модели."""
    from ..models import ModelDocument, User
    from ..services import acceptance_service as acs
    m = _m_or_404(db, mid)
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    docs, media = [], []
    for u in _machine_units(db, m):
        for i, f in enumerate(u.files or []):
            row = {"name": f.get("name"), "kind": f.get("kind"), "kind_title": acs.FILE_KINDS.get(f.get("kind"), f.get("kind")), "title": f.get("title") or "",
                   "at": f.get("at"), "by": names.get(f.get("by"), ""), "round_no": f.get("round_no") or 1,
                   "url": f"/api/parts/fleet/machines/{m.id}/files/{u.id}/{i}"}
            (media if f.get("kind") in ("photo", "video") else docs).append(row)
        if (u.act or {}).get("file"):
            docs.append({"name": u.act["file"].get("name"), "kind": "act", "kind_title": "Акт приёмки (скан)", "title": (u.act or {}).get("number") or "",
                         "at": (u.act or {}).get("date"), "by": "", "round_no": u.round_no or 1, "url": f"/api/parts/fleet/machines/{m.id}/files/{u.id}/act"})
    own = []
    for d in db.scalars(select(MachineDocument).where(MachineDocument.machine_id == m.id, MachineDocument.active.is_(True))
                        .order_by(MachineDocument.kind, MachineDocument.uploaded_at.desc())).all():
        own.append({"id": d.id, "name": d.file_name, "kind": d.kind, "kind_title": acs.DOC_KINDS.get(d.kind, d.kind), "title": d.title, "language": d.language,
                    "version": d.version, "serial": d.serial, "at": d.uploaded_at.isoformat() if d.uploaded_at else None, "by": names.get(d.uploaded_by, ""),
                    "comment": d.comment, "url": f"/api/parts/fleet/machines/{m.id}/own-documents/{d.id}"})
    model_docs = []
    if m.deal_id and m.position_id and m.serial:
        # D-269: документы модели на машины не распространяются. Из сделки машины — только документы её позиции,
        # где диапазон заводских номеров явно включает номер этой машины.
        for d in db.scalars(select(ModelDocument).where(ModelDocument.position_id == m.position_id, ModelDocument.active.is_(True))).all():
            fit = serial_in_range(m.serial, d.serial_from, d.serial_to)
            if fit is not True or not (d.serial_from or d.serial_to):
                continue
            model_docs.append({"name": d.file_name, "kind": d.kind, "kind_title": acs.DOC_KINDS.get(d.kind, d.kind), "title": d.title, "language": d.language,
                               "version": d.version, "at": d.uploaded_at.isoformat() if d.uploaded_at else None, "url": f"/api/catalog/documents/{d.id}",
                               "serial_from": d.serial_from, "serial_to": d.serial_to, "check_serial": fit is None})
    return {"machine_documents": own, "documents": docs, "media": media, "model_documents": model_docs,
            "kinds": acs.DOC_KINDS, "has_parts_catalog": any(x["kind"] == "parts_catalog" for x in own + model_docs) or any(x["kind"] == "parts_catalog" for x in docs)}


@router.post("/machines/{mid}/own-documents", status_code=201)
def machine_doc_upload(mid: str, file: UploadFile = File(...), kind: str = Form("parts_catalog"), language: str = Form("ru"), version: str = Form(""),
                       title: str = Form(""), comment: str = Form(""), db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """D-242: документ конкретной машины — каталог запчастей по заводскому номеру, паспорт, руководство, схемы."""
    import os
    import tempfile
    from .. import adapters
    from ..core.files import safe_filename
    from ..services import acceptance_service as acs
    m = _m_or_404(db, mid)
    if kind not in acs.DOC_KINDS:
        raise HTTPException(422, "Вид документа: каталог запчастей, руководство, чертежи, схемы, сертификаты или прочее")
    name = safe_filename(file.filename, "document").replace("/", "-")
    fd, path = tempfile.mkstemp()
    with os.fdopen(fd, "wb") as f:
        f.write(file.file.read())
    try:
        size = os.path.getsize(path)
        if size == 0:
            raise HTTPException(422, "Пустой файл")
        folder = f"Парк/{(m.model or 'машина').replace('/', '-')} {(m.serial or m.id[:8]).replace('/', '-')}/Документы"
        stored = adapters.storage().upload(path, folder, "07_fact", f"{kind}{('-' + language) if language else ''}{('-' + version) if version else ''} {name}")
    finally:
        os.unlink(path)
    d = MachineDocument(machine_id=m.id, kind=kind, title=title.strip()[:255] or acs.DOC_KINDS[kind], language=(language or "ru")[:8], version=version.strip()[:64],
                        serial=m.serial or "", file_name=name[:255], storage_path=stored.path, size=size, comment=comment, uploaded_by=user.id)
    db.add(d)
    db.flush()
    audit(db, user.id, m.deal_id, "machine_document", d.id, "upload", None,
          {"machine": m.id, "serial": m.serial, "kind": kind, "language": d.language, "version": d.version, "file": name})
    db.commit()
    return {"id": d.id}


@router.get("/machines/{mid}/own-documents/{did}")
def machine_doc_get(mid: str, did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    import os
    import tempfile
    from starlette.background import BackgroundTask
    from .. import adapters
    d = db.get(MachineDocument, did)
    if d is None or d.machine_id != _m_or_404(db, mid).id:
        raise HTTPException(404)
    fd, path = tempfile.mkstemp(suffix=os.path.splitext(d.file_name)[1])
    os.close(fd)
    adapters.storage().download(d.storage_path, path)
    return file_response(path, d.file_name, background=BackgroundTask(os.unlink, path))


@router.delete("/machines/{mid}/own-documents/{did}")
def machine_doc_remove(mid: str, did: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """Убрать документ из карточки машины (файл в хранилище остаётся, запись — в журнале)."""
    d = db.get(MachineDocument, did)
    if d is None or d.machine_id != _m_or_404(db, mid).id or not d.active:
        raise HTTPException(404)
    d.active = False
    audit(db, user.id, None, "machine_document", d.id, "remove", None, None)
    db.commit()
    return {"ok": True}


@router.get("/machines/{mid}/files/{uid}/{i}")
def machine_file(mid: str, uid: str, i: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    import os
    import tempfile
    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask
    from .. import adapters
    m = _m_or_404(db, mid)
    u = next((x for x in _machine_units(db, m) if x.id == uid), None)
    if u is None:
        raise HTTPException(404)
    if i == "act":
        f = (u.act or {}).get("file")
    else:
        k = int(i) if i.isdigit() else -1
        f = (u.files or [])[k] if 0 <= k < len(u.files or []) else None
    if not f:
        raise HTTPException(404)
    fd, path = tempfile.mkstemp(suffix=os.path.splitext(f.get("name") or "")[1])
    os.close(fd)
    adapters.storage().download(f["path"], path)
    return file_response(path, f.get("name") or "file", background=BackgroundTask(os.unlink, path))


@router.put("/machines/{mid}")
def update_machine(mid: str, body: MachineIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    m = _m_or_404(db, mid)
    _apply(db, m, body)
    audit(db, user.id, None, "client_machine", m.id, "update", None, body.model_dump(mode="json"))
    db.commit()
    return _payload(db, m, True)


def sync_from_deals(db: Session, deal_id: Optional[str] = None, user_id: Optional[str] = None) -> int:
    """Машины из закрытых сделок ГШО: по одной на каждую единицу позиции (серийный номер заполняется потом)."""
    stmt = select(Deal).where(Deal.execution_closed_at.is_not(None))
    if deal_id:
        stmt = stmt.where(Deal.id == deal_id)
    n = 0
    created: list[ClientMachine] = []
    for deal in db.scalars(stmt).all():
        for pos in db.scalars(select(Position).where(Position.deal_id == deal.id)).all():
            existing = {m.unit_no: m for m in db.scalars(select(ClientMachine).where(ClientMachine.deal_id == deal.id, ClientMachine.position_id == pos.id)).all()}
            for m in existing.values():      # машина из приёмки на заводе — дата ввода по закрытию сделки
                if not m.commissioned_on and deal.execution_closed_at:
                    m.commissioned_on = msk_date(deal.execution_closed_at) if hasattr(deal.execution_closed_at, "date") else deal.execution_closed_at
            have = set(existing)
            f = db.get(Factory, pos.factory_id)
            for unit in range(1, int(pos.qty or 1) + 1):
                if unit in have:
                    continue
                nm = ClientMachine(client_id=deal.client_id, deal_id=deal.id, position_id=pos.id, unit_no=unit, origin="berghaus", data_source="deal", equipment_model_id=pos.equipment_model_id,
                                   manufacturer=(f.short_name or f.name) if f else "", model=pos.model, commissioned_on=deal.execution_closed_at,
                                   created_by=user_id, comment="из сделки ГШО — укажите серийный номер")
                db.add(nm)
                created.append(nm)
                n += 1
    db.flush()
    for nm in created:   # D-186: главная сторона — клиент сделки
        fp.ensure_primary(db, nm)
    return n


@router.post("/sync-deals")
def sync_deals(db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """Добавить в парк машины закрытых сделок ГШО, которых ещё нет."""
    n = sync_from_deals(db, user_id=user.id)
    db.commit()
    return {"created": n}


class HoursIn(BaseModel):
    on: date
    hours: float = Field(ge=0)
    comment: str = ""


@router.post("/machines/{mid}/hours", status_code=201)
def add_hours(mid: str, body: HoursIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    m = _m_or_404(db, mid)
    if body.on > msk_today():
        raise HTTPException(422, "Дата замера не может быть в будущем")
    prev = db.scalars(select(MachineHours).where(MachineHours.machine_id == m.id, MachineHours.on <= body.on).order_by(MachineHours.on.desc())).first()
    if prev and body.hours < prev.hours:
        raise HTTPException(422, f"Наработка меньше прошлого замера ({prev.hours:g} м·ч на {prev.on:%d.%m.%Y})")
    db.add(MachineHours(machine_id=m.id, on=body.on, hours=body.hours, comment=body.comment, entered_by=user.id))
    db.commit()
    return _payload(db, m, True)


# ------------------------------------------------------------------ ТО-комплекты

class KitLineIn(BaseModel):
    article: str
    qty: float = Field(default=1, gt=0)
    assembly_id: Optional[str] = None          # J-e: узел строки (справочник J-c)


class KitWorkIn(BaseModel):
    work_type_id: str


class KitIn(BaseModel):
    equipment_model_id: Optional[str] = None
    other_model_id: Optional[str] = None
    name: str = Field(min_length=1)
    interval_hours: float = Field(gt=0)
    lines: list[KitLineIn] = Field(default_factory=list)
    active: bool = True
    # J-e: не переданы (прежний вид) — у существующего комплекта не меняются
    works: Optional[list[KitWorkIn]] = None
    serial_from: Optional[str] = Field(default=None, max_length=64)
    serial_to: Optional[str] = Field(default=None, max_length=64)
    interval_months: Optional[int] = Field(default=None, ge=1, le=120)   # D-259: и по календарю (не передан — не меняется)


def _kit_lines(db: Session, lines: list[KitLineIn]) -> list[dict]:
    out = []
    for l in lines:
        art = l.article.strip()
        p = db.scalars(select(Part).where(Part.article == art)).first()
        if p is None:
            na = norm_article(art)
            p = next((x for x in db.scalars(select(Part).where(Part.article.ilike(f"%{art[-4:]}%"))).all() if norm_article(x.article) == na), None) if na else None
        row = {"part_id": p.id if p else None, "article": p.article if p else art, "name": p.name_ru if p else "", "qty": l.qty}
        if l.assembly_id:
            from ..models import EquipmentAssembly
            a = db.get(EquipmentAssembly, l.assembly_id)
            if a is None:
                raise HTTPException(422, "Нет такого узла")
            row["assembly_id"], row["assembly"] = a.id, a.name_ru
        out.append(row)
    return out


def _kit_works(db: Session, works: list[KitWorkIn]) -> list[dict]:
    """Работы комплекта — снимок вида работ (код, название, норматив) на момент сохранения."""
    from ..models import ServiceWorkType
    out = []
    for w in works:
        wt = db.get(ServiceWorkType, w.work_type_id)
        if wt is None:
            raise HTTPException(422, "Нет такого вида работ в справочнике сервиса")
        out.append({"work_type_id": wt.id, "code": wt.code, "title": wt.name, "norm_hours": wt.norm_hours})
    return out


def _kit_extra(db: Session, k: MaintenanceKit, body: "KitIn") -> None:
    if body.works is not None:
        k.works = _kit_works(db, body.works)
    if body.serial_from is not None:
        k.serial_from = body.serial_from.strip()
    if body.serial_to is not None:
        k.serial_to = body.serial_to.strip()
    if "interval_months" in body.model_fields_set:
        k.interval_months = body.interval_months


def kits_for_machine(db: Session, m: ClientMachine) -> list[MaintenanceKit]:
    """D-201: комплекты модели машины, подходящие по заводскому номеру (номер вне диапазона — комплект не подходит;
    номер не известен — подходит, проверка на совести человека)."""
    from ..services.applicability import serial_in_range
    return [k for k in _kits_for(db, m) if serial_in_range(m.serial, k.serial_from, k.serial_to) is not False]


def _kit_model_title(db: Session, k: MaintenanceKit) -> str:
    if k.equipment_model_id:
        em = db.get(EquipmentModel, k.equipment_model_id)
        f = db.get(Factory, em.factory_id) if em else None
        return " ".join(x for x in ((em.trademark if em and em.trademark else (f.short_name or f.name) if f else ""), em.model if em else "") if x)
    if k.other_model_id:
        om = db.get(OtherMachineModel, k.other_model_id)
        return f"{om.manufacturer} {om.model}" if om else ""
    return ""


@router.get("/kits")
def kits(equipment_model_id: str = "", other_model_id: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Комплекты ТО (Каталог → Комплекты ТО): все или по модели; с названием модели."""
    stmt = select(MaintenanceKit).order_by(MaintenanceKit.interval_hours)
    if equipment_model_id:
        stmt = stmt.where(MaintenanceKit.equipment_model_id == equipment_model_id)
    if other_model_id:
        stmt = stmt.where(MaintenanceKit.other_model_id == other_model_id)
    return [{**serialize(k), "model_title": _kit_model_title(db, k)} for k in db.scalars(stmt).all()]


# ------------------------------------------------------------------ техника других производителей (Каталог)
class OtherModelIn(BaseModel):
    manufacturer: str = Field(min_length=1)
    model: str = Field(min_length=1)
    machine_type: str = ""


@router.get("/other-models")
def other_models(q: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Модели машин клиентов, которые мы не поставляли: для парка машин, применимости запчастей и комплектов ТО."""
    rows = db.scalars(select(OtherMachineModel).order_by(OtherMachineModel.manufacturer, OtherMachineModel.model)).all()
    if q.strip():
        ql = q.strip().lower()
        rows = [r for r in rows if ql in f"{r.manufacturer} {r.model} {r.machine_type}".lower()]
    machines: dict[str, int] = {}
    for mid in db.scalars(select(ClientMachine.other_model_id).where(ClientMachine.other_model_id.is_not(None))).all():
        machines[mid] = machines.get(mid, 0) + 1
    kits_n: dict[str, int] = {}
    for mid in db.scalars(select(MaintenanceKit.other_model_id).where(MaintenanceKit.other_model_id.is_not(None))).all():
        kits_n[mid] = kits_n.get(mid, 0) + 1
    return [{**serialize(r), "machines": machines.get(r.id, 0), "kits": kits_n.get(r.id, 0)} for r in rows]


def _dup_other(db: Session, body: OtherModelIn, exclude: Optional[str] = None) -> None:
    x = db.scalars(select(OtherMachineModel).where(OtherMachineModel.manufacturer.ilike(body.manufacturer.strip()), OtherMachineModel.model.ilike(body.model.strip()))).first()
    if x is not None and x.id != exclude:
        raise HTTPException(409, f"Модель {x.manufacturer} {x.model} уже есть")


@router.post("/other-models", status_code=201)
def create_other_model(body: OtherModelIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    _dup_other(db, body)
    m = OtherMachineModel(manufacturer=body.manufacturer.strip(), model=body.model.strip(), machine_type=body.machine_type.strip())
    db.add(m)
    db.commit()
    return serialize(m)


@router.put("/other-models/{mid}")
def update_other_model(mid: str, body: OtherModelIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    m = db.get(OtherMachineModel, mid)
    if m is None:
        raise HTTPException(404, "Модель не найдена")
    _dup_other(db, body, mid)
    m.manufacturer, m.model, m.machine_type = body.manufacturer.strip(), body.model.strip(), body.machine_type.strip()
    db.commit()
    return serialize(m)


@router.post("/kits", status_code=201)
def create_kit(body: KitIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    if bool(body.equipment_model_id) == bool(body.other_model_id):
        raise HTTPException(422, "Комплект — к модели каталога ГШО или к модели другого производителя")
    k = MaintenanceKit(equipment_model_id=body.equipment_model_id, other_model_id=body.other_model_id, name=body.name.strip(),
                       interval_hours=body.interval_hours, lines=_kit_lines(db, body.lines), active=body.active)
    _kit_extra(db, k, body)
    db.add(k)
    db.commit()
    return serialize(k)


@router.put("/kits/{kid}")
def update_kit(kid: str, body: KitIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    k = db.get(MaintenanceKit, kid)
    if k is None:
        raise HTTPException(404, "Комплект не найден")
    k.name, k.interval_hours, k.lines, k.active, k.source = body.name.strip(), body.interval_hours, _kit_lines(db, body.lines), body.active, "manual"
    _kit_extra(db, k, body)
    db.commit()
    return serialize(k)


@router.post("/kits/from-deal/{deal_id}")
def kits_from_deal(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """ТО-комплекты из листа «ЗИП на ТО» расчёта сервиса сделки: по позиции — комплект на каждую периодичность."""
    deal = db.get(Deal, deal_id)
    if deal is None:
        raise HTTPException(404, "Сделка не найдена")
    made = 0
    for pos in db.scalars(select(Position).where(Position.deal_id == deal.id)).all():
        if not pos.equipment_model_id:
            continue
        rows = [r for r in ((pos.service_calc or {}).get("spare_parts") or []) if r.get("interval_hours") and (r.get("part_no") or r.get("name"))]
        rows += [{"part_no": z.get("article"), "name": z.get("name"), "interval_hours": z.get("interval_hours"), "qty_per_service": z.get("qty")}
                 for z in pos.zip_items or [] if z.get("kind") == "to" and z.get("interval_hours") and (z.get("article") or z.get("name"))]
        by_int: dict[float, list[KitLineIn]] = {}
        for r in rows:
            by_int.setdefault(float(r["interval_hours"]), []).append(KitLineIn(article=r.get("part_no") or r.get("name"), qty=float(r.get("qty_per_service") or 1)))
        for interval, lines in sorted(by_int.items()):
            k = db.scalars(select(MaintenanceKit).where(MaintenanceKit.equipment_model_id == pos.equipment_model_id,
                                                        MaintenanceKit.interval_hours == interval)).first()
            if k and k.source == "manual":
                continue          # ручной комплект не перезаписываем
            if k is None:
                k = MaintenanceKit(equipment_model_id=pos.equipment_model_id, interval_hours=interval, name=f"ТО-{interval:g}", source="deal_zip")
                db.add(k)
            k.lines = _kit_lines(db, lines)
            made += 1
    db.commit()
    return {"kits": made}


# ------------------------------------------------------------------ подбор по машине, напоминания, заявка на комплект

@router.get("/machines/{mid}/parts")
def machine_parts(mid: str, q: str = "", limit: int = 100, offset: int = 0, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Запчасти, применимые к машине (по модели каталога ГШО или модели другого производителя). D-196: со статусом
    проверки; «не подходит» и номера вне диапазона серийных номеров не показываются. D-327: постранично."""
    m = _m_or_404(db, mid)
    _man, model = _model_title(db, m)
    from ..services.applicability import machine_parts_page
    return machine_parts_page(db, m, model, q, limit, offset)


def check_reminders(db: Session, today: Optional[date] = None) -> int:
    """Раз в час: машинам с ТО ближе, чем за parts_to_reminder_days дней, — уведомление менеджеру (одно на машину и ТО)."""
    today = today or msk_today()
    ahead = int(settings_service.get(db, "parts_to_reminder_days") or 30)
    n = 0
    for m in db.scalars(select(ClientMachine).where(ClientMachine.active.is_(True))).all():
        fc = _forecast(db, m, today)
        nx = fc["next"]
        if not nx or not nx["due_on"] or (nx["due_on"] - today).days > ahead:
            continue
        if db.scalars(select(MachineReminder).where(MachineReminder.machine_id == m.id, MachineReminder.to_hours == nx["to_hours"])).first():
            continue
        mgr = _manager_id(db, m)
        db.add(MachineReminder(machine_id=m.id, to_hours=nx["to_hours"], due_on=nx["due_on"], kit_ids=[k["id"] for k in nx["kits"]], manager_id=mgr))
        if mgr:
            cl = db.get(Client, m.client_id)
            man, model = _model_title(db, m)
            notify(db, None, mgr, "parts_to", None, f"ТО {nx['to_hours']:g} м·ч ≈ {nx['due_on']:%d.%m.%Y}: {cl.name if cl else ''}, {man} {model}"
                                                   f"{f' зав. № {m.serial}' if m.serial else ''}. Предложите комплект ({', '.join(k['name'] for k in nx['kits'])}).")
        n += 1
    db.flush()
    return n


@router.get("/reminders")
def reminders(open_only: bool = True, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    stmt = select(MachineReminder).order_by(MachineReminder.due_on)
    if open_only:
        stmt = stmt.where(MachineReminder.request_id.is_(None), MachineReminder.dismissed.is_(False))
    out = []
    for r in db.scalars(stmt).all():
        m = db.get(ClientMachine, r.machine_id)
        if m is None:
            continue
        if user.has(Role.MANAGER) and not user.has(Role.CD, Role.GD, Role.SERVICE_HEAD) and r.manager_id not in (None, user.id):
            continue
        d = _payload(db, m)
        u = db.get(User, r.manager_id) if r.manager_id else None
        out.append({**serialize(r), "machine": d, "manager_name": u.display_name if u else ""})
    return out


@router.post("/reminders/run")
def run_reminders(db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    n = check_reminders(db)
    db.commit()
    return {"created": n}


@router.post("/reminders/{rid}/dismiss")
def dismiss(rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    r = db.get(MachineReminder, rid)
    if r is None:
        raise HTTPException(404, "Напоминание не найдено")
    r.dismissed = True
    db.commit()
    return serialize(r)


class KitRequestIn(BaseModel):
    kit_ids: list[str] = Field(default_factory=list)      # пусто — комплекты ближайшего ТО
    reminder_id: Optional[str] = None


@router.post("/machines/{mid}/kit-request", status_code=201)
def kit_request(mid: str, body: KitRequestIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Заявка клиента на ТО-комплект: строки комплекта подобраны и оценены, дальше — КП как обычно."""
    if not user.has(Role.MANAGER, Role.CD, Role.GD, Role.PURCHASING):
        raise HTTPException(403, "Заявки на запчасти заводят менеджеры, закупки, КД и ЗГД")
    m = _m_or_404(db, mid)
    ids = body.kit_ids
    nx = _forecast(db, m)["next"]
    if not ids:
        if not nx:
            raise HTTPException(422, "Нет ближайшего ТО: внесите наработку и ТО-комплекты модели")
        ids = [k["id"] for k in nx["kits"]]
    ks = [k for k in (db.get(MaintenanceKit, i) for i in ids) if k is not None]
    rows = kit_lines([{"lines": k.lines} for k in ks])
    if not rows:
        raise HTTPException(422, "В комплектах нет строк")
    man, model = _model_title(db, m)
    from ..models import PartRequestLine
    req = PartRequest(number=next_number(db), client_id=m.client_id, manager_id=user.id, channel="email", machine_id=m.id,
                      machine=" ".join(x for x in (man, model, f"зав. № {m.serial}" if m.serial else "") if x),
                      comment=f"ТО-комплект: {', '.join(k.name for k in ks)}" + (f" (ТО {nx['to_hours']:g} м·ч)" if nx and not body.kit_ids else ""))
    for i, r in enumerate(rows, start=1):
        req.lines.append(PartRequestLine(no=i, raw_article=r["article"], raw_name=r["name"], qty=r["qty"], unit="шт"))
    db.add(req)
    db.flush()
    match_lines(db, req)
    _recalc(db, req)
    rem = db.get(MachineReminder, body.reminder_id) if body.reminder_id else None
    if rem is None and nx:
        rem = db.scalars(select(MachineReminder).where(MachineReminder.machine_id == m.id, MachineReminder.to_hours == nx["to_hours"])).first()
    if rem is not None:
        rem.request_id = req.id
    audit(db, user.id, None, "part_request", req.id, "create_from_kit", None, {"machine": m.id, "kits": [k.name for k in ks]})
    db.commit()
    return request_payload(db, req, user)


@router.get("/models")
def models(db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Модели для парка: каталог ГШО (производитель → модель) и модели других производителей."""
    facts = {f.id: (f.short_name or f.name) for f in db.scalars(select(Factory)).all()}
    gsho = [{"id": m.id, "title": f"{m.trademark or facts.get(m.factory_id, '')} {m.model}".strip(), "machine_type": m.machine_type}
            for m in db.scalars(select(EquipmentModel).where(EquipmentModel.status != "archived")).all()]
    other = [{"id": o.id, "title": f"{o.manufacturer} {o.model}", "manufacturer": o.manufacturer, "model": o.model, "machine_type": o.machine_type}
             for o in db.scalars(select(OtherMachineModel)).all()]
    return {"gsho": sorted(gsho, key=lambda x: x["title"]), "other": sorted(other, key=lambda x: x["title"])}


# ------------------------------------------------------------------ стороны по машине (D-186, K-3)

class PartyIn(BaseModel):
    client_id: str
    role: str = Field(default="operator", pattern="^(owner|lessor|operator|other)$")
    valid_from: Optional[date] = None
    valid_to: Optional[date] = None
    comment: str = ""
    make_primary: bool = False


def _party_or_404(db: Session, m: ClientMachine, pid: str) -> MachineParty:
    p = db.get(MachineParty, pid)
    if p is None or p.machine_id != m.id:
        raise HTTPException(404, "Запись не найдена")
    return p


def _check_dates(a: Optional[date], b: Optional[date]) -> None:
    if a and b and b < a:
        raise HTTPException(422, "Дата окончания раньше даты начала")


@router.get("/machines/{mid}/parties")
def machine_parties(mid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    return {"roles": fp.ROLES, "items": _parties_payload(db, _m_or_404(db, mid))}


@router.post("/machines/{mid}/parties", status_code=201)
def add_party(mid: str, body: PartyIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    m = _m_or_404(db, mid)
    fp.ensure_primary(db, m)
    if db.get(Client, body.client_id) is None:
        raise HTTPException(422, "Выберите клиента")
    _check_dates(body.valid_from, body.valid_to)
    if body.valid_to and body.valid_to < msk_today() and body.make_primary:
        raise HTTPException(422, "Главной может быть только действующая сторона")
    dup = db.scalars(select(MachineParty).where(MachineParty.machine_id == m.id, MachineParty.client_id == body.client_id,
                                                MachineParty.role == body.role, fp.active())).first()
    if dup:
        raise HTTPException(409, "Этот клиент уже указан у машины в этой роли")
    p = MachineParty(machine_id=m.id, client_id=body.client_id, role=body.role, valid_from=body.valid_from, valid_to=body.valid_to,
                     comment=body.comment, created_by=user.id)
    db.add(p)
    db.flush()
    if body.make_primary:
        fp.set_primary(db, m, p)
    audit(db, user.id, None, "machine_party", p.id, "create", None, {"machine_id": m.id, "client_id": p.client_id, "role": p.role, "primary": p.is_primary})
    db.commit()
    return _payload(db, m, True)


@router.put("/machines/{mid}/parties/{pid}")
def update_party(mid: str, pid: str, body: PartyIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    m = _m_or_404(db, mid)
    p = _party_or_404(db, m, pid)
    if body.client_id != p.client_id:
        raise HTTPException(409, "Клиента в записи не меняют — завершите её и добавьте новую (так сохранится история)")
    _check_dates(body.valid_from, body.valid_to)
    if p.is_primary and body.valid_to and body.valid_to < msk_today():
        raise HTTPException(409, "Это главная сторона машины — сначала сделайте главной другую")
    before = {"role": p.role, "valid_from": p.valid_from, "valid_to": p.valid_to}
    p.role, p.valid_from, p.valid_to, p.comment = body.role, body.valid_from, body.valid_to, body.comment
    if body.make_primary and not p.is_primary:
        fp.set_primary(db, m, p)
    audit(db, user.id, None, "machine_party", p.id, "update", before, {"role": p.role, "valid_from": p.valid_from, "valid_to": p.valid_to, "primary": p.is_primary})
    db.commit()
    return _payload(db, m, True)


@router.post("/machines/{mid}/parties/{pid}/primary")
def make_primary(mid: str, pid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """Главная сторона — на её клиента идут сервис и счета; клиент машины меняется на него."""
    m = _m_or_404(db, mid)
    p = _party_or_404(db, m, pid)
    if p.valid_to and p.valid_to < msk_today():
        raise HTTPException(422, "Запись завершена — главной может быть только действующая сторона")
    before = m.client_id
    fp.set_primary(db, m, p)
    audit(db, user.id, None, "machine_party", p.id, "make_primary", {"client_id": before}, {"client_id": m.client_id})
    db.commit()
    return _payload(db, m, True)


class CloseIn(BaseModel):
    on: Optional[date] = None
    comment: str = ""


@router.post("/machines/{mid}/parties/{pid}/close")
def close_party(mid: str, pid: str, body: CloseIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """Завершить: продажа, окончание лизинга или договора эксплуатации. Запись остаётся в истории."""
    m = _m_or_404(db, mid)
    p = _party_or_404(db, m, pid)
    if p.is_primary:
        raise HTTPException(409, "Это главная сторона машины — сначала сделайте главной другую")
    on = body.on or msk_today()
    _check_dates(p.valid_from, on)
    p.valid_to = on
    if body.comment:
        p.comment = (p.comment + "; " if p.comment else "") + body.comment
    audit(db, user.id, None, "machine_party", p.id, "close", None, {"valid_to": on})
    db.commit()
    return _payload(db, m, True)
