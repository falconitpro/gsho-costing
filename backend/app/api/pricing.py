"""Экран КД: расчёт в трёх сценариях, назначение цены с живым пересчётом, визация, возврат, утверждение, КП."""
from __future__ import annotations

import os
import tempfile
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import adapters
from ..calc import calc_deal, solve_price
from ..calc.types import EVENT_TITLES, PaymentEvent
from ..core.auth import CurrentUser, get_current_user, require_roles
from ..core.roles import Role, filter_payload
from ..core.workflow import (
    ApprovalStep, DealState, DealStatus, cd_checks, cd_insists_after_fd, cd_submit_price, price_changed_after_visa, rework as wf_rework, visa_decision,
)
from ..db import get_db
from ..models import Approval, Attachment, ClientPriceHistory, Deal, DealVersion, Factory, FactoryPriceHistory, FeedEntry, Position, User, Variant
from ..services import settings_service
from ..services.model_prices import Schedule, calculate as price_rows
from ..services.catalog_service import price_in_currency
from ..services.deal_calc import approval_flags, build_calc_input, negotiated, run_calc
from ..services.deal_service import apply_transition, audit, complete_tasks, create_version, ensure_folders, notify, sla
from ..services.kp_people import KpForm, KpPeople
from ..services.kp_generator import KpData, KpVariant, build_kp
from ..services.offers_service import kp_brand_check, kp_model_name
from .common import get_deal_or_404, payment_terms_set, serialize, lock_active_deal
from ..core.clock import today as msk_today

router = APIRouter(prefix="/api/deals/{deal_id}", tags=["pricing"])
CD = require_roles(Role.CD, Role.GD)
MGMT = require_roles(Role.CD, Role.FD, Role.GD)


def _ladder(db: Session) -> list[ApprovalStep]:
    rows = settings_service.get(db, "approval_ladder")
    status_by_role = {"cd": DealStatus.CD_APPROVAL, "fd": DealStatus.FD_VISA, "gd": DealStatus.GD_VISA}
    return [ApprovalStep(r["name"], Role(r["role"]), r["condition"], r.get("sla_days", 1), status_by_role[r["role"]]) for r in rows]


@router.get("/calc")
def get_calc(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(MGMT)):
    """Таблица 14 статей × 3 сценария по каждому варианту, денежный поток, курсы, чувствительность, история цен и КП."""
    deal = get_deal_or_404(db, deal_id, user)
    if deal.status in (DealStatus.DRAFT, DealStatus.LOGISTICS_CALC, DealStatus.SERVICE_CALC) and not deal.logistics_done:
        raise HTTPException(409, "Расчёт ещё не сформирован: блок логистики не завершён")
    inp, res = run_calc(db, deal)
    from sqlalchemy import and_, false, or_
    from ..services.catalog_service import same_type
    pairs = [and_(FactoryPriceHistory.model == p.model, same_type(FactoryPriceHistory.machine_type, p.machine_type)) for p in deal.positions if p.model]
    price_hist = db.scalars(select(FactoryPriceHistory).where(FactoryPriceHistory.deal_id != deal.id, or_(*pairs) if pairs else false())
                            .order_by(FactoryPriceHistory.on.desc()).limit(20)).all()
    # история цен клиентам (задачи 7, 8): по отправленным версиям КП; видят только КД/ЗГД (серверная фильтрация ключа)
    client_kp_history = []
    for h in db.scalars(select(ClientPriceHistory).where(ClientPriceHistory.client_id == deal.client_id, ClientPriceHistory.deal_id != deal.id)
                        .order_by(ClientPriceHistory.on.desc()).limit(30)).all():
        client_kp_history.append({"deal": h.deal_number, "variant": h.variant_name, "version_no": h.version_no, "price_rub": h.total_rub,
                                  "unit_price_rub": h.unit_price_rub, "status": h.outcome or "kp_sent", "models": [h.model], "on": h.on.isoformat(),
                                  "qty": h.qty, **price_in_currency(h)})
    warn_lower = []
    for v in deal.variants:
        models = {p.model for p in deal.positions if p.id in v.position_ids}
        for h in client_kp_history:
            if h["price_rub"] and v.price_rub and set(h["models"]) & models and v.price_rub < h["price_rub"]:
                warn_lower.append(f"Предложение «{v.name}»: цена ниже предыдущего КП этому клиенту ({h['deal']}, {h['price_rub']:,.0f} RUB)")
    base_any = next(iter(res.variants.values()), {}).get("base") if res.variants else None
    if base_any and base_any.defaults_used.get("client_payments"):
        warn_lower.append("Условия оплаты клиента не заданы — расчёт по типовой схеме (30 % после подписания, 70 % аккредитивом после CMR).")
    if base_any and base_any.defaults_used.get("factory_payments"):
        warn_lower.append("График оплаты заводу не задан КД — расчёт по типовой схеме (30 % в течение 14 раб. дней после контракта, 70 % после готовности).")
    from .logistics import batch_problems
    warn_lower += [x["message"] for x in batch_problems(deal)]
    factories = {f.id: f.name for f in db.scalars(select(Factory)).all()}
    warn_lower += kp_brand_check(deal, factories, db)
    from ..services.deviations import kp_warnings as deviation_warnings   # D-317: отклонения от ТЗ без решения — предупреждение, не блокировка
    warn_lower += deviation_warnings(deal)
    from ..services.legal_remarks import kp_warnings as remark_warnings   # D-318: незакрытые критичные замечания юриста
    warn_lower += remark_warnings(db, deal)
    comments = []
    for p in deal.positions:
        for k, c in ((p.logistics or {}).get("checks") or {}).items():
            if c.get("comment"):
                comments.append({"from": "логист", "item": k, "ref": p.designation, "comment": c["comment"]})
        if (p.price_reference or {}).get("comment"):
            comments.append({"from": "менеджер", "item": "цена завода", "ref": p.designation, "comment": p.price_reference["comment"]})
    checks = cd_checks(_cd_deal_dict(deal))
    from ..services import production_term as pterm
    names = {u.id: u.display_name or u.email for u in db.scalars(select(User)).all()}
    production = {p.id: {**pterm.info(p, names), "model": p.designation} for p in deal.positions}
    warn_lower += [f"Срок производства не задан: {p['model']} — расчёт по {pterm.DEFAULT_DAYS} календарных дней" for p in production.values() if p["missing"]]
    terms = {}
    for vid, scen in res.variants.items():
        terms[vid] = [{"position_id": pc.position_id, "model": next((p.designation for p in deal.positions if p.id == pc.position_id), ""),
                       "delivery_term": pc.delivery_term.model_dump(mode="json") if pc.delivery_term else None,
                       "events": {k: v.isoformat() for k, v in pc.events.items()}} for pc in scen["base"].positions]
    data = {
        "input": inp.model_dump(mode="json"), "result": res.model_dump(mode="json"),
        "approval_flags": approval_flags(res), "threshold_pct": inp.thresholds.margin_threshold_pct,
        "threshold_by_variant": {vid: inp.thresholds.margin_for((sc.get("base").price_rub if sc.get("base") else None)) for vid, sc in res.variants.items()},
        "margin_scale": [st.model_dump() for st in inp.thresholds.margin_scale],
        "factory_price_history": [serialize(h) for h in price_hist], "client_kp_history": client_kp_history,
        "warnings": res.warnings + warn_lower, "comments": comments, "cd_checks": checks, "terms": terms, "production": production,
        "can_edit_production": user.has(Role.CD, Role.GD),
        "sales_vat_pct": float(settings_service.get(db, "sales_vat_pct") or 22.0),
        "contract_currency": _contract_ccy(db, deal, inp),
        "deal_currency": {"code": deal_currency(deal), "chosen": deal.deal_currency, "offer": offer_currency(deal)},
        "units": {v.id: variant_units(deal, v) for v in deal.variants},
        "negotiated": negotiated(db, deal),
        "status": deal.status.value, "scenario_override": deal.scenario_override, "kp_brand": deal.kp_brand, "kp_images_mode": deal.kp_images_mode,
        "payment_terms": {"client_payments": deal.client_payments, "client_payment_wishes": deal.client_payment_wishes, "bank_guarantee": deal.bank_guarantee,
                          "default_client": settings_service.get(db, "default_client_payment_scheme"),
                          "default_factory": settings_service.get(db, "default_factory_payment_scheme"),
                          "advance_guarantee_default": settings_service.get(db, "advance_guarantee_cost"),
                          "positions": [{"id": p.id, "model": p.designation, "factory_payments": p.factory_payments, "factory_payments_offer": p.factory_payments_offer,
                                         "delivery_term": p.delivery_term, "production_term": p.production_term} for p in deal.positions]},
        "events": {e.value: t for e, t in EVENT_TITLES.items()},
        "fd_declined": _fd_decline(db, deal),
    }
    from ..services.mirror_offers import group_chain_summary
    data["group_chain"] = group_chain_summary(db, deal, res)      # маржа группы — при праве «Цепочка компаний группы» (D-161)
    return filter_payload(data, user)


def _cd_deal_dict(deal: Deal) -> dict:
    from sqlalchemy.orm import object_session
    from ..models import Contract
    from ..services.deal_calc import option_vat_pct
    db = object_session(deal)

    def vat(o):   # D-312: ставка опции или договора поставщика; None — «НДС не указан»
        return option_vat_pct(o, db.get(Contract, o.contract_id) if (db is not None and o.contract_id) else None)
    return {"payment_terms_set": payment_terms_set(deal),
            "positions": [{"model": p.designation, "factory_payments": p.factory_payments,
                           "local_options": [{"name": o.name, "cost": o.cost, "supplier_lead_days": o.supplier_lead_days,
                                              "vat_pct": vat(o),
                                              "param": next(({"name": r.name_ru, "value": r.value_ru} for r in (p.tech_param_rows or []) if r.id == o.tech_param_id), None)}
                                             for o in (p.local_option_rows or [])]}
                          for p in deal.positions]}


class PaymentTermsIn(BaseModel):
    """Задача 1: условия оплаты задаёт КД (ЗГД — те же права). Пустые списки = вернуться к типовой схеме."""
    client_payments: Optional[list[dict]] = None                 # уровень сделки (без альтернатив)
    variant_payments: Optional[dict[str, list[dict]]] = None     # по предложениям (с альтернативами)
    factory_payments: Optional[dict[str, list[dict]]] = None     # position_id → график заводу
    bank_guarantee: Optional[dict] = None                        # {enabled, mode: one_time_pct|annual_pct|fixed, value}
    delivery_terms: Optional[dict[str, dict]] = None             # position_id → {unit, start_event} (задача 3, правка КД)
    accept_wishes: bool = False                                  # отметка «пожелания клиента приняты»


class ProductionTermIn(BaseModel):
    value: Optional[float] = None
    unit: str = "calendar_days"            # calendar_days | working_days | weeks | months | date
    fixed_date: Optional[date] = None
    start_event: str = "factory_contract"  # factory_contract | factory_prepayment
    comment: str = ""


@router.put("/positions/{pos_id}/production-term")
def set_production_term(deal_id: str, pos_id: str, body: ProductionTermIn, db: Session = Depends(get_db),
                        user: CurrentUser = Depends(require_roles(Role.CD, Role.GD))):
    """Срок производства — правка КД или ЗГД (D-065): фиксирует значение, история — в журнале действий."""
    from ..services import production_term as pterm
    deal = get_deal_or_404(db, deal_id, user)
    pos = db.get(Position, pos_id)
    if pos is None or pos.deal_id != deal.id:
        raise HTTPException(404)
    if deal.status in (DealStatus.CLOSED,) or deal.archived_at:
        raise HTTPException(409, "Сделка закрыта — срок производства не меняется")
    raw = body.model_dump()
    if not pterm.normalize(raw):
        raise HTTPException(422, "Укажите срок производства: значение больше нуля или конкретную дату")
    if not body.comment.strip():
        raise HTTPException(422, "Укажите причину изменения срока производства")
    changed = pterm.set_term(db, pos, raw, user.id, "cd" if user.has(Role.CD) else "gd", body.comment.strip())
    reset = price_changed_after_visa(DealState(status=deal.status, service_flag=deal.service_flag)) if changed else None
    if reset:   # срок меняет даты платежей и стоимость денег — визы сбрасываются, как при изменении условий оплаты
        for a in db.scalars(select(Approval).where(Approval.deal_id == deal.id, Approval.reset_at.is_(None))).all():
            a.reset_at = datetime.now(timezone.utc)
        apply_transition(db, deal, reset, user.id)
    if changed:
        db.add(FeedEntry(deal_id=deal.id, kind="system", subject=f"Срок производства {pos.designation}: {pterm.text(pos.production_term)}",
                         body=body.comment.strip(), user_id=user.id))
    db.commit()
    return {"changed": changed, "production": pterm.info(pos), "status": deal.status.value}


