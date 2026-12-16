"""Цены конкурентов при утверждении сделки (D-066). Видят и вводят только КД и ЗГД.

Предложение конкурента: дата сведений, название конкурента (если известно), что предлагает, сумма как введена — с НДС или
без, валюта; курс ЦБ на дату сведений фиксируется. Справочно — без НДС / с НДС, в рублях и в валюте контракта.
Сравнение с нашими предложениями — по цене без НДС в рублях. Правки и удаление — в журнале действий; удалённые
строки остаются в истории. По конкуренту с названием — история предложений по всем сделкам.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, require_roles
from ..core.roles import Role
from ..db import get_db
from ..models import AuditLog, Client, Competitor, CompetitorOffer, Contract, Deal, FxRate, User, Variant
from ..services import settings_service
from ..services.deal_service import audit
from .common import get_deal_or_404
from ..core.clock import today as msk_today

router = APIRouter(tags=["competitors"])
CD_GD = require_roles(Role.CD, Role.GD)
CURRENCIES = ("RUB", "CNY", "USD", "EUR")


def name_key(name: str) -> str:
    s = re.sub(r"[«»\"'`]", "", (name or "").lower().replace("ё", "е"))
    return re.sub(r"\s+", " ", s).strip()


def rate_on(db: Session, currency: str, on: date) -> tuple[float, Optional[date]]:
    """Курс ЦБ (RUB за единицу) на дату или ближайший предыдущий; нет до даты — ближайший после."""
    cur = (currency or "RUB").upper()
    if cur == "RUB":
        return 1.0, on
    r = db.scalars(select(FxRate).where(FxRate.currency == cur, FxRate.on <= on).order_by(FxRate.on.desc())).first() \
        or db.scalars(select(FxRate).where(FxRate.currency == cur).order_by(FxRate.on)).first()
    if r is None:
        raise HTTPException(422, f"Нет курса ЦБ для валюты {cur}")
    return float(r.rate), r.on


def contract_currency(db: Session, deal: Deal) -> tuple[str, str]:
    """Валюта контракта с клиентом: договор поставки по сделке → валюта нашего предложения → RUB."""
    c = db.scalars(select(Contract).where(Contract.deal_id == deal.id, Contract.direction == "income",
                                          Contract.status.notin_(["archived", "superseded", "cancelled"])).order_by(Contract.created_at.desc())).first()
    if c is not None and c.currency:
        return c.currency.upper(), "договор с клиентом"
    from ..services.accepted_kp import active
    if a := active(deal):
        return a["offer"]["currency"], "принятое КП"
    if deal.deal_currency:
        return deal.deal_currency.upper(), "валюта сделки"
    v = next((x for x in deal.variants if x.price_currency), None)
    if v is not None:
        return v.price_currency.upper(), "валюта нашего предложения"
    from .pricing import offer_currency
    return offer_currency(deal), "валюта предложения поставщика"


def money(db: Session, amount: float, currency: str, vat_included: bool, vat_pct: float, rate: float, contract_ccy: str, on: date) -> dict:
    k = 1 + (vat_pct or 0) / 100.0
    net = amount / k if vat_included else amount
    gross = net * k
    out = {"net": round(net, 2), "gross": round(gross, 2), "rub_net": round(net * rate, 2), "rub_gross": round(gross * rate, 2)}
    if contract_ccy != currency.upper():
        crate, _ = rate_on(db, contract_ccy, on)
        out.update(contract_net=round(net * rate / crate, 2), contract_gross=round(gross * rate / crate, 2))
    else:
        out.update(contract_net=out["net"], contract_gross=out["gross"])
    return out


def _offer_dict(db: Session, o: CompetitorOffer, comp: Optional[Competitor], contract_ccy: str, names: dict[str, str]) -> dict:
    return {"id": o.id, "deal_id": o.deal_id, "variant_id": o.variant_id, "competitor_id": o.competitor_id, "competitor": comp.name if comp else "",
            "competitor_inn": comp.inn if comp else "", "brand": o.brand or "", "model": o.model or "", "other_model_id": o.other_model_id, "equipment_model_id": o.equipment_model_id,
            "on": o.on.isoformat(), "equipment": o.equipment, "qty": o.qty, "amount": o.amount, "currency": o.currency, "vat_included": o.vat_included,
            "vat_pct": o.vat_pct, "delivery_term": o.delivery_term or "", "payment_terms": o.payment_terms or "", "fx_rate": o.fx_rate, "fx_on": o.fx_on.isoformat() if o.fx_on else None, "source": o.source, "comment": o.comment,
            "created_by": names.get(o.created_by or "", ""), "created_at": o.created_at.isoformat() if o.created_at else None,
            "deleted": o.deleted_at is not None, "deleted_at": o.deleted_at.isoformat() if o.deleted_at else None,
            **money(db, o.amount, o.currency, o.vat_included, o.vat_pct, o.fx_rate, contract_ccy, o.on)}


def _snapshot(o: CompetitorOffer, comp: Optional[Competitor]) -> dict:
    return {"competitor": comp.name if comp else "", "inn": comp.inn if comp else "", "brand": o.brand or "", "model": o.model or "",
            "on": o.on.isoformat(), "equipment": o.equipment, "qty": o.qty, "amount": o.amount,
            "currency": o.currency, "vat_included": o.vat_included, "vat_pct": o.vat_pct, "variant_id": o.variant_id, "source": o.source, "comment": o.comment,
            "delivery_term": o.delivery_term or "", "payment_terms": o.payment_terms or ""}


def _names(db: Session) -> dict[str, str]:
    return {u.id: u.display_name or u.email for u in db.scalars(select(User)).all()}


class OfferIn(BaseModel):
    competitor: str = ""                   # название; пусто — «название неизвестно»
    competitor_inn: str = ""               # D-329: необязательно; по ИНН — реквизиты и статистика по компании
    brand: str = ""                        # D-329: марка и модель техники конкурента
    model: str = ""
    on: date = Field(default_factory=date.today)
    equipment: str = ""
    qty: float = 1
    amount: float
    currency: str = "RUB"
    vat_included: bool = False
    vat_pct: Optional[float] = None        # по умолчанию — НДС с продажи из настроек
    variant_id: Optional[str] = None
    source: str = ""
    comment: str = ""
    delivery_term: str = ""                # срок поставки конкурента (D-074)
    payment_terms: str = ""                # условия оплаты конкурента


def _competitor(db: Session, name: str, user_id: str, inn: str = "") -> Optional[Competitor]:
    if inn.strip():
        from ..services.tender_winner import find_competitor
        return find_competitor(db, name, inn, user_id)
    key = name_key(name)
    if not key:
        return None
    c = db.scalar(select(Competitor).where(Competitor.name_key == key))
    if c is None:
        c = Competitor(name=re.sub(r"\s+", " ", name).strip()[:255], name_key=key[:255], created_by=user_id)
        db.add(c)
        db.flush()
    return c


def _apply(db: Session, deal: Deal, o: CompetitorOffer, body: OfferIn, user: CurrentUser) -> Optional[Competitor]:
    cur = (body.currency or "RUB").upper()
    if cur not in CURRENCIES:
        raise HTTPException(422, f"Валюта: {', '.join(CURRENCIES)}")
    if body.amount <= 0:
        raise HTTPException(422, "Цена конкурента должна быть больше нуля")
    if body.variant_id and body.variant_id not in {v.id for v in deal.variants}:
        raise HTTPException(422, "Наше предложение не найдено в сделке")
    comp = _competitor(db, body.competitor, user.id, body.competitor_inn)
    o.competitor_id = comp.id if comp else None
    from ..services.tender_winner import find_model
    o.brand, o.model = re.sub(r"\s+", " ", body.brand).strip()[:255], re.sub(r"\s+", " ", body.model).strip()[:255]
    o.equipment_model_id, o.other_model_id = find_model(db, o.brand, o.model)
    if not body.equipment.strip() and (o.brand or o.model):
        body.equipment = " ".join(x for x in (o.brand, o.model) if x)
    o.on, o.equipment, o.qty, o.amount, o.currency = body.on, body.equipment.strip()[:500], body.qty or 1, body.amount, cur
    o.vat_included = body.vat_included
    o.vat_pct = body.vat_pct if body.vat_pct is not None else float(settings_service.get(db, "sales_vat_pct") or 22.0)
    o.variant_id, o.source, o.comment = body.variant_id, body.source.strip()[:255], body.comment.strip()
    o.delivery_term, o.payment_terms = body.delivery_term.strip()[:255], body.payment_terms.strip()[:500]
    o.fx_rate, o.fx_on = rate_on(db, cur, body.on)
    return comp


def _our(db: Session, deal: Deal, contract_ccy: str) -> list[dict]:
    vat = float(settings_service.get(db, "sales_vat_pct") or 22.0)
    out = []
    # после торгов (D-074) наша цена — последней редакции КП
    from ..models import DealVersion
    from ..services.negotiation import current
    ver = db.get(DealVersion, deal.approved_version_id) if deal.approved_version_id else None
    now = current(db, deal, ver) if ver else {}
    for v in deal.variants:
        if v.price_rub is None:
            continue
        price = now.get(v.id, {}).get("price_rub", v.price_rub)
        crate, _ = rate_on(db, contract_ccy, msk_today())
        out.append({"variant_id": v.id, "name": v.name, "rub_net": round(price, 2), "rub_gross": round(price * (1 + vat / 100), 2),
                    "currency": v.price_currency or "RUB", "net": v.price_amount, "vat_included": v.price_vat_included,
                    "contract_net": round(price / crate, 2), "contract_gross": round(price * (1 + vat / 100) / crate, 2)})
    return out


@router.get("/api/deals/{deal_id}/competitors")
def deal_competitors(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(CD_GD)):
    from ..services.tender_winner import model_suggestions
    deal = get_deal_or_404(db, deal_id, user)
    ccy, ccy_src = contract_currency(db, deal)
    names = _names(db)
    comps = {c.id: c for c in db.scalars(select(Competitor)).all()}
    rows = db.scalars(select(CompetitorOffer).where(CompetitorOffer.deal_id == deal.id).order_by(CompetitorOffer.on.desc(), CompetitorOffer.created_at.desc())).all()
    offers = [_offer_dict(db, o, comps.get(o.competitor_id or ""), ccy, names) for o in rows]
    our = _our(db, deal, ccy)
    by_v = {x["variant_id"]: x for x in our}
    for o in offers:   # отклонение нашего предложения от цены конкурента (без НДС, RUB)
        ref = by_v.get(o["variant_id"]) or (our[0] if len(our) == 1 else None)
        if ref and o["rub_net"]:
            o["our_variant"], o["our_rub_net"] = ref["name"], ref["rub_net"]
            o["diff_rub"] = round(ref["rub_net"] - o["rub_net"], 2)
            o["diff_pct"] = round((ref["rub_net"] - o["rub_net"]) / o["rub_net"] * 100, 1)
    return {"contract_currency": ccy, "contract_currency_source": ccy_src, "vat_pct": float(settings_service.get(db, "sales_vat_pct") or 22.0),
            "our": our, "offers": offers, "competitors": sorted(c.name for c in comps.values()),
            "competitor_list": sorted(({"id": c.id, "name": c.name, "inn": c.inn} for c in comps.values()), key=lambda x: x["name"].lower()),
            "models": model_suggestions(db)}


@router.post("/api/deals/{deal_id}/competitors", status_code=201)
def add_offer(deal_id: str, body: OfferIn, db: Session = Depends(get_db), user: CurrentUser = Depends(CD_GD)):
    deal = get_deal_or_404(db, deal_id, user)
    o = CompetitorOffer(deal_id=deal.id, created_by=user.id, amount=body.amount, on=body.on)
    comp = _apply(db, deal, o, body, user)
    db.add(o)
    db.flush()
    audit(db, user.id, deal.id, "competitor_offer", o.id, "create", after=_snapshot(o, comp))
    db.commit()
    return {"id": o.id}


def _get(db: Session, deal: Deal, oid: str) -> CompetitorOffer:
    o = db.get(CompetitorOffer, oid)
    if o is None or o.deal_id != deal.id:
        raise HTTPException(404)
    return o


@router.patch("/api/deals/{deal_id}/competitors/{oid}")
def edit_offer(deal_id: str, oid: str, body: OfferIn, db: Session = Depends(get_db), user: CurrentUser = Depends(CD_GD)):
    deal = get_deal_or_404(db, deal_id, user)
    o = _get(db, deal, oid)
    if o.deleted_at:
        raise HTTPException(409, "Запись удалена — её можно только посмотреть в истории")
    before = _snapshot(o, db.get(Competitor, o.competitor_id) if o.competitor_id else None)
    comp = _apply(db, deal, o, body, user)
    after = _snapshot(o, comp)
    if after != before:
        audit(db, user.id, deal.id, "competitor_offer", o.id, "update", before=before, after=after)
    db.commit()
    return {"id": o.id}


@router.delete("/api/deals/{deal_id}/competitors/{oid}", status_code=204)
def delete_offer(deal_id: str, oid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(CD_GD)):
    deal = get_deal_or_404(db, deal_id, user)
    o = _get(db, deal, oid)
    if o.deleted_at is None:
        o.deleted_at, o.deleted_by = datetime.now(timezone.utc), user.id
        audit(db, user.id, deal.id, "competitor_offer", o.id, "delete", before=_snapshot(o, db.get(Competitor, o.competitor_id) if o.competitor_id else None))
        db.commit()


@router.get("/api/deals/{deal_id}/competitors/{oid}/history")
def offer_history(deal_id: str, oid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(CD_GD)):
    deal = get_deal_or_404(db, deal_id, user)
    o = _get(db, deal, oid)
    names = _names(db)
    rows = db.scalars(select(AuditLog).where(AuditLog.entity == "competitor_offer", AuditLog.entity_id == o.id).order_by(AuditLog.at.desc())).all()
    return [{"at": r.at.isoformat(), "user": names.get(r.user_id or "", ""), "action": r.action, "before": r.before, "after": r.after} for r in rows]


@router.get("/api/competitors")
def competitors(q: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(CD_GD)):
    key = name_key(q)
    rows = db.scalars(select(Competitor).order_by(Competitor.name)).all()
    counts: dict[str, int] = {}
    for cid in db.scalars(select(CompetitorOffer.competitor_id).where(CompetitorOffer.deleted_at.is_(None), CompetitorOffer.competitor_id.is_not(None))).all():
        counts[cid] = counts.get(cid, 0) + 1
    return [{"id": c.id, "name": c.name, "inn": c.inn, "offers": counts.get(c.id, 0)} for c in rows
            if not key or key in c.name_key or (q.strip() and q.strip() in c.inn)]


@router.get("/api/competitors/{cid}/offers")
def competitor_offers(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(CD_GD)):
    """История предложений конкурента по всем сделкам — в хронологии, с нашей ценой в той же сделке."""
    c = db.get(Competitor, cid)
    if c is None:
        raise HTTPException(404)
    names = _names(db)
    out = []
    for o in db.scalars(select(CompetitorOffer).where(CompetitorOffer.competitor_id == c.id, CompetitorOffer.deleted_at.is_(None))
                        .order_by(CompetitorOffer.on.desc())).all():
        deal = db.get(Deal, o.deal_id)
        ccy, _ = contract_currency(db, deal)
        d = _offer_dict(db, o, c, ccy, names)
        v = db.get(Variant, o.variant_id) if o.variant_id else next((x for x in deal.variants if x.price_rub is not None), None)
        client = db.get(Client, deal.client_id) if deal.client_id else None
        d.update(deal_number=deal.number, client=client.name if client else "", our_rub_net=v.price_rub if v else None,
                 our_variant=v.name if v else "", diff_pct=round((v.price_rub - d["rub_net"]) / d["rub_net"] * 100, 1) if v and v.price_rub and d["rub_net"] else None)
        out.append(d)
    # D-329: где конкурент выиграл — итоги сделок и проигранные позиции частичных побед
    from ..models import DealLostLine
    wins = []
    for d in db.scalars(select(Deal).where(Deal.outcome == "lost", Deal.winner["competitor_id"].as_string() == c.id)).all():
        cl = db.get(Client, d.client_id) if d.client_id else None
        wins.append({"deal_number": d.number, "client": cl.name if cl else "", "what": "сделка целиком", "at": d.outcome_at.isoformat() if d.outcome_at else None, **d.winner})
    for ln in db.scalars(select(DealLostLine).where(DealLostLine.winner["competitor_id"].as_string() == c.id)).all():
        d = db.get(Deal, ln.deal_id)
        cl = db.get(Client, d.client_id) if d and d.client_id else None
        wins.append({"deal_number": d.number if d else "", "client": cl.name if cl else "", "what": f"{ln.name} × {ln.qty}",
                     "at": d.outcome_at.isoformat() if d and d.outcome_at else None, **(ln.winner or {})})
    wins.sort(key=lambda x: x.get("at") or "", reverse=True)
    return {"competitor": _comp_dict(c), "offers": out, "wins": wins}


def _comp_dict(c: Competitor) -> dict:
    return {"id": c.id, "name": c.name, "inn": c.inn, "kpp": c.kpp, "ogrn": c.ogrn, "full_name": c.full_name, "comment": c.comment,
            "registry": c.registry_data or {}, "registry_checked_at": c.registry_checked_at.isoformat() if c.registry_checked_at else None}


@router.get("/api/competitors/lookup")
def competitor_lookup(inn: str, db: Session = Depends(get_db), user: CurrentUser = Depends(CD_GD)):
    """D-329: конкурент по ИНН — реквизиты из ЕГРЮЛ/ЕГРИП (тот же источник, что у клиентов) и признак «уже есть в справочнике»."""
    from ..adapters.company_registry import inn_valid
    from .references import _registry_lookup
    inn = re.sub(r"\D", "", inn or "")
    if not inn_valid(inn):
        raise HTTPException(422, "ИНН: 10 или 12 цифр с верными контрольными цифрами")
    ex = db.scalar(select(Competitor).where(Competitor.inn == inn))
    return {"inn": inn, "existing": _comp_dict(ex) if ex else None, "results": _registry_lookup(db, inn, user)}


class CompetitorIn(BaseModel):
    name: Optional[str] = None
    inn: Optional[str] = None
    comment: Optional[str] = None
    registry: dict = Field(default_factory=dict)   # выбранная запись из поиска по ИНН — реквизиты переносятся в карточку


@router.patch("/api/competitors/{cid}")
def edit_competitor(cid: str, body: CompetitorIn, db: Session = Depends(get_db), user: CurrentUser = Depends(CD_GD)):
    """D-329: ИНН (необязательно), реквизиты из реестра, название и комментарий конкурента; правки — в журнале действий."""
    from ..adapters.company_registry import inn_valid
    c = db.get(Competitor, cid)
    if c is None:
        raise HTTPException(404)
    before = _comp_dict(c)
    if body.inn is not None:
        inn = re.sub(r"\D", "", body.inn)
        if inn and not inn_valid(inn):
            raise HTTPException(422, "ИНН: 10 или 12 цифр с верными контрольными цифрами")
        if inn and (other := db.scalar(select(Competitor).where(Competitor.inn == inn, Competitor.id != c.id))):
            raise HTTPException(409, f"Этот ИНН уже у конкурента «{other.name}»")
        c.inn = inn
    if body.name is not None and body.name.strip():
        key = name_key(body.name)
        if (other := db.scalar(select(Competitor).where(Competitor.name_key == key, Competitor.id != c.id))):
            raise HTTPException(409, f"Конкурент «{other.name}» уже есть в справочнике")
        c.name, c.name_key = re.sub(r"\s+", " ", body.name).strip()[:255], key[:255]
    if body.comment is not None:
        c.comment = body.comment.strip()
    if body.registry:
        r = body.registry
        if re.sub(r"\D", "", str(r.get("inn") or "")) != c.inn:
            raise HTTPException(422, "Реквизиты из реестра — по другому ИНН")
        c.kpp, c.ogrn, c.full_name = str(r.get("kpp") or "")[:9], str(r.get("ogrn") or "")[:15], str(r.get("full_name") or "")[:1000]
        c.registry_data = {k: r.get(k) for k in ("name", "full_name", "kpp", "ogrn", "address", "director", "status", "okved", "registered_on", "kind", "source")}
        c.registry_checked_at = datetime.now(timezone.utc)
    after = _comp_dict(c)
    if after != before:
        audit(db, user.id, None, "competitor", c.id, "update", before=before, after=after)
    db.commit()
    return after


@router.get("/api/reports/outcomes")
def outcomes_report(date_from: Optional[date] = None, date_to: Optional[date] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(CD_GD)):
    """D-320 (этап 6а): причины проигрышей и отмен за период — сделки целиком и проигранные позиции частичных побед; конкуренты."""
    from ..services import outcomes as oc
    f = datetime(date_from.year, date_from.month, date_from.day, tzinfo=timezone.utc) if date_from else None
    t = datetime(date_to.year, date_to.month, date_to.day, tzinfo=timezone.utc) if date_to else None
    if t:
        from datetime import timedelta
        t += timedelta(days=1)
    return oc.report(db, f, t)


# ------------------------------------------------------------------ D-330: оборудование конкурентов (каталог) и вкладка «Конкуренты» (юридический блок)
VIEWERS = require_roles(Role.CD, Role.GD, Role.FD, Role.LAWYER, Role.MANAGER, Role.ADMIN)
EDITORS = require_roles(Role.CD, Role.GD, Role.LAWYER)


def _can_price(user: CurrentUser) -> bool:
    return user.has(Role.CD, Role.GD)


@router.get("/api/catalog/competitor-equipment")
def competitor_equipment(q: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(VIEWERS)):
    """Марки и модели конкурентов: предложения, сделки, клиенты, победы; цены за единицу без НДС — только КД и ЗГД."""
    from ..services.competitor_stats import equipment
    return equipment(db, user, _can_price(user), q)


@router.get("/api/catalog/competitor-equipment/item")
def competitor_equipment_item(key: str, db: Session = Depends(get_db), user: CurrentUser = Depends(VIEWERS)):
    from ..services.competitor_stats import equipment_item
    r = equipment_item(db, user, key, _can_price(user))
    if r is None:
        raise HTTPException(404, "Модель не найдена")
    return r


class ModelTypeIn(BaseModel):
    machine_type_id: Optional[str] = None


@router.patch("/api/catalog/competitor-equipment/{mid}")
def competitor_equipment_type(mid: str, body: ModelTypeIn, db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.CD, Role.GD, Role.ADMIN))):
    """Вид машины по классификатору для модели другого производителя."""
    from ..models import MachineType, OtherMachineModel
    m = db.get(OtherMachineModel, mid)
    if m is None:
        raise HTTPException(404, "Модель не найдена")
    t = db.get(MachineType, body.machine_type_id) if body.machine_type_id else None
    if body.machine_type_id and t is None:
        raise HTTPException(422, "Вид машины не найден в классификаторе")
    before = {"machine_type_id": m.machine_type_id, "machine_type": m.machine_type}
    m.machine_type_id, m.machine_type = (t.id, t.name) if t else (None, m.machine_type)
    audit(db, user.id, None, "other_machine_model", m.id, "update", before=before, after={"machine_type_id": m.machine_type_id, "machine_type": m.machine_type})
    db.commit()
    return {"id": m.id, "machine_type_id": m.machine_type_id, "machine_type": m.machine_type}


@router.get("/api/legal/competitors")
def legal_competitors(q: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(VIEWERS)):
    """Справочник конкурентов со сводкой: сделки, клиенты, предложения, победы, наши победы; разница в цене — только КД и ЗГД."""
    from ..services.competitor_stats import competitors_list
    return {"items": competitors_list(db, user, _can_price(user), q), "can_price": _can_price(user), "can_edit": user.has(Role.CD, Role.GD, Role.LAWYER)}


@router.get("/api/legal/competitors/{cid}")
def legal_competitor(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(VIEWERS)):
    from ..services.competitor_stats import competitor_card
    c = db.get(Competitor, cid)
    if c is None:
        raise HTTPException(404, "Конкурент не найден")
    return {**competitor_card(db, user, c, _can_price(user)), "can_edit": user.has(Role.CD, Role.GD, Role.LAWYER)}


class NewCompetitorIn(BaseModel):
    name: str = ""
    inn: str = ""
    comment: str = ""


@router.post("/api/legal/competitors", status_code=201)
def legal_competitor_create(body: NewCompetitorIn, db: Session = Depends(get_db), user: CurrentUser = Depends(EDITORS)):
    """Новый конкурент вручную (без сделки): название и/или ИНН; по ИНН — реквизиты подтягиваются отдельной проверкой."""
    from ..services.tender_winner import find_competitor
    if not body.name.strip() and not body.inn.strip():
        raise HTTPException(422, "Укажите название или ИНН")
    inn = re.sub(r"\D", "", body.inn)
    name = body.name.strip()
    if not name and inn:   # только ИНН — название из реестра
        from .references import _registry_lookup
        found = _registry_lookup(db, inn, user)
        name = (found[0].get("name") if found else "") or ""
        if not name:
            raise HTTPException(422, "По ИНН ничего не найдено — укажите название")
    exists = db.scalar(select(Competitor).where(Competitor.inn == inn)) if inn else db.scalar(select(Competitor).where(Competitor.name_key == name_key(name)))
    if exists is not None:
        raise HTTPException(409, f"Конкурент «{exists.name}» уже есть в справочнике")
    c = find_competitor(db, name, inn, user.id)
    if body.comment.strip():
        c.comment = body.comment.strip()
    audit(db, user.id, None, "competitor", c.id, "create", after=_comp_dict(c))
    db.commit()
    return _comp_dict(c)


@router.patch("/api/legal/competitors/{cid}")
def legal_competitor_edit(cid: str, body: CompetitorIn, db: Session = Depends(get_db), user: CurrentUser = Depends(EDITORS)):
    """Правка карточки конкурента юристом, КД или ЗГД — тот же порядок, что в «Торгах» (D-329)."""
    return edit_competitor(cid, body, db, user)


@router.post("/api/legal/competitors/{cid}/registry-check")
def legal_competitor_recheck(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(EDITORS)):
    """Проверка по ИНН в ЕГРЮЛ/ЕГРИП: реквизиты, статус, руководитель, ОКВЭД обновляются в карточке; изменения — в журнале действий."""
    from .references import _registry_lookup
    c = db.get(Competitor, cid)
    if c is None:
        raise HTTPException(404, "Конкурент не найден")
    if not c.inn:
        raise HTTPException(422, "У конкурента нет ИНН")
    found = _registry_lookup(db, c.inn, user)
    if not found:
        raise HTTPException(404, "По ИНН ничего не найдено в реестре")
    c = db.get(Competitor, cid)
    return edit_competitor(cid, CompetitorIn(registry=found[0]), db, user)
