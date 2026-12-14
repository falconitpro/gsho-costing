"""Изображения и чертежи позиции (задача 10), опции, реализуемые в России (задача 6), настройки подачи КП (задачи 9, 10)."""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.files import safe_filename
from .. import adapters
from ..core.auth import CurrentUser, get_current_user
from ..core.roles import Role
from ..core.workflow import add_business_days
from ..db import get_db
from ..models import Attachment, LocalOption, Position, PositionImage, Task
from ..services.deal_service import audit, ensure_folders, notify
from .common import get_deal_or_404, serialize
from ..core.clock import today as msk_today

router = APIRouter(prefix="/api/deals/{deal_id}", tags=["images-local-options"])
IMAGE_KINDS = {"photo", "render", "drawing", "scheme"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".pdf", ".dwg", ".dxf", ".svg"}


def _pos(db: Session, deal, pos_id: str) -> Position:
    pos = db.get(Position, pos_id)
    if pos is None or pos.deal_id != deal.id:
        raise HTTPException(404, "Позиция не найдена")
    return pos


# ------------------------------------------------------------------ изображения

@router.post("/positions/{pos_id}/images", status_code=201)
async def upload_image(deal_id: str, pos_id: str, file: UploadFile = File(...), kind: str = Form("photo"), source: str = Form("own"),
                       caption: str = Form(""), has_factory_logo: bool = Form(False), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Загружают менеджер, КД, ЗГД: фото, рендеры, чертежи (PDF/DWG/DXF — как вложение без предпросмотра)."""
    deal = get_deal_or_404(db, deal_id, user)
    if not user.can("images", 2):
        raise HTTPException(403, "Файлы загружают менеджер, КД и ЗГД")
    pos = _pos(db, deal, pos_id)
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in IMAGE_EXT:
        raise HTTPException(422, f"Формат {ext or '?'} не поддерживается: {', '.join(sorted(IMAGE_EXT))}")
    d = tempfile.mkdtemp()
    path = os.path.join(d, safe_filename(file.filename, f"image{ext}"))
    with open(path, "wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        ensure_folders(db, deal)
        stored = adapters.storage().upload(path, deal.storage_folder, "01_rfq", f"img_{pos.model}_{safe_filename(file.filename, 'image')}".replace("/", "-"))
        att = Attachment(deal_id=deal.id, folder="01_rfq", entity="position", entity_id=pos.id, file_name=safe_filename(file.filename, "image"),
                         storage_path=stored.path, storage_url=stored.url, sha256=stored.sha256, size=stored.size, uploaded_by=user.id)
    except Exception as e:
        raise HTTPException(502, f"Хранилище недоступно: {e}")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    db.add(att)
    db.flush()
    img = PositionImage(deal_id=deal.id, position_id=pos.id, attachment_id=att.id, kind=kind if kind in IMAGE_KINDS else "photo",
                        source=source if source in ("client", "factory", "own") else "own", caption=caption,
                        has_factory_logo=has_factory_logo or source == "factory", uploaded_by=user.id)
    db.add(img)
    db.flush()
    audit(db, user.id, deal.id, "position_image", img.id, "upload", after={"file": file.filename, "kind": img.kind, "source": img.source})
    db.commit()
    return {**serialize(img), "file_name": att.file_name, "url": f"/api/files/{att.storage_path}"}


@router.post("/offers/{offer_id}/images", status_code=201)
async def upload_offer_image(deal_id: str, offer_id: str, file: UploadFile = File(...), caption: str = Form(""), kind: str = Form("photo"),
                             db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Задача 10: фото и чертежи из ответа завода — к ответу-кандидату (задача 9). При отборе завода попадают в позицию
    с источником «завод» и отметкой «есть логотип завода» (на проверку перед вложением в КП)."""
    from ..models import FactoryOffer
    deal = get_deal_or_404(db, deal_id, user)
    if not user.can("images", 2):
        raise HTTPException(403, "Файлы загружают менеджер, КД и ЗГД")
    offer = db.get(FactoryOffer, offer_id)
    if offer is None or offer.deal_id != deal.id:
        raise HTTPException(404, "Ответ завода не найден")
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in IMAGE_EXT:
        raise HTTPException(422, f"Формат {ext or '?'} не поддерживается: {', '.join(sorted(IMAGE_EXT))}")
    d = tempfile.mkdtemp()
    path = os.path.join(d, safe_filename(file.filename, f"image{ext}"))
    with open(path, "wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        ensure_folders(db, deal)
        stored = adapters.storage().upload(path, deal.storage_folder, "01_rfq", f"img_завод_{safe_filename(file.filename, 'image')}")
    except Exception as e:
        raise HTTPException(502, f"Хранилище недоступно: {e}")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    att = Attachment(deal_id=deal.id, folder="01_rfq", entity="factory_offer", entity_id=offer.id, file_name=safe_filename(file.filename, "image"),
                     storage_path=stored.path, storage_url=stored.url, sha256=stored.sha256, size=stored.size, uploaded_by=user.id)
    db.add(att)
    db.flush()
    offer.images = [*(offer.images or []), att.id]
    # ответ завода этой позиции — сразу в блок изображений позиции (на проверку логотипа)
    pos = db.get(Position, offer.source_position_id) if offer.source_position_id else None
    if pos and pos.factory_id == offer.factory_id:
        db.add(PositionImage(deal_id=deal.id, position_id=pos.id, attachment_id=att.id, kind=kind if kind in IMAGE_KINDS else "photo",
                             source="factory", caption=caption, has_factory_logo=True, uploaded_by=user.id))
    audit(db, user.id, deal.id, "factory_offer", offer.id, "image", after={"file": file.filename})
    db.commit()
    return {"offer_id": offer.id, "attachment_id": att.id, "file_name": att.file_name, "url": f"/api/files/{att.storage_path}", "images": len(offer.images)}


@router.get("/positions/{pos_id}/images")
def list_images(deal_id: str, pos_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not user.can("images"):
        raise HTTPException(403)
    pos = _pos(db, deal, pos_id)
    out = []
    for img in sorted(pos.image_rows or [], key=lambda i: (not i.in_kp, i.kp_order)):
        att = db.get(Attachment, img.attachment_id)
        out.append({**serialize(img), "file_name": att.file_name if att else "", "url": f"/api/files/{att.storage_path}" if att else "",
                    "is_image": bool(att) and os.path.splitext(att.file_name)[1].lower() in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg")})
    return out


class ImagePatch(BaseModel):
    kind: Optional[str] = None
    source: Optional[str] = None
    caption: Optional[str] = None
    has_factory_logo: Optional[bool] = None
    send_to_factory: Optional[bool] = None
    in_kp: Optional[bool] = None
    kp_order: Optional[int] = None


@router.patch("/positions/{pos_id}/images/{image_id}")
def patch_image(deal_id: str, pos_id: str, image_id: str, body: ImagePatch, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Подписи и отметки — менеджер/КД/ЗГД; выбор «В КП» и порядок — только КД/ЗГД."""
    deal = get_deal_or_404(db, deal_id, user)
    img = db.get(PositionImage, image_id)
    if img is None or img.position_id != pos_id or img.deal_id != deal.id:
        raise HTTPException(404)
    data = body.model_dump(exclude_none=True)
    if ("in_kp" in data or "kp_order" in data) and not user.can("kp_images_select", 2):
        raise HTTPException(403, "Файлы для КП выбирает КД или ЗГД")
    if not user.can("images", 2):
        raise HTTPException(403)
    for k, v in data.items():
        setattr(img, k, v)
    audit(db, user.id, deal.id, "position_image", img.id, "update", after=data)
    db.commit()
    return serialize(img)


@router.delete("/positions/{pos_id}/images/{image_id}", status_code=204)
def delete_image(deal_id: str, pos_id: str, image_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not user.can("images", 2):
        raise HTTPException(403)
    img = db.get(PositionImage, image_id)
    if img and img.deal_id == deal.id:
        db.delete(img)
        db.commit()


class KpSettingsIn(BaseModel):
    kp_brand: Optional[str] = None          # factory | company (задача 9)
    kp_images_mode: Optional[str] = None    # document | attachment | both (задача 10)


@router.patch("/kp-settings")
def kp_settings(deal_id: str, body: KpSettingsIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Бренд подачи и способ вложения изображений в КП — КД или ЗГД."""
    deal = get_deal_or_404(db, deal_id, user)
    if not user.can("kp_images_select", 2):
        raise HTTPException(403, "Бренд подачи и вложения в КП задаёт КД или ЗГД")
    from ..services.offers_service import kp_model_name
    if body.kp_brand == "company":
        missing = [p.designation for p in deal.positions if not kp_model_name(p, db)]
        if missing:
            raise HTTPException(422, {"message": "Задайте наименование под брендом компании в каталоге", "positions": missing})
    for k, v in body.model_dump(exclude_none=True).items():
        if k == "kp_brand" and v not in ("factory", "company"):
            raise HTTPException(422, "Бренд подачи: под маркой завода или под брендом компании")
        if k == "kp_images_mode" and v not in ("document", "attachment", "both"):
            raise HTTPException(422, "Способ вложения: в документ, к письму или и то и другое")
        setattr(deal, k, v)
    audit(db, user.id, deal.id, "deal", deal.id, "kp_settings", after=body.model_dump(exclude_none=True))
    db.commit()
    return {"kp_brand": deal.kp_brand, "kp_images_mode": deal.kp_images_mode}


# ------------------------------------------------------------------ опции, реализуемые в России (задача 6)

class LocalOptionIn(BaseModel):
    name: str
    qty: int = 1
    supplier: str = ""
    cost: float = 0.0
    currency: str = "RUB"
    supplier_lead_days: int = 30
    needs_install: bool = True
    install_stage: str = "during_commissioning"   # before_handover | during_commissioning
    installer: str = "service"
    install_days: int = 0
    install_cost_rub: float = 0.0
    vat_rate: Optional[float] = None   # D-312: стоимость — без НДС; ставка НДС поставщика (0 — без НДС); None — «НДС не указан»
    comment: str = ""
    tech_param_id: Optional[str] = None
    quote_attachment_id: Optional[str] = None
    # лист технических характеристик для КП: итоговое значение после доукомплектования (клиент видит его как обычный параметр машины)
    param_name_ru: Optional[str] = None     # новый параметр, если в листе его нет
    param_unit: Optional[str] = None
    param_value_ru: Optional[str] = None


def _check_vat(v) -> None:
    """D-312: ставка НДС опции РФ — из перечня; пусто — «НДС не указан» (виза КД потребует подтверждения)."""
    from ..services.rf_addons import VAT_RATES
    if v is None:
        return
    try:
        ok = float(v) in VAT_RATES
    except (TypeError, ValueError):
        ok = False
    if not ok:
        raise HTTPException(422, "Ставка НДС: 0 (без НДС), 5, 7, 10, 20 или 22 %")


PARAM_FIELDS = ("param_name_ru", "param_unit", "param_value_ru")


def _bind_param(db: Session, pos: Position, o: LocalOption, data: dict) -> None:
    """Опция РФ обязательно отражается в листе технических характеристик: существующий параметр или новый,
    с итоговым значением. Строка помечается «в РФ» — в запрос и договор заводу она не идёт."""
    from ..models import PositionTechParam
    name = (data.get("param_name_ru") or "").strip()
    value = data.get("param_value_ru")
    if "tech_param_id" in data and data.get("tech_param_id") and not name:
        r = db.get(PositionTechParam, data["tech_param_id"])
        if r is None or r.position_id != pos.id:
            raise HTTPException(422, "Параметр листа технических характеристик не найден в этой позиции")
    elif name:
        rows = list(pos.tech_param_rows or [])
        r = next((x for x in rows if (x.name_ru or "").strip().lower() == name.lower()), None)
        if r is None:
            r = PositionTechParam(position_id=pos.id, no=max([x.no or 0 for x in rows] + [0]) + 1, name_ru=name,
                                  unit=(data.get("param_unit") or "").strip(), source="manual", filled_by=None)
            db.add(r)
            db.flush()
    elif o.tech_param_id:
        r = db.get(PositionTechParam, o.tech_param_id)
        if r is None:
            raise HTTPException(422, "Выберите параметр листа технических характеристик или создайте новый")
    else:
        raise HTTPException(422, "Выберите параметр листа технических характеристик или создайте новый: "
                                 "опция РФ должна быть видна клиенту в характеристиках машины")
    o.tech_param_id, r.local_ru = r.id, True
    if value is not None:
        r.value_ru = value.strip()


def _option_tasks(db: Session, deal, pos: Position, o: LocalOption, user_id: str, quoted: bool = False) -> None:
    """Задачи на этапе расчёта: менеджеру — КП поставщиков, сервису — оценка установки, КД — утвердить стоимость."""
    existing = {t.block for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.done_at.is_(None))).all()}
    today = msk_today()
    specs = []
    if not quoted:   # D-149: стоимость и срок поставщика внесены при создании опции — запрашивать КП не нужно
        specs.append((Role.MANAGER, deal.manager_id, f"Запросить КП поставщиков опции «{o.name}» ({pos.designation})", f"local_option_quote:{o.id}", 2))
    if o.needs_install:
        specs.append((Role.SERVICE_HEAD, deal.service_head_id, f"Оценить время и стоимость установки опции «{o.name}» ({pos.designation})", f"local_option_install_est:{o.id}", 2))
    specs.append((Role.CD, None, f"Утвердить стоимость опции РФ «{o.name}» ({pos.designation})", f"local_option_approve:{o.id}", 2))
    from ..services.deal_service import _assignee
    from ..core.workflow import TaskSpec
    for role, assignee, title, block, days in specs:
        if block in existing:
            continue
        spec = TaskSpec(role, title, add_business_days(today, days), block)
        a = assignee or _assignee(db, deal, spec)
        db.add(Task(deal_id=deal.id, role=role.value, assignee_id=a, title=title, block=block, due=spec.due))
        notify(db, deal, a, "task_new", ["app"], f"{deal.number}: {title}")


@router.post("/positions/{pos_id}/local-options", status_code=201)
def add_option(deal_id: str, pos_id: str, body: LocalOptionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not user.can("local_options", 2):
        raise HTTPException(403)
    pos = _pos(db, deal, pos_id)
    if body.install_stage not in ("before_handover", "during_commissioning"):
        raise HTTPException(422, "Когда устанавливается: до передачи клиенту или во время ПНР")
    _check_vat(body.vat_rate)
    data = body.model_dump()
    o = LocalOption(deal_id=deal.id, position_id=pos.id, per_unit=True, **{k: v for k, v in data.items() if k not in PARAM_FIELDS})   # D-089: на 1 машину
    db.add(o)
    db.flush()
    _bind_param(db, pos, o, data)
    _option_tasks(db, deal, pos, o, user.id, quoted=bool(body.cost) and "supplier_lead_days" in body.model_fields_set)
    audit(db, user.id, deal.id, "local_option", o.id, "create", after=body.model_dump())
    db.commit()
    return serialize(o)


class Installation(BaseModel):
    installer: Literal["service", "contractor"]
    install_stage: Literal["during_commissioning", "before_handover"]
    install_days: int = Field(ge=0, le=36500, strict=True)
    install_cost_rub: float = Field(ge=0, allow_inf_nan=False)
    model_config = {"extra": "forbid"}


@router.put("/positions/{pos_id}/local-options/{opt_id}/installation")
def estimate_installation(deal_id: str, pos_id: str, opt_id: str, body: Installation, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from .common import can_fill_calculation
    if not user.has(Role.SERVICE_HEAD, Role.CD, Role.GD):
        raise HTTPException(403)
    deal = get_deal_or_404(db, deal_id, user)
    if not can_fill_calculation(user, deal):
        raise HTTPException(409, "Для изменения оценки верните сделку на доработку")
    return patch_option(deal_id, pos_id, opt_id, {**body.model_dump(), "needs_install": True}, db, user)


@router.patch("/positions/{pos_id}/local-options/{opt_id}")
def patch_option(deal_id: str, pos_id: str, opt_id: str, body: dict, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not user.can("local_options", 2):
        raise HTTPException(403)
    o = db.get(LocalOption, opt_id)
    _pos(db, deal, pos_id)
    if o is None or o.position_id != pos_id or o.deal_id != deal.id:
        raise HTTPException(404)
    allowed = (set(LocalOptionIn.model_fields) - set(PARAM_FIELDS)) | {"status"}
    if "vat_rate" in body:
        _check_vat(body["vat_rate"])
    before = serialize(o)
    old_param = o.tech_param_id
    for k, v in body.items():
        if k in allowed and k != "tech_param_id":
            setattr(o, k, v)
    if any(k in body for k in ("tech_param_id", *PARAM_FIELDS)):
        _bind_param(db, _pos(db, deal, pos_id), o, body)
        if old_param and old_param != o.tech_param_id:   # прежний параметр больше не «в РФ», если к нему не привязана другая опция
            from ..models import PositionTechParam
            other = db.scalars(select(LocalOption).where(LocalOption.tech_param_id == old_param, LocalOption.id != o.id)).first()
            r = db.get(PositionTechParam, old_param)
            if r is not None and other is None:
                r.local_ru = False
    if any(k in body for k in ("qty", "cost")):
        o.per_unit = True     # D-089: изменённые количество / стоимость — на 1 машину
    if body.get("status") == "approved" or body.get("approve"):
        if not user.has(Role.CD, Role.GD, Role.PURCHASING):
            raise HTTPException(403, "Стоимость опции утверждает КД (или закупки)")
        o.status, o.cost_approved_by = "approved", user.id
        from datetime import datetime, timezone
        for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.block == f"local_option_approve:{o.id}", Task.done_at.is_(None))).all():
            t.done_at = datetime.now(timezone.utc)
    if ("cost" in body and user.has(Role.MANAGER)) or (o.cost and "supplier_lead_days" in body):   # D-149: внесены стоимость и срок поставщика
        from datetime import datetime, timezone
        for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.block == f"local_option_quote:{o.id}", Task.done_at.is_(None))).all():
            t.done_at = datetime.now(timezone.utc)
    if {"install_days", "install_cost_rub"} <= body.keys() and user.has(Role.SERVICE_HEAD, Role.CD, Role.GD) and (
        body.keys() <= (set(Installation.model_fields) | {"needs_install"}) or o.install_days or o.install_cost_rub
    ):
        from datetime import datetime, timezone
        for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.block == f"local_option_install_est:{o.id}", Task.done_at.is_(None))).all():
            t.done_at = datetime.now(timezone.utc)
    audit(db, user.id, deal.id, "local_option", o.id, "update", {k: before.get(k) for k in body}, body)
    db.commit()
    return serialize(o)


@router.delete("/positions/{pos_id}/local-options/{opt_id}", status_code=204)
def delete_option(deal_id: str, pos_id: str, opt_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not user.can("local_options", 2):
        raise HTTPException(403)
    o = db.get(LocalOption, opt_id)
    if o and o.position_id == pos_id:
        from datetime import datetime, timezone
        for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.done_at.is_(None), Task.block.like(f"local_option_%:{o.id}"))).all():
            t.done_at = datetime.now(timezone.utc)
        db.delete(o)
        db.commit()