@router.get("/positions/{pos_id}/production-term/history")
def production_term_history(deal_id: str, pos_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services import production_term as pterm
    deal = get_deal_or_404(db, deal_id, user)
    pos = db.get(Position, pos_id)
    if pos is None or pos.deal_id != deal.id:
        raise HTTPException(404)
    return {"current": pterm.info(pos), "history": pterm.history(db, pos)}


@router.post("/payment-terms")
def payment_terms(deal_id: str, body: PaymentTermsIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = lock_active_deal(db, deal_id, user)
    if not user.can("payment_terms", 2):
        raise HTTPException(403, "Условия оплаты задаёт коммерческий директор")
    if deal.status not in (DealStatus.DRAFT, DealStatus.LOGISTICS_CALC, DealStatus.SERVICE_CALC, DealStatus.CALC_READY, DealStatus.CD_APPROVAL, DealStatus.REWORK, DealStatus.FD_VISA, DealStatus.GD_VISA, DealStatus.APPROVED):
        raise HTTPException(409, "Условия отправленного КП изменяются через редакцию, подписанного договора — через согласование изменений")
    for term in (body.delivery_terms or {}).values():
        days = term.get("base_plan_days")
        if days is not None and (type(days) is not int or not 1 <= days <= 3650):
            raise HTTPException(422, "Базовый план: введите целое число от 1 до 3650 календарных дней")
    before = {"client_payments": deal.client_payments, "bank_guarantee": deal.bank_guarantee}
    if body.client_payments is not None:
        deal.client_payments = body.client_payments
    if body.variant_payments:
        for v in deal.variants:
            if v.id in body.variant_payments:
                v.client_payments = body.variant_payments[v.id]
    if body.factory_payments:
        for p in deal.positions:
            if p.id in body.factory_payments:
                p.factory_payments = body.factory_payments[p.id]
    if body.bank_guarantee is not None:
        deal.bank_guarantee = body.bank_guarantee
    changed_terms = False
    if body.delivery_terms:
        for p in deal.positions:
            if p.id in body.delivery_terms:
                if (p.delivery_term or {}) != body.delivery_terms[p.id]:
                    changed_terms = True
                p.delivery_term = body.delivery_terms[p.id]
    if body.accept_wishes:
        db.add(FeedEntry(deal_id=deal.id, kind="system", subject="Пожелания клиента по оплате приняты КД", body=deal.client_payment_wishes or "", user_id=user.id))
    # изменение условий после визы сбрасывает визы (как цена)
    reset = price_changed_after_visa(DealState(status=deal.status, service_flag=deal.service_flag))
    if reset and (body.client_payments is not None or body.variant_payments or body.factory_payments or changed_terms or body.bank_guarantee is not None):
        for a in db.scalars(select(Approval).where(Approval.deal_id == deal.id, Approval.reset_at.is_(None))).all():
            a.reset_at = datetime.now(timezone.utc)
        apply_transition(db, deal, reset, user.id)
    audit(db, user.id, deal.id, "deal", deal.id, "payment_terms", before, body.model_dump(exclude_none=True))
    db.commit()
    inp, res = run_calc(db, deal)
    return filter_payload({"ok": True, "result": res.model_dump(mode="json"), "cd_checks": cd_checks(_cd_deal_dict(deal)), "status": deal.status.value}, user)


class PriceIn(BaseModel):
    variant_id: str
    mode: str = "amount"            # amount | markup | margin
    value: float
    currency: Optional[str] = None  # валюта цены клиенту; по умолчанию — валюта предложения завода (или ранее выбранная)
    vat_included: bool = False      # сумма введена с НДС (только mode=amount): в расчёт идёт сумма без НДС (D-066)
    per_unit: bool = True           # сумма — за 1 шт. (при количестве больше одной), в расчёт идёт × количество (D-085)
    service_in_kp: Optional[bool] = None
    client_payments: Optional[list[dict]] = None
    overhead_pct_override: Optional[float] = None
    overhead_override_comment: str = ""


@router.post("/variants/{vid}/model-prices")
def model_prices(deal_id: str, vid: str, body: Schedule, preview: bool = True, expected_revision: Optional[int] = None,
                 db: Session = Depends(get_db), user: CurrentUser = Depends(CD)):
    deal = get_deal_or_404(db, deal_id, user)
    if not preview:
        db.refresh(deal, with_for_update=True)
    v = db.scalar(select(Variant).where(Variant.id == vid, Variant.deal_id == deal.id).with_for_update())
    if not v:
        raise HTTPException(404)
    if not v.in_kp:
        raise HTTPException(409, "Предложение не включено в КП")
    revised = deal.status in (DealStatus.APPROVED, DealStatus.KP_SENT)
    if not revised and deal.status not in (DealStatus.CALC_READY, DealStatus.CD_APPROVAL, DealStatus.REWORK, DealStatus.FD_VISA, DealStatus.GD_VISA):
        raise HTTPException(409, "Назначение цены недоступно на этом этапе")
    inp = build_calc_input(db, deal)
    vi = next(i for i in inp.variants if i.id == vid)
    cur = (v.price_currency or "RUB") if revised else deal_currency(deal, v)
    rate = (v.price_fx_rate if revised and v.price_currency == cur else None) or (1 if cur == "RUB" else inp.fx.rates.get(cur))
    if not rate:
        raise HTTPException(422, "Не задан курс валюты предложения")
    qty = {p.id: p.qty for p in deal.positions if not v.position_ids or p.id in v.position_ids}
    try:
        rows = price_rows(body, qty)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    amount = round(sum(r["amount"] for r in rows), 2)
    rub = round(amount * rate, 2)
    schedule = {"plan": body.model_dump(mode="json", exclude={"people"}), "currency": cur, "rows": rows, "qty": qty, "rate": rate}
    vi.price_rub, vi.model_prices = rub, schedule
    if _contract_ccy(db, deal, inp)["code"] == cur:
        vi.client_currency = cur
        vi.client_fx_rate = rate
    calculated = calc_deal(inp).variants
    base = calculated[vid]["base"]
    result = {"rows": [dict(row) for row in rows], "rate": rate, "currency": cur, "amount": amount, "margin": base.margin_pct, "profit": base.profit_rub, "models": {}}
    for pc in base.positions:
        sales = pc.price_rub or 0
        profit = sales * (1 + (base.client_fx_diff_rub or 0) / rub) - pc.total_rub
        result["models"][pc.position_id] = {"margin": round(100 * profit / sales, 2) if sales else None, "profit": round(profit, 2), "cost": pc.total_rub}
        for line in result["rows"]:
            if line["position_id"] != pc.position_id:
                continue
            fee = pc.items_rub.get("external_commission", 0)
            unit_sales = line["unit"] * rate
            unit_cost = (pc.total_rub - fee) / qty[pc.position_id] + (fee * unit_sales / sales if sales else 0)
            unit_profit = unit_sales * (1 + (base.client_fx_diff_rub or 0) / rub) - unit_cost
            line["profit_unit"] = round(unit_profit, 2)
            line["margin_unit"] = round(unit_profit / unit_sales * 100, 2)
    result["needs_reason"] = revised and (base.margin_pct < inp.thresholds.margin_for(rub) or any(x["margin_unit"] < 0 for x in result["rows"]))
    if revised:
        ver = _approved_version(db, deal)
        prev = _last_revision(db, deal, ver)
        current_no = prev.no if prev else 0
        if expected_revision is not None and current_no != expected_revision:
            raise HTTPException(409, "Редакция КП изменилась. Обновите страницу и проверьте цены ещё раз.")
        if cur != (_kp_currency(deal) or "RUB"):
            raise HTTPException(409, "Валюты построчной спецификации и КП должны совпадать")
        changes = dict((prev.changes if prev else {}) or {})
        existing = changes.get(vid) or {}
        if existing.get("adjustments"):
            raise HTTPException(409, "В действующем КП есть отдельная скидка или надбавка. Сначала согласуйте её замену в редакторе КП.")
        changes[vid] = {**existing, "model_prices": schedule, "base_rub": rub}
        totals = revision_totals(deal, ver, changes)
        economics = {k: (calculated[k]["base"].cost_total_rub, calculated[k]["base"].client_fx_diff_rub or 0) for k in totals}
        quote_rub, quote_profit, quote_margin = _revision_economics(totals, economics)
        selected = totals[vid]
        net = selected["total"] / rate
        vat = float(settings_service.get(db, "sales_vat_pct") or 22.0)
        result["quote"] = {"revision": current_no, "extras": round(sum(a or 0 for _, a in selected["extras"]) / rate, 2),
                           "net": round(net, 2), "gross": round(net * (1 + vat / 100), 2), "vat_pct": vat,
                           "margin": quote_margin, "profit": quote_profit, "multiple": len(totals) > 1}
        result["needs_reason"] = result["needs_reason"] or quote_margin is None or quote_margin < inp.thresholds.margin_for(quote_rub)
    if preview:
        return result
    if result["needs_reason"] and not body.reason.strip():
        raise HTTPException(422, "Для выпуска укажите причину цены ниже порога или убыточной позиции")
    if revised:
        return _save_revision(deal, ver, changes, body.reason.strip() or "Изменены построчные цены и скидки моделей", db, user,
                              economics, people=body.people)
    before = v.model_prices
    v.model_prices, v.price_mode, v.price_amount, v.price_rub = schedule, "amount", amount, rub
    v.price_currency, v.price_fx_rate = cur, rate
    v.price_input_amount = v.price_input_currency = v.price_input_units = None
    v.price_vat_included = False
    reset = price_changed_after_visa(DealState(status=deal.status, service_flag=deal.service_flag))
    if reset:
        for a in db.scalars(select(Approval).where(Approval.deal_id == deal.id, Approval.reset_at.is_(None))).all():
            a.reset_at = datetime.now(timezone.utc)
        apply_transition(db, deal, reset, user.id)
    audit(db, user.id, deal.id, "variant", vid, "model_prices", before, schedule)
    db.commit()
    return result


@router.post("/price")
def set_price(deal_id: str, body: PriceIn, db: Session = Depends(get_db), user: CurrentUser = Depends(CD)):
    """Цена суммой, наценкой или целевой маржой — остальные два пересчитываются; живой пересчёт маржи/разрыва."""
    deal = lock_active_deal(db, deal_id, user)
    if deal.status not in (DealStatus.DRAFT, DealStatus.LOGISTICS_CALC, DealStatus.SERVICE_CALC, DealStatus.CALC_READY, DealStatus.CD_APPROVAL, DealStatus.REWORK, DealStatus.FD_VISA, DealStatus.GD_VISA, DealStatus.APPROVED):
        raise HTTPException(409, "Назначение цены недоступно на этом этапе. После отправки КП используйте торги и редакции")
    v = db.get(Variant, body.variant_id)
    if v is None or v.deal_id != deal.id:
        raise HTTPException(404)
    if v.model_prices:
        if body.service_in_kp is None:
            raise HTTPException(409, "Для этого предложения измените цены в таблице моделей")
        changed = v.service_in_kp != body.service_in_kp
        v.service_in_kp = body.service_in_kp
        reset = price_changed_after_visa(DealState(status=deal.status, service_flag=deal.service_flag)) if changed else None
        if reset:
            for a in db.scalars(select(Approval).where(Approval.deal_id == deal.id, Approval.reset_at.is_(None))):
                a.reset_at = datetime.now(timezone.utc)
            apply_transition(db, deal, reset, user.id)
        db.commit()
        return {"variant": serialize(v)}
    if body.overhead_pct_override is not None and not body.overhead_override_comment:
        raise HTTPException(422, "Переопределение накладных требует комментария (и визы ЗГД)")
    before = serialize(v)
    if body.service_in_kp is not None:
        v.service_in_kp = body.service_in_kp
    if body.client_payments is not None:
        v.client_payments = body.client_payments
    v.overhead_pct_override, v.overhead_override_comment = body.overhead_pct_override, body.overhead_override_comment
    db.flush()
    inp = build_calc_input(db, deal)
    # D-080: цена всегда в валюте сделки (по умолчанию — валюта предложения поставщика); сумма в другой валюте (например, в рублях)
    # пересчитывается в валюту сделки по курсу ЦБ на дату расчёта
    cur = deal_currency(deal, v)
    in_cur = (body.currency or cur).upper()
    rate = 1.0 if cur == "RUB" else (inp.fx.rates or {}).get(cur)
    in_rate = 1.0 if in_cur == "RUB" else (inp.fx.rates or {}).get(in_cur)
    if not rate or not in_rate:
        raise HTTPException(422, f"Нет курса ЦБ для валюты {cur if not rate else in_cur} на дату расчёта")
    if body.mode in ("markup", "margin") and (v.price_currency != cur or v.price_fx_rate != rate):
        # D-123: подбор цены по марже учитывает курсовую разницу по оплатам клиента — валюта и курс цены нужны до подбора
        v.price_currency, v.price_fx_rate = cur, rate
        db.flush()
        inp = build_calc_input(db, deal)
    vat_pct = float(settings_service.get(db, "sales_vat_pct") or 22.0)
    vat_in = body.mode == "amount" and body.vat_included
    n = variant_units(deal, v) if body.per_unit else 1
    if body.mode == "amount":
        price = (body.value / (1 + vat_pct / 100.0) if vat_in else body.value) * in_rate * n
    elif body.mode == "markup":
        price = solve_price(inp, v.id, target_markup_pct=body.value)
    elif body.mode == "margin":
        price = solve_price(inp, v.id, target_margin_pct=body.value)
    else:
        raise HTTPException(422, "Способ задания цены: сумма, наценка или маржа")
    v.price_rub, v.price_mode = round(price, 2), body.mode
    v.price_currency, v.price_fx_rate = cur, rate
    v.price_amount = round(price / rate, 2)
    v.price_vat_included, v.price_vat_pct = vat_in, vat_pct
    v.price_input_amount = round(body.value, 2) if body.mode == "amount" else None
    v.price_input_currency = in_cur if body.mode == "amount" else None
    v.price_input_units = n if body.mode == "amount" else None
    reset = price_changed_after_visa(DealState(status=deal.status, service_flag=deal.service_flag))
    commercial_fields = ("price_rub", "price_currency", "price_amount", "price_vat_included", "price_vat_pct", "service_in_kp", "client_payments", "overhead_pct_override")
    if reset and any(before.get(k) != getattr(v, k) for k in commercial_fields):
        for a in db.scalars(select(Approval).where(Approval.deal_id == deal.id, Approval.reset_at.is_(None))).all():
            a.reset_at = datetime.now(timezone.utc)
        apply_transition(db, deal, reset, user.id)
    audit(db, user.id, deal.id, "variant", v.id, "price", {"price_rub": before.get("price_rub")}, {"price_rub": v.price_rub, "mode": body.mode, "currency": cur, "amount": v.price_amount, "rate": rate,
                                                                                        "vat_included": vat_in, "vat_pct": vat_pct, "entered": v.price_input_amount, "entered_currency": v.price_input_currency, "per_units": n})
    db.commit()
    inp, res = run_calc(db, deal)
    return {"variant": serialize(v), "result": res.variants[v.id], "approval_flags": approval_flags(res), "warnings": res.warnings}


class TrialPrice(BaseModel):
    mode: str = "amount"            # amount | markup | margin — как при назначении цены
    value: float
    currency: Optional[str] = None
    vat_included: bool = False
    per_unit: bool = True


class PricePreviewIn(BaseModel):
    """Примерка цены (D-313): до 4 пробных цен; показатели считаются как при назначении, но ничего не сохраняется."""
    variant_id: str
    trials: list[TrialPrice]


@router.post("/price/preview")
def price_preview(deal_id: str, body: PricePreviewIn, db: Session = Depends(get_db), user: CurrentUser = Depends(MGMT)):
    """Пробная цена клиенту → все показатели сделки (3 сценария, деньги, визы). Не пишет цену, историю цен и журнал:
    цена попадает в историю только при назначении (POST /price)."""
    deal = get_deal_or_404(db, deal_id, user)
    v = db.get(Variant, body.variant_id)
    if v is None or v.deal_id != deal.id:
        raise HTTPException(404)
    if v.model_prices:
        raise HTTPException(409, "Для этого предложения цены задаются в таблице моделей — там же предпросмотр")
    if not 1 <= len(body.trials) <= 4:
        raise HTTPException(422, "Примерка: от 1 до 4 цен")
    inp = build_calc_input(db, deal)
    cur = deal_currency(deal, v)
    rate = 1.0 if cur == "RUB" else (inp.fx.rates or {}).get(cur)
    if not rate:
        raise HTTPException(422, f"Нет курса ЦБ для валюты {cur} на дату расчёта")
    vat_pct = float(settings_service.get(db, "sales_vat_pct") or 22.0)
    c_ccy = _contract_ccy(db, deal, inp)["code"]
    units = variant_units(deal, v)
    out = []
    for t in body.trials:
        in_cur = (t.currency or cur).upper()
        in_rate = 1.0 if in_cur == "RUB" else (inp.fx.rates or {}).get(in_cur)
        if not in_rate:
            raise HTTPException(422, f"Нет курса ЦБ для валюты {in_cur} на дату расчёта")
        trial = inp.model_copy(deep=True)
        vi = next(i for i in trial.variants if i.id == v.id)
        if c_ccy == cur and cur != "RUB":     # как в расчёте после назначения: договор в валюте цены (D-123)
            vi.client_currency, vi.client_fx_rate = cur, rate
        n = units if t.per_unit else 1
        if t.mode == "amount":
            price = (t.value / (1 + vat_pct / 100.0) if t.vat_included else t.value) * in_rate * n
        elif t.mode in ("markup", "margin"):
            price = solve_price(trial, v.id, **({"target_markup_pct": t.value} if t.mode == "markup" else {"target_margin_pct": t.value}))
        else:
            raise HTTPException(422, "Способ задания цены: сумма, наценка или маржа")
        vi.price_rub = round(price, 2)
        res = calc_deal(trial)
        sc = res.variants[v.id]
        out.append({"input": t.model_dump(), "price_rub": vi.price_rub, "currency": cur, "rate": rate,
                    "unit_amount": round(vi.price_rub / rate / units, 2), "units": units, "vat_pct": vat_pct,
                    "threshold_pct": trial.thresholds.margin_for(vi.price_rub),
                    "result": {k: r.model_dump(mode="json") for k, r in sc.items()},
                    "approval": res.approval.model_dump(), "approval_flags": approval_flags(res), "warnings": res.warnings})
    db.rollback()    # примерка ничего не сохраняет
    return filter_payload({"variant_id": v.id, "trials": out}, user)


def _contract_ccy(db: Session, deal: Deal, inp) -> dict:
    """Валюта контракта с клиентом и её курс на дату расчёта — справочный пересчёт цены предложения."""
    from .competitors import contract_currency
    ccy, src = contract_currency(db, deal)
    return {"code": ccy, "source": src, "rate": 1.0 if ccy == "RUB" else (inp.fx.rates or {}).get(ccy)}


def deal_currency(deal: Deal, v: Optional[Variant] = None) -> str:
    """Валюта сделки (D-080): выбранная КД / ЗГД, иначе — валюта предложения поставщика."""
    return (deal.deal_currency or offer_currency(deal, v)).upper()


class DealCurrencyIn(BaseModel):
    currency: Optional[str] = None      # пусто — вернуть валюту предложения поставщика
    comment: str = ""


@router.put("/deal-currency")
def set_deal_currency(deal_id: str, body: DealCurrencyIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Смена валюты сделки (КД / ЗГД) до утверждения расчёта; назначенные цены пересчитываются в новую валюту по курсу ЦБ."""
    deal = lock_active_deal(db, deal_id, user)
    if not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Валюту сделки меняют КД или ЗГД")
    if deal.status in (DealStatus.APPROVED, DealStatus.KP_SENT, DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION, DealStatus.CLOSED):
        raise HTTPException(409, "После утверждения валюта сделки меняется через «Вернуть на доработку»")
    from .competitors import CURRENCIES
    new = (body.currency or "").upper() or None
    if new and new not in CURRENCIES:
        raise HTTPException(422, f"Валюта: {', '.join(CURRENCIES)}")
    before = deal_currency(deal)
    if any(v.model_prices for v in deal.variants) and (new or offer_currency(deal)) != before:
        raise HTTPException(409, "Сначала согласуйте пересчёт построчных цен в новой валюте")
    deal.deal_currency = new
    cur = deal_currency(deal)
    inp = build_calc_input(db, deal)
    rate = 1.0 if cur == "RUB" else (inp.fx.rates or {}).get(cur)
    if not rate:
        raise HTTPException(422, f"Нет курса ЦБ для валюты {cur}")
    for v in deal.variants:
        if v.price_rub is not None and (v.price_currency or "RUB").upper() != cur:
            v.price_currency, v.price_fx_rate, v.price_amount = cur, rate, round(v.price_rub / rate, 2)
    audit(db, user.id, deal.id, "deal", deal.id, "deal_currency", {"currency": before}, {"currency": cur, "chosen": new}, body.comment.strip() or None)
    db.commit()
    return {"deal_currency": cur, "chosen": new, "offer_currency": offer_currency(deal)}


def variant_units(deal: Deal, v: Variant) -> int:
    """Количество единиц техники в предложении (D-085): цена фиксируется за 1 шт., итог — × количество.
    Одна позиция — её количество; несколько разных позиций — 1 (цена за комплект)."""
    poss = [p for p in deal.positions if not v.position_ids or p.id in v.position_ids]
    return max(1, int(poss[0].qty or 1)) if len(poss) == 1 else 1


def offer_currency(deal: Deal, v: Optional[Variant] = None) -> str:
    """Валюта предложения завода: самая частая валюта цен позиций предложения (иначе — базовая валюта сделки)."""
    poss = [p for p in deal.positions if v is None or not v.position_ids or p.id in v.position_ids]
    curs = [(p.currency or "").upper() for p in poss if p.currency]
    return max(sorted(set(curs)), key=curs.count) if curs else (deal.base_currency or "CNY").upper()


class ComparePaymentsIn(BaseModel):
    variant_id: str
    alternative: list[dict]


@router.post("/compare-payments")
def compare_payments(deal_id: str, body: ComparePaymentsIn, db: Session = Depends(get_db), user: CurrentUser = Depends(MGMT)):
    """Сравнение двух наборов условий оплаты для одного варианта (например, с гарантией и без)."""
    deal = get_deal_or_404(db, deal_id, user)
    inp = build_calc_input(db, deal)
    base = calc_deal(inp).variants[body.variant_id]
    for v in inp.variants:
        if v.id == body.variant_id:
            from ..calc.types import PaymentLine
            v.client_payments = [PaymentLine(**l) for l in body.alternative]
    alt = calc_deal(inp).variants[body.variant_id]
    return {"current": base, "alternative": alt}


class ScenarioOverrideIn(BaseModel):
    dk: dict[str, float] = {}
    dt: dict[str, int] = {}
    use_historical_volatility: Optional[bool] = None
    comment: str


@router.post("/scenario-override")
def scenario_override(deal_id: str, body: ScenarioOverrideIn, db: Session = Depends(get_db), user: CurrentUser = Depends(CD)):
    deal = lock_active_deal(db, deal_id, user)
    if not body.comment:
        raise HTTPException(422, "Нужен комментарий")
    before = deal.scenario_override
    deal.scenario_override = body.model_dump(exclude_none=True)
    audit(db, user.id, deal.id, "deal", deal.id, "scenario_override", before, deal.scenario_override, body.comment)
    db.commit()
    return deal.scenario_override


@router.post("/submit")
def submit(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(CD)):
    """КД задал цену по каждому варианту → коммерческая виза; далее ФД/ЗГД по условиям или утверждение."""
    deal = lock_active_deal(db, deal_id, user)
    if deal.status == DealStatus.REWORK and (not deal.logistics_done or (deal.service_flag and not deal.service_done)):
        raise HTTPException(409, "Завершите необходимые расчёты после возврата на доработку")
    for v in deal.variants:
        if v.in_kp and v.model_prices and v.model_prices["qty"] != {p.id: p.qty for p in deal.positions if not v.position_ids or p.id in v.position_ids}:
            raise HTTPException(409, "Состав предложения изменился. Пересохраните цены по моделям")
    if any(v.price_rub is None for v in deal.variants if v.in_kp):
        raise HTTPException(422, "Задайте цену по каждому предложению")
    from ..services.mirror_offers import require_chain_visa
    require_chain_visa(db, deal)        # внутренняя цепочка утверждена ФД/ЗГД до КП (D-166)
    errors = cd_checks(_cd_deal_dict(deal))
    if errors:
        raise HTTPException(422, {"message": "Перед утверждением задайте условия оплаты, оцените опции РФ и заполните их характеристики для КП", "errors": errors})
    inp, res = run_calc(db, deal)
    from ..calc.costing import allocation_gaps
    gaps = allocation_gaps(inp)
    if gaps:   # D-151: не утверждаем расчёт, где доля логистики позиции обнулилась из-за отсутствующей массы/объёма
        raise HTTPException(422, {"message": "Не хватает данных для распределения логистики", "errors": gaps})
    flags = approval_flags(res)
    st = DealState(status=deal.status, service_flag=deal.service_flag, in_execution=deal.in_execution, execution_started=deal.execution_started)
    try:
        tr = cd_submit_price(st, flags, msk_today(), sla(db), _ladder(db))
    except Exception as e:
        raise HTTPException(409, str(e))
    self_approval = user.manages(deal)   # «считал — не утверждает»: пока только предупреждение
    db.add(Approval(deal_id=deal.id, step="commercial", role=user.roles and sorted(r.value for r in user.roles)[0], user_id=user.id,
                    approved=True, prices_snapshot={v.id: v.price_rub for v in deal.variants},
                    comment="Внимание: утверждает менеджер этой сделки (считал и утвердил один человек)" if self_approval else ""))
    complete_tasks(db, deal, block="pricing")
    apply_transition(db, deal, tr, user.id)
    if self_approval:
        from ..models import User
        audit(db, user.id, deal.id, "deal", deal.id, "self_approval", None, {"by": user.display_name}, "КД утвердил собственную сделку")
        for u in db.scalars(select(User).where(User.is_active.is_(True))).all():
            if Role.GD.value in (u.roles or []) and u.id != user.id:
                notify(db, deal, u.id, "self_approval", None, f"{deal.number}: цену утвердил менеджер этой сделки ({user.display_name}) — проверьте")
    if tr.status == DealStatus.APPROVED:
        _finalize_approval(db, deal, user.id)
    elif tr.status in (DealStatus.CONTRACT, DealStatus.EXECUTION):
        _finalize_contract_change(db, deal, user.id)
    db.commit()
    return {"status": deal.status.value, "approval_flags": flags, "reasons": res.approval.reasons, "self_approval": self_approval}


class VisaIn(BaseModel):
    approved: bool
    comment: str = ""
    cd_insists: bool = False


@router.post("/visa")
def visa(deal_id: str, body: VisaIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = lock_active_deal(db, deal_id, user)
    by = Role.GD if deal.status == DealStatus.GD_VISA else Role.FD
    acting = None
    if by not in user.roles:
        # D-112: заместитель на период отсутствия визирует за ФД / ЗГД (назначается в карточке сотрудника)
        from ..models import User as _U
        acting = next((u for u in (db.get(_U, i) for i in user.acting_for) if u is not None and by.value in (u.roles or [])), None)
        if acting is None:
            raise HTTPException(403, f"Виза этой ступени — {'ЗГД' if by == Role.GD else 'ФД'}")
    if not body.approved and not body.comment:
        raise HTTPException(422, "Отказ требует комментария")
    inp, res = run_calc(db, deal)
    from ..calc.costing import allocation_gaps
    gaps = allocation_gaps(inp)
    if gaps:   # D-151: не утверждаем расчёт, где доля логистики позиции обнулилась из-за отсутствующей массы/объёма
        raise HTTPException(422, {"message": "Не хватает данных для распределения логистики", "errors": gaps})
    flags = approval_flags(res)
    st = DealState(status=deal.status, service_flag=deal.service_flag, in_execution=deal.in_execution, execution_started=deal.execution_started)
    try:
        tr = visa_decision(st, by, body.approved, flags, msk_today(), sla(db), _ladder(db), cd_insists=body.cd_insists)
    except Exception as e:
        raise HTTPException(409, str(e))
    db.add(Approval(deal_id=deal.id, step="financial" if by == Role.FD else "general", role=by.value, user_id=user.id,
                    approved=body.approved, comment=((f"за {acting.display_name}: " if acting is not None else "") + body.comment).strip(),
                    prices_snapshot={v.id: v.price_rub for v in deal.variants}))
    complete_tasks(db, deal, block="visa")
    apply_transition(db, deal, tr, user.id)
    if tr.status == DealStatus.APPROVED:
        _finalize_approval(db, deal, user.id)
    elif tr.status in (DealStatus.CONTRACT, DealStatus.EXECUTION):
        _finalize_contract_change(db, deal, user.id)
    elif tr.new_version:
        create_version(db, deal, "rework", user.id)
    db.commit()
    return {"status": deal.status.value}


def _fd_decline(db: Session, deal: Deal) -> Optional[dict]:
    """Последний отказ ФД по текущим ценам (сделка на доработке у КД): КД может настоять и передать на визу ЗГД."""
    if deal.status != DealStatus.REWORK:
        return None
    last = db.scalars(select(Approval).where(Approval.deal_id == deal.id, Approval.reset_at.is_(None)).order_by(Approval.at.desc())).first()
    if last is None or last.step != "financial" or last.approved:
        return None
    if any(abs((last.prices_snapshot or {}).get(v.id) or 0) != abs(v.price_rub or 0) for v in deal.variants if v.in_kp):
        return None   # цена изменена после отказа — нужна обычная отправка на визу
    u = db.get(User, last.user_id)
    return {"comment": last.comment, "at": last.at.isoformat() if last.at else None, "user": u.display_name if u else ""}


class InsistIn(BaseModel):
    comment: str


@router.post("/insist")
def insist(deal_id: str, body: InsistIn, db: Session = Depends(get_db), user: CurrentUser = Depends(CD)):
    """ФД отказал, КД настаивает: сделка уходит на визу ЗГД с той же ценой (ступень ЗГД, условие fd_declined)."""
    deal = lock_active_deal(db, deal_id, user)
    if not body.comment.strip():
        raise HTTPException(422, "Укажите, почему КД настаивает на цене")
    if _fd_decline(db, deal) is None:
        raise HTTPException(409, "Настоять можно только после отказа ФД, пока цена не менялась")
    st = DealState(status=deal.status, service_flag=deal.service_flag, in_execution=deal.in_execution, execution_started=deal.execution_started)
    try:
        tr = cd_insists_after_fd(st, msk_today(), sla(db), _ladder(db))
    except Exception as e:
        raise HTTPException(409, str(e))
    db.add(Approval(deal_id=deal.id, step="commercial", role="cd", user_id=user.id, approved=True, comment=f"КД настаивает: {body.comment}",
                    prices_snapshot={v.id: v.price_rub for v in deal.variants}))
    complete_tasks(db, deal, block="pricing")
    apply_transition(db, deal, tr, user.id)
    db.commit()
    return {"status": deal.status.value}


def _finalize_contract_change(db: Session, deal: Deal, user_id: str) -> None:
    """Задача 2: изменённые условия контракта утверждены — новая версия расчёта, этапы исполнения пересобираются."""
    ver = create_version(db, deal, "contract_change", user_id)
    deal.approved_version_id = ver.id
    from ..services.execution_service import rebuild_stages
    rebuild_stages(db, deal)


class ReworkIn(BaseModel):
    block: str
    reason: str = ""          # прежний свободный текст (совместимость); новый экран присылает reason_code и comment
    reason_code: str = ""     # D-100: причина из справочника «Возвраты на доработку»
    comment: str = ""


@router.post("/rework")
def rework(deal_id: str, body: ReworkIn, db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.CD, Role.GD, Role.FD))):
    deal = lock_active_deal(db, deal_id, user)
    from ..services import rework_reasons as rr
    item = None
    reason = body.reason.strip()
    if body.reason_code:
        try:
            item, reason = rr.resolve(db, body.reason_code, body.comment)
        except ValueError as e:
            raise HTTPException(422, str(e))
    try:
        tr = wf_rework(DealState(status=deal.status, service_flag=deal.service_flag), body.block, reason, msk_today(), sla(db))
    except Exception as e:
        raise HTTPException(409, str(e))
    if body.block in ("manager", "logistics"):
        deal.logistics_done = False
    if body.block in ("manager", "service"):
        deal.service_done = False
    for a in db.scalars(select(Approval).where(Approval.deal_id == deal.id, Approval.reset_at.is_(None))).all():
        a.reset_at = datetime.now(timezone.utc)
    complete_tasks(db, deal, block=body.block)     # прежняя доработка того же блока заменяется новой (без дублей задач)
    create_version(db, deal, "rework", user.id)
    # код причины — сразу в запись о смене статуса (для отчёта «Возвраты на доработку» без дубля «без кода»);
    # журнал только на вставку (триггер audit_log_immutable), дописывать запись после создания нельзя
    apply_transition(db, deal, tr, user.id, audit_extra={"reason_code": item["code"]} if item is not None else None)
    if item is not None:
        audit(db, user.id, deal.id, "deal", deal.id, "rework_reason", None,
              {"code": item["code"], "title": item["title"], "block": body.block, "comment": body.comment.strip()}, reason)
    db.commit()
    return {"status": deal.status.value, "version_no": deal.current_version_no}


def _finalize_approval(db: Session, deal: Deal, user_id: str) -> DealVersion:
    """Утверждение: версия расчёта + Excel + КП в OneDrive, черновик письма менеджеру."""
    ver = create_version(db, deal, "approval", user_id)
    deal.approved_version_id = ver.id
    try:
        capture = {}
        kp_path = _build_kp_file(db, deal, ver, capture=capture)
        ensure_folders(db, deal)
        stored = adapters.storage().upload(kp_path, deal.storage_folder, "05_kp", os.path.basename(kp_path))
        ver.kp_path = stored.path
        ver.client_offer = {"sha256": stored.sha256, "variants": capture}
        db.add(Attachment(deal_id=deal.id, folder="05_kp", entity="version", entity_id=ver.id, file_name=os.path.basename(kp_path),
                          storage_path=stored.path, storage_url=stored.url, sha256=stored.sha256, size=stored.size, uploaded_by=user_id))
        # D-188: черновик письма всем контактам клиента больше не создаётся — адресатов выбирает менеджер при отправке
    except Exception as e:
        audit(db, user_id, deal.id, "kp", ver.id, "kp_failed", comment=str(e)[:500])
    return ver


def revision_totals(deal: Deal, ver: DealVersion, changes: dict) -> dict:
    """Итоги редакции КП по предложениям: стоимость оборудования, услуги, скидки / надбавки, итог и маржа (ориентир)."""
    res = ver.calc_result or {}
    out = {}
    for v in deal.variants:
        if not v.in_kp or v.price_rub is None:
            continue
        ch = (changes or {}).get(v.id) or {}
        base = float(ch.get("base_rub") or v.price_rub)   # торги (D-074): цена шага вместо цены версии
        extras = [(str(e.get("name") or "").strip(), (float(e["price_rub"]) if e.get("price_rub") not in (None, "") else None))
                  for e in ch.get("extras") or [] if str(e.get("name") or "").strip()]
        subtotal = base + sum(a for _, a in extras if a)
        adj = []
        for a in ch.get("adjustments") or []:
            try:
                val = float(a.get("value") or 0)
            except (TypeError, ValueError):
                continue
            if not val:
                continue
            amount = subtotal * val / 100.0 if a.get("mode") == "pct" else val
            sign = -1 if a.get("kind") == "discount" else 1
            label = a.get("label") or (("Скидка" if sign < 0 else "Надбавка") + (f" {val:g} %" if a.get("mode") == "pct" else ""))
            adj.append((label, round(sign * amount, 2)))
        total = round(subtotal + sum(x for _, x in adj), 2)
        cost = ((res.get("variants") or {}).get(v.id) or {}).get("base", {}).get("cost_total_rub")
        out[v.id] = {"name": v.name, "base": base, "extras": extras, "adjustments": adj, "total": total,
                     "cost": cost, "margin_pct": round((total - cost) / total * 100, 2) if cost and total else None,
                     "configuration": (ch.get("configuration") or "").strip(), "service_in_kp": ch.get("service_in_kp")}
    return out


def _kp_currency(deal: Deal) -> Optional[str]:
    """Для всех вариантов одна валюта сделки, включая смешанные прайсы."""
    cur = deal_currency(deal)
    return None if cur == "RUB" else cur


def _issue_rate(deal, ver, v):
    cur = deal_currency(deal)
    if cur == "RUB":
        return 1.0
    rate = v.price_fx_rate if v.price_currency == cur else None
    rate = rate or ((ver.calc_input or {}).get("fx") or {}).get("rates", {}).get(cur)
    if not rate or float(rate) <= 0:
        raise HTTPException(409, f"Нет сохранённого курса {cur} для КП. Проверьте утверждённый расчёт.")
    return float(rate)


def _build_kp_file(db: Session, deal: Deal, ver: DealVersion, changes: Optional[dict] = None, revision_no: int = 0, capture=None, workdir=None, people=None) -> str:
    s = settings_service.get_all(db)
    rev = revision_totals(deal, ver, changes) if changes is not None else {}
    res = ver.calc_result
    factories = {f.id: f for f in db.scalars(select(Factory)).all()}
    company = deal.kp_brand == "company"
    single = not deal.has_alternatives
    variants = []
    from ..models import EquipmentModel
    machine_types = []
    for v in deal.variants:
        if not v.in_kp or v.price_rub is None:
            continue
        poss = [p for p in deal.positions if not v.position_ids or p.id in v.position_ids]
        for p in poss:
            kind = (p.machine_type or "").strip()
            if not kind and p.equipment_model_id:
                kind = getattr(db.get(EquipmentModel, p.equipment_model_id), "machine_type", "")
            machine_types.append(kind)
        qty = sum(p.qty for p in poss)
        base = res["variants"][v.id]["base"]
        vch = (changes or {}).get(v.id) or {}
        pay = vch.get("client_payments") or v.client_payments or deal.client_payments or s.get("default_client_payment_scheme") or []   # торги: условия шага
        terms = []
        for pc in base.get("positions", []):
            dt = pc.get("delivery_term") or {}
            p = next((x for x in poss if x.id == pc["position_id"]), None)
            if p and dt.get("text"):
                terms.append(f"{_kp_model(p, company, db, factories)}: {dt['text']}")
        local_opts = [o.name for p in poss for o in (p.local_option_rows or [])]
        variants.append(KpVariant(
            name="Предложение" if single else v.name,
            model_factory="; ".join(_kp_model(p, company, db, factories) + ("" if company else f" / {factories[p.factory_id].name if p.factory_id in factories else ''}") for p in poss),
            qty=qty, configuration=("; ".join(o.get("name", "") for p in poss for o in (p.options or [])) or "базовая") + (f"; доукомплектование в РФ: {', '.join(local_opts)}" if local_opts else ""),
            basis=poss[0].basis if poss else "", delivery_days=base["delivery_days"], delivery_term_text="; ".join(terms) if terms else f"{base['delivery_days']} дн.",
            unit_price_rub=v.price_rub / max(qty, 1), total_rub=v.price_rub,
            qty_text="; ".join(f"{_kp_model(p, company, db, factories)} — {p.qty or 1} шт." for p in poss) if len(poss) > 1 else "",
            per_set=len(poss) > 1 and qty > 1, vat_pct=float(s.get("sales_vat_pct") or 22.0),
            payment_terms="; ".join(_pay_text(l) for l in pay),
            warranty="; ".join(f"{p.warranty_months or '—'} мес. / {p.warranty_hours or '—'} м·ч" for p in poss),
            service_line=("включено в цену" if v.service_in_kp else None) if deal.service_flag else None,
        ))
        r = rev.get(v.id)
        snapshot = next((i.get("model_prices") for i in (ver.calc_input or {}).get("variants", []) if i["id"] == v.id), None)
        schedule = vch.get("model_prices") or snapshot
        if schedule:
            positions = {p.id: p for p in poss}
            if schedule["currency"] != deal_currency(deal) or abs(float(schedule["rate"]) - _issue_rate(deal, ver, v)) > 0.000001:
                raise HTTPException(409, "Валюты построчной спецификации и КП должны совпадать")
            target = round(sum(row["amount"] for row in schedule["rows"]) * schedule["rate"], 2)
            if (r and (r["adjustments"] or abs(r["base"] - target) > 0.011)) or (not r and abs(v.price_rub - target) > 0.011):
                raise HTTPException(409, "Измените скидку через таблицу моделей: сумма КП должна совпадать со строками")
            for row in schedule["rows"]:
                p = positions.get(row["position_id"])
                if not p:
                    raise HTTPException(409, "Состав КП изменился: требуется новый расчёт")
                variants[-1].model_lines.append((_kp_model(p, company, db, factories), row["qty"], row["unit"], row["amount"]))
        if r:   # редакция КП: услуги, скидки / надбавки, комплектация
            kv = variants[-1]
            kv.base_total_rub, kv.extra_lines, kv.adjustments, kv.total_rub = r["base"], r["extras"], r["adjustments"], r["total"]
            # D-094: цена за единицу — из редакции (после торгов), а не из утверждённой версии; при «Скидке» строкой — от первой цены
            kv.unit_price_rub = r["base"] / max(qty, 1)
            if r["configuration"]:
                kv.configuration = r["configuration"]
            if vch.get("delivery_term"):
                kv.delivery_term_text = vch["delivery_term"]
            if r["service_in_kp"] is not None and deal.service_flag:
                kv.service_line = "включено в цену" if r["service_in_kp"] else None
    kp_currency = _kp_currency(deal)
    if kp_currency:   # цена клиенту назначена в валюте — КП в этой валюте (по курсу на момент назначения цены)
        for v, kv in zip([x for x in deal.variants if x.in_kp and x.price_rub is not None], variants):
            k = _issue_rate(deal, ver, v)
            kv.unit_price_rub, kv.total_rub = kv.unit_price_rub / k, kv.total_rub / k
            if kv.base_total_rub is not None:
                kv.base_total_rub = kv.base_total_rub / k
            kv.extra_lines = [(n, a / k if a else a) for n, a in kv.extra_lines]
            kv.adjustments = [(n, a / k) for n, a in kv.adjustments]
    tech: dict[str, list[tuple[str, str, str]]] = {}
    tech_by_position = {}
    from ..services import tech_release, technical_case
    technical = {}
    images: dict[str, list[tuple[str, str]]] = {}
    attach_files: list[str] = []
    st = adapters.storage()
    for p in deal.positions:
        title = _kp_model(p, company, db, factories) + (f" ({p.machine_type})" if p.machine_type else "")
        rows = [(r.name_ru, r.value_ru or "", r.unit or "") for r in sorted(p.tech_param_rows or [], key=lambda r: r.no) if (r.value_ru or "").strip()]
        if not rows:   # совместимость: опросник RFQ по кодам
            rows = [(f.get("name", ""), f.get("value", ""), f.get("unit", "")) for code, f in sorted((p.tech_params or {}).items())
                    if not code.startswith("_") and 1 <= int(code.split(".")[0]) <= 11 and f.get("value") not in (None, "")]
        card = technical_case.latest(db, p.id)
        if card:
            ready = tech_release.kp_rows(p, card)
            if ready:
                rows = ready
                technical[p.id] = technical_case.digest([p.id,card.revision,p.qty,p.factory_id,ready])
        if title in tech:  # одна модель может поставляться с разным исполнением
            title = f"{title} · позиция {len(tech)+1}"
        tech[title] = rows
        tech_by_position[p.id] = rows
        # задача 10: изображения, отмеченные КД/ЗГД «В КП»; способ вложения — документ / письмо / оба
        for img in sorted((i for i in (p.image_rows or []) if i.in_kp), key=lambda i: i.kp_order):
            att = db.get(Attachment, img.attachment_id)
            if not att:
                continue
            try:
                local = st.download(att.storage_path, os.path.join(tempfile.mkdtemp(), att.file_name))
            except Exception:
                continue
            if deal.kp_images_mode in ("document", "both"):
                images.setdefault(title, []).append((local, img.caption))
            if deal.kp_images_mode in ("attachment", "both"):
                attach_files.append(local)
    delivery_terms = [(f.get("name", ""), str(f.get("value", ""))) for p in deal.positions for code, f in (p.logistics_params or {}).items()
                      if code.startswith("14.") and f.get("value") not in (None, "")]
    service_block = None
    if deal.service_flag and any(v.service_in_kp for v in deal.variants):
        sc = next((p.service_calc for p in deal.positions if (p.service_calc or {}).get("result")), None)
        if sc:
            service_block = {"regulations": list(sc["result"]["executions"]), "spare_parts": f"{len(sc.get('spare_parts', []))} позиций по листу ЗИП",
                             "visits": f"{sum(r['visits'] for r in sc['result']['rows'])} выездов", "price": "включено в цену"}
    today = msk_today()
    from datetime import timedelta
    forbidden = [factories[p.factory_id].name for p in deal.positions if p.factory_id in factories] + \
                [factories[p.factory_id].name_zh for p in deal.positions if p.factory_id in factories and factories[p.factory_id].name_zh] if company else []
    people = (people or KpPeople()).resolved(db)
    from ..services.group_seller import deal_seller
    seller = deal_seller(db, deal)
    other = seller.name if seller and seller.code != "ru" else ""
    data = KpData(
        seller=other, machine_types=machine_types,
        kp_no=f"КП-{deal.number[2:]}" + (f"/{revision_no}" if revision_no else ""), kp_date=today.strftime("%d.%m.%Y"), valid_until=(today + timedelta(days=s["kp_validity_days"])).strftime("%d.%m.%Y"),
        client=deal.client.name, site=deal.site, manager=people.label, manager_contact=people.contacts, intro_text=s.get("kp_intro_text") or
        "Уважаемые коллеги! Благодарим за запрос и направляем коммерческое предложение на поставку горношахтного оборудования.",
        variants=variants, tech_specs=tech, service_block=service_block, delivery_terms=delivery_terms,
        payment_and_warranty="Условия оплаты и гарантии — согласно таблице предложения.", fx_clause_pct=s["kp_fx_clause_pct"],
        signatures=people.signature, requisites="" if other else s.get("company_requisites", ""),
        single_offer=single, images=images, brand_company=company, forbidden_words=[w for w in forbidden if w], currency=kp_currency or "RUB",
    )
    if capture is not None:
        from ..services.accepted_kp import snapshot
        from ..services.legal_packages import production_term_text, warranty_text
        from ..services.legal_contracts import _norm_line
        for v, kv in zip([x for x in deal.variants if x.in_kp and x.price_rub is not None], variants):
            items, params, options = [], [], []
            for p in (p for p in deal.positions if not v.position_ids or p.id in v.position_ids):
                name = _kp_model(p, company, db, factories)
                items.append(dict(n=len(items)+1, designation=name, name=p.machine_type, model=name, machine_type=p.machine_type,
                                  qty=p.qty or 1, unit="шт", options="; ".join(o.get("name","") for o in (p.options or [])),
                                  production_term=production_term_text(p.production_term,p.production_days), warranty=warranty_text(p)))
                for label,value,unit in tech_by_position.get(p.id, []):
                    tp=next((x for x in p.tech_param_rows or [] if x.name_ru==label and x.value_ru==value),None)
                    params.append(dict(n=len(params)+1, position=name, name=label, value=value, unit=unit,
                                       requirement=(tp.customer_requirement_ru or "") if tp else "",
                                       comment="реализуется в РФ" if tp and tp.local_ru else "",position_no=len(items)))
                for opt in p.local_option_rows or []:
                    options.append(dict(n=len(options)+1,name=opt.name,qty=opt.qty,position=name,comment="доукомплектование в РФ"))
            pay = ((changes or {}).get(v.id) or {}).get("client_payments") or v.client_payments or deal.client_payments or s.get("default_client_payment_scheme") or []
            capture[v.id] = snapshot(kv,data.currency,items,params,options,[{**_norm_line(l,i),**{k:l[k] for k in ("runtime_hours","guarantee","guarantee_pct","guarantee_months","fixed_rate") if k in l}} for i,l in enumerate(pay)])
            if technical:
                capture[v.id]["technical"] = {k:value for k,value in technical.items() if not v.position_ids or k in v.position_ids}
            capture[v.id]["service_detail"] = service_block if kv.service_line else None
            capture[v.id]["rate"] = _issue_rate(deal, ver, v)
            schedule = ((changes or {}).get(v.id) or {}).get("model_prices") or next((i.get("model_prices") for i in (ver.calc_input or {}).get("variants",[]) if i["id"]==v.id),None) or {}
            capture[v.id]["schedule"] = {k:schedule[k] for k in ("qty","currency","rate") if k in schedule}
            if schedule:
                capture[v.id]["schedule"]["plan"]={k:schedule["plan"][k] for k in ("prices","discount") if k in (schedule.get("plan") or {})}
                capture[v.id]["schedule"]["rows"]=[{k:r[k] for k in ("position_id","qty","unit","amount") if k in r} for r in schedule.get("rows",[])]
    if not revision_no and not workdir:
        ver.kp_meta = {"kp_brand": deal.kp_brand, "kp_images_mode": deal.kp_images_mode, "images_in_document": sum(len(v) for v in images.values()),
                       "attachments": [os.path.basename(f) for f in attach_files]}
    tmpdir = workdir or tempfile.mkdtemp()
    return build_kp(data, os.path.join(tmpdir, f"{deal.number}_КП_v{ver.version_no}" + (f"_ред{revision_no}" if revision_no else "") + ".docx"))


def _kp_model(p: Position, company: bool, db: Session, factories: dict) -> str:
    if company:
        return kp_model_name(p, db) or p.model
    return p.designation


def _pay_text(l: dict) -> str:
    ev = l.get("event")
    try:
        title = EVENT_TITLES[PaymentEvent(ev)]
    except Exception:
        title = str(ev)
    share = f"{l.get('share_pct')} %" if l.get("share_pct") is not None else f"{l.get('amount')}"
    off = l.get("offset_days") or 0
    kind = "раб. дн." if l.get("offset_kind") == "working" else "дн."
    via = " (аккредитив)" if l.get("via") == "lc" else ""
    return f"{share} — {title}" + (f" + {off} {kind}" if off else "") + via


# ------------------------------------------------------------------ КП: пересобрать, выгрузить Word / PDF, отправить клиенту

def _kp_access(deal: Deal, user: CurrentUser) -> None:
    if not (user.has(Role.CD, Role.GD, Role.ADMIN) or (user.acts_as_manager(deal))):
        raise HTTPException(403, "КП формируют и отправляют менеджер сделки, КД или ЗГД")


def _approved_version(db: Session, deal: Deal) -> DealVersion:
    ver = db.get(DealVersion, deal.approved_version_id) if deal.approved_version_id else None
    if ver is None or deal.status not in (DealStatus.APPROVED, DealStatus.KP_SENT, DealStatus.CONTRACT, DealStatus.EXECUTION):
        raise HTTPException(409, "КП формируется по утверждённой версии расчёта — сначала утвердите расчёт")
    return ver


def _kp_local(db: Session, deal: Deal, ver: DealVersion, rebuild: bool = False, people=None) -> str:
    """Локальный путь к файлу КП утверждённой версии; при отсутствии или rebuild=True — собирается заново и сохраняется в «05 КП»."""
    if ver.kp_path and not rebuild:
        local = os.path.join(tempfile.mkdtemp(), os.path.basename(ver.kp_path))
        try:
            return adapters.storage().download(ver.kp_path, local)
        except Exception:
            pass
    capture = {}
    path = _build_kp_file(db, deal, ver, capture=capture, people=people)
    ensure_folders(db, deal)
    stored = adapters.storage().upload(path, deal.storage_folder, "05_kp", os.path.basename(path))
    ver.kp_path = stored.path
    ver.client_offer = {"sha256": stored.sha256, "variants": capture} if deal.status == DealStatus.APPROVED else None
    ver.kp_meta = {k: v for k, v in (ver.kp_meta or {}).items() if k not in ("pdf_path", "pdf_for")}   # PDF пересоберётся
    db.add(Attachment(deal_id=deal.id, folder="05_kp", entity="version", entity_id=ver.id, file_name=os.path.basename(path),
                      storage_path=stored.path, storage_url=stored.url, sha256=stored.sha256, size=stored.size, uploaded_by=None))
    return path


def _to_pdf(docx_path: str, directory: Optional[str] = None) -> str:
    """Word → PDF через LibreOffice (установлен в образе бэкенда)."""
    import shutil
    import subprocess
    out = directory or tempfile.mkdtemp()
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        raise HTTPException(503, "Конвертер в PDF недоступен на сервере (LibreOffice)")
    subprocess.run([exe, "--headless", "--convert-to", "pdf", "--outdir", out, docx_path], check=True, timeout=120,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "HOME": out})
    pdf = os.path.join(out, os.path.splitext(os.path.basename(docx_path))[0] + ".pdf")
    if not os.path.isfile(pdf):
        raise HTTPException(500, "Не удалось преобразовать КП в PDF")
    return pdf


def _kp_pdf(db: Session, deal: Deal, ver: DealVersion, docx_path: str) -> str:
    """PDF версии КП: собирается один раз (LibreOffice ~30 с) и хранится в «05 КП»; после «Сформировать КП» — заново."""
    meta = dict(ver.kp_meta or {})
    if meta.get("pdf_path") and meta.get("pdf_for") == ver.kp_path:
        local = os.path.join(tempfile.mkdtemp(), os.path.basename(meta["pdf_path"]))
        try:
            return adapters.storage().download(meta["pdf_path"], local)
        except Exception:
            pass
    pdf = _to_pdf(docx_path)
    try:
        stored = adapters.storage().upload(pdf, deal.storage_folder, "05_kp", os.path.basename(pdf))
        ver.kp_meta = {**meta, "pdf_path": stored.path, "pdf_for": ver.kp_path}
        db.commit()
    except Exception:
        pass
    return pdf


class ReissueIn(KpForm):
    preview_hash: str = Field(default="", max_length=64)


@router.get("/kp/reissues")
def reissue_history(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.kp_reissue import history
    deal = get_deal_or_404(db, deal_id, user)
    _kp_access(deal, user)
    return history(db, deal)


@router.post("/kp/reissue")
def reissue_kp(deal_id: str, body: ReissueIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from base64 import b64encode
    from pathlib import Path
    from ..services import kp_reissue as files
    from ..services.mirror_offers import require_chain_visa
    from ..models import KpDispatch

    deal = get_deal_or_404(db, deal_id, user)
    _kp_access(deal, user)
    if body.preview_hash:
        db.refresh(deal, with_for_update=True)
        _kp_access(deal, user)
    ver = db.get(DealVersion, deal.approved_version_id) if deal.approved_version_id else None
    if not ver or ver.deal_id != deal.id or deal.status not in (
        DealStatus.APPROVED, DealStatus.KP_SENT, DealStatus.CONTRACT, DealStatus.EXECUTION, DealStatus.CLOSED
    ):
        raise HTTPException(409, "Нужна утверждённая версия КП.")
    from ..services.accepted_kp import active as accepted_offer
    from ..models import KpRevision
    accepted = accepted_offer(deal)
    if accepted:
        rev = db.get(KpRevision, accepted["source_id"]) if accepted["revision"] else None
        if (rev or ver).id != accepted["source_id"] or (rev and (rev.deal_id != deal.id or rev.version_id != ver.id)):
            raise HTTPException(409, "Не найдена принятая клиентом редакция.")
    else:
        rev = _last_revision(db, deal, ver)
    target = rev or ver
    no = rev.no if rev else 0
    source = f"Расчёт v{ver.version_no} · " + (f"редакция №{no}" if rev else "исходное КП")
    if accepted:
        source += " · принято клиентом"
    active = not accepted and deal.status == DealStatus.APPROVED and not deal.archived_at and not (rev and rev.sent_at) and not db.scalar(
        select(KpDispatch.id).where(KpDispatch.deal_id == deal.id, KpDispatch.version_id == ver.id).limit(1))
    if active:
        require_chain_visa(db, deal)
    previous = files.history(db, deal)
    with tempfile.TemporaryDirectory() as directory:
        old, old_hash = files.original(target, directory)
        if accepted and old_hash != accepted["sha256"]:
            raise HTTPException(409, "Файл отличается от принятого клиентом КП.")
        capture = {}
        path = _build_kp_file(db, deal, ver, rev.changes if rev else None, no, capture, workdir=directory, people=body.people)
        prior = (target.client_offer or {}).get("variants", {})
        if {k:v["technical"] for k,v in prior.items() if v.get("technical")} != {k:v["technical"] for k,v in capture.items() if v.get("technical")}:
            raise HTTPException(409, "Техкарта изменилась. Вместо перевыпуска создайте новую редакцию КП.")
        baseline = (target.client_offer or {}).get("variants") or {}
        if baseline and (set(baseline) != set(capture) or any(
            old_row[key] != capture[k].get(key) for k, old_row in baseline.items()
            for key in ("net", "currency", "payment_text", "configuration", "delivery", "warranty", "service") if key in old_row
        )):
            raise HTTPException(409, "Цена или условия изменились. Для изменения условий нужна новая редакция КП.")
        if rev and rev.prices and any(k not in capture or abs(capture[k]["net"] - amount / capture[k]["rate"]) > 0.011
                                      for k, amount in rev.prices.items()):
            raise HTTPException(409, "Цена не совпадает с редакцией КП.")
        fingerprint = files.fingerprint(path, deal.id, user.id, ver.id, target.id, old_hash, active,
                                        previous[0]["id"] if previous else None)
        if body.preview_hash and fingerprint != body.preview_hash:
            raise HTTPException(409, "КП изменилось. Откройте предпросмотр заново.")
        pdf = _to_pdf(path, directory)
        if not body.preview_hash:
            from ..services.kp_generator import pdf_thumbnail
            thumb = pdf_thumbnail(pdf, 1550)
            return {"thumbnail": b64encode(Path(thumb).read_bytes()).decode("ascii") if thumb else "",
                    "preview_hash": fingerprint, "source": source, "active": bool(active), "verified": bool(baseline),
                    "pdf": b64encode(Path(pdf).read_bytes()).decode("ascii"),
                    "prices": [{"name": row["name"], "amount": row["net"], "currency": row["currency"]} for row in capture.values()]}
        group, saved = files.save_files(db, deal, user, source, old, path, pdf)
        if active:
            target.kp_path = saved["word"].path
            target.client_offer = {"sha256": saved["word"].sha256, "variants": capture}
            if rev:
                rev.pdf_path = saved["pdf"].path
            else:
                ver.kp_meta = {**(ver.kp_meta or {}), "pdf_path": saved["pdf"].path, "pdf_for": target.kp_path}
        audit(db, user.id, deal.id, "kp", ver.id, "kp_reissue", {"sha256": old_hash},
              {"group": group, "revision": no, "active": bool(active), "sha256": saved["word"].sha256})
        db.flush()
        result = files.history(db, deal)
        db.commit()
        return {"history": result, "active": bool(active)}


@router.post("/kp/build")
def kp_build(deal_id: str, body: Optional[KpForm] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Сформировать КП»: пересобрать файл по утверждённой версии (после правки подачи КП, изображений, реквизитов)."""
    from ..services import kp_dispatch as kd
    deal = kd.lock_send(db, deal_id, user)
    kd.check_pending(db, deal_id, "")
    _kp_access(deal, user)
    from ..services.mirror_offers import require_chain_visa
    require_chain_visa(db, deal)
    ver = _approved_version(db, deal)
    _kp_local(db, deal, ver, rebuild=True, people=body.people if body else None)
    audit(db, user.id, deal.id, "kp", ver.id, "kp_rebuilt")
    db.commit()
    return {"version_no": ver.version_no, "kp_path": ver.kp_path}


@router.get("/kp/file")
def kp_file(deal_id: str, format: str = "docx", original: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Выгрузить КП»: Word (docx) или PDF — актуальная редакция (если КП изменяли) или КП утверждённой версии."""
    from fastapi.responses import FileResponse
    deal = get_deal_or_404(db, deal_id, user)
    ver = _approved_version(db, deal)
    last = None if original else _last_revision(db, deal, ver)
    if last is not None:
        return _revision_file(db, deal, last, format)
    path = _kp_local(db, deal, ver)
    db.commit()
    name = f"{deal.number}_КП_v{ver.version_no}"
    if format == "pdf":
        return FileResponse(_kp_pdf(db, deal, ver, path), filename=name + ".pdf", media_type="application/pdf")
    return FileResponse(path, filename=name + ".docx",
                        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")


@router.get("/kp/recipients")
def kp_recipients(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Адресаты КП (D-188): контакты клиента из единого справочника с адресами — для явного выбора; ничего не отмечено."""
    from ..services import kp_dispatch as kd
    deal = get_deal_or_404(db, deal_id, user)
    cand = kd.candidates(db, deal)
    ver=db.get(DealVersion,deal.approved_version_id) if deal.approved_version_id else None
    latest=_last_revision(db,deal,ver) if ver else None
    target=latest or ver
    receipt={"no":latest.no if latest else 0,"hash":target.client_offer["sha256"]} if target and target.client_offer else None
    from ..models import KpSendPending
    pending = db.get(KpSendPending, deal.id)
    return {"requires_reconciliation": bool(pending), "can_reconcile": user.has(Role.CD, Role.GD),
            "candidate_file":receipt,"candidates": cand, "recipients": [{"name": c["name"], "position": c["position"], "email": e, "phone": c["phone"]} for c in cand for e in c["emails"]],
            "mail_configured": _mail_provider() != "console", "subject": f"Коммерческое предложение {deal.number}", "client_id": deal.client_id,
            "body": "Добрый день!\n\nНаправляем коммерческое предложение во вложении. Будем рады ответить на вопросы.\n\nС уважением,",
            "dispatches": kd.history(db, deal.id)}


class RecipientsIn(BaseModel):
    to: list[str] = []
    cc: list[str] = []


@router.post("/kp/recipients/preview")
def kp_recipients_preview(deal_id: str, body: RecipientsIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Проверка адресатов без отправки: кто, адрес, организация, роль, Кому / Копия."""
    from ..services import kp_dispatch as kd
    deal = get_deal_or_404(db, deal_id, user)
    items = kd.resolve(db, deal, body.to, body.cc)
    return {"client_name": deal.client.name if deal.client else "", "items": items}


class KpSendIn(BaseModel):
    to: list[str]
    cc: list[str] = []
    subject: str = ""
    body: str = ""
    sent_file_hash: Optional[str] = None
    format: str = Field(default="pdf", pattern="^(pdf|docx|both)$")
    dispatch_key: str = ""         # D-188: повтор с тем же ключом не отправляет письмо второй раз


@router.post("/kp/send")
def kp_send(deal_id: str, body: KpSendIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Отправить клиенту»: письмо из системы с КП во вложении выбранным получателям и отметка «КП отправлено»."""
    import html
    from ..adapters.mail import OutgoingMail
    from ..services.letterhead import branded
    from ..services import kp_dispatch as kd
    from .deals import mark_kp_sent
    deal = kd.lock_send(db, deal_id, user)
    _kp_access(deal, user)
    key = body.dispatch_key.strip()
    if not key or len(key) > 64:
        raise HTTPException(409, "Откройте отправку заново для получения ключа отправки")
    request_hash = kd.fingerprint(body)
    prev = kd.existing(db, key)
    if prev is not None:
        if prev.deal_id != deal.id or prev.sent_by != user.id or prev.method != "system" or prev.request_hash != request_hash:
            raise HTTPException(409, "Ключ использован другой отправкой")
        from ..models import KpDispatchRecipient
        sent = [r.email for r in db.scalars(select(KpDispatchRecipient).where(KpDispatchRecipient.dispatch_id == prev.id).order_by(KpDispatchRecipient.position)).all()]
        return {"status": deal.status.value, "sent_to": sent, "message_id": prev.message_id, "provider": _mail_provider(), "repeated": True}
    kd.check_pending(db, deal.id, key)
    from ..services.mirror_offers import require_chain_visa
    require_chain_visa(db, deal)
    ver = _approved_version(db, deal)
    if _mail_provider() == "console":
        raise HTTPException(409, "Почта не подключена — выгрузите КП и отправьте из своей почты, затем отметьте «КП отправлено вручную»")
    if deal.status != DealStatus.APPROVED:
        raise HTTPException(409, "КП уже отправлено — повторная отправка без смены статуса: выгрузите файл и отправьте вручную")
    items = kd.resolve(db, deal, body.to, body.cc)
    to = [i["email"] for i in items if i["kind"] == "to"]
    cc = [i["email"] for i in items if i["kind"] == "cc"]
    last = _last_revision(db, deal, ver)
    from hashlib import sha256
    from pathlib import Path
    from docx import Document
    target = last or ver
    digest = (target.client_offer or {}).get("sha256")
    if not target.kp_path or not digest or body.sent_file_hash != digest:
        raise HTTPException(409, "КП отсутствует или изменилось. Проверьте актуальный файл и откройте отправку заново.")
    docx = adapters.storage().download(target.kp_path, os.path.join(tempfile.mkdtemp(), os.path.basename(target.kp_path)))
    if sha256(Path(docx).read_bytes()).hexdigest() != digest:
        raise HTTPException(409, "Файл КП не совпадает с сохранённой версией. Отправка отменена.")
    if Document(docx).core_properties.identifier != "bh-kp-v2":
        action = "Нажмите «Перевыпустить на новом бланке»"
        raise HTTPException(409, f"КП на прежнем бланке. {action} и проверьте документ перед отправкой.")
    files = [] if body.format == "pdf" else [docx]
    if body.format != "docx":
        files.append(_to_pdf(docx))
    subject = body.subject or f"Коммерческое предложение {deal.number}"
    html_body = "".join(f"<p>{html.escape(par).replace(chr(10), '<br>')}</p>" for par in (body.body or "").split("\n\n"))
    mail = OutgoingMail(to=to, cc=cc, subject=subject, body_html=branded(db, html_body, deal.seller_entity_id),
                        attachments=files, sender=user.email or "", box="sales", actor=user.id, deal_id=deal.id, ref="kp")
    msg_id = kd.send_once(db, deal, user, ver, last, key, request_hash, digest, items, mail)
    mark_kp_sent(db, deal, user, to + cc, "система", subject=subject, body_text=f"{body.body}\n\nВложение: {', '.join(os.path.basename(f) for f in files)}")
    kd.record(db, deal, items, "system", user.id, subject=subject, message_id=msg_id, version_id=ver.id, revision_no=last.no if last else 0, key=key, request_hash=request_hash)
    audit(db, user.id, deal.id, "kp", ver.id, "kp_sent_from_system", after={"to": to, "cc": cc, "format": body.format, "message_id": msg_id})
    db.commit()
    return {"status": deal.status.value, "sent_to": to + cc, "message_id": msg_id, "provider": _mail_provider()}


class ReconcileSendIn(BaseModel):
    dispatch_key: str
    delivered: bool
    reason: str = Field(min_length=5, max_length=500)
    message_id: str = Field(default="", max_length=255)


@router.get("/kp/pending")
def pending_send(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(CD)):
    from ..models import KpSendPending
    get_deal_or_404(db, deal_id, user)
    p = db.get(KpSendPending, deal_id)
    return {"pending": serialize(p) if p else None}


@router.post("/kp/reconcile")
def reconcile_send(deal_id: str, body: ReconcileSendIn, db: Session = Depends(get_db), user: CurrentUser = Depends(CD)):
    """Ручная сверка неопределённого результата. Никогда не отправляет письмо."""
    from ..models import KpSendPending
    from ..services import kp_dispatch as kd
    from .deals import mark_kp_sent
    deal = kd.lock_send(db, deal_id, user)
    p = db.get(KpSendPending, deal_id, with_for_update=True)
    if not p or p.dispatch_key != body.dispatch_key:
        raise HTTPException(409, "Ожидающая отправка изменилась или уже сверена")
    if len(body.reason.strip()) < 5:
        raise HTTPException(422, "Опишите основание сверки")
    if body.delivered:
        if not body.message_id.strip():
            raise HTTPException(422, "Укажите идентификатор письма из почтовой системы")
        ver = _approved_version(db, deal)
        last = _last_revision(db, deal, ver)
        if (p.version_id != ver.id or p.revision_no != (last.no if last else 0)
                or ((last or ver).client_offer or {}).get("sha256") != p.file_hash):
            raise HTTPException(409, "Версия КП изменилась. Требуется разбор истории сделки.")
        if p.step_id:
            from ..models import NegotiationStep
            from .negotiation import confirm_step
            step = db.get(NegotiationStep, p.step_id)
            if not step or step.deal_id != deal.id or not last or step.kp_revision_id != last.id or step.sent_at:
                raise HTTPException(409, "Шаг торгов изменился. Проверьте историю отправки.")
            confirm_step(db, deal, user, step, last, p.recipients, "сверка")
        else:
            mark_kp_sent(db, deal, user, [i["email"] for i in p.recipients], "сверка", subject=p.subject)
        kd.record(db, deal, p.recipients, "system", p.actor_id, subject=p.subject, message_id=body.message_id.strip(),
                  version_id=p.version_id, revision_no=p.revision_no, key=p.dispatch_key, request_hash=p.request_hash)
    audit(db, user.id, deal.id, "kp", p.version_id, "kp_send_reconciled",
          after={"sent": body.delivered, "key": p.dispatch_key, "hash": p.file_hash, "actor": p.actor_id}, comment=body.reason)
    db.delete(p)
    db.commit()
    return {"status": deal.status.value}


def _mail_provider() -> str:
    from ..core.config import get_settings
    return get_settings().mail_provider


class ReportDateIn(BaseModel):
    report_date: Optional[date] = None   # пусто — сегодняшняя дата


@router.put("/report-date")
def set_report_date(deal_id: str, body: ReportDateIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Дата отчёта (расчёта): курсы ЦБ, прогноз и сроки считаются на эту дату. Меняют КД или ЗГД."""
    deal = get_deal_or_404(db, deal_id, user)
    if not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Дату отчёта меняют КД или ЗГД")
    before = deal.report_date
    deal.report_date = body.report_date
    audit(db, user.id, deal.id, "deal", deal.id, "report_date", {"report_date": str(before) if before else None},
          {"report_date": str(body.report_date) if body.report_date else None})
    db.commit()
    return {"report_date": deal.report_date.isoformat() if deal.report_date else None}


# ------------------------------------------------------------------ редакции КП (КД / ЗГД): скидки, надбавки, услуги, комплектация

def _last_revision(db: Session, deal: Deal, ver: DealVersion):
    from ..models import KpRevision
    return db.scalar(select(KpRevision).where(KpRevision.deal_id == deal.id, KpRevision.version_id == ver.id).order_by(KpRevision.no.desc()).limit(1))


def _revision_file(db: Session, deal: Deal, rev, format: str):
    from fastapi.responses import FileResponse
    name = f"{deal.number}_КП_ред{rev.no}"
    local = adapters.storage().download(rev.kp_path, os.path.join(tempfile.mkdtemp(), os.path.basename(rev.kp_path)))
    if format != "pdf":
        return FileResponse(local, filename=name + ".docx", media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    if rev.pdf_path:
        try:
            return FileResponse(adapters.storage().download(rev.pdf_path, os.path.join(tempfile.mkdtemp(), os.path.basename(rev.pdf_path))),
                                filename=name + ".pdf", media_type="application/pdf")
        except Exception:
            pass
    pdf = _to_pdf(local)
    try:
        rev.pdf_path = adapters.storage().upload(pdf, deal.storage_folder, "05_kp", os.path.basename(pdf)).path
        db.commit()
    except Exception:
        pass
    return FileResponse(pdf, filename=name + ".pdf", media_type="application/pdf")


def _cd_gd(user: CurrentUser) -> None:
    if not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Изменяют КП КД или ЗГД")


@router.get("/current-offer")
def current_offer(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Действующее предложение» (D-103): цена, которую клиент видит сейчас, и сверка мест её хранения. Только чтение."""
    from ..services import current_offer as co
    deal = get_deal_or_404(db, deal_id, user)
    if not user.can("price"):
        raise HTTPException(403, "Цена сделки для вашей роли закрыта")
    return co.build(db, deal)


@router.get("/kp/revisions")
def kp_revisions(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """История КП: исходное КП утверждённой версии и все редакции — дата, автор, цена, изменения, файлы."""
    from ..models import KpRevision, User
    deal = get_deal_or_404(db, deal_id, user)
    ver = db.get(DealVersion, deal.approved_version_id) if deal.approved_version_id else None
    if ver is None:
        return {"rows": [], "variants": [], "can_edit": False}
    users = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    kp_vars = [v for v in deal.variants if v.in_kp and v.price_rub is not None]
    snapshots = (ver.calc_result or {}).get("variants") or {}
    bases = {v.id: (snapshots.get(v.id) or {}).get("base") or {} for v in kp_vars}
    original = {v.id: float(bases[v.id].get("price_rub") if bases[v.id].get("price_rub") is not None else v.price_rub) for v in kp_vars}
    base_total = sum(original.values())
    base_margin = None
    if len(bases) == 1:
        base_margin = next(iter(bases.values())).get("margin_pct")
    elif base_total and all(b.get("profit_rub") is not None for b in bases.values()):
        base_margin = sum(b["profit_rub"] for b in bases.values()) / base_total * 100
    cur, rates = _kp_history_currency(db, deal, kp_vars)

    def money(prices: dict, total_rub: Optional[float], before_rub: Optional[float]) -> dict:
        """D-095: цены строки истории в валюте сделки — за 1 шт. и за всё количество; рубли — справочно."""
        lines = []
        for v in kp_vars:
            rub = prices.get(v.id)
            if rub is None:
                continue
            n, k = variant_units(deal, v), rates.get(v.id) or 0
            lines.append({"id": v.id, "name": v.name, "units": n, "total_rub": round(rub, 2), "unit_rub": round(rub / n, 2),
                          "total": round(rub / k, 2) if k else None, "unit": round(rub / n / k, 2) if k else None})
        k0 = rates.get(kp_vars[0].id) if kp_vars else None
        units = lines[0]["units"] if len(lines) == 1 else None
        return {"variants": lines, "units": units,
                "price": round(total_rub / k0, 2) if total_rub is not None and k0 else None,
                "price_before": round(before_rub / k0, 2) if before_rub is not None and k0 else None,
                "unit_price": round(total_rub / k0 / units, 2) if total_rub is not None and k0 and units else None,
                "unit_price_rub": round(total_rub / units, 2) if total_rub is not None and units else None}

    rows = [{"id": None, "no": 0, "at": ver.created_at.isoformat() if ver.created_at else None, "author": users.get(ver.created_by or "", ""),
             "description": f"КП по утверждённой версии расчёта {ver.version_no}", "price_rub": base_total, "price_before_rub": None,
             "margin_pct": base_margin, "has_file": bool(ver.kp_path),
             "changes": {}, "sent_at": None, **money(original, base_total, None)}]
    for r in db.scalars(select(KpRevision).where(KpRevision.deal_id == deal.id, KpRevision.version_id == ver.id).order_by(KpRevision.no)).all():
        prices = {vid: float(x) for vid, x in (r.prices or {}).items() if x is not None} or ({kp_vars[0].id: float(r.price_rub)} if len(kp_vars) == 1 and r.price_rub is not None else {})
        rows.append({"id": r.id, "no": r.no, "at": r.created_at.isoformat() if r.created_at else None, "author": users.get(r.created_by or "", ""),
                     "description": r.description, "price_rub": r.price_rub, "price_before_rub": r.price_before_rub, "margin_pct": r.margin_pct,
                     "has_file": bool(r.kp_path), "changes": r.changes, "sent_at": r.sent_at.isoformat() if r.sent_at else None,
                     **money(prices, r.price_rub, r.price_before_rub)})
    variants = [{"id": v.id, "name": v.name, "price_rub": v.price_rub, "service_flag": deal.service_flag, "service_in_kp": v.service_in_kp,
                 "configuration": "; ".join(o.get("name", "") for p in deal.positions if p.id in v.position_ids for o in (p.options or [])) or "базовая"}
                for v in deal.variants if v.in_kp and v.price_rub is not None]
    return {"rows": rows, "variants": variants, "currency": cur, "can_edit": user.has(Role.CD, Role.GD) and deal.status in (DealStatus.APPROVED, DealStatus.KP_SENT),
            "threshold_pct": _thr_for(db, sum(v["price_rub"] or 0 for v in variants) or None)}


def _kp_history_currency(db: Session, deal: Deal, kp_vars: list) -> tuple[str, dict]:
    """Валюта истории КП (D-095) — как в самом КП: валюта назначенной цены и её курс на момент назначения;
    иначе — валюта сделки по курсу ЦБ расчёта."""
    cur = deal_currency(deal)
    if cur == "RUB":
        return cur, {v.id: 1.0 for v in kp_vars}
    rates = {v.id: float(v.price_fx_rate) for v in kp_vars if (v.price_currency or "").upper() == cur and v.price_fx_rate}
    if len(rates) < len(kp_vars):
        try:
            r = (build_calc_input(db, deal).fx.rates or {}).get(cur)
        except Exception:
            r = None
        if r:
            rates.update({v.id: float(r) for v in kp_vars if v.id not in rates})
    return cur, rates


def _thr_for(db: Session, price_rub: Optional[float]) -> float:
    from ..calc.types import OverheadStep, Thresholds
    s = settings_service.get_all(db)
    return Thresholds(margin_threshold_pct=s["margin_threshold_pct"],
                      margin_scale=[OverheadStep(**o) for o in (s.get("margin_threshold_scale") or []) if o.get("pct") is not None]).margin_for(price_rub)


def _carry_negotiation(db: Session, deal: Deal, ver: DealVersion, changes: dict) -> dict:
    """Правка КП (услуги, комплектация) после шагов торгов сохраняет цену и условия последнего шага (D-074)."""
    prev = _last_revision(db, deal, ver)
    out = {k: dict(v or {}) for k, v in (changes or {}).items()}
    for vid, ch in ((prev.changes or {}) if prev else {}).items():
        cur = out.setdefault(vid, {})
        for k in ("base_rub", "client_payments", "delivery_term", "model_prices"):
            if k in ch and k not in cur:
                cur[k] = ch[k]
        if "base_rub" not in ch and ch.get("adjustments") and not cur.get("adjustments") and prev and prev.id in _negotiation_revs(db, deal):
            cur["adjustments"] = ch["adjustments"]
    return out


def _negotiation_revs(db: Session, deal: Deal) -> set[str]:
    from ..models import NegotiationStep
    return {r for r in db.scalars(select(NegotiationStep.kp_revision_id).where(NegotiationStep.deal_id == deal.id)).all() if r}


class KpRevisionIn(KpForm):
    changes: dict = {}          # {variant_id: {adjustments: [{kind, mode, value, label}], extras: [{name, price_rub}], configuration, service_in_kp}}
    description: str = ""


@router.post("/kp/revisions/preview")
def kp_revision_preview(deal_id: str, body: KpRevisionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    _cd_gd(user)
    ver = _approved_version(db, deal)
    changes = _carry_negotiation(db, deal, ver, body.changes)
    totals = revision_totals(deal, ver, changes)
    economics = _current_model_economics(db, deal, changes, totals)
    if economics:
        for k, t in totals.items():
            t["cost"] = economics[k][0]
            t["margin_pct"] = _revision_economics({k: t}, economics)[2]
    return {"variants": totals, "threshold_pct": _thr_for(db, sum((t.get("total") or 0) for t in totals.values()) or None)}


@router.post("/kp/revisions", status_code=201)
def kp_revision_create(deal_id: str, body: KpRevisionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Новая редакция КП: файл КП с изменениями (скидки, надбавки, услуги, комплектация), цена, маржа, описание изменений."""
    deal = get_deal_or_404(db, deal_id, user)
    _cd_gd(user)
    db.refresh(deal, with_for_update=True)
    if deal.status not in (DealStatus.APPROVED, DealStatus.KP_SENT):
        raise HTTPException(409, "КП изменяют после утверждения расчёта (до заключения контракта)")
    if not body.description.strip():
        raise HTTPException(422, "Опишите, что изменено в КП")
    ver = _approved_version(db, deal)
    if any("model_prices" in (c or {}) for c in body.changes.values()):
        raise HTTPException(422, "Построчные цены задаются через таблицу моделей")
    return _save_revision(deal, ver, _carry_negotiation(db, deal, ver, body.changes), body.description, db, user, people=body.people)


def _revision_economics(totals, economics):
    total = round(sum(t["total"] for t in totals.values()), 2)
    costs = [(economics or {}).get(k, (t["cost"], 0)) for k, t in totals.items()]
    if not costs or any(c is None for c, _ in costs):
        return total, None, None
    profit = round(total + sum((fx or 0) - c for c, fx in costs), 2)
    return total, profit, round(profit / total * 100, 2) if total else None


def _current_model_economics(db, deal, changes, totals):
    """При правке услуг оставляем экономику действующих построчных цен, включая курсовую разницу."""
    if not any(v.id in totals and (v.model_prices or (changes.get(v.id) or {}).get("model_prices")) for v in deal.variants):
        return None
    calculated = calc_deal(build_calc_input(db, deal)).variants
    return {k: (calculated[k]["base"].cost_total_rub, calculated[k]["base"].client_fx_diff_rub or 0) for k in totals}


def _save_revision(deal, ver, changes, description, db, user, economics=None, people=None):
    from ..services import kp_dispatch as kd
    kd.check_pending(db, deal.id, "")
    from ..models import KpRevision
    totals = revision_totals(deal, ver, changes)
    prev = _last_revision(db, deal, ver)
    before = prev.price_rub if prev else sum(float(v.price_rub or 0) for v in deal.variants if v.in_kp and v.price_rub is not None)
    no = (prev.no if prev else 0) + 1
    capture = {}
    path = _build_kp_file(db, deal, ver, changes, revision_no=no, capture=capture, people=people)
    ensure_folders(db, deal)
    stored = adapters.storage().upload(path, deal.storage_folder, "05_kp", os.path.basename(path))
    db.add(Attachment(deal_id=deal.id, folder="05_kp", entity="version", entity_id=ver.id, file_name=os.path.basename(path),
                      storage_path=stored.path, storage_url=stored.url, sha256=stored.sha256, size=stored.size, uploaded_by=user.id))
    total, _, margin = _revision_economics(totals, economics or _current_model_economics(db, deal, changes, totals))
    rev = KpRevision(deal_id=deal.id, version_id=ver.id, no=no, created_by=user.id, description=description.strip(), changes=changes,
                     client_offer={"sha256": stored.sha256, "variants": capture},
                     price_before_rub=before, price_rub=total, margin_pct=margin,
                     prices={k: t["total"] for k, t in totals.items()}, kp_path=stored.path)
    db.add(rev)
    audit(db, user.id, deal.id, "kp", ver.id, "kp_revision", {"price_rub": before}, {"no": no, "price_rub": total, "description": rev.description})
    db.commit()
    return {"id": rev.id, "no": no, "price_rub": total, "margin_pct": rev.margin_pct}


@router.get("/kp/revisions/{rev_id}/file")
def kp_revision_file(deal_id: str, rev_id: str, format: str = "docx", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..models import KpRevision
    deal = get_deal_or_404(db, deal_id, user)
    rev = db.get(KpRevision, rev_id)
    if rev is None or rev.deal_id != deal.id:
        raise HTTPException(404)
    return _revision_file(db, deal, rev, format)


# ------------------------------------------------------------------ цена производителя: «что если», обратный расчёт, запрос (D-091)
FP_EDIT_STATUSES = (DealStatus.CALC_READY, DealStatus.CD_APPROVAL, DealStatus.REWORK)


class FpChange(BaseModel):
    mode: str = "price"            # price — новая цена за 1 шт. в валюте завода; discount_pct — скидка от текущей
    value: float


class FpWhatIfIn(BaseModel):
    variant_id: str
    changes: dict[str, FpChange]   # position_id → изменение


def _fp_new_price(p: Position, ch: FpChange) -> float:
    if ch.mode == "discount_pct":
        if not -100 < ch.value < 100:
            raise HTTPException(422, "Скидка — от −100 до 100 %")
        return round(float(p.unit_price or 0) * (1 - ch.value / 100.0), 2)
    if ch.mode != "price" or ch.value <= 0:
        raise HTTPException(422, "Новая цена производителя должна быть больше нуля")
    return round(float(ch.value), 2)


def _base_summary(res, vid: str) -> dict:
    b = (res.variants.get(vid) or {}).get("base")
    if b is None:
        return {}
    return {"cost_total_rub": round(b.cost_total_rub, 2), "price_rub": b.price_rub, "margin_pct": b.margin_pct, "markup_pct": b.markup_pct,
            "profit_rub": b.profit_rub, "cash_gap_rub": round(b.cash_gap.amount_rub, 2), "cash_gap_days": b.cash_gap.days,
            "factory_price_rub": round((b.items_rub or {}).get("factory_price", 0.0), 2), "finance_rub": round((b.items_rub or {}).get("finance", 0.0), 2),
            "customs_rub": round(sum((b.items_rub or {}).get(k, 0.0) for k in ("customs_duty", "import_vat", "broker_util", "customs_fee", "util_fee")), 2)}


def _variant_poss(deal: Deal, v: Variant) -> list[Position]:
    return [p for p in deal.positions if not v.position_ids or p.id in v.position_ids]


@router.post("/factory-price/what-if")
def factory_price_what_if(deal_id: str, body: FpWhatIfIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Что будет с себестоимостью и маржой, если производитель даст скидку или новую цену (цена продажи — прежняя)."""
    deal = get_deal_or_404(db, deal_id, user)
    if not user.has(Role.CD, Role.GD, Role.FD):
        raise HTTPException(403)
    v = next((x for x in deal.variants if x.id == body.variant_id), None)
    if v is None:
        raise HTTPException(404, "Предложение не найдено")
    poss = {p.id: p for p in _variant_poss(deal, v)}
    inp = build_calc_input(db, deal)
    before = _base_summary(calc_deal(inp), v.id)
    new_prices = {}
    for pid, ch in body.changes.items():
        if pid not in poss:
            raise HTTPException(422, "Позиция не входит в предложение")
        new_prices[pid] = _fp_new_price(poss[pid], ch)
    for ip in inp.positions:
        if ip.id in new_prices:
            ip.unit_price = new_prices[ip.id]
    after = _base_summary(calc_deal(inp), v.id)
    return {"before": before, "after": after, "new_prices": new_prices,
            "positions": {pid: {"unit_price": poss[pid].unit_price, "currency": poss[pid].currency, "qty": poss[pid].qty} for pid in poss}}


class FpSolveIn(BaseModel):
    variant_id: str
    position_id: str
    target_margin_pct: float
    sale_price_unit: Optional[float] = None    # цена продажи без НДС за 1 шт. в валюте сделки; пусто — текущая
    sale_currency: Optional[str] = None


@router.post("/factory-price/solve")
def factory_price_solve(deal_id: str, body: FpSolveIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Какая цена производителя нужна, чтобы при заданной цене продажи получить заданную маржу (базовый сценарий)."""
    deal = get_deal_or_404(db, deal_id, user)
    if not user.has(Role.CD, Role.GD, Role.FD):
        raise HTTPException(403)
    v = next((x for x in deal.variants if x.id == body.variant_id), None)
    if v is None:
        raise HTTPException(404, "Предложение не найдено")
    pos = next((p for p in _variant_poss(deal, v) if p.id == body.position_id), None)
    if pos is None:
        raise HTTPException(422, "Позиция не входит в предложение")
    if not -50 < body.target_margin_pct < 90:
        raise HTTPException(422, "Маржа — от −50 до 90 %")
    inp = build_calc_input(db, deal)
    iv = next(x for x in inp.variants if x.id == v.id)
    if body.sale_price_unit:
        cur = (body.sale_currency or deal_currency(deal, v)).upper()
        rate = 1.0 if cur == "RUB" else (v.price_fx_rate if cur == (v.price_currency or "").upper() and v.price_fx_rate else (inp.fx.rates or {}).get(cur))
        if not rate:
            raise HTTPException(422, f"Нет курса для {cur}")
        iv.price_rub = round(body.sale_price_unit * rate * variant_units(deal, v), 2)
    if not iv.price_rub:
        raise HTTPException(422, "Сначала задайте цену продажи")
    ip = next(x for x in inp.positions if x.id == pos.id)

    def margin_at(price: float) -> float:
        ip.unit_price = price
        b = calc_deal(inp).variants[v.id]["base"]
        return b.margin_pct if b.margin_pct is not None else -1e9

    lo, hi = 0.0, max(float(pos.unit_price or 1) * 3, 1.0)
    if margin_at(lo) < body.target_margin_pct:
        raise HTTPException(422, "Даже при нулевой цене производителя маржа ниже заданной — снизьте маржу или поднимите цену продажи")
    while margin_at(hi) > body.target_margin_pct and hi < 1e12:
        hi *= 2
    for _ in range(40):
        mid = (lo + hi) / 2
        if margin_at(mid) > body.target_margin_pct:
            lo = mid
        else:
            hi = mid
    need = round(lo, 2)
    margin_at(need)
    after = _base_summary(calc_deal(inp), v.id)
    cur_price = float(pos.unit_price or 0)
    return {"unit_price": need, "currency": pos.currency, "current_unit_price": cur_price,
            "discount_pct": round((1 - need / cur_price) * 100, 2) if cur_price else None, "sale_price_rub": iv.price_rub, "after": after}


class FpRequestIn(BaseModel):
    position_id: str
    mode: str = "price"
    value: float
    comment: str = ""


@router.post("/factory-price/request", status_code=201)
def factory_price_request(deal_id: str, body: FpRequestIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Запрос производителю: скидка или новая цена — задача менеджеру сделки (связь с заводом), запись в ленте."""
    from ..models import Task
    from ..services.deal_service import notify_new_task
    deal = get_deal_or_404(db, deal_id, user)
    if not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Запрос производителю формирует КД или ЗГД")
    pos = next((p for p in deal.positions if p.id == body.position_id), None)
    if pos is None:
        raise HTTPException(404)
    want = _fp_new_price(pos, FpChange(mode=body.mode, value=body.value))
    what = (f"скидку {body.value:g} %" if body.mode == "discount_pct" else "новую цену") + f" — {want:,.2f} {pos.currency} за 1 шт. (сейчас {float(pos.unit_price or 0):,.2f})"
    title = f"Запросить у производителя {what.replace(',', ' ')}: {pos.machine_type or ''} {pos.designation or pos.model or ''}".strip()
    t = Task(deal_id=deal.id, role=Role.MANAGER.value, assignee_id=deal.manager_id, title=title[:500] + (f". {body.comment.strip()}" if body.comment.strip() else ""),
             block="factory_price_request", due=msk_today())
    db.add(t)
    db.flush()
    db.add(FeedEntry(deal_id=deal.id, kind="system", subject="Запрос производителю: скидка / новая цена", body=title + (f"\n{body.comment.strip()}" if body.comment.strip() else "")))
    audit(db, user.id, deal.id, "position", pos.id, "factory_price_request", after={"mode": body.mode, "value": body.value, "unit_price": want})
    notify_new_task(db, t)
    db.commit()
    return {"task_id": t.id, "unit_price": want}


class FpApplyIn(BaseModel):
    position_id: str
    unit_price: float
    comment: str = ""


@router.post("/factory-price/apply")
def factory_price_apply(deal_id: str, body: FpApplyIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Подтверждённая цена производителя — в расчёт (КД / ЗГД до утверждения); прежняя цена — в истории цен завода."""
    deal = get_deal_or_404(db, deal_id, user)
    if not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Цену производителя в расчёте меняют КД или ЗГД")
    if deal.status not in FP_EDIT_STATUSES:
        raise HTTPException(409, "Цену производителя меняют до утверждения; после — через «Вернуть на доработку»")
    pos = next((p for p in deal.positions if p.id == body.position_id), None)
    if pos is None:
        raise HTTPException(404)
    if body.unit_price <= 0:
        raise HTTPException(422, "Цена должна быть больше нуля")
    if not body.comment.strip():
        raise HTTPException(422, "Укажите основание: ответ производителя, письмо, договорённость")
    before = float(pos.unit_price or 0)
    pos.unit_price = round(body.unit_price, 2)
    if pos.factory_id:
        db.add(FactoryPriceHistory(factory_id=pos.factory_id, model=pos.model or pos.designation or "", machine_type=(pos.machine_type or "").strip(), unit_price=pos.unit_price, currency=pos.currency or "CNY",
                                   on=msk_today(), deal_id=deal.id, source="offer"))
    db.add(FeedEntry(deal_id=deal.id, kind="system", subject="Цена производителя изменена в расчёте",
                     body=f"{pos.machine_type or ''} {pos.designation or ''}: {before:,.2f} → {pos.unit_price:,.2f} {pos.currency} за 1 шт. {body.comment.strip()}".replace(",", " ")))
    audit(db, user.id, deal.id, "position", pos.id, "factory_price_applied", {"unit_price": before}, {"unit_price": pos.unit_price}, body.comment.strip())
    db.commit()
    return {"unit_price": pos.unit_price, "before": before}
