"""Несколько заводов по одному запросу клиента (задача 9): ответы-кандидаты, сравнение «параметр × завод»,
отбор КД/ЗГД, дублирование заявки, бренд подачи КП."""
from __future__ import annotations

import re
import uuid
from decimal import Decimal
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.roles import Role
from ..core.workflow import DealStatus, add_business_days
from ..models import (
    Batch, Deal, Factory, FactoryOffer, FactoryPriceHistory, FeedEntry, LocalOption, Position, PositionImage, PositionTechParam, Task,
)
from .deal_service import audit, notify
from .tech_params_service import _norm
from ..core.clock import today as msk_today


def _copy_columns(src, dst, skip: set[str]) -> None:
    for c in src.__table__.columns:
        if c.name in skip:
            continue
        setattr(dst, c.name, getattr(src, c.name))


def duplicate_deal(db: Session, deal: Deal, user_id: str, offer_id: Optional[str] = None, copy_calcs: bool = True, comment: str = "") -> Deal:
    """Новая заявка того же клиента: требования, технические характеристики, изображения, опции РФ, выбранный ответ завода;
    расчёты логиста и сервиса копируются с пометкой «проверить» и задачами на проверку. Цена КД, условия оплаты и визы — заново."""
    if not deal.request_group_id:
        deal.request_group_id = str(uuid.uuid4())
    from .deal_service import lock_deal_numbers
    lock_deal_numbers(db)        # D-315: одновременные копии одной заявки не получают один суффикс
    siblings = len(db.scalars(select(Deal.id).where(Deal.request_group_id == deal.request_group_id)).all()) or 1
    base_no = deal.number.split("-")[0:3]
    root = "-".join(base_no) if len(base_no) >= 3 else deal.number
    # первая копия — «-1» (D-2026-0033-1), следующие — «-2», «-3»…; исходная заявка остаётся без суффикса
    number = f"{root}-{siblings}"
    while db.scalar(select(Deal.id).where(Deal.number == number)):
        number = number.rsplit("-", 1)[0] + f"-{int(number.rsplit('-', 1)[1]) + 1}"
    new = Deal(number=number, machine_type_id=deal.machine_type_id, client_id=deal.client_id, contact=deal.contact, site=deal.site, region=deal.region, requested_at=deal.requested_at,
               kp_due=deal.kp_due, seller_entity_id=deal.seller_entity_id, priority=deal.priority, status=DealStatus.DRAFT, manager_id=deal.manager_id, logistician_id=deal.logistician_id,
               service_head_id=deal.service_head_id, base_currency=deal.base_currency, operating_conditions=dict(deal.operating_conditions or {}),
               service_flag=deal.service_flag, target_hours=deal.target_hours, client_payment_wishes=deal.client_payment_wishes,
               parent_deal_id=deal.id, request_group_id=deal.request_group_id, kp_brand=deal.kp_brand, has_alternatives=False)
    db.add(new)
    db.flush()
    offer = db.get(FactoryOffer, offer_id) if offer_id else None
    batch_map: dict[str, str] = {}
    if copy_calcs:
        for b in deal.batches:
            nb = Batch(deal_id=new.id)
            _copy_columns(b, nb, {"id", "deal_id", "created_at", "updated_at", "actual_events", "border_actual"})
            nb.items = {**(b.items or {}), "copied_from": deal.number, "verify": True}
            db.add(nb)
            db.flush()
            batch_map[b.id] = nb.id
    source_positions = [p for p in deal.positions if not offer or offer.source_position_id in (None, p.id)]
    for p in source_positions:
        np_ = Position(deal_id=new.id)
        _copy_columns(p, np_, {"id", "deal_id", "created_at", "updated_at", "batch_id", "rfq_import_id", "actual_events", "logistics", "service_calc",
                               "type_from_catalog"})      # D-352: копия — новая позиция, тип вне каталога нужно выбрать
        np_.batch_id = batch_map.get(p.batch_id) if copy_calcs else None
        np_.logistics = {**(p.logistics or {}), "copied_from": deal.number, "verify": True} if copy_calcs and p.logistics else {}
        np_.service_calc = {**(p.service_calc or {}), "copied_from": deal.number, "verify": True} if copy_calcs and p.service_calc else {}
        np_.factory_payments = []   # график заводу задаёт КД заново
        if np_.production_term:     # срок переносится значением; фиксацию КД / ЗГД новая сделка проходит заново
            np_.production_term = {**(np_.production_term or {}), "source": "copy", "comment": f"из сделки {deal.number}", "fixed": False}
        if offer:
            np_.factory_id, np_.model, np_.unit_price, np_.currency, np_.basis = offer.factory_id, offer.model or p.model, offer.unit_price or p.unit_price, offer.currency, offer.basis
            from .production_term import normalize
            if normalize(offer.production_term) and not (p.production_term or {}).get("fixed"):
                np_.production_term = {**normalize(offer.production_term), "source": "offer", "set_by": user_id, "set_at": msk_today().isoformat(),
                                       "comment": "ответ завода при копировании", "fixed": False}
            if offer.factory_id != p.factory_id:
                from .catalog_service import resolve_trademark
                np_.trademark = resolve_trademark(db, offer.factory_id, np_.model, machine_type=np_.machine_type or "")
            np_.factory_payments_offer = offer.factory_payments or []
            np_.offer_id = offer.id
            np_.price_reference = {}
        db.add(np_)
        db.flush()
        rows = offer.params if offer and offer.params else [{c.name: getattr(r, c.name) for c in r.__table__.columns} for r in (p.tech_param_rows or [])]
        for r in rows:
            db.add(PositionTechParam(position_id=np_.id, **{k: v for k, v in r.items() if k in PositionTechParam.__table__.columns.keys() and k not in ("id", "position_id", "created_at", "updated_at")}))
        for o in p.local_option_rows or []:
            no = LocalOption(deal_id=new.id, position_id=np_.id)
            _copy_columns(o, no, {"id", "deal_id", "position_id", "created_at", "updated_at", "ordered_at", "installed_at",
                                  # этап 3: группа, договор и даты относятся к исполнению исходной сделки
                                  "group_label", "contract_id", "site_planned_on", "site_accepted_on", "late_exception"})
            no.late_exception = {}
            no.status = "estimate" if o.status in ("ordered", "received", "installed") else o.status
            db.add(no)
        for img in p.image_rows or []:
            db.add(PositionImage(deal_id=new.id, position_id=np_.id, attachment_id=img.attachment_id, kind=img.kind, source=img.source, caption=img.caption,
                                 has_factory_logo=img.has_factory_logo, in_kp=False, send_to_factory=False, uploaded_by=img.uploaded_by))
        if offer and offer.images:
            for aid in offer.images:
                db.add(PositionImage(deal_id=new.id, position_id=np_.id, attachment_id=aid, kind="photo", source="factory", has_factory_logo=True, uploaded_by=user_id))
        if offer and offer.unit_price:
            db.add(FactoryPriceHistory(factory_id=offer.factory_id, model=np_.model, machine_type=(np_.machine_type or "").strip(), unit_price=offer.unit_price, currency=offer.currency, basis=offer.basis,
                                       production_term=offer.production_term or {}, factory_payments=offer.factory_payments or [], on=msk_today(), deal_id=new.id, source="offer"))
    db.flush()
    db.refresh(new)
    from ..api.deals import ensure_default_variant
    ensure_default_variant(db, new)
    if offer:
        offer.status, offer.selected_deal_id, offer.selected_by = "selected", new.id, user_id
        if offer.end_supplier_id:
            from . import mirror_offers as mirror
            mirror.on_selected(db, [offer], deal.id, user_id)
    if copy_calcs and (deal.batches or any(p.logistics for p in deal.positions)):
        new.logistics_done = new.service_done = False
        for role, flag, title in ((Role.LOGISTICIAN, True, "Проверить скопированный расчёт логистики (другой завод — маршрут, вес, габариты)"),
                                  (Role.SERVICE_HEAD, deal.service_flag, "Проверить скопированный расчёт сервиса (регламенты ТО другого завода)")):
            if flag:
                assignee = new.logistician_id if role == Role.LOGISTICIAN else new.service_head_id
                db.add(Task(deal_id=new.id, role=role.value, assignee_id=assignee, title=title, block="copied_calc", due=add_business_days(msk_today(), 2)))
    db.add(FeedEntry(deal_id=new.id, kind="system", subject="Заявка создана дублированием", body=f"Из {deal.number}" + (f" (ответ завода {offer.model})" if offer else "") + (f": {comment}" if comment else ""), user_id=user_id))
    db.add(FeedEntry(deal_id=deal.id, kind="system", subject="Создана связанная заявка", body=f"{new.number}" + (f" — ответ завода {offer.model}" if offer else ""), user_id=user_id))
    audit(db, user_id, new.id, "deal", new.id, "duplicate", after={"from": deal.number, "offer_id": offer_id, "copy_calcs": copy_calcs})
    return new


