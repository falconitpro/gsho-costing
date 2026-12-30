"""Блок менеджера: сделки, позиции, варианты, импорт RFQ, отправка на расчёт, лента, версии."""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import date
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.files import safe_filename
from .. import adapters
from ..adapters.storage import sha256_file
from ..core.auth import CurrentUser, get_current_user, require_roles
from ..core.roles import Role, filter_payload
from ..core.workflow import DealState, DealStatus, close as wf_close, kp_sent as wf_kp_sent, manager_check_items, manager_checks, send_to_calc
from ..db import get_db
from ..models import Attachment, AuditLog, Client, Deal, DealVersion, EquipmentModel, Factory, FactoryPriceHistory, FeedEntry, MachineType, Position, RfqImport, Variant
from ..services import settings_service
from ..services.deal_service import apply_transition, audit, complete_tasks, ensure_folders, next_number, sla
from ..services.rfq_import import parse_rfq, price_reference
from .common import deal_payload, get_deal_or_404, is_deal_owner, payment_terms_set, serialize, lock_active_deal, lock_outcome_group
from ..core.clock import msk_date, today as msk_today

router = APIRouter(prefix="/api/deals", tags=["deals"])


class DealCreate(BaseModel):
    client_id: str
    contact: str = ""
    site: str = ""
    region: str = ""
    requested_at: date = Field(default_factory=date.today)
    kp_due: Optional[date] = None
    kp_due_time: str = ""
    tender_platform: str = ""
    tender_number: str = ""
    priority: str = "normal"
    base_currency: str = "CNY"
    service_flag: bool = False
    target_hours: Optional[float] = None
    client_payment_wishes: str = ""          # задача 1: пожелания клиента по оплате (условия задаёт КД)
    has_alternatives: bool = False           # задача 5: альтернативные предложения в одном КП
    manager_id: Optional[str] = None         # КД / ЗГД: ответственный менеджер (по умолчанию — тот, кто заводит)
    machine_type_id: Optional[str] = None    # D-355: обязателен — тип каталога или тип с заявкой у ЗГД (проверяет for_new_deal)


class DealUpdate(BaseModel):
    contact: Optional[str] = None
    site: Optional[str] = None
    region: Optional[str] = None
    kp_due: Optional[date] = None
    priority: Optional[str] = None
    operating_conditions: Optional[dict] = None
    service_flag: Optional[bool] = None
    target_hours: Optional[float] = None
    client_payments: Optional[list[dict]] = None       # только КД/ЗГД (задача 1)
    bank_guarantee: Optional[dict] = None              # только КД/ЗГД
    base_currency: Optional[str] = None
    client_payment_wishes: Optional[str] = None
    has_alternatives: Optional[bool] = None
    keep_variant_id: Optional[str] = None             # задача 5: какое предложение оставить при выключении альтернатив


class PositionIn(BaseModel):
    # D-069: при ручном вводе до ответа завода известны только требования клиента — завод, модель и цена могут быть пустыми;
    # что обязательно при создании и перед расчётом — «Настройки → Заявка»
    factory_id: Optional[str] = None
    trademark: str = ""                                    # торговая марка; пусто — по сопоставлению «завод → марки»
    model: str = ""
    machine_type: str = ""                                # D-352: только название типа из каталога
    machine_type_id: Optional[str] = None
    client_type_text: str = ""                            # как машина названа у клиента
    qty: int = 1
    unit_price: Optional[float] = None                    # пусто или 0 — цена ещё неизвестна
    currency: str = "CNY"
    options: list[dict] = Field(default_factory=list)
    options_price: float = 0.0
    basis: str = "FCA"
    delivery_point: str = ""
    production_days: Optional[int] = None                 # пусто — срок узнаем из ответа завода
    delivery_days: int = 10
    production_term: dict = Field(default_factory=dict)    # задача 3: {value, unit, fixed_date, start_event}
    delivery_term: dict = Field(default_factory=dict)      # задача 3: {unit, start_event}
    warranty_months: Optional[int] = None
    warranty_hours: Optional[float] = None
    zip_price: Optional[float] = None
    factory_payments: list[dict] = Field(default_factory=list)   # менеджер: условия завода как справка (factory_payments_offer); график задаёт КД
    tech_params: dict = Field(default_factory=dict)        # ручной ввод техданных (коды RFQ)
    logistics_params: dict = Field(default_factory=dict)   # поля с меткой L
    execution_id: Optional[str] = None                     # задача 7: исполнение из каталога
    price_comment: str = ""
    form_rows: list[dict] = Field(default_factory=list)    # ручной ввод таблицей: [{code, value, requirement, comment}] → строки таблицы
    custom_rows: list[dict] = Field(default_factory=list)  # свои строки формы (D-070): [{id?, name, unit, requirement, value, comment, section_no}]
    row_order: list[str] = Field(default_factory=list)     # порядок строк формы: «c:<код>» / «x:<номер своей строки>»


def _actual_sale(deal, v, db) -> dict:
    """Цена предложения для показа (D-103): действующая — после торгов и редакций КП (actual_offer, D-093)."""
    if v is None:
        return {"price_rub": None, "price_amount": None, "price_currency": None}
    if v.price_rub is None:
        return {"price_rub": None, "price_amount": v.price_amount, "price_currency": v.price_currency}
    from ..services.deal_calc import actual_offer
    ao = actual_offer(deal, v, db)
    return {"price_rub": ao["price_rub"], "price_amount": ao["price_amount"], "price_currency": v.price_currency}


def _production_days(term: dict, fallback: int) -> int:
    """Срок производства в календарных днях (производное поле для совместимости и справок)."""
    unit, value = term.get("unit"), term.get("value")
    if unit == "date" and term.get("fixed_date"):
        return fallback
    if not value:
        return fallback
    if unit == "weeks":
        return int(round(float(value) * 7))
    if unit == "working_days":
        return int(round(float(value) * 7 / 5))
    return int(round(float(value)))


class VariantIn(BaseModel):
    name: str
    position_ids: list[str]
    client_payments: list[dict] = Field(default_factory=list)
    service_in_kp: bool = False


@router.get("")
def list_deals(status: Optional[str] = None, archived: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    q = select(Deal).order_by(Deal.created_at.desc())
    q = q.where(Deal.archived_at.isnot(None)) if archived else q.where(Deal.archived_at.is_(None))
    if status:
        try:
            q = q.where(Deal.status == DealStatus(status.lower()))
        except ValueError:
            raise HTTPException(422, f"Неизвестный статус сделки: {status}")
    from ..services.execution_service import status_detail
    deals = [d for d in db.scalars(q).all() if _visible(user, d)]
    out = []
    numbers = {d.id: d.number for d in deals}
    children: dict[str, int] = {}
    for d in deals:
        if d.parent_deal_id:
            children[d.parent_deal_id] = children.get(d.parent_deal_id, 0) + 1
    from datetime import date as _date
    from ..models import ExecutionStage, User
    from ..services.execution_service import won_variant
    users = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    post_win = [d.id for d in deals if d.status in (DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION, DealStatus.CLOSED)]
    stages: dict[str, list] = {}
    if post_win:
        for st in db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id.in_(post_win))).all():
            stages.setdefault(st.deal_id, []).append(st)
    today = msk_today()
    fin = user.can("finance_analytics")   # суммы в списке сделок — только ФД, КД, ЗГД
    # что сделать мне по сделке и к какому сроку (D-073): открытые задачи на меня или на мою роль без исполнителя
    from ..models import Task as _Task
    my_tasks: dict[str, list] = {}
    ids = [d.id for d in deals]
    if ids:
        for t in db.scalars(select(_Task).where(_Task.deal_id.in_(ids), _Task.done_at.is_(None))).all():
            if t.assignee_id == user.id or (t.assignee_id is None and t.role in {r.value for r in user.roles}):
                my_tasks.setdefault(t.deal_id, []).append(t)
    from ..services.deal_list import enrich
    extra = enrich(db, deals, user, today, stages)
    for d in deals:
        row = serialize(d, exclude={"client_payments", "bank_guarantee", "operating_conditions", "scenario_override", "logistics_info"})
        row.update(extra.get(d.id, {}))
        row["client_name"] = d.client.name if d.client else None
        row["status_detail"] = status_detail(d)
        row["manager_name"] = users.get(d.manager_id, "")
        # оборудование: «2 × Самосвал XDR80T; 1 × Погрузчик …»
        poss = list(d.positions or [])
        row["machines"] = sum(int(p.qty or 0) for p in poss)
        row["equipment"] = "; ".join(f"{int(p.qty or 1)} × {' '.join(x for x in (p.machine_type or '', p.trademark or '', p.model or '') if x).strip()}" for p in poss[:4]) \
            + (f" … ещё {len(poss) - 4}" if len(poss) > 4 else "")
        # для сводной таблицы: наименование и количество отдельными столбцами, построчно по позициям
        row["equipment_lines"] = [{"qty": int(p.qty or 1), "name": " ".join(x for x in (p.machine_type or "", p.trademark or "", p.model or "") if x).strip()} for p in poss[:4]]
        row["equipment_more"] = max(0, len(poss) - 4)
        # кратко для таблицы: «7×ACY307G · 3×AJK320C» (модель, иначе вид техники)
        short = [f"{int(p.qty or 1)}×{(p.model or p.machine_type or '').strip()}" for p in poss[:3] if (p.model or p.machine_type)]
        row["equipment_short"] = " · ".join(short) + (f" +{len(poss) - 3}" if len(poss) > 3 else "")
        mt = sorted(my_tasks.get(d.id, []), key=lambda t: (t.due or _date.max))
        row["my_tasks"] = [{"title": t.display_title, "due": t.due.isoformat() if t.due else None, "overdue": bool(t.due and t.due < today), "block": t.block} for t in mt]
        v = won_variant(d) if d.variants else None
        if fin and v is not None and v.price_rub is not None:
            from ..services.deal_calc import actual_offer
            ao = actual_offer(d, v, db)      # D-093: после торгов — актуальная цена (последняя редакция КП)
            row["price_rub"] = ao["price_rub"]
            row["price_amount"] = ao["price_amount"]
            row["price_currency"] = v.price_currency
        sts = stages.get(d.id) or []
        if sts:
            # закрытая сделка не «просрочена»: невыполненные необязательные этапы (предприёмка) остаются без факта навсегда (D-150)
            open_ = [] if d.status == DealStatus.CLOSED else sorted((s for s in sts if not s.actual_on and (s.refined_on or s.planned_on)),
                                                                     key=lambda s: (s.refined_on or s.planned_on, s.sort))
            nxt = open_[0] if open_ else None
            row["exec"] = {"done": sum(1 for s in sts if s.actual_on), "total": len(sts),
                           "overdue": sum(1 for s in open_ if (s.refined_on or s.planned_on) < today),
                           "next": {"title": nxt.title, "on": (nxt.refined_on or nxt.planned_on).isoformat()} if nxt else None,
                           "delay_days": max([((s.actual_on or s.refined_on or s.planned_on) - s.baseline_on).days for s in sts
                                              if s.baseline_on and (s.actual_on or s.refined_on or s.planned_on)], default=None)}
        # задача 9: группировка связанных заявок в списке
        row["group"] = d.parent_deal_id or d.id
        row["parent_number"] = numbers.get(d.parent_deal_id, "") if d.parent_deal_id else ""
        row["related_count"] = children.get(d.parent_deal_id or d.id, 0)   # у исходной — число дублей; у дубля — исходная + другие дубли
        out.append(row)
    return filter_payload(out, user)


