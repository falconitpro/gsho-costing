"""Каталог оборудования (задача 7), типы машин, шаблоны технических характеристик и глоссарий (задача 4), история цен клиентам (задача 8)."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.files import safe_filename
from ..core.auth import CurrentUser, get_current_user
from ..core.files import file_response
from ..core.roles import Role
from ..db import get_db
from ..models import Position, EquipmentExecution, EquipmentModel, Factory, FactoryPriceHistory, Glossary, MachineSection, MachineType, TechParamTemplate
from ..services import catalog_service as cs, machine_catalog, tech_params_service as tps
from ..services.deal_service import audit
from .common import get_deal_or_404, serialize
from .machine_type_requests import gd_only
from ..core.clock import today as msk_today

router = APIRouter(prefix="/api", tags=["catalog"])


def _catalog_editor(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.can("catalog", 2):
        raise HTTPException(403, "Каталог правят КД и ЗГД")
    return user


# ------------------------------------------------------------------ дерево и модели

@router.get("/catalog/tree")
def catalog_tree(include_pending: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return cs.tree(db, include_pending=include_pending and user.can("catalog", 2))


@router.get("/catalog/models/{model_id}/card")
def model_card(model_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Карточка машины: исполнения с техническими характеристиками, фото и чертежами, опции РФ, регламенты;
    КД и ЗГД — цены и сроки завода, цены клиентам и аналитическая справка."""
    m = db.get(EquipmentModel, model_id)
    if m is None or m.status == "archived":
        raise HTTPException(404)
    return cs.model_card(db, m, with_prices=user.has(Role.CD, Role.GD, Role.ADMIN))