# ------------------------------------------------------------------ ответы заводов и сравнение

_N = r"[+-]?(?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d+)?"
_U = r"[^\s\d±<>=≤≥]+[23²³]?"
# Только известные единицы. Не приводим регистр префиксов: мВт и МВт различны.
_UNITS = {u: (kind, Decimal(factor)) for kind, group in {
    "длина": {"мм": "1", "см": "10", "м": "1000", "mm": "1", "cm": "10", "m": "1000", "毫米": "1", "米": "1000"},
    "масса": {"кг": "1", "т": "1000", "kg": "1", "t": "1000", "千克": "1", "吨": "1000"},
    "энергия": {"кВт·ч": "1", "кВтч": "1", "kWh": "1", "Wh": ".001", "千瓦时": "1"},
    "напряжение": {"В": "1", "V": "1", "кВ": "1000", "kV": "1000"},
    "заряд": {"Ah": "1", "А·ч": "1", "Ач": "1"},
    "мощность": {"Вт": "1", "кВт": "1000", "МВт": "1000000", "мВт": ".001"},
    "ток": {"А": "1", "A": "1", "мА": ".001"},
    "объём": {"м3": "1", "м³": "1", "л": ".001", "m³": "1", "m3": "1", "立方米": "1"},
}.items() for u, factor in group.items()}
_OP = {"не менее": ">=", "минимум": ">=", "от": ">=", "≥": ">=", "не более": "<=",
       "максимум": "<=", "до": "<=", "≤": "<="}