def _visible(user: CurrentUser, d: Deal) -> bool:
    from .common import can_see_deal
    return can_see_deal(user, d)


@router.post("", status_code=201)
def create_deal(body: DealCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.MANAGER, Role.CD, Role.GD))):
    deal, warning = prepare_deal(body, db, user)
    db.commit()
    db.refresh(deal)
    return deal_payload(deal, user, {"warning": warning} if warning else None)


def prepare_deal(body: DealCreate, db: Session, user: CurrentUser):
    if db.get(Client, body.client_id) is None:
        raise HTTPException(400, "Клиент не найден")
    from ..models import User
    manager_id = user.id
    if body.manager_id and body.manager_id != user.id:
        if not user.has(Role.CD, Role.GD):
            raise HTTPException(403, "Ответственного менеджера назначают КД или ЗГД")
        m = db.get(User, body.manager_id)
        if m is None or not m.is_active or not ({"manager", "cd"} & set(m.roles or [])):
            raise HTTPException(422, "Менеджер не найден")
        manager_id = m.id
    from ..services import machine_binding as mb
    mtype, treq = mb.for_new_deal(db, body.machine_type_id)      # D-355
    from ..services.group_seller import default_seller_id
    deal = Deal(number=next_number(db, body.requested_at.year), manager_id=manager_id, seller_entity_id=default_seller_id(db), **body.model_dump(exclude={"manager_id"}))
    db.add(deal)
    db.flush()
    audit(db, user.id, deal.id, "deal", deal.id, "create", after={**body.model_dump(mode="json"), "machine_type": mtype.name, **({"machine_type_request_id": treq.id} if treq else {})})
    if treq is not None:
        mb.link_deal(db, treq, deal, user)
    # по этому клиенту уже работает коллега — предупреждение в ответе и в ленте
    others = [d for d in db.scalars(select(Deal).where(Deal.client_id == deal.client_id, Deal.id != deal.id, Deal.archived_at.is_(None), Deal.deleted_at.is_(None),
                                                       Deal.status.notin_([DealStatus.LOST, DealStatus.CANCELLED, DealStatus.CLOSED]))).all() if not user.manages(d)]
    warning = None
    if others:
        from ..models import User
        who = sorted({(db.get(User, d.manager_id).display_name if d.manager_id and db.get(User, d.manager_id) else "—") for d in others})
        warning = f"По этому клиенту уже работает {', '.join(who)}: {', '.join(d.number for d in others[:3])}"
        db.add(FeedEntry(deal_id=deal.id, kind="system", direction="in", counterparty="", subject="Внимание: по клиенту есть открытые сделки коллег", body=warning, user_id=user.id))
    return deal, warning


@router.get("/colleagues")
def colleagues_deals(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Сделки коллег для менеджера — в минимальном объёме, только чтение: номер, клиент, объект, оборудование без цен, статус, менеджер, срок КП.
    Нужны, чтобы не дублировать работу по одному клиенту и знать, к кому обратиться."""
    if not user.has(Role.MANAGER) or user.has(Role.CD, Role.FD, Role.GD):
        return []
    from ..models import User
    from ..services.execution_service import status_detail
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    deals = db.scalars(select(Deal).where(Deal.archived_at.is_(None), Deal.deleted_at.is_(None),
                                          Deal.status.notin_([DealStatus.LOST, DealStatus.CANCELLED, DealStatus.CLOSED])).order_by(Deal.updated_at.desc())).all()
    out = []
    for d in deals:
        if user.manages(d):
            continue
        poss = list(d.positions)
        out.append({"id": d.id, "number": d.number, "client_id": d.client_id, "client_name": d.client.name if d.client else "", "site": d.site,
                    "equipment": "; ".join(f"{int(p.qty or 1)} × {p.designation}" for p in poss[:3]) + (f" … ещё {len(poss) - 3}" if len(poss) > 3 else ""),
                    "status": d.status.value, "status_detail": status_detail(d), "manager_name": names.get(d.manager_id, ""), "kp_due": d.kp_due.isoformat() if d.kp_due else None,
                    "updated_at": d.updated_at.isoformat() if d.updated_at else None})
    return out


@router.get("/{deal_id}")
def get_deal(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    dd = _deal_dict(deal)
    extra: dict[str, Any] = {"checks": manager_checks(dd), "check_items": manager_check_items(dd), "now": _now_block(db, deal, user), "seller": _seller_block(db, deal, user)}
    from ..services.deal_purge import allowed
    if deal.machine_type_id and not deal.positions:      # D-355: выбранный при заведении тип — для первой позиции
        from ..services import machine_binding as mb
        t = db.get(MachineType, deal.machine_type_id)
        extra["start_type"] = {"name": t.name, "pending": t.status == "pending", "archived": mb.is_archived(db, t)}
    return {**deal_payload(deal, user, extra), "can_purge": allowed(user)}


# Продавец клиенту (компания группы): по умолчанию — основная компания; вручную меняют ФД, ЗГД, КД до подписания договора с клиентом
SELLER_LOCKED = (DealStatus.EXECUTION, DealStatus.CLOSED, DealStatus.LOST, DealStatus.CANCELLED)


def _seller_locked(db: Session, deal: Deal) -> str:
    from ..models import Contract
    if deal.status in SELLER_LOCKED:
        return "сделка в исполнении или завершена"
    if deal.contract_signed_at:
        return "договор с клиентом подписан"
    c = db.scalar(select(Contract).where(Contract.deal_id == deal.id, Contract.cp_kind == "client", Contract.doc_type == "contract").limit(1))
    if c is not None:
        return f"договор с клиентом уже оформлен в юридическом блоке ({c.number or 'без номера'})"
    return ""


def _seller_block(db: Session, deal: Deal, user: CurrentUser) -> dict:
    from ..services.group_seller import deal_seller, sellers
    cur = deal_seller(db, deal)
    lock = _seller_locked(db, deal)
    opts = sellers(db)
    return {"id": cur.id if cur else None, "name": cur.name if cur else "", "is_default": bool(cur and cur.is_default_seller),
            "can_change": user.has(Role.FD, Role.GD, Role.CD) and not lock and len(opts) > 1, "locked": lock,
            "options": [{"id": e.id, "name": e.name, "is_default": e.is_default_seller} for e in opts]}


class SellerIn(BaseModel):
    entity_id: str


@router.patch("/{deal_id}/seller")
def set_deal_seller(deal_id: str, body: SellerIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Продавец сделки — другая компания группы, продающая клиентам (например, второе юрлицо в РФ). Только ФД, ЗГД, КД."""
    from ..models import LegalEntity
    if not user.has(Role.FD, Role.GD, Role.CD):
        raise HTTPException(403, "Продавца в сделке меняют ФД, ЗГД или КД")
    deal = get_deal_or_404(db, deal_id, user)
    lock = _seller_locked(db, deal)
    if lock:
        raise HTTPException(409, f"Продавца изменить нельзя: {lock}")
    e = db.get(LegalEntity, body.entity_id)
    if e is None or not e.is_active or not e.sells_to_clients:
        raise HTTPException(422, "Продавцом может быть только действующая компания группы с отметкой «продаёт клиентам»")
    before = deal.seller_entity_id
    if before == e.id:
        return {"seller": _seller_block(db, deal, user), "warning": None}
    deal.seller_entity_id = e.id
    audit(db, user.id, deal.id, "deal", deal.id, "seller", before={"seller_entity_id": before}, after={"seller_entity_id": e.id, "name": e.name})
    warning = None
    if deal.status in (DealStatus.APPROVED, DealStatus.KP_SENT, DealStatus.WON):
        warning = f"КП уже выпущено от имени прежнего продавца — перевыпустите КП от «{e.name}»"
    db.add(FeedEntry(deal_id=deal.id, kind="system", direction="in", counterparty="", subject="Изменён продавец по сделке",
                     body=f"Продавец: {e.name}" + (f". {warning}" if warning else ""), user_id=user.id))
    db.commit()
    return {"seller": _seller_block(db, deal, user), "warning": warning}


def _now_block(db: Session, deal: Deal, user: CurrentUser) -> dict:
    """Строка «Сейчас» в шапке карточки: ближайшая открытая задача (кто, срок), просроченные этапы исполнения, итог продажи после выигрыша."""
    from datetime import date as _date
    from ..core.workflow import role_title
    from ..models import ExecutionStage, Task, User
    from ..services.execution_service import won_variant
    today = msk_today()
    names = {}
    def name(uid):
        if uid and uid not in names:
            u = db.get(User, uid)
            names[uid] = u.display_name if u else ""
        return names.get(uid, "")
    tasks = db.scalars(select(Task).where(Task.deal_id == deal.id, Task.done_at.is_(None)).order_by(Task.due)).all()
    t = tasks[0] if tasks else None
    out: dict[str, Any] = {"task": {"title": t.display_title, "who": name(t.assignee_id) or role_title(t.role), "due": t.due.isoformat(), "overdue_days": max((today - t.due).days, 0),
                                    "block": t.block} if t else None,
                           "open_tasks": len(tasks)}
    if deal.status in (DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION, DealStatus.CLOSED):
        sts = db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id)).all()
        late = [s for s in sts if not s.actual_on and (s.refined_on or s.planned_on) and (s.refined_on or s.planned_on) < today]
        done_codes = {s.code for s in sts if s.actual_on}
        if deal.status == DealStatus.CLOSED:
            phase = "closed"
        elif {"shipment", "border", "delivery"} & done_codes:
            phase = "delivery"
        elif "factory_acceptance" in done_codes:
            phase = "shipment"
        elif "readiness" in done_codes or "factory_preacceptance" in done_codes:
            phase = "acceptance"
        elif deal.status == DealStatus.EXECUTION:
            phase = "production"
        else:
            phase = "contract"
        out["exec"] = {"phase": phase, "done": sum(1 for s in sts if s.actual_on), "total": len(sts), "overdue": [{"title": s.title, "days": (today - (s.refined_on or s.planned_on)).days} for s in
                                                                                                   sorted(late, key=lambda s: s.refined_on or s.planned_on)[:3]]}
        ver = db.get(DealVersion, deal.approved_version_id) if deal.approved_version_id else None
        v = won_variant(deal) if deal.variants else None
        res = ((ver.calc_result or {}).get("variants", {}).get(v.id, {}) if (ver and v) else {}).get("base", {})
        won_log = db.scalar(select(AuditLog).where(AuditLog.deal_id == deal.id, AuditLog.entity == "deal", AuditLog.action == "status",
                                                   AuditLog.after["status"].as_string() == "won").order_by(AuditLog.at.desc()).limit(1))
        out["sale"] = {"won_on": msk_date(won_log.at).isoformat() if won_log and won_log.at else None,
                       **_actual_sale(deal, v, db),
                       "margin_pct": res.get("margin_pct"), "approved_by": name(ver.created_by) if ver else "", "kp_version": ver.version_no if ver else None}
        if not user.can("price"):
            out["sale"].update(price_rub=None, price_amount=None)
        if not user.can("cost"):
            out["sale"]["margin_pct"] = None
    return out


