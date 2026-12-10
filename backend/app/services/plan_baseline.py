"""D-321 (этап 6б): снимок плана на подписании контракта.

Снимок делается один раз — при начале исполнения (контракт подписан) — из утверждённой версии расчёта и этапов исполнения.
Он не меняется: прогноз живёт в этапах (planned_on / refined_on) и в экономике сделки, а снимок — точка отсчёта для план/факта (6в).
После допсоглашения ЗГД может снять новый снимок с причиной; прежние остаются в истории.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Deal, DealPlanBaseline, DealVersion, ExecutionStage

DATE_CODES = ("production", "readiness", "factory_acceptance", "shipment", "border", "declaration", "delivery", "commissioning")
PAY_KINDS = ("payment_in", "payment_out")


def _r(v) -> Optional[float]:
    return None if v is None else round(float(v), 2)


def _iso(d) -> Optional[str]:
    return d.isoformat() if isinstance(d, date) else (str(d)[:10] if d else None)


def latest(db: Session, deal_id: str) -> Optional[DealPlanBaseline]:
    return db.scalars(select(DealPlanBaseline).where(DealPlanBaseline.deal_id == deal_id).order_by(DealPlanBaseline.seq.desc())).first()


def build_data(db: Session, deal: Deal) -> tuple[dict[str, Any], Optional[str], Optional[str]]:
    """Содержимое снимка: итог по варианту, позиции, даты этапов, график платежей."""
    from .execution_service import STAGE_DEFS, won_variant
    ver = db.get(DealVersion, deal.approved_version_id) if deal.approved_version_id else None
    v = won_variant(deal)
    res = ((ver.calc_result or {}).get("variants", {}).get(v.id) if (ver and v) else None) or {}
    base = res.get("base") or {}
    pos_by_id = {p.id: p for p in deal.positions}
    positions = []
    for pc in base.get("positions") or []:
        p = pos_by_id.get(pc.get("position_id"))
        price, cost = pc.get("price_rub"), pc.get("total_rub")
        profit = None if price is None or cost is None else price - cost
        positions.append({
            "position_id": pc.get("position_id"), "name": (p.designation if p else "") or (p.model if p else ""), "qty": p.qty if p else None,
            "batch_id": p.batch_id if p else None, "price_rub": _r(price), "cost_rub": _r(cost), "profit_rub": _r(profit),
            "margin_pct": None if not price or profit is None else round(profit / price * 100, 2),
            "items_rub": {k: _r(x) for k, x in (pc.get("items_rub") or {}).items()},
            "events": {k: _iso(x) for k, x in (pc.get("events") or {}).items()}})
    stages = db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id).order_by(ExecutionStage.sort)).all()
    st_rows, pays = [], []
    for s in stages:
        kind = STAGE_DEFS.get(s.code, {}).get("kind", "date")
        row = {"stage_id": s.id, "code": s.code, "title": s.title, "kind": kind, "position_id": s.position_id, "batch_id": s.batch_id,
               "on": _iso(s.baseline_on or s.planned_on), "amount": _r(s.amount), "currency": s.currency, "amount_rub_net": _r(s.amount_rub_net),
               "responsible_roles": list(s.responsible_roles or [])}
        (pays if kind in PAY_KINDS else st_rows).append(row)
    batches = [{"batch_id": b.id, "name": b.name} for b in deal.batches]
    totals = {"revenue_rub": _r(base.get("price_rub")), "cost_rub": _r(base.get("cost_total_rub")), "profit_rub": _r(base.get("profit_rub")),
              "margin_pct": None if base.get("margin_pct") is None else round(float(base["margin_pct"]), 2),
              "items_rub": {k: _r(x) for k, x in (base.get("items_rub") or {}).items()}}
    data = {"version_no": ver.version_no if ver else None, "variant_name": v.name if v else "", "contract_number": deal.contract_number or "",
            "contract_signed_at": _iso(deal.contract_signed_at), "totals": totals, "positions": positions, "batches": batches,
            "stages": st_rows, "payments": pays}
    return data, (ver.id if ver else None), (v.id if v else None)


def freeze(db: Session, deal: Deal, user_id: Optional[str], reason: str = "contract", note: str = "", backfilled: bool = False,
           force: bool = False) -> DealPlanBaseline:
    """Снимает снимок. Повторно (без force) не снимает: возвращает существующий — снимок неизменяемый."""
    cur = latest(db, deal.id)
    if cur is not None and not force:
        return cur
    data, ver_id, var_id = build_data(db, deal)
    seq = (db.scalar(select(func.max(DealPlanBaseline.seq)).where(DealPlanBaseline.deal_id == deal.id)) or 0) + 1
    b = DealPlanBaseline(deal_id=deal.id, seq=seq, deal_version_id=ver_id, variant_id=var_id, reason=reason, note=note,
                         backfilled=backfilled, data=data, created_by=user_id)
    db.add(b)
    db.flush()
    return b


def serialize(b: DealPlanBaseline, names: Optional[dict] = None) -> dict[str, Any]:
    return {"id": b.id, "seq": b.seq, "reason": b.reason, "note": b.note, "backfilled": b.backfilled, "deal_version_id": b.deal_version_id,
            "variant_id": b.variant_id, "created_at": b.created_at.isoformat() if b.created_at else None,
            "created_by": (names or {}).get(b.created_by, "") if b.created_by else "", **(b.data or {})}