def req_status(val: str, req: str, unit: str = "", answer_unit: Optional[str] = None) -> str:
    """Сравниваем целые выражения; непонятный текст или размерность требует проверки."""
    val, req, unit = (" ".join((s or "").split()) for s in (val, req, unit))
    if not val or not req or max(len(val), len(req)) > 512 or max(sum(c.isdigit() for c in s) for s in (val, req)) > 24:
        return "unknown"
    if not any(ch.isdigit() for ch in val + req):
        a, b = val.casefold(), req.casefold()
        binary = {"да": True, "yes": True, "是": True, "нет": False, "no": False, "否": False}
        if a in binary and b in binary:
            return "match" if binary[a] == binary[b] else "mismatch"
        if a == b:
            return "match"
        if {a, b} in ({"да", "нет"}, {"соответствует", "не соответствует"}):
            return "mismatch"
        return "unknown"

    value = re.fullmatch(fr"({_N})\s*({_U})?", val)
    bound = re.fullmatch(fr"(не менее|не более|минимум|максимум|от|до|>=|<=|≥|≤|>|<|=)?\s*({_N})\s*({_U})?", req, re.I)
    interval = re.fullmatch(fr"(?:от\s+)?({_N})(?:\s*[–…]\s*|\s+-\s+|\s+до\s+)({_N})\s*({_U})?", req, re.I)
    tolerance = re.fullmatch(fr"({_N})\s*±\s*({_N})\s*({_U})?", req)
    if bound and bound[1] and req == val and (bound[3] or answer_unit is None or answer_unit == unit):
        return "match"  # завод буквально подтвердил тот же предел, включая единицу
    if not value or not (bound or interval or tolerance):
        # Обозначение модели, а не произвольное первое число из строки.
        if re.fullmatch(r"[A-Za-zА-Яа-я][\w.-]*", val) and val in re.split(r"\s+/\s+|\s+или\s+", req):
            return "match"
        return "unknown"

    def quantity(raw, u):
        kind, factor = _UNITS.get(u, (u, Decimal(1)))
        return kind, Decimal(raw.replace(" ", "").replace(",", ".")) * factor

    av, au = value.groups()
    form = bound or interval or tolerance
    x, y, ru = form.groups()
    ak, a = quantity(av, au or (unit if answer_unit is None else answer_unit))
    rk, b = quantity(y, ru or unit)
    if ak != rk:
        return "unknown"
    if bound:
        op = (x or "=").lower()
        op = _OP.get(op, op)
        ok = {"=": a == b, "<=": a <= b, ">=": a >= b, "<": a < b, ">": a > b}[op]
    else:
        _, lo = quantity(x, ru or unit)
        if tolerance:
            if b < 0:
                return "unknown"
            ok = lo - b <= a <= lo + b
        else:
            if lo > b:
                return "unknown"
            ok = lo <= a <= b
    return "match" if ok else "mismatch"