def _deal_dict(deal: Deal) -> dict:
    from sqlalchemy.orm import object_session
    from ..services import request_fields as rf
    from ..services import machine_binding as mb
    db = object_session(deal)
    return {"client_id": deal.client_id, "required_calc": rf.get(db)["calc"] if db is not None else rf.DEFAULT["calc"],
            "positions": [{**serialize(p), "type_block": mb.block(p), "factory": p.factory_id, "tech_param_rows": [serialize(r) for r in (p.tech_param_rows or [])],
                           "local_options": [serialize(o) for o in (p.local_option_rows or [])]} for p in deal.positions],
            "client_payments": deal.client_payments, "variants": [serialize(v) for v in deal.variants], "has_alternatives": deal.has_alternatives,
            "service_flag": deal.service_flag, "target_hours": deal.target_hours,
            "payment_terms_set": payment_terms_set(deal)}


def ensure_default_variant(db: Session, deal: Deal) -> None:
    """Задача 5: без альтернатив система ведёт один служебный вариант со всеми позициями (не показывается как выбор)."""
    default = next((v for v in deal.variants if v.is_default), None)
    if deal.has_alternatives:
        return
    if default is None:
        default = Variant(deal_id=deal.id, name="Предложение", position_ids=[p.id for p in deal.positions], is_default=True)
        db.add(default)
        db.flush()
        deal.variants.append(default)
    else:
        default.position_ids = [p.id for p in deal.positions]


def _editable_by_manager(deal: Deal, user: CurrentUser) -> None:
    if deal.archived_at:
        raise HTTPException(409, "Архивная сделка доступна только для просмотра")
    from .common import can_fill_calculation
    if user.has(Role.CD, Role.GD) and can_fill_calculation(user, deal):
        return
    if user.has(Role.GD) and deal.status in (DealStatus.APPROVED, DealStatus.KP_SENT):
        return
    if not is_deal_owner(user, deal):
        raise HTTPException(403, "Редактировать исходные данные может только менеджер сделки")
    if deal.status not in (DealStatus.DRAFT, DealStatus.REWORK, DealStatus.APPROVED, DealStatus.KP_SENT):
        raise HTTPException(409, "Сделка на расчёте — верните её на доработку для изменений")


class KpDeadlineIn(BaseModel):
    """Срок приёма КП клиентом (тендер): дата, время окончания (МСК), площадка / способ подачи, номер закупки."""
    kp_due: Optional[date] = None
    kp_due_time: str = ""
    tender_platform: str = ""
    tender_number: str = ""


