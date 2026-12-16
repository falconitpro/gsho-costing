"""D-329: итог торгов — кто выиграл и с какой ценой.

Победитель выбирается из цен конкурентов сделки (вкладка «Торги» → «Конкуренты») или вносится вручную; бывает «неизвестен».
В итог сделки (и в проигранную строку частичной победы) записывается неизменяемая копия: конкурент, ИНН, марка, модель,
цена с признаком НДС и валютой, дата и источник. Последующие правки цены конкурента итог не меняют.
Ручной ввод пополняет справочник конкурентов (с ИНН, если указан), справочник моделей других производителей
и — если цену вводит КД/ЗГД — цены конкурентов сделки (источник «итог торгов»).
Цены видят только КД и ЗГД (D-066): менеджер выбирает победителя из списка без цен, цена копируется сервером.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Competitor, CompetitorOffer, Deal, EquipmentModel, Factory, OtherMachineModel

MODES = ("offer", "manual", "unknown")
PRICE_KEYS = ("amount", "net", "gross", "rub_net", "final_amount", "final_net", "final_rub_net", "vat_pct", "fx_rate")
TENDER_SOURCE = "итог торгов"


def _clean(v: Any, n: int) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


def find_model(db: Session, brand: str, model: str, machine_type: str = "") -> tuple[Optional[str], Optional[str]]:
    """Марка и модель → наш каталог (если совпала торговая марка или завод и модель) или справочник моделей других производителей.
    Новая модель другого производителя заводится автоматически, как в «Парке» (D-182)."""
    brand, model = _clean(brand, 255), _clean(model, 255)
    if not brand or not model:
        return None, None
    em = db.scalars(select(EquipmentModel).join(Factory, Factory.id == EquipmentModel.factory_id)
                    .where(func.lower(EquipmentModel.model) == model.lower(),
                           (func.lower(EquipmentModel.trademark) == brand.lower()) | (func.lower(Factory.name) == brand.lower()))).first()
    if em is not None:
        return em.id, None
    om = db.scalars(select(OtherMachineModel).where(func.lower(OtherMachineModel.manufacturer) == brand.lower(),
                                                    func.lower(OtherMachineModel.model) == model.lower())).first()
    if om is None:
        om = OtherMachineModel(manufacturer=brand, model=model, machine_type=_clean(machine_type, 255))
        db.add(om)
        db.flush()
    return None, om.id


def model_suggestions(db: Session) -> list[dict]:
    """Подсказки «марка — модель»: модели других производителей и наш каталог (торговая марка или завод)."""
    out = {(o.manufacturer, o.model): {"brand": o.manufacturer, "model": o.model, "ours": False}
           for o in db.scalars(select(OtherMachineModel)).all()}
    for em, fname in db.execute(select(EquipmentModel, Factory.name).join(Factory, Factory.id == EquipmentModel.factory_id)
                                .where(EquipmentModel.status != "archived")).all():
        b = em.trademark or fname
        out.setdefault((b, em.model), {"brand": b, "model": em.model, "ours": True})
    return sorted(out.values(), key=lambda x: (x["brand"].lower(), x["model"].lower()))


def find_competitor(db: Session, name: str, inn: str, user_id: Optional[str]) -> Optional[Competitor]:
    """Конкурент по ИНН (если указан), иначе по названию; нет — заводится. ИНН проверяется по контрольным цифрам."""
    from ..adapters.company_registry import inn_valid
    from ..api.competitors import name_key
    inn = re.sub(r"\D", "", inn or "")
    if inn and not inn_valid(inn):
        raise HTTPException(422, f"ИНН конкурента {inn} не прошёл проверку контрольных цифр")
    name = _clean(name, 255)
    c = db.scalar(select(Competitor).where(Competitor.inn == inn)) if inn else None
    key = name_key(name)
    if c is None and key:
        c = db.scalar(select(Competitor).where(Competitor.name_key == key))
        if c is not None and inn and c.inn and c.inn != inn:
            raise HTTPException(409, f"Конкурент «{c.name}» уже записан с другим ИНН ({c.inn}). Проверьте ИНН или уточните название")
    if c is None:
        if not key:
            if inn:
                raise HTTPException(422, "Укажите название конкурента или найдите его по ИНН")
            return None
        c = Competitor(name=name, name_key=key[:255], created_by=user_id)
        db.add(c)
        db.flush()
    if inn and not c.inn:
        c.inn = inn
    return c


def deal_offers(db: Session, deal: Deal, with_price: bool) -> list[dict]:
    """Цены конкурентов сделки для выбора победителя; без прав на цену — только кто и что предлагал."""
    comps = {c.id: c for c in db.scalars(select(Competitor)).all()}
    rows = db.scalars(select(CompetitorOffer).where(CompetitorOffer.deal_id == deal.id, CompetitorOffer.deleted_at.is_(None))
                      .order_by(CompetitorOffer.on.desc(), CompetitorOffer.created_at.desc())).all()
    out = []
    for o in rows:
        c = comps.get(o.competitor_id or "")
        x = {"id": o.id, "competitor_id": o.competitor_id, "competitor": c.name if c else "", "inn": c.inn if c else "",
             "brand": o.brand or "", "model": o.model or "", "equipment": o.equipment, "qty": o.qty, "on": o.on.isoformat(), "source": o.source}
        if with_price:
            k = 1 + (o.vat_pct or 0) / 100.0
            net = o.amount / k if o.vat_included else o.amount
            x.update(amount=o.amount, currency=o.currency, vat_included=o.vat_included, vat_pct=o.vat_pct, net=round(net, 2), rub_net=round(net * o.fx_rate, 2))
        out.append(x)
    return out


def _num(v: Any, what: str) -> Optional[float]:
    if v in (None, ""):
        return None
    try:
        f = float(str(v).replace(",", ".").replace(" ", "").replace("\u00a0", ""))
    except ValueError:
        raise HTTPException(422, f"{what} — число")
    if f <= 0:
        raise HTTPException(422, f"{what} должна быть больше нуля")
    return f


def _snap_offer(o: CompetitorOffer, c: Optional[Competitor]) -> dict:
    k = 1 + (o.vat_pct or 0) / 100.0
    net = o.amount / k if o.vat_included else o.amount
    return {"offer_id": o.id, "competitor_id": c.id if c else None, "competitor": c.name if c else "", "inn": c.inn if c else "",
            "brand": o.brand or "", "model": o.model or "", "equipment": o.equipment, "qty": o.qty,
            "amount": o.amount, "currency": o.currency, "vat_included": o.vat_included, "vat_pct": o.vat_pct,
            "net": round(net, 2), "fx_rate": o.fx_rate, "rub_net": round(net * o.fx_rate, 2), "on": o.on.isoformat(), "source": o.source}


def resolve(db: Session, deal: Deal, w: Optional[dict], user_id: Optional[str], can_price: bool, label: str = "Победитель") -> dict:
    """Проверка выбора победителя и копия для итога. Пустой выбор — {} (старый порядок: только название конкурента)."""
    if not w or not w.get("mode"):
        return {}
    mode = str(w.get("mode"))
    if mode not in MODES:
        raise HTTPException(422, f"{label}: выберите из списка конкурентов, внесите вручную или отметьте «неизвестен»")
    if mode == "unknown":
        return {"mode": "unknown"}
    final = _num(w.get("final_amount"), f"{label}: итоговая цена победителя")
    if (final is not None or (mode == "manual" and w.get("amount") not in (None, ""))) and not can_price:
        raise HTTPException(403, "Цену конкурента вводят КД или ЗГД (D-066); выберите победителя из списка или укажите только название")
    if mode == "offer":
        o = db.get(CompetitorOffer, str(w.get("offer_id") or ""))
        if o is None or o.deal_id != deal.id or o.deleted_at is not None:
            raise HTTPException(422, f"{label}: цена конкурента не найдена в этой сделке")
        snap = {"mode": "offer", **_snap_offer(o, db.get(Competitor, o.competitor_id) if o.competitor_id else None)}
    else:
        from ..api.competitors import rate_on
        from ..core.clock import today as msk_today
        from ..services import settings_service
        name, brand, model = _clean(w.get("competitor"), 255), _clean(w.get("brand"), 255), _clean(w.get("model"), 255)
        if not (name or w.get("inn")):
            raise HTTPException(422, f"{label}: укажите конкурента (название или ИНН)")
        c = find_competitor(db, name, str(w.get("inn") or ""), user_id)
        em_id, om_id = find_model(db, brand, model)
        amount = _num(w.get("amount"), f"{label}: цена")
        snap = {"mode": "manual", "offer_id": None, "competitor_id": c.id if c else None, "competitor": c.name if c else name,
                "inn": c.inn if c else "", "brand": brand, "model": model, "equipment": " ".join(x for x in (brand, model) if x),
                "qty": float(w.get("qty") or 1), "on": msk_today().isoformat(), "source": TENDER_SOURCE}
        if amount is not None:
            cur = (str(w.get("currency") or "RUB")).upper()
            if cur not in ("RUB", "CNY", "USD", "EUR"):
                raise HTTPException(422, f"{label}: валюта RUB, CNY, USD или EUR")
            vat_inc = bool(w.get("vat_included", True))
            vat_pct = float(settings_service.get(db, "sales_vat_pct") or 22.0)
            rate, fx_on = rate_on(db, cur, msk_today())
            o = CompetitorOffer(deal_id=deal.id, competitor_id=c.id if c else None, on=msk_today(), equipment=snap["equipment"][:500],
                                brand=brand, model=model, equipment_model_id=em_id, other_model_id=om_id, qty=snap["qty"], amount=amount,
                                currency=cur, vat_included=vat_inc, vat_pct=vat_pct, fx_rate=rate, fx_on=fx_on, source=TENDER_SOURCE,
                                comment="внесено при отметке итога сделки", created_by=user_id)
            db.add(o)
            db.flush()
            from .deal_service import audit
            audit(db, user_id, deal.id, "competitor_offer", o.id, "create", after={"competitor": snap["competitor"], "amount": amount, "currency": cur,
                                                                               "vat_included": vat_inc, "brand": brand, "model": model, "source": TENDER_SOURCE})
            snap = {**snap, **_snap_offer(o, c), "mode": "manual"}
    if final is not None:
        k = 1 + (snap.get("vat_pct") or 0) / 100.0
        fnet = final / k if snap.get("vat_included") else final
        snap.update(final_amount=final, final_net=round(fnet, 2), final_rub_net=round(fnet * (snap.get("fx_rate") or 1), 2))
    return snap


def strip_price(w: dict) -> dict:
    return {k: v for k, v in (w or {}).items() if k not in PRICE_KEYS}


def legacy(w: dict) -> tuple[str, Optional[float], str]:
    """Поля итога прежнего вида (D-320): название конкурента, цена и валюта — для сводки и старых экранов."""
    if not w or w.get("mode") == "unknown":
        return "", None, ""
    price = w.get("final_amount") or w.get("amount")
    return w.get("competitor") or "", price, (w.get("currency") or "") if price else ""