def compare(db: Session, deal: Deal, source_position: Optional[Position], can_chain: bool = False) -> dict:
    """Таблица «параметр × завод»: соответствие требованиям заказчика (match / mismatch / empty), цена, срок, условия оплаты.
    Запросы компании группы конечным поставщикам (L) не сравниваются — сравнивается её предложение (U), D-150."""
    from . import mirror_offers as mirror
    offers = db.scalars(select(FactoryOffer).where(FactoryOffer.deal_id == deal.id, FactoryOffer.mirror_of_id.is_(None)).order_by(FactoryOffer.created_at)).all()
    factories = {f.id: f for f in db.scalars(select(Factory)).all()}
    base_rows = [{c.name: getattr(r, c.name) for c in r.__table__.columns} for r in sorted(source_position.tech_param_rows or [], key=lambda r: r.no)] if source_position else []
    cols = []
    for o in offers:
        f = factories.get(o.factory_id)
        col = {"offer_id": o.id, "factory_id": o.factory_id, "factory": f.name if f else o.factory_id, "model": o.model, "unit_price": o.unit_price,
               "currency": o.currency, "basis": o.basis, "production_term": o.production_term, "factory_payments": o.factory_payments, "status": o.status,
               "answered": o.answer_received_at is not None, "images": len(o.images or []), "selected_deal_id": o.selected_deal_id}
        if o.end_supplier_id:
            col["mirror"] = mirror.view(db, o, can_chain)
        cols.append(col)
    by_offer = {o.id: {(_norm(r.get("name_ru")) or str(r.get("no"))): r for r in (o.params or [])} for o in offers}
    rows = []
    for r in base_rows:
        if r.get("local_ru"):
            continue
        key = _norm(r.get("name_ru")) or str(r.get("no"))
        req = (r.get("customer_requirement_ru") or "").strip()
        cells = []
        for o in offers:
            v = by_offer[o.id].get(key) or {}
            val = (v.get("value_ru") or v.get("value_zh") or "").strip()
            status = "empty" if not val else ("unknown" if not req else req_status(val, req, r.get("unit") or "", v.get("unit")))
            cells.append({"value": val, "value_zh": v.get("value_zh") or "", "comment": v.get("comment_ru") or "", "status": status})
        rows.append({"no": r.get("no"), "name_ru": r.get("name_ru"), "unit": r.get("unit"), "requirement": req, "required": r.get("required"), "cells": cells})
    return {"offers": cols, "rows": rows}