@router.patch("/{deal_id}/kp-deadline")
def update_kp_deadline(deal_id: str, body: KpDeadlineIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Клиент может перенести срок приёма предложений и после отправки КП — правка доступна до результата сделки
    менеджеру сделки, КД и ЗГД (не требует возврата на доработку: на расчёт не влияет)."""
    deal = get_deal_or_404(db, deal_id, user)
    if not (is_deal_owner(user, deal) or user.has(Role.CD, Role.GD)):
        raise HTTPException(403, "Срок приёма КП меняют менеджер сделки, КД или ЗГД")
    if deal.status in (DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION, DealStatus.CLOSED, DealStatus.LOST, DealStatus.CANCELLED):
        raise HTTPException(409, "Результат по сделке уже есть — срок приёма КП не меняется")
    t = (body.kp_due_time or "").strip()
    if t:
        import re
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
            raise HTTPException(422, "Время окончания приёма — в формате ЧЧ:ММ")
        if body.kp_due is None:
            raise HTTPException(422, "Укажите дату приёма КП")
    before = {k: (getattr(deal, k).isoformat() if k == "kp_due" and deal.kp_due else getattr(deal, k)) for k in ("kp_due", "kp_due_time", "tender_platform", "tender_number")}
    deal.kp_due, deal.kp_due_time = body.kp_due, t
    deal.tender_platform, deal.tender_number = body.tender_platform.strip()[:255], body.tender_number.strip()[:128]
    after = {"kp_due": deal.kp_due.isoformat() if deal.kp_due else None, "kp_due_time": t, "tender_platform": deal.tender_platform, "tender_number": deal.tender_number}
    audit(db, user.id, deal.id, "deal", deal.id, "kp_deadline", before, after)
    db.commit()
    db.refresh(deal)
    return deal_payload(deal, user)


def _refresh_service_scope(db, deal, before, user):
    from ..core.workflow import TaskSpec, TransitionResult, add_business_days, block_completed

    hours_changed = deal.target_hours != before["target_hours"]
    if hours_changed:
        for position in deal.positions:
            if position.service_hours is None and position.service_calc:
                position.service_calc = {k: v for k, v in position.service_calc.items() if k != "result"}
    if before["service_flag"] == deal.service_flag and not (hours_changed and deal.service_flag):
        return
    was_done = deal.service_done
    deal.service_done = False
    if deal.status not in (DealStatus.LOGISTICS_CALC, DealStatus.SERVICE_CALC, DealStatus.CALC_READY):
        return
    if not deal.service_flag:
        complete_tasks(db, deal, block="service")
        if deal.logistics_done and deal.status != DealStatus.CALC_READY:
            state = DealState(status=deal.status, service_flag=False, logistics_done=True)
            apply_transition(db, deal, block_completed(state, "logistics", msk_today(), sla(db)), user.id)
    elif was_done or not before["service_flag"] or deal.status == DealStatus.CALC_READY:
        complete_tasks(db, deal, block="service")
        stage = DealStatus.SERVICE_CALC if deal.logistics_done else DealStatus.LOGISTICS_CALC
        task = TaskSpec(Role.SERVICE_HEAD, "Расчёт сервиса до наработки", add_business_days(msk_today(), sla(db).service_days), "service")
        apply_transition(db, deal, TransitionResult(status=stage, tasks=[task], audit="Изменены условия сервиса"), user.id)


@router.patch("/{deal_id}")
def update_deal(deal_id: str, body: DealUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    data = body.model_dump(exclude_none=True)
    if deal.archived_at:
        raise HTTPException(409, "Сделка в архиве")
    if "target_hours" in data and not 100 <= data["target_hours"] <= 100000:
        raise HTTPException(422, "Наработка должна быть от 100 до 100 000 м·ч")
    if ("client_payments" in data or "bank_guarantee" in data):
        if not user.can("payment_terms", 2):
            raise HTTPException(403, "Условия оплаты и БГ задаёт коммерческий директор")
    if data.keys() - {"client_payments", "bank_guarantee"} or not data:
        _editable_by_manager(deal, user)
    keep_id = data.pop("keep_variant_id", None)
    if data.get("has_alternatives") is False and deal.has_alternatives:
        offers = [v for v in deal.variants if not v.is_default]
        if len(offers) > 1 and not any(v.id == keep_id for v in offers):
            # задача 5: предупреждение и выбор, какое предложение остаётся основным (остальные будут удалены)
            raise HTTPException(409, {"message": "Выключение альтернатив удалит предложения. Выберите, какое оставить основным.",
                                      "choose_variant": [{"id": v.id, "name": v.name, "price_rub": v.price_rub, "positions": len(v.position_ids or [])}
                                                         for v in offers]})
    before = serialize(deal)
    for k, v in data.items():
        setattr(deal, k, v)
    if "service_flag" in data or "target_hours" in data:
        _refresh_service_scope(db, deal, before, user)
    if "has_alternatives" in data:
        if deal.has_alternatives:
            for v in deal.variants:
                if v.is_default:
                    v.is_default, v.name = False, v.name if v.name != "Предложение" else "Предложение А"
        else:
            # выключение альтернатив: оставляем основным первое предложение с ценой (или первое), остальные удаляем
            keep = next((v for v in deal.variants if v.id == keep_id), None) \
                or next((v for v in deal.variants if v.price_rub is not None), deal.variants[0] if deal.variants else None)
            for v in list(deal.variants):
                if v is not keep:
                    db.delete(v)
            if keep:
                keep.is_default, keep.position_ids = True, [p.id for p in deal.positions]
            db.flush()
            db.refresh(deal)
            ensure_default_variant(db, deal)
    audit(db, user.id, deal.id, "deal", deal.id, "update", {k: before.get(k) for k in data}, body.model_dump(exclude_none=True, mode="json"))
    db.commit()
    db.refresh(deal)
    return deal_payload(deal, user)


# ------------------------------------------------------------------ позиции и варианты

@router.post("/{deal_id}/positions", status_code=201)
def add_position(deal_id: str, body: PositionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    pos, from_catalog = prepare_position(deal_id, body, db, user)
    db.commit()
    return {**serialize(pos), "from_catalog": from_catalog}


def prepare_position(deal_id: str, body: PositionIn, db: Session, user: CurrentUser):
    deal = get_deal_or_404(db, deal_id, user)
    _editable_by_manager(deal, user)
    if body.factory_id:
        fac = db.get(Factory, body.factory_id)
        if fac is None:
            raise HTTPException(400, "Завод не найден")
        from ..services.suppliers import require_approved
        require_approved(fac, "выбрать его в сделке")
    from ..services import request_fields as rf
    data = body.model_dump()
    data["unit_price"] = data.get("unit_price") or 0.0
    if body.execution_id:   # из каталога: тип техники, модель и завод — из карточки модели (если не введены)
        from ..models import EquipmentExecution
        ex = db.get(EquipmentExecution, body.execution_id)
        em = db.get(EquipmentModel, ex.model_id) if ex else None
        if em is not None:
            data["machine_type"] = data.get("machine_type") or em.machine_type or ""
            data["model"] = data.get("model") or em.model
            data["factory_id"] = data.get("factory_id") or em.factory_id
    # D-352: тип — только из каталога, для каждой позиции; у исполнения каталога — тип его модели
    from ..services import machine_binding as mb
    mt = mb.choose(db, data.get("machine_type"), data.get("machine_type_id")) if data.get("machine_type_id") or mb.clean(data.get("machine_type")) else None
    if mt is not None:
        data["machine_type"], data["machine_type_id"] = mt.name, mt.id
    miss = rf.missing(rf.get(db)["create"], {**data, "production_term": data.get("production_term")})
    if miss:
        raise HTTPException(422, {"message": "Заполните обязательные поля: " + ", ".join(miss), "missing": miss})
    if mt is None:   # даже если «Тип техники» снят с обязательных полей
        mb.choose(db, "")
    comment = data.pop("price_comment")
    form_rows = data.pop("form_rows") or []
    custom_rows, row_order = data.pop("custom_rows") or [], data.pop("row_order") or []
    # задача 1: график оплаты заводу задаёт КД; введённое менеджером — справка «условия завода»
    data["factory_payments_offer"] = data.pop("factory_payments") or []
    if user.can("payment_terms", 2):
        data["factory_payments"] = data["factory_payments_offer"]
    from ..services import production_term as pterm
    if not pterm.normalize(data.get("production_term")) and data.get("production_days"):
        data["production_term"] = {"value": data["production_days"], "unit": "calendar_days"}
    term_src = "manager"
    from ..services.catalog_service import resolve_trademark
    data["trademark"] = resolve_trademark(db, body.factory_id, body.model, body.trademark, machine_type=getattr(body, "machine_type", "") or "")
    if body.execution_id and not body.unit_price:   # из каталога без цены — последняя цена и срок завода по модели
        from ..services.catalog_service import same_type
        h = db.scalars(select(FactoryPriceHistory).where(FactoryPriceHistory.factory_id == body.factory_id, FactoryPriceHistory.model == body.model,
                                                         same_type(FactoryPriceHistory.machine_type, data.get("machine_type") or getattr(body, "machine_type", "")))
                       .order_by(FactoryPriceHistory.on.desc())).first()
        if h is not None:
            data["unit_price"], data["currency"] = h.unit_price, h.currency
            if pterm.normalize(h.production_term) and not body.production_term:
                data["production_term"], term_src = h.production_term, "catalog"
            if h.factory_payments and not data["factory_payments_offer"]:
                data["factory_payments_offer"] = h.factory_payments
            comment = comment or f"цена из каталога (последнее предложение завода от {h.on:%d.%m.%Y})"
    raw_term = data.pop("production_term", None)
    data.pop("production_days", None)
    pos = Position(deal_id=deal.id, **data)
    pos.tech_params = {**pos.tech_params, "_source_file": "каталог" if body.execution_id else "ручной ввод"}
    pos.price_reference = _price_ref(db, pos, comment) if pos.factory_id and pos.unit_price else {}
    if pos.price_reference.get("needs_comment") and not comment:
        raise HTTPException(422, {"message": "Отклонение цены от истории выше порога — нужен комментарий", "price_reference": pos.price_reference})
    db.add(pos)
    db.flush()
    pterm.set_term(db, pos, raw_term, user.id, term_src)
    if pos.factory_id and pos.unit_price:   # без завода и цены — это ещё запрос клиента, в историю цен не пишем
        _record_price(db, pos, deal)
    from ..services.tech_params_service import init_position_rows
    init_position_rows(db, pos, user.id)   # задача 4/7: перечень технических характеристик из исполнения каталога или шаблона по типу
    from_catalog = {}
    if pos.execution_id:   # из каталога — фото и чертежи, опции РФ, данные логиста, ТН ВЭД, цена и срок завода
        from ..services.catalog_service import apply_execution_to_position
        from_catalog = apply_execution_to_position(db, deal, pos, user.id)
    if form_rows:
        from ..services.tech_params_service import apply_form_rows, sync_position
        apply_form_rows(pos, form_rows, user.id, skip_empty=True)   # пустые поля формы не затирают данные исполнения из каталога
        sync_position(db, pos)
    if custom_rows or row_order:   # свои строки и порядок строк формы (D-070)
        from ..services.tech_params_service import apply_custom_rows, init_position_rows as _init
        _init(db, pos, user.id)
        apply_custom_rows(db, pos, custom_rows, row_order, user.id)
    ensure_default_variant(db, deal)
    audit(db, user.id, deal.id, "position", pos.id, "create", after={**data, "from_catalog": from_catalog} if from_catalog else data)
    return pos, from_catalog


def _pterm_norm(t: dict | None) -> dict:
    from ..services.production_term import normalize
    return normalize(t)


def _price_ref(db: Session, pos: Position, comment: str) -> dict:
    from ..services.catalog_service import same_type
    hist = [{"unit_price": h.unit_price, "currency": h.currency, "on": h.on}
            for h in db.scalars(select(FactoryPriceHistory).where(FactoryPriceHistory.factory_id == pos.factory_id, FactoryPriceHistory.model == pos.model,
                                                                    same_type(FactoryPriceHistory.machine_type, pos.machine_type))).all()]
    ref = price_reference(pos.unit_price, pos.currency, hist, settings_service.get(db, "price_deviation_pct"))
    ref["comment"] = comment
    return ref


def _record_price(db: Session, pos: Position, deal: Deal, source: str = "rfq") -> None:
    db.add(FactoryPriceHistory(factory_id=pos.factory_id, model=pos.model, machine_type=(pos.machine_type or "").strip(), execution_id=pos.execution_id, unit_price=pos.unit_price,
                               currency=pos.currency, basis=pos.basis, production_term=_pterm_norm(pos.production_term) or {"value": pos.production_days, "unit": "calendar_days"},
                               factory_payments=pos.factory_payments_offer or pos.factory_payments or [], on=msk_today(), deal_id=deal.id, source=source))


@router.patch("/{deal_id}/positions/{pos_id}")
def update_position(deal_id: str, pos_id: str, body: dict, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    _editable_by_manager(deal, user)
    pos = db.get(Position, pos_id)
    if pos is None or pos.deal_id != deal.id:
        raise HTTPException(404)
    allowed = set(PositionIn.model_fields) - {"price_comment", "tech_params", "logistics_params", "factory_payments", "form_rows", "custom_rows", "row_order",
                                             "machine_type", "machine_type_id"}
    if body.get("factory_id") and body["factory_id"] != pos.factory_id:
        from ..services.suppliers import require_approved
        fac = db.get(Factory, body["factory_id"])
        if fac is None:
            raise HTTPException(400, "Завод не найден")
        require_approved(fac, "выбрать его в сделке")
    before = serialize(pos)
    from ..services import machine_binding as mb
    new_type = mb.clean(body.get("machine_type"))
    if (body.get("machine_type_id") or pos.machine_type_id) != pos.machine_type_id or new_type.lower() != mb.clean(pos.machine_type).lower() and "machine_type" in body:   # D-352: сменить тип можно только на тип каталога
        mt = mb.choose(db, new_type, body.get("machine_type_id"))
        if mt.id != pos.machine_type_id:
            if pos.machine_type and mb.started(db, pos):
                raise HTTPException(409, "Тип машины после начала техпроработки меняет ЗГД: кнопка «Сменить тип» в позиции")
            mb.change(db, pos, mt, user)
    if "unit_price" in body and body["unit_price"] is None:
        body["unit_price"] = 0.0          # цена ещё неизвестна (D-069)
    if "factory_id" in body and not body["factory_id"]:
        body["factory_id"] = None
    for k, v in body.items():
        if k in allowed and k not in ("production_term", "production_days"):
            setattr(pos, k, v)
    from ..services import request_fields as rf
    miss = rf.missing(rf.get(db)["create"], {**serialize(pos), "production_term": body.get("production_term", pos.production_term)})
    if miss:
        db.rollback()
        raise HTTPException(422, {"message": "Заполните обязательные поля: " + ", ".join(miss), "missing": miss})
    if "trademark" in body or "factory_id" in body:   # смена завода — марка по сопоставлению, если не указана явно
        from ..services.catalog_service import resolve_trademark
        pos.trademark = resolve_trademark(db, pos.factory_id, pos.model, body.get("trademark") or "", machine_type=pos.machine_type or "")
    if "factory_payments" in body:
        pos.factory_payments_offer = body["factory_payments"] or []
        if user.can("payment_terms", 2):
            pos.factory_payments = pos.factory_payments_offer
    if "production_term" in body or "production_days" in body:
        from ..services import production_term as pterm
        raw = body.get("production_term") if pterm.normalize(body.get("production_term")) else (
            {"value": body["production_days"], "unit": "calendar_days"} if body.get("production_days") else None)
        pos.production_term, pos.production_days = before.get("production_term"), before.get("production_days")   # записывает только set_term
        if raw:
            try:
                pterm.set_term(db, pos, raw, user.id, "cd" if user.has(Role.CD) else "gd" if user.has(Role.GD) else "manager",
                               "в карточке позиции" if user.has(Role.CD, Role.GD) else "")
            except pterm.FixedTermError as e:
                db.rollback()
                raise HTTPException(409, str(e))
    for key in ("tech_params", "logistics_params"):
        if isinstance(body.get(key), dict):
            setattr(pos, key, {**(getattr(pos, key) or {}), **body[key]})
    if "machine_type" in body or "model" in body or "tech_params" in body:   # карточка позиции → строки 1.1 / 1.2 / 1.3 таблицы
        from ..services.tech_params_service import rows_follow_position
        rows_follow_position(pos)
    if body.get("execution_id") and body["execution_id"] != before.get("execution_id"):   # выбрано другое исполнение — его перечень
        from ..services.tech_params_service import init_position_rows
        init_position_rows(db, pos, user.id, replace=True)
        from ..services.catalog_service import apply_execution_to_position
        apply_execution_to_position(db, deal, pos, user.id)
    if isinstance(body.get("form_rows"), list) and body["form_rows"]:   # ручной ввод таблицей — значения, требования, комментарии
        from ..services.tech_params_service import apply_form_rows, init_position_rows, sync_position
        init_position_rows(db, pos, user.id)
        apply_form_rows(pos, body["form_rows"], user.id, skip_empty=body.get("execution_id") != before.get("execution_id"))
        sync_position(db, pos)
    if body.get("custom_rows") or body.get("row_order"):   # свои строки и порядок строк формы (D-070)
        from ..services.tech_params_service import apply_custom_rows, init_position_rows as _init
        _init(db, pos, user.id)
        apply_custom_rows(db, pos, body.get("custom_rows") or [], body.get("row_order") or [], user.id)
    if {"machine_type", "trademark"} & set(body) or "form_rows" in body:   # исправленные тип / марка — в модель каталога, созданную импортом
        from ..services.catalog_service import position_catalog_model, sync_model_from_position
        cat = position_catalog_model(db, pos, linked=True)
        if cat is not None:
            sync_model_from_position(db, cat, pos, user.id)
    if "unit_price" in body and pos.factory_id and pos.unit_price:
        pos.price_reference = _price_ref(db, pos, body.get("price_comment", ""))
        _record_price(db, pos, deal)
    if {"unit_price", "currency", "basis", "production_term", "form_rows"} & set(body):   # обновить ответ завода позиции
        from ..services.offers_service import offer_from_position
        db.flush()
        db.refresh(pos)
        offer_from_position(db, deal, pos, user.id)
    from ..services.tech_tasks import sync as sync_register
    sync_register(db, deal, existing_only=True)
    audit(db, user.id, deal.id, "position", pos.id, "update", {k: before.get(k) for k in body}, body)
    db.commit()
    return serialize(pos)


@router.delete("/{deal_id}/positions/{pos_id}", status_code=204)
def delete_position(deal_id: str, pos_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    _editable_by_manager(deal, user)
    pos = db.get(Position, pos_id)
    if pos and pos.deal_id == deal.id:
        db.scalar(select(Deal.id).where(Deal.id == deal.id).with_for_update())
        audit(db, user.id, deal.id, "position", pos.id, "delete", before=serialize(pos))
        from sqlalchemy import update as _upd
        from ..models import Task as ReplyTask
        from ..core.clock import now as reply_now
        db.execute(_upd(ReplyTask).where(ReplyTask.deal_id==deal.id, ReplyTask.block=="tech_reply:"+pos.id,
                                        ReplyTask.done_at.is_(None)).values(done_at=reply_now()))
        from ..models import ClientRequestItem
        # D-320: строка запроса клиента (этап 5а) остаётся, связь с удалённой позицией снимается — иначе удаление падало
        db.execute(_upd(ClientRequestItem).where(ClientRequestItem.position_id == pos.id).values(position_id=None))
        db.delete(pos)
        db.flush()
        from ..services.tech_tasks import sync
        sync(db, deal)
        for v in deal.variants:
            v.position_ids = [x for x in (v.position_ids or []) if x != pos_id]
        db.commit()


@router.post("/{deal_id}/variants", status_code=201)
def add_variant(deal_id: str, body: VariantIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    _editable_by_manager(deal, user)
    if not deal.has_alternatives:
        raise HTTPException(409, "Предложения добавляются только при включённой отметке «Альтернативные предложения»")
    data = body.model_dump()
    if data.get("client_payments") and not user.can("payment_terms", 2):
        data["client_payments"] = []
    v = Variant(deal_id=deal.id, **data)
    db.add(v)
    db.flush()
    audit(db, user.id, deal.id, "variant", v.id, "create", after=body.model_dump())
    db.commit()
    return serialize(v)


@router.delete("/{deal_id}/variants/{var_id}", status_code=204)
def delete_variant(deal_id: str, var_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    _editable_by_manager(deal, user)
    v = db.get(Variant, var_id)
    if v and v.deal_id == deal.id:
        db.delete(v)
        db.commit()


# ------------------------------------------------------------------ импорт RFQ

@router.get("/rfq/template")
def rfq_template_schema(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Все поля опросника из актуального шаблона RFQ (разделы, коды, названия RU/CN, единицы, поля для логиста) — для ручного ввода."""
    from ..models import Template
    from ..services.rfq_import import template_fields
    from ..services.rfq_template import template_path
    custom = db.scalar(select(Template).where(Template.kind == "rfq", Template.is_active.is_(True)).order_by(Template.version.desc()))
    out = template_fields(template_path(custom.file_path if custom else None))
    from ..services.tech_params_service import l_codes
    lc = l_codes(db)
    if lc is not None:   # поля для логиста — по настройке «Поля для логиста»
        out["fields"] = [{**f, "is_l": f["code"] in lc} for f in out["fields"]]
    from ..services import request_fields as rf   # обязательность — по «Настройки → Заявка» (D-069)
    out["required"], out["required_calc"] = sorted(rf.codes(db, "create")), sorted(rf.codes(db, "calc"))
    out["required_fields"] = rf.public(db)
    return out


@router.get("/rfq/template/file")
def rfq_template_file(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Пустой шаблон RFQ для отправки заводу."""
    from fastapi.responses import FileResponse
    from ..models import Template
    from ..services.rfq_template import clean_template_copy
    custom = db.scalar(select(Template).where(Template.kind == "rfq", Template.is_active.is_(True)).order_by(Template.version.desc()))
    dst = clean_template_copy(os.path.join(tempfile.mkdtemp(), "RFQ_RU-CN.xlsx"), custom.file_path if custom else None)
    return FileResponse(dst, filename="RFQ_RU-CN.xlsx")


@router.post("/{deal_id}/rfq/preview")
async def rfq_preview(deal_id: str, file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Предпросмотр распознанных полей с подсветкой пустых обязательных (ничего не сохраняет)."""
    deal = get_deal_or_404(db, deal_id, user)
    _editable_by_manager(deal, user)
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
        shutil.copyfileobj(file.file, tmp)
        path = tmp.name
    try:
        from ..services.tech_params_service import l_codes
        from ..services import request_fields as rf
        parsed = parse_rfq(path, required=rf.codes(db, "create")).apply_l_codes(l_codes(db))
    finally:
        os.unlink(path)
    return parsed.to_dict()


@router.post("/{deal_id}/rfq/import", status_code=201)
async def rfq_import(deal_id: str, file: UploadFile = File(...), price_comment: str = Form(""), machine_type_id: str = Form(""), db: Session = Depends(get_db),
                     user: CurrentUser = Depends(get_current_user)):
    """Разбирает файл, создаёт позицию, пополняет каталог и историю цен, кладёт файл в 01 Запрос и RFQ."""
    deal = get_deal_or_404(db, deal_id, user)
    _editable_by_manager(deal, user)
    tmpdir = tempfile.mkdtemp()
    path = os.path.join(tmpdir, safe_filename(file.filename, "rfq.xlsx"))
    with open(path, "wb") as f:
        shutil.copyfileobj(file.file, f)
    from ..services.tech_params_service import l_codes
    from ..services import request_fields as rf
    parsed = parse_rfq(path, required=rf.codes(db, "create")).apply_l_codes(l_codes(db))   # поля для логиста — по настройке
    attempt = (db.scalar(select(RfqImport.attempt).where(RfqImport.deal_id == deal.id).order_by(RfqImport.attempt.desc())) or 0) + 1
    imp = RfqImport(deal_id=deal.id, file_path=path, file_hash=sha256_file(path), template_version=parsed.template_version,
                    attempt=attempt, parsed=parsed.to_dict(), errors=[e.__dict__ for e in parsed.errors], imported_by=user.id)
    db.add(imp)
    db.flush()   # id попытки нужен позиции (rfq_import_id) — источник «RFQ» в списке позиций
    if not parsed.ok:
        db.commit()
        raise HTTPException(422, {"message": "Ошибки импорта — исправьте файл и загрузите повторно", "errors": imp.errors,
                                  "missing_required": parsed.missing_required})
    # завод (в запросе клиента его может не быть — выберем при запросе заводу, D-069)
    fname = (parsed.header.get("factory_name") or "").strip()
    factory = db.scalar(select(Factory).where(Factory.name == fname)) if fname else None
    from ..services.suppliers import is_approved, new_factory_status
    if factory is None and fname:
        factory = Factory(name=fname, address=parsed.header.get("factory_address") or "", supplies=["gsho"], **new_factory_status(user))
        db.add(factory)
        db.flush()
    if factory is not None and not is_approved(factory):
        imp.factory_id = factory.id
        imp.errors = [*(imp.errors or []), {"code": "0.7", "message": f"Завод «{fname}» не утверждён КД или ЗГД", "severity": "error"}]
        db.commit()
        raise HTTPException(409, f"Завод «{fname}» {'заведён и ' if factory.approval_status == 'pending' else ''}ждёт утверждения КД или ЗГД "
                                 "(раздел «Поставщики») — загрузите RFQ повторно после утверждения")
    imp.factory_id = factory.id if factory else None
    from ..services.catalog_service import resolve_trademark
    pos_data = parsed.position
    # D-352: тип — выбранный менеджером, иначе точное совпадение с каталогом; иной текст файла остаётся словами клиента
    from ..services import machine_binding as mb
    said = str(pos_data.get("machine_type") or "").strip()
    mt = mb.choose(db, None, machine_type_id) if machine_type_id else mb.by_name(db, said)
    pos = Position(
        deal_id=deal.id, factory_id=factory.id if factory else None, machine_type=mt.name if mt else "", machine_type_id=mt.id if mt else None,
        client_type_text=said, model=str(pos_data.get("model") or ""),
        qty=int(pos_data.get("qty") or 1), unit_price=float(pos_data.get("unit_price") or 0), currency=pos_data.get("currency") or "CNY",
        options=parsed.options, options_price=pos_data.get("options_price") or 0.0, basis=pos_data.get("basis") or "FCA",
        delivery_point=pos_data.get("delivery_point") or "", production_days=int(pos_data.get("production_days") or 90),
        delivery_days=int(pos_data.get("delivery_days") or 10), warranty_months=pos_data.get("warranty_months"),
        warranty_hours=pos_data.get("warranty_hours"), zip_price=pos_data.get("zip_price"),
        tech_params={**parsed.tech_params, "_source_file": file.filename, "_rfq": {"title": parsed.title, "version": parsed.template_version,
                     "sections": parsed.sections, "filled": parsed.filled_count, "total": len(parsed.fields),
                     "fields": {c: f.as_dict() for c, f in parsed.fields.items()}}},
        logistics_params=parsed.logistics_params, rfq_import_id=imp.id,
        trademark=resolve_trademark(db, factory.id if factory else None, str(pos_data.get("model") or ""), str(pos_data.get("trademark") or "")),
        service_calc={"spare_parts": parsed.spare_parts, "zip_target_hours": parsed.zip_target_hours, "zip_currency": parsed.zip_currency},
    )
    pos.price_reference = _price_ref(db, pos, price_comment) if factory and pos.unit_price else {}
    if pos.price_reference.get("needs_comment") and not price_comment:
        db.commit()
        raise HTTPException(422, {"message": "Отклонение цены завода от истории выше порога — укажите комментарий",
                                  "price_reference": pos.price_reference, "preview": parsed.to_dict()})
    if pos_data.get("production_days"):   # срока в запросе клиента может не быть
        pos.production_term = {"value": pos.production_days, "unit": "calendar_days", "start_event": "factory_contract", "source": "rfq",
                               "set_by": user.id, "set_at": msk_today().isoformat(), "comment": "", "fixed": False}
    db.add(pos)
    db.flush()
    if factory and pos.unit_price:
        _record_price(db, pos, deal)
    from ..services.tech_params_service import rows_from_rfq
    rows_from_rfq(db, pos, parsed, user.id)   # задача 4: таблица технических характеристик из ответа завода в шаблоне RFQ
    db.refresh(pos)
    from ..services.offers_service import offer_from_position
    offer_from_position(db, deal, pos, user.id, f"RFQ: {file.filename or ''}")   # ответ завода в RFQ → «Заводы и ответы»
    ensure_default_variant(db, deal)
    # шапка сделки из раздела 0 опросника (заполняем только пустое, менеджер мог ввести раньше)
    deal.operating_conditions = {**(deal.operating_conditions or {}), **{k: parsed.header.get(k) for k in ("temp_min", "temp_max", "operating_conditions") if parsed.header.get(k) is not None}}
    if not deal.kp_due and parsed.header.get("kp_due"):
        try:
            deal.kp_due = date.fromisoformat(str(parsed.header["kp_due"])[:10])
        except ValueError:
            pass
    if parsed.header.get("priority") and deal.priority == "normal":
        deal.priority = str(parsed.header["priority"])
    if deal.service_flag and not deal.target_hours and parsed.zip_target_hours:
        deal.target_hours = parsed.zip_target_hours
    # каталог оборудования: новая модель или различия с каталогом
    from ..services.catalog_service import find_model, norm_name
    cat = find_model(db, factory.id, pos.model, pos.machine_type) if factory and pos.model else None   # D-269: и по наименованию машины
    catalog_diff = {}
    if cat is None and factory and pos.model and norm_name(pos.machine_type):
        cat_new = EquipmentModel(factory_id=factory.id, machine_type=pos.machine_type.strip(), machine_type_id=pos.machine_type_id, model=pos.model, trademark=pos.trademark, tech_params=parsed.tech_params,
                                 logistics_params=parsed.logistics_params)
        db.add(cat_new)
        db.flush()
        pos.equipment_model_id = cat_new.id
    elif cat is not None:
        for code, f in {**parsed.tech_params, **parsed.logistics_params}.items():
            old = (cat.tech_params.get(code) or cat.logistics_params.get(code) or {}).get("value")
            if old not in (None, f.get("value")):
                catalog_diff[code] = {"name": f.get("name"), "catalog": old, "rfq": f.get("value")}
    # файл в хранилище
    try:
        ensure_folders(db, deal)
        stored = adapters.storage().upload(path, deal.storage_folder, "01_rfq", f"RFQ_{(factory.name if factory else 'запрос')[:30]}_v{attempt}.xlsx")
        db.add(Attachment(deal_id=deal.id, folder="01_rfq", entity="position", entity_id=pos.id, file_name=safe_filename(file.filename, "rfq.xlsx"),
                          storage_path=stored.path, storage_url=stored.url, sha256=stored.sha256, size=stored.size, uploaded_by=user.id))
        imp.file_path = stored.path
    except Exception as e:
        audit(db, user.id, deal.id, "rfq", imp.id, "storage_failed", comment=str(e)[:300])
    audit(db, user.id, deal.id, "position", pos.id, "import_rfq", after={"file": file.filename, "attempt": attempt})
    type_note = []
    if not mt:
        type_note = [{"code": "1.1", "severity": "warning", "message": f"В файле тип «{said}» — его нет в каталоге. Выберите тип в позиции" if said else "Выберите тип машины в позиции"}]
    elif said and said.lower() != mt.name.lower():
        type_note = [{"code": "1.1", "severity": "warning", "message": f"В файле «{said}», в сделке остаётся выбранный тип «{mt.name}»"}]
    db.commit()
    return {"position": serialize(pos), "price_reference": pos.price_reference, "catalog_diff": catalog_diff,
            "warnings": [e for e in imp.errors if e["severity"] == "warning"] + type_note, "template_version": parsed.template_version}


@router.post("/{deal_id}/positions/{pos_id}/catalog-update")
def catalog_update(deal_id: str, pos_id: str, codes: list[str], db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Менеджер выбрал: обновить каталог значениями из RFQ по указанным кодам (иначе значения остаются только в сделке)."""
    deal = get_deal_or_404(db, deal_id, user)
    pos = db.get(Position, pos_id)
    from ..services.catalog_service import find_model
    cat = find_model(db, pos.factory_id, pos.model, pos.machine_type) if pos else None
    if cat is None:
        raise HTTPException(404, "В каталоге нет машины с таким наименованием, заводом и моделью")
    tp, lp = dict(cat.tech_params), dict(cat.logistics_params)
    for code in codes:
        if code in pos.logistics_params:
            lp[code] = pos.logistics_params[code]
        elif code in pos.tech_params:
            tp[code] = pos.tech_params[code]
    cat.tech_params, cat.logistics_params = tp, lp
    audit(db, user.id, deal.id, "equipment_model", cat.id, "update_from_rfq", after={"codes": codes})
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ переходы менеджера

class SendToCalcIn(BaseModel):
    force: bool = False          # КД / ЗГД: отправить, хотя обязательные данные заполнены не до конца
    comment: str = ""


@router.post("/{deal_id}/send-to-calc")
def send_to_calc_ep(deal_id: str, body: Optional[SendToCalcIn] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    body = body or SendToCalcIn()
    deal = lock_active_deal(db, deal_id, user)
    if not user.has(Role.CD, Role.GD):      # КД и ЗГД отправляют на расчёт и не свою сделку
        _editable_by_manager(deal, user)
    from ..services import machine_binding as mb
    mb.require(deal.positions)      # D-352: без утверждённого типа дальше нельзя, в том числе «без полных данных»
    errors = manager_checks(_deal_dict(deal))
    if errors and not (body.force and user.has(Role.CD, Role.GD)):
        raise HTTPException(422, {"message": "Проверки не пройдены", "errors": errors, "can_force": user.has(Role.CD, Role.GD)})
    if errors and not deal.positions:
        raise HTTPException(422, {"message": "В сделке нет позиций — считать нечего", "errors": errors})
    if errors:
        audit(db, user.id, deal.id, "deal", deal.id, "send_to_calc_incomplete", None,
              {"missing": errors, "comment": body.comment}, f"Отправлено на расчёт без полных данных: {'; '.join(str(e) for e in errors)}"
              + (f". {body.comment}" if body.comment else ""))
    st = DealState(status=deal.status, service_flag=deal.service_flag)
    try:
        tr = send_to_calc(st, msk_today(), sla(db))
    except Exception as e:
        raise HTTPException(409, str(e))
    deal.logistics_done = deal.service_done = False
    complete_tasks(db, deal, block="manager")
    apply_transition(db, deal, tr, user.id)
    db.commit()
    return {"status": deal.status.value}


class KpSentIn(BaseModel):
    sent_file_hash: str = ""
    recipients: list[str]                  # «Кому»
    cc: list[str] = []
    sent_via: str = "outlook"   # outlook | system
    dispatch_key: str = ""      # D-188: повтор не создаёт второй снимок


@router.post("/{deal_id}/kp-sent")
def kp_sent_ep(deal_id: str, body: KpSentIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services import kp_dispatch as kd
    deal = kd.lock_send(db, deal_id, user)
    _editable_by_manager(deal, user)
    from ..services.mirror_offers import require_chain_visa
    require_chain_visa(db, deal)
    previous = kd.existing(db, body.dispatch_key)
    if previous:
        if previous.deal_id != deal.id or previous.sent_by != user.id or previous.method != "manual" or previous.request_hash != kd.fingerprint(body):
            raise HTTPException(409, "Ключ использован другой отправкой")
        return {"status": deal.status.value, "repeated": True}
    kd.check_pending(db, deal.id, body.dispatch_key)
    items = kd.resolve(db, deal, body.recipients, body.cc)   # D-188: только контакты клиента, «Кому» и «Копия» раздельно
    from .pricing import _last_revision
    ver=db.get(DealVersion,deal.approved_version_id) if deal.approved_version_id else None
    last=_last_revision(db,deal,ver) if ver else None
    target=last or ver
    if body.sent_file_hash and (not target or (target.client_offer or {}).get("sha256") != body.sent_file_hash):
        raise HTTPException(409,"Файл КП изменился. Откройте отправку заново")
    from ..services.accepted_kp import enabled
    if enabled(deal.id) and not body.sent_file_hash:
        raise HTTPException(409,"Нужно подтвердить конкретный файл КП")
    mark_kp_sent(db, deal, user, [i["email"] for i in items], body.sent_via)
    kd.record(db, deal, items, "manual", user.id, request_hash=kd.fingerprint(body), subject=f"КП по сделке {deal.number}", version_id=deal.approved_version_id, revision_no=(last.no if last else 0) if body.sent_file_hash else None, key=body.dispatch_key)
    db.commit()
    return {"status": deal.status.value}


def mark_kp_sent(db: Session, deal: Deal, user: CurrentUser, recipients: list[str], sent_via: str, subject: str = "", body_text: str = "") -> None:
    """Отметка «КП отправлено»: переход статуса, лента, задачи, история цен клиентам, предложение пополнить каталог."""
    try:
        tr = wf_kp_sent(DealState(status=deal.status, service_flag=deal.service_flag))
    except Exception as e:
        raise HTTPException(409, str(e))
    db.add(FeedEntry(deal_id=deal.id, kind="mail_out", direction="out", counterparty=", ".join(recipients),
                     subject=subject or f"КП по сделке {deal.number}", body=body_text or f"Отправлено через {sent_via}", user_id=user.id))
    complete_tasks(db, deal, block="kp")
    apply_transition(db, deal, tr, user.id)
    schedule_status_check(db, deal, user.id, note="КП отправлено")
    # задачи 7, 8: история цен клиентам по отправленной версии КП; предложение занести оборудование в каталог
    from ..services.catalog_service import record_client_prices, propose_catalog_task
    record_client_prices(db, deal, user.id)
    propose_catalog_task(db, deal, user.id)


def schedule_status_check(db: Session, deal: Deal, user_id: Optional[str], expected_on: Optional[date] = None, note: str = "") -> date:
    """Ожидание результата: задача менеджеру «уточнить у клиента решение по КП» к дате ожидаемого решения
    (или через N рабочих дней из настроек), прежняя задача ожидания закрывается."""
    from ..core.workflow import add_business_days
    from ..models import Task
    from ..services import settings_service
    from ..services.deal_service import notify
    complete_tasks(db, deal, block="waiting")
    days = int(settings_service.get(db, "waiting_check_days") or 5)
    due = expected_on or add_business_days(msk_today(), days)
    deal.decision_expected_on = due
    title = f"Уточнить у клиента решение по КП (ждём до {due.strftime('%d.%m')})"
    db.add(Task(deal_id=deal.id, role=Role.MANAGER.value, assignee_id=deal.manager_id, title=title, block="waiting", due=due))
    if deal.manager_id:
        notify(db, deal, deal.manager_id, "waiting", None, f"{deal.number}: {title}" + (f" — {note}" if note else ""))
    return due


class StatusCheckIn(BaseModel):
    note: str = ""                          # что сказал клиент
    expected_on: Optional[date] = None      # когда ждём решение; пусто — через N рабочих дней по настройке


@router.post("/{deal_id}/status-check")
def status_check(deal_id: str, body: StatusCheckIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Менеджер уточнил статус у клиента: отметка «уточнил», заметка, следующая дата напоминания."""
    deal = lock_active_deal(db, deal_id, user)
    if deal.status != DealStatus.KP_SENT:
        raise HTTPException(409, "Ожидание результата — только после отправки КП")
    if not (user.has(Role.CD, Role.GD) or user.manages(deal)):
        raise HTTPException(403, "Статус уточняет менеджер сделки, КД или ЗГД")
    if body.expected_on and body.expected_on < msk_today():
        raise HTTPException(422, "Дата ожидаемого решения уже прошла")
    deal.status_checked_on = msk_today()
    deal.status_check_note = body.note.strip()
    due = schedule_status_check(db, deal, user.id, body.expected_on)
    db.add(FeedEntry(deal_id=deal.id, kind="note", direction="in", counterparty=deal.client.name if deal.client else "",
                     subject=f"Статус уточнён, решение ждём до {due.strftime('%d.%m.%Y')}", body=body.note.strip(), user_id=user.id))
    audit(db, user.id, deal.id, "deal", deal.id, "status_check", None, {"note": body.note.strip(), "expected_on": due.isoformat()})
    db.commit()
    from ..services.execution_service import status_detail
    return {"status_checked_on": deal.status_checked_on.isoformat(), "decision_expected_on": due.isoformat(), "status_detail": status_detail(deal)}


class OutcomeIn(BaseModel):
    outcome: str
    reason: str = ""                       # D-320: пусто — текст из кодов причин
    won_variant_id: Optional[str] = None   # задача 5: какое предложение выбрал клиент
    offer_id: Optional[str] = None
    offer_hash: Optional[str] = None
    acceptance_basis: str = Field("", max_length=1000)
    full_scope: bool = False
    # D-320 (этап 6а): коды причин из справочника, частичная победа (проигранные строки), конкурент при проигрыше
    codes: list[str] = Field(default_factory=list)
    partial: bool = False
    lost_lines: list[dict] = Field(default_factory=list)
    competitor: str = Field("", max_length=255)
    competitor_price: Optional[float] = None
    competitor_currency: str = Field("", max_length=3)
    # D-329: победитель торгов {mode: offer|manual|unknown, offer_id | competitor, inn, brand, model, amount, currency, vat_included, final_amount}
    winner: Optional[dict] = None


@router.get("/{deal_id}/handover-options")
def handover_options(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services import accepted_kp as ak
    deal = get_deal_or_404(db,deal_id,user)
    if not (user.has(Role.CD,Role.GD) or (user.acts_as_manager(deal))):
        raise HTTPException(403)
    options=[]
    if ak.enabled(deal.id) and deal.status == DealStatus.KP_SENT:
        for key,no,p in ak.sources(db,deal):
            for vid,v in p["variants"].items():
                options.append(dict(id=key, hash=p["sha256"], no=no, variant=vid, name=v["name"], total=v["gross"], currency=v["currency"]))
    return {"enabled":ak.enabled(deal.id),"options":options}


@router.get("/{deal_id}/outcome-scope")
def outcome_scope(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user), variant_id: Optional[str] = None):
    """D-320: справочник причин, что из запроса клиента не вошло в КП (кандидаты в проигранные строки), сохранённые строки."""
    from ..services import outcomes as oc
    deal = get_deal_or_404(db, deal_id, user)
    lines = oc.lost_lines(db, deal)
    if not user.has(Role.CD, Role.GD):
        for x in lines:
            x["competitor_price"] = None
    from ..models import Competitor
    from ..services import tender_winner as tw
    can_price = user.has(Role.CD, Role.GD)
    if not can_price:
        for x in lines:
            x["winner"] = tw.strip_price(x.get("winner") or {})
    # D-329: цены конкурентов сделки — для выбора победителя (менеджеру — без цен); справочник конкурентов и моделей — подсказки
    try:
        scope_data = oc.scope(db, deal, variant_id)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"reasons": oc.REASONS, **scope_data, "lost_lines": lines, "can_price": can_price,
            "competitor": deal.competitor, "competitor_price": deal.competitor_price if can_price else None,
            "competitor_currency": deal.competitor_currency,
            "winner": (deal.winner or {}) if can_price else tw.strip_price(deal.winner or {}),
            "offers": tw.deal_offers(db, deal, can_price),
            "competitors": [{"name": c.name, "inn": c.inn} for c in db.scalars(select(Competitor).order_by(Competitor.name)).all()],
            "models": tw.model_suggestions(db)}


@router.post("/{deal_id}/outcome")
def outcome_ep(deal_id: str, body: OutcomeIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal, peers = lock_outcome_group(db, deal_id, user)
    # исход сделки отмечают менеджер сделки, КД и ЗГД
    if not (user.has(Role.CD, Role.GD) or (user.acts_as_manager(deal))):
        raise HTTPException(403, "Результат сделки отмечают менеджер сделки, КД или ЗГД")
    from ..services import outcomes as oc
    codes = [c for c in dict.fromkeys(body.codes) if c in oc.REASONS.get(body.outcome, {})]
    if len(codes) != len(set(body.codes)):
        raise HTTPException(422, "Причина не из справочника")
    if not body.reason.strip():
        body.reason = oc.reason_text(body.outcome, codes, "")
    if not body.reason.strip():
        raise HTTPException(422, "Укажите причину")
    lines: list[dict] = []
    if body.outcome == "won":
        if body.partial:
            try:
                lines = oc.check_lines(body.lost_lines)
            except ValueError as e:
                raise HTTPException(422, str(e))
            if not lines:
                raise HTTPException(422, "Частичная победа: укажите, что не выиграно (позиция, количество, причина)")
    if (body.competitor_price or any(x.get("competitor_price") for x in lines)) and not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Цену конкурента вводят КД или ЗГД (D-066); укажите только название")
    if body.outcome == "won":
        if body.won_variant_id:
            selected_variant = next((v for v in deal.variants if v.id == body.won_variant_id and v.in_kp), None)
            if selected_variant is None:
                from ..services import accepted_kp as ak
                # В защищённой передаче чужой вариант означает конфликт с отправленным снимком.
                raise HTTPException(409 if ak.enabled(deal.id) else 422, "Выберите предложение из КП этой сделки")
            if deal.approved_version_id:
                version = db.get(DealVersion, deal.approved_version_id)
                if version is None or version.deal_id != deal.id or selected_variant.id not in (version.calc_result or {}).get("variants", {}):
                    raise HTTPException(409, "Предложение не входит в утверждённую версию. Повторите согласование")
        if deal.has_alternatives and not body.won_variant_id:
            raise HTTPException(422, "Укажите, какое предложение выбрал клиент")
        data = oc.scope(db, deal, body.won_variant_id)
        if body.partial:
            try:
                oc.check_lost_scope(data, lines)
            except ValueError as e:
                raise HTTPException(422, str(e))
        elif data["gaps"]:
            raise HTTPException(422, {"message": "Часть запроса клиента не вошла в КП — отметьте частичную победу и укажите причины",
                                      "gaps": data["gaps"]})
    # D-329: победитель торгов — из цен конкурентов сделки или вручную; копия фиксируется в итоге
    from ..services import tender_winner as tw
    can_price = user.has(Role.CD, Role.GD)
    winner = tw.resolve(db, deal, body.winner, user.id, can_price) if body.outcome == "lost" else {}
    for i, x in enumerate(lines, 1):
        x["winner"] = tw.resolve(db, deal, x.pop("winner_in", None), user.id, can_price, f"Строка {i}")
        if x["winner"]:
            x["competitor"], x["competitor_price"], x["currency"] = tw.legacy(x["winner"])
    if body.outcome == "won":
        from ..services import accepted_kp as ak
        if body.offer_id and not ak.enabled(deal.id):
            raise HTTPException(409,"Защищённая передача не включена для этой сделки")
        if ak.enabled(deal.id):
            db.refresh(deal, with_for_update=True)
            if deal.accepted_kp or deal.status != DealStatus.KP_SENT:
                raise HTTPException(409,"Принимается только отправленное КП, один раз")
            if not body.full_scope or not body.acceptance_basis.strip():
                raise HTTPException(422,"Укажите основание и подтвердите весь состав. Для частичной победы пересчитайте и согласуйте отдельное КП")
            selected = next(((no,p) for key,no,p in ak.sources(db,deal) if key==body.offer_id and p["sha256"]==body.offer_hash),None)
            if not selected or body.won_variant_id not in selected[1]["variants"]:
                raise HTTPException(409,"Нет снимка этой редакции и варианта; выберите актуальный файл либо сформируйте новое КП")
            no,p=selected
            from datetime import datetime, timezone
            deal.accepted_kp=dict(offer=p["variants"][body.won_variant_id], variant_id=body.won_variant_id,version_id=deal.approved_version_id,
                                  source_id=body.offer_id,revision=no,sha256=body.offer_hash,basis=body.acceptance_basis.strip(),by=user.id,at=datetime.now(timezone.utc).isoformat())
            audit(db,user.id,deal.id,"deal",deal.id,"accepted_kp",None,{k:v for k,v in deal.accepted_kp.items() if k!="offer"})
    try:
        tr = wf_close(DealState(status=deal.status, service_flag=deal.service_flag), body.outcome, body.reason, msk_today(), sla(db))
    except Exception as e:
        raise HTTPException(409, str(e))
    complete_tasks(db, deal, block="waiting")   # ожидание результата закончено
    deal.outcome, deal.outcome_reason = body.outcome, body.reason
    from datetime import datetime as _dt, timezone as _tz
    deal.outcome_codes, deal.outcome_partial, deal.outcome_at = codes, bool(lines), _dt.now(_tz.utc)
    deal.competitor = body.competitor.strip() if body.outcome == "lost" else ""
    deal.competitor_price = body.competitor_price if body.outcome == "lost" else None
    deal.competitor_currency = body.competitor_currency.upper() if body.outcome == "lost" and body.competitor_price else ""
    deal.winner = winner
    if winner:
        deal.competitor, deal.competitor_price, deal.competitor_currency = tw.legacy(winner)
    oc.save_lines(db, deal, lines, user.id)
    if winner:   # D-329: в ленте сделки — кто выиграл, без цены (цены видят только КД и ЗГД)
        db.add(FeedEntry(deal_id=deal.id, kind="system", subject="Итог торгов",
                         body="Победитель неизвестен" if winner["mode"] == "unknown" else
                         "Победитель: " + (winner.get("competitor") or "название неизвестно")
                         + (f" (ИНН {winner['inn']})" if winner.get("inn") else "")
                         + (f", {' '.join(x for x in (winner.get('brand'), winner.get('model')) if x)}" if winner.get("brand") or winner.get("model") else ""),
                         user_id=user.id))
    oc.register_competitors(db, [deal.competitor] + [x["competitor"] for x in lines], user.id)
    if lines:
        db.add(FeedEntry(deal_id=deal.id, kind="system", subject="Частичная победа",
                         body="Не выиграно: " + "; ".join(f"{x['name']} × {x['qty']} — {oc.REASONS['lost'][x['reason_code']]}"
                                                         + (f" ({x['competitor']})" if x["competitor"] else "") for x in lines), user_id=user.id))
    if body.won_variant_id:
        deal.won_variant_id = body.won_variant_id
    elif not deal.has_alternatives:
        deal.won_variant_id = next((v.id for v in deal.variants if v.is_default), None)
    apply_transition(db, deal, tr, user.id)
    from ..services.catalog_service import update_client_price_outcome
    update_client_price_outcome(db, deal)
    closed_related: list[str] = []
    if body.outcome == "won":
        from ..services.execution_service import rebuild_stages
        stages = rebuild_stages(db, deal)
        if a := deal.accepted_kp:
            payable = [s for s in stages if s.code in ("client_advance","client_final")]
            o=a["offer"]
            if not payable or any(s.amount is None or s.currency != o["currency"] for s in payable) or abs(sum(float(s.amount) for s in payable)-o["gross"]) > 0.011:
                raise HTTPException(409,"Сумма графика или валюта не совпадает с принятым КП. Передача остановлена; проверьте график и пересчитайте редакцию")
        # задача 9: связанные заявки по тому же запросу клиента закрываются автоматически
        if deal.request_group_id and not lines:
            from ..core.workflow import OPEN_STATUSES
            from ..services.notification_kinds import close_stage_notices
            from ..services.finance.sources import sync_calculation
            for d in peers:
                if d.status in OPEN_STATUSES and not d.archived_at and not d.deleted_at and d.client_id == deal.client_id:
                    before = d.status.value
                    d.status, d.outcome, d.outcome_reason = DealStatus.LOST, "lost", f"Клиент выбрал другое предложение ({deal.number})"
                    d.outcome_at, d.outcome_codes = deal.outcome_at, ["other"]
                    close_stage_notices(db, d.id)
                    audit(db, user.id, d.id, "deal", d.id, "status", {"status": before}, {"status": "lost", "auto_group": True}, d.outcome_reason)
                    db.add(FeedEntry(deal_id=d.id, kind="system", subject="Заявка закрыта", body=d.outcome_reason, user_id=user.id))
                    complete_tasks(db, d)
                    update_client_price_outcome(db, d)
                    if d.approved_version_id:
                        sync_calculation(db, d, user.id)
                    closed_related.append(d.number)
    db.commit()
    return {"status": deal.status.value, "closed_related": closed_related}


class ReopenIn(BaseModel):
    reason: str


@router.post("/{deal_id}/reopen")
def reopen(deal_id: str, body: ReopenIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Вернуть в работу, не объявляя неотправленное КП отправленным и не восстанавливая утраченную визу."""
    deal = lock_active_deal(db, deal_id, user)
    if not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Вернуть сделку в работу могут КД или ЗГД")
    if deal.status not in (DealStatus.LOST, DealStatus.CANCELLED):
        raise HTTPException(409, "Вернуть в работу можно проигранную или отменённую сделку")
    if not body.reason.strip():
        raise HTTPException(422, "Укажите причину")
    if deal.contract_signed_at or deal.factory_contract_signed_at or deal.accepted_kp:
        raise HTTPException(409, "Есть принятые или подписанные обязательства. Требуется сверка, автоматический возврат запрещён")
    from ..core.workflow import TransitionResult, TaskSpec, add_business_days
    from ..models import Approval
    from datetime import datetime, timezone
    prior = db.scalar(select(AuditLog).where(AuditLog.deal_id == deal.id, AuditLog.entity == "deal", AuditLog.action == "status")
                      .order_by(AuditLog.id.desc()).limit(1))
    before = (prior.before or {}).get("status") if prior and (prior.after or {}).get("status") == deal.status.value else None
    version = db.get(DealVersion, deal.approved_version_id) if deal.approved_version_id else None
    valid_version = version is not None and version.deal_id == deal.id and version.reason == "approval"
    if valid_version and before in (DealStatus.APPROVED.value, DealStatus.KP_SENT.value):
        status = DealStatus(before)
    elif before == DealStatus.DRAFT.value:
        status = DealStatus.DRAFT
    else:
        status = DealStatus.REWORK
    deal.outcome, deal.outcome_reason = None, ""
    deal.outcome_codes, deal.outcome_partial, deal.outcome_at, deal.competitor, deal.competitor_price, deal.competitor_currency = [], False, None, "", None, ""
    deal.winner, deal.won_variant_id = {}, None
    deal.decision_expected_on = None
    from ..services import outcomes as oc
    oc.save_lines(db, deal, [], user.id)
    tr = TransitionResult(status=status, audit=f"Возвращена в работу: {body.reason.strip()}")
    if status == DealStatus.APPROVED:
        tr.tasks.append(TaskSpec(Role.MANAGER, "Проверить и отправить согласованное КП", add_business_days(msk_today(), sla(db).manager_rework_days), "kp"))
    elif status in (DealStatus.DRAFT, DealStatus.REWORK):
        # Утверждённый снимок сохраняем как историю, не считаем его действующей визой.
        for approval in db.scalars(select(Approval).where(Approval.deal_id == deal.id, Approval.reset_at.is_(None))):
            approval.reset_at = datetime.now(timezone.utc)
        deal.logistics_done = deal.service_done = False
        tr.tasks.append(TaskSpec(Role.MANAGER, "Проверить исходные данные после возврата", add_business_days(msk_today(), sla(db).manager_rework_days), "manager"))
    complete_tasks(db, deal)
    apply_transition(db, deal, tr, user.id)
    if status == DealStatus.KP_SENT:
        schedule_status_check(db, deal, user.id, note="Сделка возвращена в работу")
    db.add(FeedEntry(deal_id=deal.id, kind="system", subject="Сделка возвращена в работу", body=body.reason, user_id=user.id))
    from ..services.catalog_service import update_client_price_outcome
    update_client_price_outcome(db, deal)
    db.commit()
    return {"status": deal.status.value}


class DuplicateIn(BaseModel):
    offer_id: Optional[str] = None       # задача 9: ответ завода, который переносится в новую заявку
    copy_calcs: bool = True              # копировать расчёты логиста и сервиса (помечаются «проверить»)
    comment: str = ""


@router.post("/{deal_id}/duplicate", status_code=201)
def duplicate(deal_id: str, body: DuplicateIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Задача 9: «Дублировать заявку» — новая сделка того же клиента с копией требований, технических характеристик, изображений,
    выбранного ответа завода и (по умолчанию) расчётов логиста и сервиса. Номер — производный (D-2026-0042-2)."""
    deal = get_deal_or_404(db, deal_id, user)
    if not (user.has(Role.GD, Role.CD) or (user.acts_as_manager(deal))):
        raise HTTPException(403)
    from ..services.offers_service import duplicate_deal
    new = duplicate_deal(db, deal, user.id, offer_id=body.offer_id, copy_calcs=body.copy_calcs, comment=body.comment)
    db.commit()
    db.refresh(new)
    return deal_payload(new, user)


@router.get("/{deal_id}/related")
def related(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Связанные заявки по одному запросу клиента (задача 9)."""
    deal = get_deal_or_404(db, deal_id, user)
    if not deal.request_group_id:
        return []
    out = []
    for d in db.scalars(select(Deal).where(Deal.request_group_id == deal.request_group_id, Deal.deleted_at.is_(None)).order_by(Deal.number)).all():
        row = {"id": d.id, "number": d.number, "status": d.status.value, "outcome": d.outcome, "parent_deal_id": d.parent_deal_id,
               "factories": sorted({p.factory_id for p in d.positions}), "models": [p.designation for p in d.positions], "current": d.id == deal.id}
        if user.can("price"):
            v0 = next((v for v in d.variants if v.price_rub is not None), None)
            row["price_rub"] = _actual_sale(d, v0, db)["price_rub"]
        out.append(row)
    return out


# ------------------------------------------------------------------ лента, версии, вложения, журнал

# лента сделки — app/api/deal_feed.py (D-127)


@router.get("/{deal_id}/versions")
def versions(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    rows = db.scalars(select(DealVersion).where(DealVersion.deal_id == deal.id).order_by(DealVersion.version_no.desc())).all()
    out = []
    for v in rows:
        d = serialize(v, exclude={"calc_input", "calc_result"})
        if not user.can("cost_files"):
            d.pop("excel_path", None)                         # без права на папку 04 — только версия без себестоимости
        out.append(d)
    return filter_payload(out, user)


@router.get("/{deal_id}/versions/{ver_id}")
def version_detail(deal_id: str, ver_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    v = db.get(DealVersion, ver_id)
    if v is None or v.deal_id != deal.id:
        raise HTTPException(404)
    return filter_payload(serialize(v), user)


@router.get("/{deal_id}/attachments")
def attachments(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    rows = db.scalars(select(Attachment).where(Attachment.deal_id == deal.id)).all()
    if not user.can("cost_files"):
        rows = [r for r in rows if r.folder != "04_cost"]
    return [serialize(r) for r in rows]


@router.get("/{deal_id}/audit")
def audit_log(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.CD, Role.FD, Role.GD, Role.ADMIN))):
    from ..models import AuditLog
    rows = db.scalars(select(AuditLog).where(AuditLog.deal_id == deal_id).order_by(AuditLog.at.desc())).all()
    return [serialize(r) for r in rows]
