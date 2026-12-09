"""Подлинником для передачи служат клиентские данные, переданные в генератор КП."""
import os
from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy import select
from ..models import DealVersion, KpRevision, KpDispatch


def enabled(deal_id):
    setting=os.getenv("ACCEPTED_KP_PILOT", "")
    return setting.lower() in {"1", "true"} or deal_id in {x.strip() for x in setting.split(",") if x.strip()}


def money(n):
    return float(Decimal(str(n)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def snapshot(kv, cur, items, params, options, payments):
    net = money(kv.total_rub)
    tax = money(Decimal(str(net))*Decimal(str(kv.vat_pct))/100)
    return dict(name=kv.name, currency=cur, net=net, vat=tax, gross=money(net+tax), vat_rate=kv.vat_pct,
                base=money(kv.base_total_rub if kv.base_total_rub is not None else net),
                model_lines=kv.model_lines, extras=kv.extra_lines, adjustments=kv.adjustments,
                configuration=kv.configuration, delivery=kv.delivery_term_text, warranty=kv.warranty,
                service=kv.service_line, payment_text=kv.payment_terms, payments=payments,
                items=items, params=params, options=options)


def sources(db, deal):
    ver=db.get(DealVersion, deal.approved_version_id) if deal.approved_version_id else None
    if not ver or ver.deal_id != deal.id:
        return []
    dispatched=set(db.scalars(select(KpDispatch.revision_no).where(KpDispatch.deal_id==deal.id,KpDispatch.version_id==ver.id)))
    out=[(ver.id,0,ver.client_offer)] if 0 in dispatched else []
    out.extend((r.id,r.no,r.client_offer) for r in db.scalars(select(KpRevision).where(
        KpRevision.deal_id==deal.id,KpRevision.version_id==ver.id).order_by(KpRevision.no)) if r.no in dispatched)
    return [(key,no,p) for key,no,p in out if p and p.get("sha256")]


def active(deal):
    a=getattr(deal,"accepted_kp",None) or {}
    return a if a and a["version_id"]==deal.approved_version_id and (deal.negotiation_info or {}).get("rebased_version_id")!=a["version_id"] else {}