def submit_compare(db: Session, deal: Deal, user_id: str) -> None:
    """Менеджер отправил сравнение на отбор → задача КД (видна и ЗГД)."""
    if not db.scalar(select(Task.id).where(Task.deal_id == deal.id, Task.block == "offers", Task.done_at.is_(None))):
        db.add(Task(deal_id=deal.id, role=Role.CD.value, title="Отобрать заводы для КП (сравнение ответов)", block="offers", due=add_business_days(msk_today(), 1)))
    db.add(FeedEntry(deal_id=deal.id, kind="system", subject="Сравнение ответов заводов отправлено на отбор", body="", user_id=user_id))


def select_offers(db: Session, deal: Deal, offer_ids: list[str], user_id: str, copy_calcs: bool = True) -> list[Deal]:
    """КД/ЗГД отобрал ответы: первый — в исходную заявку (позиция обновляется), остальные — отдельные заявки дублированием.
    Неотобранные ответы остаются в истории цен завода."""
    offers = [o for o in db.scalars(select(FactoryOffer).where(FactoryOffer.deal_id == deal.id)).all() if o.id in offer_ids]
    if not offers:
        raise ValueError("Ответы не найдены")
    created: list[Deal] = []
    first, rest = offers[0], offers[1:]
    pos = next((p for p in deal.positions if p.id == first.source_position_id), deal.positions[0] if deal.positions else None)
    if pos is not None:
        if first.factory_id != pos.factory_id:
            from .catalog_service import resolve_trademark
            pos.trademark = resolve_trademark(db, first.factory_id, first.model or pos.model, machine_type=pos.machine_type or "")
        pos.factory_id, pos.model = first.factory_id, first.model or pos.model
        if first.unit_price:
            pos.unit_price, pos.currency, pos.basis = first.unit_price, first.currency, first.basis
        from .production_term import set_term
        set_term(db, pos, first.production_term, user_id, "offer", f"выбран ответ завода {first.model or ''}".strip())
        pos.factory_payments_offer, pos.offer_id = first.factory_payments or [], first.id
        for r in pos.tech_param_rows or []:
            v = next((x for x in (first.params or []) if _norm(x.get("name_ru")) == _norm(r.name_ru) or (x.get("no") == r.no and not r.name_ru)), None)
            if v:
                r.value_ru, r.value_zh, r.comment_ru = v.get("value_ru") or "", v.get("value_zh") or "", v.get("comment_ru") or ""
                r.translation_status, r.source = v.get("translation_status") or "none", "factory_answer"
        for aid in first.images or []:
            if not db.scalar(select(PositionImage.id).where(PositionImage.position_id == pos.id, PositionImage.attachment_id == aid)):
                db.add(PositionImage(deal_id=deal.id, position_id=pos.id, attachment_id=aid, kind="photo", source="factory", has_factory_logo=True, uploaded_by=user_id))
        if first.unit_price:
            db.add(FactoryPriceHistory(factory_id=first.factory_id, model=pos.model, machine_type=(pos.machine_type or "").strip(), unit_price=first.unit_price, currency=first.currency, basis=first.basis,
                                       production_term=first.production_term or {}, factory_payments=first.factory_payments or [], on=msk_today(), deal_id=deal.id, source="offer"))
    first.status, first.selected_deal_id, first.selected_by = "selected", deal.id, user_id
    for o in rest:
        created.append(duplicate_deal(db, deal, user_id, offer_id=o.id, copy_calcs=copy_calcs))
    for o in db.scalars(select(FactoryOffer).where(FactoryOffer.deal_id == deal.id, FactoryOffer.mirror_of_id.is_(None))).all():
        if o.id not in offer_ids and o.status in ("requested", "answered"):
            o.status = "rejected"
    from . import mirror_offers as mirror   # запросы конечным поставщикам — вслед за предложениями компании группы
    mirror.on_selected(db, offers, deal.id, user_id)
    for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.block == "offers", Task.done_at.is_(None))).all():
        t.done_at = datetime.now(timezone.utc)
    notify(db, deal, deal.manager_id, "offers_selected", ["app", "outlook"], f"{deal.number}: заводы для КП отобраны" + (f", созданы заявки {', '.join(d.number for d in created)}" if created else ""))
    return created