@router.get("/catalog/images/{attachment_id}")
def catalog_image(attachment_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Фото и чертежи исполнения каталога: доступны всем, кто видит каталог (не только участникам сделки-источника)."""
    import os
    from fastapi.responses import FileResponse, RedirectResponse
    from ..core.config import get_settings
    from ..models import Attachment
    used = any(im.get("attachment_id") == attachment_id for e in db.scalars(select(EquipmentExecution).where(EquipmentExecution.status != "archived")).all()
               for im in (e.images or []))
    att = db.get(Attachment, attachment_id) if used else None
    if att is None or att.folder == "04_cost":
        raise HTTPException(404)
    if att.scan_status in ("infected", "error", "pending"):
        raise HTTPException(410, "Файл заблокирован проверкой безопасности")
    s = get_settings()
    from ..core.download_audit import note
    note(entity_type="attachment", entity_id=att.id)
    if s.storage_provider == "s3":
        # короткая ссылка после проверки (04 §9): не сохранённый storage_url; inline — только для безопасных типов
        from .. import adapters
        from ..core.files import INLINE_TYPES
        inline = os.path.splitext(att.file_name)[1].lower() in INLINE_TYPES
        note(presigned=True, inline=inline)
        return RedirectResponse(adapters.storage(s).presigned(att.storage_path, att.file_name, inline=inline), status_code=307,
                                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    if s.storage_provider != "local":
        raise HTTPException(404)
    full = os.path.join(s.storage_local_root, att.storage_path)
    if not os.path.isfile(full):
        raise HTTPException(404)
    return file_response(full, att.file_name)


@router.get("/catalog/executions/{exec_id}")
def execution(exec_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    ex = db.get(EquipmentExecution, exec_id)
    if ex is None:
        raise HTTPException(404)
    d = serialize(ex)
    m = db.get(EquipmentModel, ex.model_id)
    d["model"] = serialize(m) if m else None
    if user.can("factory_price_history"):
        d["factory_prices"] = [serialize(h) for h in db.scalars(select(FactoryPriceHistory).where(FactoryPriceHistory.factory_id == m.factory_id, FactoryPriceHistory.model == m.model,
                                                                                                    cs.same_type(FactoryPriceHistory.machine_type, m.machine_type))
                                                                 .order_by(FactoryPriceHistory.on.desc()).limit(30)).all()] if m else []
    if user.can("client_price_history") and m:
        from ..models import ClientPriceHistory
        d["client_prices"] = [serialize(h) for h in db.scalars(select(ClientPriceHistory).where(ClientPriceHistory.model == m.model, cs.same_type(ClientPriceHistory.machine_type, m.machine_type)).order_by(ClientPriceHistory.on.desc()).limit(30)).all()]
    return d


class ExecutionDecision(BaseModel):
    approve: bool = True
    name: Optional[str] = None
    brand_name: Optional[str] = None


@router.post("/catalog/executions/{exec_id}/decision")
def execution_decision(exec_id: str, body: ExecutionDecision, db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    """КД или ЗГД подтверждает (или отклоняет) занесение исполнения в каталог; подтверждение одного закрывает задачу для обоих."""
    ex = db.get(EquipmentExecution, exec_id)
    if ex is None:
        raise HTTPException(404)
    cs.approve_execution(db, ex, user.id, body.approve, body.name, body.brand_name)
    audit(db, user.id, ex.source_deal_id, "equipment_execution", ex.id, "approve" if body.approve else "reject", after=body.model_dump())
    db.commit()
    return serialize(ex)


class ExecutionPatch(BaseModel):
    name: Optional[str] = None
    brand_name: Optional[str] = None
    tech_params: Optional[list[dict]] = None
    local_options: Optional[list[dict]] = None     # опции РФ: [{name, cost, currency, install_days}]
    images: Optional[list[dict]] = None            # порядок, подписи, вид; только уже приложенные файлы
    status: Optional[str] = None


@router.patch("/catalog/executions/{exec_id}")
def execution_patch(exec_id: str, body: ExecutionPatch, db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    ex = db.get(EquipmentExecution, exec_id)
    if ex is None:
        raise HTTPException(404)
    data = body.model_dump(exclude_none=True)
    if "name" in data and not data["name"].strip():
        raise HTTPException(422, "Укажите наименование исполнения")
    if body.tech_params is not None:
        rows = []
        for i, r in enumerate(body.tech_params, start=1):
            if not str(r.get("name_ru") or "").strip() and not str(r.get("code") or "").strip():
                continue                                   # пустая строка таблицы
            rows.append({**r, "no": i, "name_ru": str(r.get("name_ru") or "").strip()})
        data["tech_params"] = rows
    if body.images is not None:
        have = {im.get("attachment_id"): im for im in ex.images or []}
        data["images"] = [{**have[im["attachment_id"]], **{k: im[k] for k in ("caption", "kind") if k in im}}
                          for im in body.images if im.get("attachment_id") in have]
    if body.local_options is not None:
        data["local_options"] = [o for o in body.local_options if str(o.get("name") or "").strip()]
    before = {k: getattr(ex, k) for k in data if k not in ("tech_params", "images", "local_options")}
    for k, v in data.items():
        setattr(ex, k, v)
    if "tech_params" in data:
        ex.fingerprint = tps.fingerprint(data["tech_params"])
    for k, title in (("tech_params", "строк"), ("images", "файлов"), ("local_options", "опций")):
        if k in data:
            before[k], data[k] = "прежний перечень", f"{len(data[k])} {title}"
    audit(db, user.id, None, "equipment_execution", ex.id, "update", before, data)
    db.commit()
    return serialize(ex)


class ModelPatch(BaseModel):
    model: Optional[str] = None              # наименование модели
    machine_type: Optional[str] = None       # тип машины (новый тип заводится в справочник)
    machine_type_id: Optional[str] = None
    trademark: Optional[str] = None          # торговая марка завода
    brand_name: Optional[str] = None         # собственное наименование под брендом компании
    status: Optional[str] = None
    names: Optional[dict] = None
    default_hs_code: Optional[str] = None
    hs_info: Optional[dict] = None            # {description, duty_pct, vat_pct, util_applies}
    logistics_params: Optional[dict] = None   # {код: {name, value, unit}}
    maintenance_regulations: Optional[list[dict]] = None   # [{name, interval_hours, operations: [{name, hours}]}]
    default_hours_per_month: Optional[float] = None
    acceptance_checklist: Optional[list[dict]] = None   # чек-лист приёмки на заводе: [{group, item}]
    comment: str = ""                        # что и почему исправлено (в историю изменений)


MODEL_FIELD_TITLES = {"model": "модель", "machine_type": "тип машины", "trademark": "торговая марка", "brand_name": "наименование под брендом компании",
                      "status": "статус", "names": "наименования", "default_hs_code": "код ТН ВЭД", "name": "наименование исполнения",
                      "tech_params": "технические характеристики", "hs_info": "ТН ВЭД: описание и ставки", "logistics_params": "данные для логистики",
                      "maintenance_regulations": "регламенты ТО", "default_hours_per_month": "наработка в месяц", "acceptance_checklist": "чек-лист приёмки"}


@router.patch("/catalog/models/{model_id}")
def model_patch(model_id: str, body: ModelPatch, db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    """Корректировка модели каталога (КД, ЗГД): наименование, тип машины, торговая марка, наименование под брендом компании,
    код ТН ВЭД, статус. Каждое изменение — в историю модели (было / стало, кто, когда, комментарий)."""
    m = db.get(EquipmentModel, model_id)
    if m is None:
        raise HTTPException(404)
    data = body.model_dump(exclude_none=True)
    comment = data.pop("comment", "")
    if "model" in data:
        data["model"] = data["model"].strip()
        if not data["model"]:
            raise HTTPException(422, "Укажите наименование модели")
    if "machine_type_id" in data:
        mt = db.get(MachineType, data["machine_type_id"])
        from ..services.machine_binding import is_archived
        if is_archived(db, mt) and mt.id != m.machine_type_id:
            raise HTTPException(422, f"Тип «{mt.name}» в архиве. Выберите действующий тип каталога")
        if mt:
            data["machine_type"] = mt.name
    elif "machine_type" in data and data["machine_type"].strip():
        name = data["machine_type"].strip()
        from ..services.machine_binding import ensure_type, is_archived
        mt = ensure_type(db, name, user.id)      # D-352: новый тип — на утверждение ЗГД
        if is_archived(db, mt) and mt.id != m.machine_type_id and mt.name != m.machine_type:
            raise HTTPException(422, f"Тип «{mt.name}» в архиве. Выберите действующий тип каталога")
        data["machine_type"], data["machine_type_id"] = mt.name, mt.id
    if "model" in data or "machine_type" in data:   # D-269: одна машина = завод + наименование + модель
        from ..services.catalog_service import norm_name
        new_model, new_type = data.get("model", m.model), data.get("machine_type", m.machine_type)
        if any(norm_name(x.machine_type) == norm_name(new_type) for x in db.scalars(
                select(EquipmentModel).where(EquipmentModel.factory_id == m.factory_id, EquipmentModel.model == new_model, EquipmentModel.id != m.id)).all()):
            raise HTTPException(409, "У этого завода уже есть машина с таким наименованием и моделью — объедините дубли")
    if "maintenance_regulations" in data:
        data["maintenance_regulations"] = [r for r in data["maintenance_regulations"] if str(r.get("name") or "").strip() and float(r.get("interval_hours") or 0) > 0]
    if "acceptance_checklist" in data:
        data["acceptance_checklist"] = [{"group": str(x.get("group") or "Проверки").strip(), "item": str(x.get("item") or "").strip()}
                                        for x in data["acceptance_checklist"] if str(x.get("item") or "").strip()]
    if "hs_info" in data:
        data["hs_info"] = {**(m.hs_info or {}), **data["hs_info"]}
    if "status" in data and data["status"] not in ("approved", "pending", "archived"):
        raise HTTPException(422, "Статус: подтверждена, на проверке или в архиве")
    before = {k: getattr(m, k) for k in data if hasattr(m, k)}
    old_name, old_type = m.model, m.machine_type
    for k, v in data.items():
        setattr(m, k, v)
    m.approved_by = m.approved_by or user.id          # проверена вручную — автоматическая синхронизация из сделок больше не меняет тип и марку
    waiting = db.scalar(select(EquipmentExecution.id).where(EquipmentExecution.model_id == m.id, EquipmentExecution.status == "pending").limit(1))
    if m.status == "pending" and "status" not in data and not waiting:   # пока исполнение на подтверждении — правка не подтверждает модель
        m.status = "approved"
    if data.get("trademark"):
        cs.remember_trademark(db.get(Factory, m.factory_id), data["trademark"])
    if m.model != old_name or m.machine_type != old_type:   # история цен — к новой модели / наименованию (D-270)
        from ..models import ClientPriceHistory
        for h in db.scalars(select(FactoryPriceHistory).where(FactoryPriceHistory.factory_id == m.factory_id, FactoryPriceHistory.model == old_name,
                                                              cs.same_type(FactoryPriceHistory.machine_type, old_type))).all():
            h.model, h.machine_type = m.model, m.machine_type
        for h in db.scalars(select(ClientPriceHistory).where(ClientPriceHistory.factory_id == m.factory_id, ClientPriceHistory.model == old_name,
                                                             cs.same_type(ClientPriceHistory.machine_type, old_type))).all():
            h.model, h.machine_type = m.model, m.machine_type
    changed = {k: v for k, v in data.items() if before.get(k) != v}
    if changed:
        audit(db, user.id, None, "equipment_model", m.id, "update", {k: before.get(k) for k in changed}, changed, comment)
    db.commit()
    return serialize(m)


@router.get("/catalog/models/{model_id}/history")
def model_history(model_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """История изменений модели и её исполнений: когда, кто, что было и что стало, комментарий."""
    from ..models import AuditLog, Deal, User
    m = db.get(EquipmentModel, model_id)
    if m is None:
        raise HTTPException(404)
    ex_ids = [e.id for e in db.scalars(select(EquipmentExecution).where(EquipmentExecution.model_id == m.id)).all()]
    ex_names = {e.id: e.name for e in db.scalars(select(EquipmentExecution).where(EquipmentExecution.model_id == m.id)).all()}
    rows = db.scalars(select(AuditLog).where(((AuditLog.entity == "equipment_model") & (AuditLog.entity_id == m.id))
                                             | ((AuditLog.entity == "equipment_execution") & (AuditLog.entity_id.in_(ex_ids or ["-"]))))
                      .order_by(AuditLog.at.desc()).limit(300)).all()
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    deals = {d.id: d.number for d in db.scalars(select(Deal)).all()}
    actions = {"update": "изменение", "sync": "из сделки", "approve": "подтверждено", "reject": "отклонено", "merge": "объединение", "history": "использовано в сделке",
               "create": "создание", "archive": "в архив"}
    out = []
    for r in rows:
        fields = sorted(set((r.before or {}).keys()) | set((r.after or {}).keys()))
        changes = [{"field": MODEL_FIELD_TITLES.get(f, f), "before": (r.before or {}).get(f), "after": (r.after or {}).get(f)}
                   for f in fields if f not in ("approve", "tech_params", "machine_type_id", "names") and (r.before or {}).get(f) != (r.after or {}).get(f)]
        out.append({"at": r.at.isoformat() if r.at else None, "user": names.get(r.user_id, "система") if r.user_id else "система",
                    "object": "модель" if r.entity == "equipment_model" else f"исполнение «{ex_names.get(r.entity_id, '')}»",
                    "action": actions.get(r.action, r.action), "changes": changes, "comment": r.comment or "",
                    "deal": deals.get(r.deal_id) if r.deal_id else None})
    return out


class MergeIn(BaseModel):
    into_id: str


@router.post("/catalog/executions/{exec_id}/merge")
def execution_merge(exec_id: str, body: MergeIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    """Объединение дублей исполнений: ссылки позиций и истории цен переносятся в целевое исполнение, дубль — в архив."""
    from ..models import ClientPriceHistory, Position
    src, dst = db.get(EquipmentExecution, exec_id), db.get(EquipmentExecution, body.into_id)
    if src is None or dst is None or src.id == dst.id:
        raise HTTPException(404 if src is None or dst is None else 422, "Исполнение не найдено" if src is None or dst is None else "Нельзя объединить с самим собой")
    moved = 0
    for model in (Position, FactoryPriceHistory, ClientPriceHistory):
        for row in db.scalars(select(model).where(model.execution_id == src.id)).all():
            row.execution_id, moved = dst.id, moved + 1
    if not dst.brand_name and src.brand_name:
        dst.brand_name = src.brand_name
    src.status = "archived"
    audit(db, user.id, None, "equipment_execution", src.id, "merge", after={"into": dst.id, "moved_refs": moved})
    db.commit()
    return {"merged": src.id, "into": dst.id, "moved_refs": moved}


@router.post("/catalog/models/{model_id}/merge")
def model_merge(model_id: str, body: MergeIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    """Объединение дублей моделей (например, «XDR-80T» и «XDR80T»): исполнения и история цен завода переходят к целевой модели."""
    from ..models import ClientPriceHistory
    src, dst = db.get(EquipmentModel, model_id), db.get(EquipmentModel, body.into_id)
    if src is None or dst is None or src.id == dst.id:
        raise HTTPException(404 if src is None or dst is None else 422, "Модель не найдена" if src is None or dst is None else "Нельзя объединить с самой собой")
    ex_moved = 0
    for ex in db.scalars(select(EquipmentExecution).where(EquipmentExecution.model_id == src.id)).all():
        ex.model_id, ex_moved = dst.id, ex_moved + 1
    hist = 0
    for h in db.scalars(select(FactoryPriceHistory).where(FactoryPriceHistory.factory_id == src.factory_id, FactoryPriceHistory.model == src.model,
                                                          cs.same_type(FactoryPriceHistory.machine_type, src.machine_type))).all():
        h.factory_id, h.model, h.machine_type, hist = dst.factory_id, dst.model, dst.machine_type, hist + 1
    for h in db.scalars(select(ClientPriceHistory).where(ClientPriceHistory.factory_id == src.factory_id, ClientPriceHistory.model == src.model,
                                                         cs.same_type(ClientPriceHistory.machine_type, src.machine_type))).all():
        h.model, h.machine_type = dst.model, dst.machine_type
    if not dst.brand_name and src.brand_name:
        dst.brand_name = src.brand_name
    src.status = "archived"
    audit(db, user.id, None, "equipment_model", src.id, "merge", after={"into": dst.id, "executions": ex_moved, "factory_prices": hist})
    db.commit()
    return {"merged": src.id, "into": dst.id, "executions": ex_moved, "factory_prices": hist}


@router.get("/catalog/archive")
def catalog_archive(db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    """Архив каталога (объединённые и архивированные модели/исполнения) — для восстановления."""
    return {"models": [serialize(m) for m in db.scalars(select(EquipmentModel).where(EquipmentModel.status == "archived")).all()],
            "executions": [serialize(e) for e in db.scalars(select(EquipmentExecution).where(EquipmentExecution.status == "archived")).all()]}


@router.get("/catalog/price-reference")
def price_reference(factory_id: str, model: str, execution_id: str = "", machine_type: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Справка при вводе позиции: последние цены и сроки производства завода (менеджер, КД, ЗГД) и цены клиентам (КД, ЗГД)."""
    from ..models import ClientPriceHistory
    out: dict = {"factory_prices": None, "client_prices": None}
    if user.can("factory_price_history"):
        q = select(FactoryPriceHistory).where(FactoryPriceHistory.factory_id == factory_id, FactoryPriceHistory.model == model,
                                              cs.same_type(FactoryPriceHistory.machine_type, machine_type))   # D-270
        out["factory_prices"] = [{"on": h.on, "unit_price": h.unit_price, "currency": h.currency, "basis": h.basis, "production_term": h.production_term,
                                  "source": h.source, "deal_id": h.deal_id}
                                 for h in db.scalars(q.order_by(FactoryPriceHistory.on.desc()).limit(5)).all()]
    if user.can("client_price_history"):
        q = select(ClientPriceHistory).where(ClientPriceHistory.model == model, cs.same_type(ClientPriceHistory.machine_type, machine_type))
        if execution_id:
            q = q.where(ClientPriceHistory.execution_id == execution_id)
        out["client_prices"] = [{"on": h.on, "client_id": h.client_id, "deal_number": h.deal_number, "unit_price_rub": h.unit_price_rub, "qty": h.qty,
                                 "outcome": h.outcome, "kp_brand": h.kp_brand}
                                for h in db.scalars(q.order_by(ClientPriceHistory.on.desc()).limit(5)).all()]
    return out


# ------------------------------------------------------------------ добавление оборудования прямо в каталог

def _catalog_contributor(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.has(Role.MANAGER, Role.CD, Role.GD):
        raise HTTPException(403, "Добавлять оборудование в каталог могут менеджер, КД и ЗГД")
    return user


class EquipmentIn(BaseModel):
    factory_id: Optional[str] = None
    factory_name: str = ""
    factory_address: str = ""
    machine_type: str = ""
    trademark: str = ""
    model: str
    execution_name: str = ""
    brand_name: str = ""
    tech_params: list[dict] = Field(default_factory=list)
    logistics_params: dict = Field(default_factory=dict)
    unit_price: Optional[float] = None
    currency: str = "CNY"
    basis: str = ""
    production_term: dict = Field(default_factory=dict)
    comment: str = ""


def _added(ex: EquipmentExecution, created: bool, editor: bool) -> dict:
    return {**serialize(ex), "created": created,
            "message": ("Добавлено в каталог" if editor else "Отправлено на подтверждение КД/ЗГД") if created else "Такое исполнение уже есть в каталоге — добавлена запись истории цен"}


@router.post("/catalog/equipment", status_code=201)
def catalog_add(body: EquipmentIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_contributor)):
    """Добавить оборудование вручную: завод → тип → модель → исполнение с техническими характеристиками и ценой.
    Менеджер — на подтверждение КД/ЗГД; КД и ЗГД — сразу в каталог."""
    editor = user.can("catalog", 2)
    try:
        ex, created = cs.add_equipment(db, body.model_dump(), user, editor)
    except ValueError as e:
        raise HTTPException(422, str(e))
    db.commit()
    return _added(ex, created, editor)


def _tmp_upload(file: UploadFile) -> str:
    import os
    import shutil
    import tempfile
    d = tempfile.mkdtemp()
    path = os.path.join(d, safe_filename(file.filename, "table.xlsx"))
    with open(path, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return path


@router.post("/catalog/equipment/import/preview")
async def catalog_import_preview(file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_contributor)):
    """Предпросмотр файла: опросник RFQ одной машины (kind=rfq — данные для формы добавления) или список моделей (kind=list)."""
    import os
    import shutil
    from ..services.rfq_import import parse_rfq
    path = _tmp_upload(file)
    try:
        parsed = None
        if (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
            try:
                parsed = parse_rfq(path).apply_l_codes(tps.l_codes(db))
            except Exception:
                parsed = None
        if parsed is not None and len(parsed.fields) >= 20 and parsed.position.get("model"):
            pos = parsed.position
            rows = tps.rfq_rows(db, parsed, pos.get("machine_type") or "")
            return {"kind": "rfq", "item": {
                "factory_name": parsed.header.get("factory_name") or "", "factory_address": parsed.header.get("factory_address") or "",
                "machine_type": pos.get("machine_type") or "", "model": str(pos.get("model") or ""), "unit_price": pos.get("unit_price"),
                "currency": pos.get("currency") or "CNY", "basis": pos.get("basis") or "",
                "production_term": {"value": int(pos["production_days"]), "unit": "calendar_days"} if pos.get("production_days") else {},
                "tech_params": rows, "logistics_params": parsed.logistics_params},
                "messages": [{"severity": e.severity, "message": e.message} for e in parsed.errors],
                "filled": sum(1 for r in rows if r["value_ru"]), "total": len(rows)}
        sheets = tps.read_table(path, file.filename or "")
        return {"kind": "list", "sheets": [{"name": sh["name"], "rows": sh["rows"][:200], "total_rows": len(sh["rows"]),
                                            "mapping": cs.guess_list_mapping(sh["rows"])} for sh in sheets],
                "columns": [{"key": k, "title": t} for k, t in (("factory", "Завод"), ("machine_type", "Тип машины"), ("model", "Модель"),
                            ("execution", "Исполнение"), ("brand_name", "Наименование под брендом"), ("unit_price", "Цена"),
                            ("currency", "Валюта"), ("basis", "Базис"), ("production_days", "Срок производства, дн"))]}
    except Exception as e:
        raise HTTPException(422, f"Не удалось прочитать файл: {e}")
    finally:
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)


@router.post("/catalog/equipment/import/apply")
async def catalog_import_apply(file: UploadFile = File(...), mapping: str = Form(...), default_factory_id: str = Form(""),
                               db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_contributor)):
    """Список моделей из таблицы: по строке — модель/исполнение каталога (и цена в истории цен завода, если указана)."""
    import json
    import os
    import shutil
    editor = user.can("catalog", 2)
    mp = json.loads(mapping)
    cols = {k: int(v) for k, v in (mp.get("columns") or {}).items() if v not in (None, "")}
    if "model" not in cols:
        raise HTTPException(422, "Укажите столбец «Модель»")
    if "factory" not in cols and not default_factory_id:
        raise HTTPException(422, "Укажите столбец «Завод» или выберите завод для всего списка")
    path = _tmp_upload(file)
    try:
        sheets = tps.read_table(path, file.filename or "")
        sheet = next((x for x in sheets if x["name"] == mp.get("sheet")), sheets[0])
        sel = set(mp.get("selected_rows") or []) or None
        added, existing, errors = [], 0, []
        for i in range(int(mp.get("first_row") or 0), len(sheet["rows"])):
            if sel is not None and i not in sel:
                continue
            row = sheet["rows"][i]
            cell = lambda k: (str(row[cols[k]]).strip() if k in cols and cols[k] < len(row) and row[cols[k]] not in (None, "") else "")
            if not cell("model"):
                continue
            try:
                ex, created = cs.add_equipment(db, {"factory_id": None if cell("factory") else default_factory_id, "factory_name": cell("factory"),
                                                    "machine_type": cell("machine_type"), "model": cell("model"), "trademark": cell("trademark"), "execution_name": cell("execution"),
                                                    "brand_name": cell("brand_name"), "unit_price": cell("unit_price") or None,
                                                    "currency": cell("currency") or "CNY", "basis": cell("basis"),
                                                    "production_days": cell("production_days") or None}, user, editor)
                if created:
                    added.append({"id": ex.id, "model": cell("model"), "status": ex.status})
                else:
                    existing += 1
            except ValueError as e:
                errors.append({"row": i, "message": str(e)})
        db.commit()
        return {"added": added, "existing": existing, "errors": errors,
                "message": f"Добавлено {len(added)}" + ("" if editor else " (на подтверждение КД/ЗГД)") + (f", уже были в каталоге: {existing}" if existing else "")}
    finally:
        shutil.rmtree(os.path.dirname(path), ignore_errors=True)


# ------------------------------------------------------------------ типы машин

class MachineTypeIn(BaseModel):
    name: str
    name_zh: str = ""
    section_id: Optional[str] = None     # D-313: раздел классификатора; без раздела вид в заявках не предлагается


def _type_out(t: MachineType, sections: dict[str, MachineSection]) -> dict:
    d = serialize(t)
    sec = sections.get(t.section_id or "")
    d["section_code"], d["section_name"] = (sec.code, sec.name) if sec else ("", "")
    from ..services.machine_binding import archive_section
    d["archived"] = t.status == "archived" or archive_section(sec)      # D-355: и типы архивного раздела
    return d


def _sections(db: Session) -> dict[str, MachineSection]:
    return {s.id: s for s in db.scalars(select(MachineSection)).all()}


@router.get("/refs/machine-types")
def machine_types(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Виды машин: по разделам классификатора (порядок раздела, номер позиции), затем виды без раздела (прежние)."""
    secs = _sections(db)
    rows = db.scalars(select(MachineType)).all()
    key = lambda t: (0, secs[t.section_id].sort, t.no or 10**6, t.name.lower()) if t.section_id in secs else (1, 0, 0, t.name.lower())
    return [_type_out(t, secs) for t in sorted(rows, key=key)]


@router.post("/refs/machine-types", status_code=201)
def create_machine_type(body: MachineTypeIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-352: новый тип предлагает любой, кто работает с каталогом; утверждает только ЗГД (свой тип — сразу, код — при утверждении)."""
    from ..services import machine_binding as mb
    t, _ = mb.propose(db, user, body.name, body.section_id, name_zh=body.name_zh, justification="предложен в каталоге")
    db.commit()
    return _type_out(t, _sections(db))


class MachineTypePatch(BaseModel):
    name_zh: Optional[str] = None
    section_id: Optional[str] = None     # перенос в другой раздел или привязка прежнего вида к классификатору


@router.patch("/refs/machine-types/{type_id}")
def patch_machine_type(type_id: str, body: MachineTypePatch, db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    """D-313: КД / ЗГД — китайское название, раздел. При переносе вид становится последним в новом разделе,
    номера в прежнем разделе выстраиваются заново без пропусков."""
    t = db.get(MachineType, type_id)
    if t is None:
        raise HTTPException(404)
    before = serialize(t)
    if body.name_zh is not None:
        t.name_zh = body.name_zh.strip()
    if body.section_id is not None and body.section_id != t.section_id:
        if t.section_id is None and not user.has(Role.GD):   # D-352: тип попадает в каталог заявок только решением ЗГД
            raise HTTPException(403, "Включить прежний тип в классификатор может только ЗГД")
        sec = db.get(MachineSection, body.section_id)
        if sec is None:
            raise HTTPException(422, "Раздел не найден")
        old = db.get(MachineSection, t.section_id) if t.section_id else None
        t.no = machine_catalog.next_no(db, sec)
        t.section_id, t.code = sec.id, machine_catalog.type_code(sec.code, t.no)
        if old is not None:
            machine_catalog.renumber(db, old)
    audit(db, user.id, None, "machine_type", t.id, "update", before=before, after=serialize(t))
    db.commit()
    return _type_out(t, _sections(db))


# ------------------------------------------------------------------ разделы классификатора (D-313)

class MachineSectionIn(BaseModel):
    code: str
    name: str
    name_zh: str = ""


class MachineSectionPatch(BaseModel):
    name: Optional[str] = None
    name_zh: Optional[str] = None
    sort: Optional[int] = None


@router.get("/refs/machine-sections")
def machine_sections(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    counts = dict(db.execute(select(MachineType.section_id, func.count()).where(MachineType.section_id.is_not(None), MachineType.status != "archived").group_by(MachineType.section_id)).all())
    from ..services.machine_binding import archive_section
    return [{**serialize(s), "types": counts.get(s.id, 0), "archived": archive_section(s)} for s in db.scalars(select(MachineSection).order_by(MachineSection.sort, MachineSection.name)).all()]


@router.post("/refs/machine-sections", status_code=201)
def create_machine_section(body: MachineSectionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    import re
    code = body.code.strip().upper()
    name = " ".join(body.name.split())
    if not re.fullmatch(r"[А-ЯЁA-Z][А-ЯЁA-Z0-9]{1,15}", code):
        raise HTTPException(422, "Код раздела — буквы и цифры, 2–16 знаков (например, БУР)")
    if not name:
        raise HTTPException(422, "Укажите название раздела")
    if db.scalar(select(MachineSection).where((MachineSection.code == code) | (func.lower(MachineSection.name) == name.lower()))):
        raise HTTPException(409, "Раздел с таким кодом или названием уже есть")
    sec = MachineSection(code=code, name=name, name_zh=body.name_zh.strip(), sort=(db.scalar(select(func.max(MachineSection.sort))) or 0) + 1)
    db.add(sec)
    db.flush()
    audit(db, user.id, None, "machine_section", sec.id, "create", after=serialize(sec))
    db.commit()
    return {**serialize(sec), "types": 0}


@router.patch("/refs/machine-sections/{section_id}")
def patch_machine_section(section_id: str, body: MachineSectionPatch, db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    sec = db.get(MachineSection, section_id)
    if sec is None:
        raise HTTPException(404)
    before = serialize(sec)
    if body.name is not None:
        name = " ".join(body.name.split())
        if not name:
            raise HTTPException(422, "Укажите название раздела")
        if db.scalar(select(MachineSection).where(func.lower(MachineSection.name) == name.lower(), MachineSection.id != sec.id)):
            raise HTTPException(409, "Раздел с таким названием уже есть")
        sec.name = name
    if body.name_zh is not None:
        sec.name_zh = body.name_zh.strip()
    if body.sort is not None:
        sec.sort = body.sort
    audit(db, user.id, None, "machine_section", sec.id, "update", before=before, after=serialize(sec))
    db.commit()
    return serialize(sec)


@router.delete("/refs/machine-sections/{section_id}", status_code=204)
def delete_machine_section(section_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(gd_only)):
    """D-353: удалить пустой раздел (без видов, в том числе архивных, и без заявок)."""
    from ..models import MachineTypeRequest
    sec = db.get(MachineSection, section_id)
    if sec is None:
        raise HTTPException(404)
    if db.scalar(select(MachineType.id).where(MachineType.section_id == sec.id).limit(1)):
        raise HTTPException(409, "В разделе есть виды, в том числе в архиве. Сначала перенесите их")
    if db.scalar(select(MachineTypeRequest.id).where(MachineTypeRequest.section_id == sec.id).limit(1)):
        raise HTTPException(409, "По разделу есть заявки на типы: он остаётся для истории")
    audit(db, user.id, None, "machine_section", sec.id, "delete", before=serialize(sec))
    db.delete(sec)
    db.commit()


@router.post("/refs/machine-types/{type_id}/archive")
def archive_machine_type(type_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(gd_only)):
    """D-353: убрать тип из выбора, не меняя сделок."""
    return _archive(db, type_id, user, True)


@router.post("/refs/machine-types/{type_id}/restore")
def restore_machine_type(type_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(gd_only)):
    return _archive(db, type_id, user, False)


def _archive(db: Session, type_id: str, user: CurrentUser, on: bool) -> dict:
    from ..services import machine_binding as mb
    t = db.get(MachineType, type_id, with_for_update=True)
    if t is None:
        raise HTTPException(404)
    (mb.archive if on else mb.restore)(db, t, user)
    db.commit()
    return _type_out(t, _sections(db))


def _type_request(db: Session, t: MachineType, user: CurrentUser):
    """Открытая заявка типа; у типа, заведённого до D-352, — создаётся."""
    from ..models import MachineTypeRequest
    r = db.scalars(select(MachineTypeRequest).where(MachineTypeRequest.type_id == t.id, MachineTypeRequest.kind == "new",
                                                    MachineTypeRequest.status.in_(("pending", "returned"))).with_for_update()).first()
    if r is None:
        if t.status != "pending":
            raise HTTPException(409, "Тип уже утверждён")
        r = MachineTypeRequest(kind="new", type_id=t.id, name=t.name, section_id=t.section_id, requested_by=t.proposed_by)
        db.add(r)
        db.flush()
    return r


@router.post("/refs/machine-types/{type_id}/approve")
def approve_machine_type(type_id: str, body: Optional[MachineTypeIn] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(gd_only)):
    """Утвердить тип (только ЗГД), при необходимости исправив название и раздел."""
    from ..services import machine_binding as mb
    t = db.get(MachineType, type_id)
    if t is None:
        raise HTTPException(404)
    mb.approve(db, _type_request(db, t, user), user, body.name if body else "", body.section_id if body else None, body.name_zh if body else "")
    db.commit()
    return serialize(t)


class MachineTypeReject(BaseModel):
    replace_with: Optional[str] = None     # id существующего типа: позиции с отклонённым типом получают его
    comment: str = ""


@router.post("/refs/machine-types/{type_id}/reject")
def reject_machine_type(type_id: str, body: MachineTypeReject, db: Session = Depends(get_db), user: CurrentUser = Depends(gd_only)):
    from ..services import machine_binding as mb
    t = db.get(MachineType, type_id)
    if t is None:
        raise HTTPException(404)
    if t.status != "pending":
        raise HTTPException(409, "Отклонить можно только тип на утверждении")
    used = db.scalar(select(func.count()).select_from(Position).where((Position.machine_type_id == t.id) | (Position.machine_type == t.name))) or 0
    r = _type_request(db, t, user)
    if body.replace_with:
        mb.replace(db, r, user, body.replace_with, body.comment)
    else:
        mb.reject(db, r, user, body.comment)
    db.commit()
    return {"ok": True, "replaced": used}


# ------------------------------------------------------------------ шапка заявки (D-071): общая для всех сделок, правят КД и ЗГД

@router.get("/refs/request-header")
def request_header(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services import request_header as rh
    return {"rows": rh.rows(db)}


@router.put("/refs/request-header")
def save_request_header(rows: list[dict], db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    from ..services import request_header as rh
    from ..services import settings_service
    val = rh.normalize(rows)
    if not val:
        raise HTTPException(422, "В шапке нет ни одного поля")
    settings_service.set_value(db, "request_header_rows", val, user.id, "шапка заявки")
    db.commit()
    return {"rows": len(val)}


# ------------------------------------------------------------------ шаблоны технических характеристик (обязательность задают КД/ЗГД)

class TemplateRowIn(BaseModel):
    id: Optional[str] = None
    no: int
    code: str = ""
    name_ru: str
    name_zh: str = ""
    unit: str = ""
    required: bool = False
    section: str = ""


def _tpl_rows(db: Session, machine_type_id: str) -> tuple[list[dict], bool]:
    """Строки шаблона по типу (или общего, если своего нет); блок — раздел, для строк RFQ без блока — по коду (D-070)."""
    rows = []
    if machine_type_id:
        rows = db.scalars(select(TechParamTemplate).where(TechParamTemplate.machine_type_id == machine_type_id).order_by(TechParamTemplate.no)).all()
    inherited = bool(machine_type_id) and not rows
    if not rows:
        rows = tps.ensure_general_template(db)
        db.commit()
    out = [serialize(r) for r in rows]
    for r in out:
        r["section"] = tps.block_name(r.get("code") or "", r.get("section") or "")
    return out, inherited


@router.get("/refs/tech-param-templates")
def templates(machine_type_id: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    rows, inherited = _tpl_rows(db, machine_type_id)
    return {"machine_type_id": (machine_type_id or None) if not inherited else None, "rows": rows, "inherited": inherited}


@router.get("/refs/tech-param-templates/file")
def template_file(machine_type_id: str = "", kind: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Шаблон в Excel — поправить в таблице и загрузить обратно (D-070); kind=header — шапка заявки (D-071)."""
    import os
    import tempfile
    from ..services import template_excel
    if kind == "header":
        from ..services import request_header as rh
        rows, mt, name = rh.rows(db), None, "Шапка заявки.xlsx"
    else:
        rows, _ = _tpl_rows(db, machine_type_id)
        mt = db.get(MachineType, machine_type_id) if machine_type_id else None
        name = f"Шаблон ТХ — {mt.name if mt else 'общий'}.xlsx"
    path = os.path.join(tempfile.mkdtemp(), "template.xlsx")
    template_excel.export(rows, path, name[:-5])
    return file_response(path, name, inline=False)


@router.post("/refs/tech-param-templates/parse")
async def template_parse(file: UploadFile = File(...), user: CurrentUser = Depends(_catalog_editor)):
    """Разбор файла Excel в строки шаблона — без сохранения: строки открываются в редакторе, их можно поправить и сохранить."""
    from ..services import template_excel
    if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(422, "Нужен файл Excel (.xlsx)")
    path = _tmp_upload(file)
    try:
        res = template_excel.parse(path)
    except Exception as e:   # повреждённый или не тот файл
        raise HTTPException(422, f"Не удалось прочитать файл: {e}")
    if not res["rows"]:
        raise HTTPException(422, "В файле не найдено ни одного параметра")
    return res


@router.put("/refs/tech-param-templates")
def save_template(rows: list[TemplateRowIn], machine_type_id: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    mt_id = machine_type_id or None
    existing = db.scalars(select(TechParamTemplate).where(TechParamTemplate.machine_type_id == mt_id)).all()
    by_id = {r.id: r for r in existing}
    keep = set()
    rows = [r for r in rows if r.name_ru.strip()]          # пустые строки не сохраняются
    if not rows:
        raise HTTPException(422, "В шаблоне нет ни одного параметра")
    for i, r in enumerate(rows, 1):                      # порядок — как на экране (D-070)
        r.no, r.name_ru, r.section = i, r.name_ru.strip(), r.section.strip()[:255]
        row = by_id.get(r.id) if r.id else None
        if row is None:
            row = TechParamTemplate(machine_type_id=mt_id, **r.model_dump(exclude={"id"}))
            db.add(row)
            db.flush()
        else:
            for k, v in r.model_dump(exclude={"id"}).items():
                setattr(row, k, v)
        keep.add(row.id)
    for row in existing:
        if row.id not in keep:
            db.delete(row)
    audit(db, user.id, None, "tech_param_template", mt_id or "general", "save", after={"rows": len(rows)})
    db.commit()
    return {"rows": len(rows)}


# ------------------------------------------------------------------ глоссарий

class GlossaryIn(BaseModel):
    term_ru: str
    term_zh: str
    kind: str = "param"
    status: str = "confirmed"


@router.get("/refs/glossary")
def glossary(q: str = "", status: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if not user.can("glossary"):
        raise HTTPException(403)
    stmt = select(Glossary).order_by(Glossary.status.desc(), Glossary.term_ru)
    if q:
        stmt = stmt.where((Glossary.term_ru.ilike(f"%{q}%")) | (Glossary.term_zh.ilike(f"%{q}%")))
    if status:
        stmt = stmt.where(Glossary.status == status)
    return [serialize(g) for g in db.scalars(stmt.limit(500)).all()]


@router.post("/refs/glossary", status_code=201)
def glossary_upsert(body: GlossaryIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if not user.can("glossary", 2):
        raise HTTPException(403)
    g = db.scalar(select(Glossary).where(Glossary.term_ru == body.term_ru, Glossary.kind == body.kind))
    if g is None:
        g = Glossary(**body.model_dump(), changed_by=user.id)
        db.add(g)
    else:
        g.term_zh, g.status, g.changed_by = body.term_zh, body.status, user.id
    db.commit()
    return serialize(g)


@router.post("/refs/glossary/{gid}/confirm")
def glossary_confirm(gid: str, term_zh: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Подтверждение машинного перевода человеком — после этого термин используется при переводе."""
    if not user.can("glossary", 2):
        raise HTTPException(403)
    g = db.get(Glossary, gid)
    if g is None:
        raise HTTPException(404)
    if term_zh:
        g.term_zh = term_zh
    g.status, g.changed_by = "confirmed", user.id
    db.commit()
    return serialize(g)


@router.delete("/refs/glossary/{gid}", status_code=204)
def glossary_delete(gid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if not user.can("glossary", 2):
        raise HTTPException(403)
    g = db.get(Glossary, gid)
    if g:
        db.delete(g)
        db.commit()


# ------------------------------------------------------------------ пополнение каталога из КП (сделка)

@router.get("/deals/{deal_id}/catalog/candidates")
def candidates(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    return cs.catalog_candidates(db, deal)


class ProposeIn(BaseModel):
    position_ids: list[str]
    names: dict[str, str] = Field(default_factory=dict)


@router.post("/deals/{deal_id}/catalog/propose")
def propose(deal_id: str, body: ProposeIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Менеджер подтверждает состав для занесения → исполнения «на проверке» и задача КД/ЗГД."""
    deal = get_deal_or_404(db, deal_id, user)
    if not (user.has(Role.GD, Role.CD) or (user.acts_as_manager(deal))):
        raise HTTPException(403)
    created = cs.propose(db, deal, body.position_ids, body.names, user.id)
    audit(db, user.id, deal.id, "catalog", deal.id, "propose", after={"executions": [e.id for e in created]})
    db.commit()
    return {"created": [serialize(e) for e in created]}


@router.get("/catalog/pending")
def pending(db: Session = Depends(get_db), user: CurrentUser = Depends(_catalog_editor)):
    """Очередь на подтверждение для КД/ЗГД."""
    rows = db.scalars(select(EquipmentExecution).where(EquipmentExecution.status == "pending").order_by(EquipmentExecution.created_at)).all()
    out = []
    for e in rows:
        m = db.get(EquipmentModel, e.model_id)
        out.append({**serialize(e), "model": m.model if m else "", "factory_id": m.factory_id if m else None})
    return out


# ------------------------------------------------------------------ заявка клиенту из каталога

class DealFromCatalogIn(BaseModel):
    client_id: str
    qty: int = 1
    site: str = ""
    region: str = ""
    contact: str = ""
    kp_due: Optional[str] = None
    priority: str = "normal"
    comment: str = ""
    manager_id: Optional[str] = None          # КД / ЗГД могут назначить менеджера сделки
    machine_type_id: Optional[str] = None     # D-355: если у модели нет действующего типа каталога


@router.post("/catalog/executions/{exec_id}/create-deal", status_code=201)
def create_deal_from_catalog(exec_id: str, body: DealFromCatalogIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Новая заявка клиенту по выбранной машине каталога: позиция с техническими характеристиками исполнения, фото и чертежами,
    опциями РФ, данными для логиста, кодом ТН ВЭД, последними ценой и сроком завода."""
    from datetime import date as _date
    from ..models import Client, Deal, FeedEntry, Position, User
    from ..services.deal_service import next_number
    from .common import deal_payload
    from .deals import _production_days, ensure_default_variant
    if not user.has(Role.MANAGER, Role.CD, Role.GD):
        raise HTTPException(403, "Заявку создают менеджер, КД или ЗГД")
    ex = db.get(EquipmentExecution, exec_id)
    if ex is None or ex.status == "archived":
        raise HTTPException(404, "Исполнение не найдено")
    if ex.status != "approved":
        raise HTTPException(409, "Исполнение ещё не подтверждено КД / ЗГД")
    model = db.get(EquipmentModel, ex.model_id)
    if db.get(Client, body.client_id) is None:
        raise HTTPException(400, "Клиент не найден")
    manager_id = user.id
    if body.manager_id and user.has(Role.CD, Role.GD):
        m = db.get(User, body.manager_id)
        if m is None or "manager" not in (m.roles or []):
            raise HTTPException(422, "Менеджер не найден")
        manager_id = m.id
    kp_due = _date.fromisoformat(body.kp_due) if body.kp_due else None
    from ..services import machine_binding as mb
    own = mb.by_name(db, model.machine_type, pending=True)      # D-355: без действующего типа модели его выбирают в форме
    mt, treq = mb.for_new_deal(db, body.machine_type_id or (own.id if own else None))
    deal = Deal(machine_type_id=mt.id, number=next_number(db, msk_today().year), manager_id=manager_id, client_id=body.client_id, site=body.site, region=body.region,
                contact=body.contact, kp_due=kp_due, priority=body.priority, requested_at=msk_today())
    db.add(deal)
    db.flush()
    h = db.scalars(select(FactoryPriceHistory).where(FactoryPriceHistory.factory_id == model.factory_id, FactoryPriceHistory.model == model.model,
                                                     cs.same_type(FactoryPriceHistory.machine_type, model.machine_type))
                   .order_by(FactoryPriceHistory.on.desc())).first()
    term = (h.production_term if h and h.production_term else {}) or {}
    if treq is not None:
        mb.link_deal(db, treq, deal, user)
    pos = Position(deal_id=deal.id, factory_id=model.factory_id, model=model.model, machine_type=mt.name, machine_type_id=mt.id, trademark=model.trademark or "",
                   qty=max(body.qty, 1), unit_price=h.unit_price if h else 0.0, currency=h.currency if h else "CNY", basis=(h.basis if h and h.basis else "FCA"),
                   production_term=({**term, "source": "catalog", "set_by": user.id, "set_at": msk_today().isoformat(), "comment": "", "fixed": False} if term else {}),
                   production_days=_production_days(term, 90) if term else 90, execution_id=ex.id,
                   factory_payments_offer=(h.factory_payments if h else []) or [], tech_params={"_source_file": "каталог"},
                   logistics_params=dict(model.logistics_params or {}))
    pos.price_reference = {"last_price": h.unit_price if h else None, "on": h.on.isoformat() if h else None, "currency": h.currency if h else None,
                           "deviation_pct": 0 if h else None, "needs_comment": False, "comment": "цена из каталога" if h else "", "history": []}
    db.add(pos)
    db.flush()
    tps.init_position_rows(db, pos, user.id)
    done = cs.apply_execution_to_position(db, deal, pos, user.id)
    db.refresh(deal)
    ensure_default_variant(db, deal)
    note = f"Заявка создана из каталога: {model.trademark + ' ' if model.trademark and not model.model.startswith(model.trademark) else ''}{model.model} — {ex.name}"
    db.add(FeedEntry(deal_id=deal.id, kind="system", subject=note, body=body.comment, user_id=user.id))
    audit(db, user.id, deal.id, "deal", deal.id, "create", after={"from_catalog": ex.id, "qty": body.qty, **{k: v for k, v in done.items()}})
    db.commit()
    db.refresh(deal)
    return {**deal_payload(deal, user), "from_catalog": done, "price_known": h is not None}



@router.get("/catalog/search")
def catalog_search(q: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Единый поиск Каталога (J-a, D-197): модели и исполнения ГШО, запчасти (артикул, OEM, кросс-номер, название),
    техника других производителей и — при доступе к парку — машины клиентов по серийному номеру.
    Номера сравниваются без пробелов, дефисов, точек и регистра («BH 0001» = «bh-0001»); у каждой находки — причина
    совпадения (match). Порядок: полное совпадение номера → начало → вхождение."""
    from ..services import catalog_search as cs
    return cs.search(db, user, q)