def kp_brand_check(deal: Deal, factories: dict[str, str], db: Optional[Session] = None) -> list[str]:
    """Предупреждения перед КП под брендом компании: нет собственного наименования, файлы с логотипом завода."""
    warnings: list[str] = []
    if deal.kp_brand != "company":
        return warnings
    for p in deal.positions:
        if not kp_model_name(p, db):
            warnings.append(f"{p.designation}: не задано наименование под брендом компании в каталоге")
        for img in p.image_rows or []:
            if img.in_kp and (img.has_factory_logo or img.source == "factory"):
                warnings.append(f"{p.designation}: файл «{img.caption or img.attachment_id[:8]}» помечен как файл завода / с логотипом — подтвердите вложение")
    return warnings


def kp_model_name(p: Position, db: Optional[Session]) -> str:
    """Наименование модели под брендом компании: из исполнения, иначе из модели каталога."""
    if db is None:
        return ""
    from ..models import EquipmentExecution, EquipmentModel
    ex = db.get(EquipmentExecution, p.execution_id) if p.execution_id else None
    if ex and ex.brand_name:
        return ex.brand_name
    from .catalog_service import find_model
    m = find_model(db, p.factory_id, p.model, p.machine_type)
    return (m.brand_name if m else "") or ""


def offer_from_position(db: Session, deal: Deal, pos: Position, user_id: Optional[str], source: str = "") -> Optional[FactoryOffer]:
    """Вкладка «Заводы и ответы» заполняется и с вкладки «Технические характеристики»: значения завода в таблице позиции,
    импорт ответа завода или RFQ становятся ответом завода позиции (цена, срок, условия, параметры). Отобранный или
    отклонённый ответ не меняется."""
    if not pos.factory_id:
        return None
    if pos.offer_id:   # позиция взята из предложения компании группы — его меняет только ответ конечного поставщика (D-150)
        linked = db.get(FactoryOffer, pos.offer_id)
        if linked is not None and linked.end_supplier_id:
            return linked
    rows = sorted(pos.tech_param_rows or [], key=lambda r: r.no or 0)
    filled = [r for r in rows if (r.value_ru or r.value_zh) and not r.local_ru]
    o = db.scalar(select(FactoryOffer).where(FactoryOffer.deal_id == deal.id, FactoryOffer.factory_id == pos.factory_id,
                                             FactoryOffer.source_position_id == pos.id, FactoryOffer.mirror_of_id.is_(None),
                                             FactoryOffer.end_supplier_id.is_(None)))
    if o is None:
        if not filled and not pos.unit_price:
            return None
        o = FactoryOffer(deal_id=deal.id, source_position_id=pos.id, factory_id=pos.factory_id)
        db.add(o)
    elif o.status in ("selected", "rejected"):
        return o
    o.model = pos.model or o.model
    if pos.unit_price:
        o.unit_price, o.currency = pos.unit_price, pos.currency or o.currency
    o.basis = pos.basis or o.basis
    from .production_term import normalize
    o.production_term = normalize(pos.production_term) or ({"value": pos.production_days, "unit": "calendar_days"} if pos.production_days else o.production_term)
    o.factory_payments = pos.factory_payments_offer or o.factory_payments or []
    o.params = [{"no": r.no, "code": r.code, "name_ru": r.name_ru, "name_zh": r.name_zh, "unit": r.unit,
                 "customer_requirement_ru": r.customer_requirement_ru, "value_ru": r.value_ru, "value_zh": r.value_zh,
                 "comment_ru": r.comment_ru, "comment_zh": r.comment_zh, "translation_status": r.translation_status} for r in rows if not r.local_ru]
    if filled:
        o.status = "answered"
        o.answer_received_at = o.answer_received_at or datetime.now(timezone.utc)
    if source and source not in (o.comment or ""):
        o.comment = ((o.comment + "; ") if o.comment else "") + source
    db.flush()
    return o
