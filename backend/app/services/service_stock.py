"""D-273: склад и финансы сервиса (правила согласованы владельцем 04.12).

1. Резерв. Клиент согласовал смету → запчасти из её строк резервируются на складе под наряд (склады с наибольшим свободным
   остатком). Не хватает → уведомление руководителю сервиса и закупкам. Новая согласованная версия сметы пересчитывает резерв,
   отмена наряда снимает его.
2. Списание. Закрытие наряда списывает запчасти: по умолчанию — количество из согласованной сметы, руководитель сервиса может
   указать фактически использованное (`work_orders.parts_used`). Движение склада вида `service` с номером наряда, выгрузка в 1С — как
   у отгрузки (onec_status pending).
3. Выручка. Закрытый наряд за счёт клиента по договору → ожидаемое поступление в «Финансах» (источник `service_order`):
   сумма согласованной сметы с НДС, срок — отсрочка из условий оплаты договора, иначе настройка «Сервис: срок оплаты, дней».
   Гарантия и «за счёт компании» выручку не создают.
4. Себестоимость наряда — запчасти по закупочной цене + часы (факт, иначе норматив) × ставка ФОТ из настроек.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.clock import today as msk_today
from ..models import (Part, PartStock, PartStockMove, ServiceEstimate, ServiceEstimateLine, ServicePartReservation, WorkOrder, WorkOrderWork)


def approved_estimate(db: Session, wo: WorkOrder) -> Optional[ServiceEstimate]:
    return db.scalar(select(ServiceEstimate).where(ServiceEstimate.work_order_id == wo.id, ServiceEstimate.status == "approved")
                     .order_by(ServiceEstimate.version.desc()).limit(1))


def _part_lines(db: Session, est: Optional[ServiceEstimate]) -> list[ServiceEstimateLine]:
    if est is None:
        return []
    return [ln for ln in db.scalars(select(ServiceEstimateLine).where(ServiceEstimateLine.estimate_id == est.id)
                                    .order_by(ServiceEstimateLine.position)).all() if ln.kind == "part" and ln.part_id and (ln.qty or 0) > 0]


def open_reservations(db: Session, wo: WorkOrder) -> list[ServicePartReservation]:
    return db.scalars(select(ServicePartReservation).where(ServicePartReservation.work_order_id == wo.id, ServicePartReservation.released_at.is_(None))).all()


def release(db: Session, wo: WorkOrder) -> None:
    from .parts_kp import recompute_reserved
    rows = open_reservations(db, wo)
    now = datetime.now(timezone.utc)
    for r in rows:
        r.released_at = now
    db.flush()
    recompute_reserved(db, [r.part_id for r in rows])


def reserve(db: Session, wo: WorkOrder, est: ServiceEstimate) -> list[dict]:
    """Резерв под согласованную смету (прежний резерв наряда снимается). Возвращает нехватку: [{part_id, title, need, got}]."""
    from .parts_kp import recompute_reserved
    release(db, wo)
    short = []
    for ln in _part_lines(db, est):
        need, got = float(ln.qty), 0.0
        stocks = sorted(db.scalars(select(PartStock).where(PartStock.part_id == ln.part_id)).all(),
                        key=lambda s: (s.qty or 0) - (s.reserved or 0), reverse=True)
        for s in stocks:
            free = float(s.qty or 0) - float(s.reserved or 0)
            take = min(free, need - got)
            if take <= 0:
                continue
            db.add(ServicePartReservation(part_id=ln.part_id, warehouse_id=s.warehouse_id, work_order_id=wo.id, estimate_line_id=ln.id, qty=round(take, 4)))
            s.reserved = round(float(s.reserved or 0) + take, 4)
            got += take
            if got >= need:
                break
        if got < need:
            short.append({"part_id": ln.part_id, "title": ln.title, "article": ln.article, "need": need, "got": round(got, 4)})
    db.flush()
    recompute_reserved(db, [ln.part_id for ln in _part_lines(db, est)])
    if short:
        _notify_short(db, wo, short)
    return short


def _notify_short(db: Session, wo: WorkOrder, short: list[dict]) -> None:
    from ..core.roles import Role
    from ..models import User
    from .deal_service import notify
    text = f"Наряд {wo.number}: не хватает на складе — " + "; ".join(
        f"{x['article'] + ' ' if x['article'] else ''}{x['title']}: нужно {x['need']:g}, есть {x['got']:g}" for x in short)
    for u in db.scalars(select(User).where(User.is_active.is_(True))).all():
        if {Role.SERVICE_HEAD, Role.PURCHASING} & set(u.roles or []):
            notify(db, None, u.id, "service", None, (text + " — закажите")[:900], link=f"/service?o={wo.id}")


def plan(db: Session, wo: WorkOrder) -> list[dict]:
    """Запчасти наряда: по согласованной смете — сколько нужно, зарезервировано, к списанию (факт или из сметы), списано."""
    if wo.status == "closed" and wo.cost_snapshot:
        return wo.cost_snapshot["items"]
    est = approved_estimate(db, wo)
    used = wo.parts_used or {}
    res = {}
    for r in open_reservations(db, wo):
        res[r.estimate_line_id] = res.get(r.estimate_line_id, 0.0) + float(r.qty)
    written = {}
    for m in db.scalars(select(PartStockMove).where(PartStockMove.kind == "service", PartStockMove.doc_number == wo.number)).all():
        written[m.part_id] = written.get(m.part_id, 0.0) - float(m.qty)
    out = []
    for ln in _part_lines(db, est):
        p = db.get(Part, ln.part_id)
        use = float(used.get(ln.id, ln.qty))
        # Старые движения привязаны к артикулу, а не строке. Не повторять весь расход в каждой строке.
        qty = min(max(use, 0), max(written.get(ln.part_id, 0), 0))
        written[ln.part_id] = round(written.get(ln.part_id, 0) - qty, 4)
        out.append({"line_id": ln.id, "part_id": ln.part_id, "article": ln.article or (p.article if p else ""), "title": ln.title, "unit": ln.unit,
                    "need": float(ln.qty), "reserved": round(res.get(ln.id, 0.0), 4),
                    "use": use, "written_off": round(qty, 4),
                    "purchase_price": p.purchase_price if p else None, "purchase_currency": (p.purchase_currency if p else "") or "RUB"})
    return out


def write_off(db: Session, wo: WorkOrder, user_id: Optional[str]) -> list[dict]:
    """Закрытие наряда: списание использованных запчастей (сначала с зарезервированных складов), резерв снимается."""
    from .parts_kp import recompute_reserved
    from .parts_stock import add_stock
    if db.scalar(select(PartStockMove.id).where(PartStockMove.kind == "service", PartStockMove.doc_number == wo.number).limit(1)):
        return []   # уже списано (повторное закрытие после возврата в работу не списывает второй раз)
    done = []
    rows = open_reservations(db, wo)
    for x in plan(db, wo):
        left = float(x["use"])
        if left <= 0:
            continue
        sources = [(r.warehouse_id, float(r.qty)) for r in rows if r.estimate_line_id == x["line_id"]]
        others = sorted(db.scalars(select(PartStock).where(PartStock.part_id == x["part_id"])).all(),
                        key=lambda s: (s.qty or 0) - (s.reserved or 0), reverse=True)
        sources += [(s.warehouse_id, max(float(s.qty or 0) - float(s.reserved or 0), 0.0)) for s in others]
        for wh, avail in sources:
            take = min(avail, left)
            if take <= 0:
                continue
            add_stock(db, part_id=x["part_id"], warehouse_id=wh, qty=-round(take, 4), kind="service", doc_number=wo.number, user_id=user_id)
            done.append({"part_id": x["part_id"], "line_id": x["line_id"], "warehouse_id": wh, "qty": round(take, 4)})
            left -= take
            if left <= 0:
                break
    now = datetime.now(timezone.utc)
    for r in rows:
        r.released_at = now
    db.flush()
    recompute_reserved(db, [r.part_id for r in rows] + [d["part_id"] for d in done])
    return done


def labor_rate(db: Session) -> Optional[float]:
    from . import settings_service
    try:
        v = settings_service.get(db, "service_labor_cost_rate")
    except Exception:
        return None
    return float(v) if v not in (None, "", 0) else None


def cost(db: Session, wo: WorkOrder) -> dict:
    """Себестоимость наряда: запчасти по закупочной цене (по валютам) + часы × ставка ФОТ (RUB)."""
    if wo.status == "closed" and wo.cost_snapshot:
        return wo.cost_snapshot["cost"]
    return _cost(db, wo, plan(db, wo))


def _cost(db: Session, wo: WorkOrder, items: list[dict]) -> dict:
    parts: dict[str, float] = {}
    missing_price = []
    closed = wo.status == "closed"
    for x in items:
        q = x["written_off"] if closed else (x["written_off"] or x["use"])   # закрыт — только фактически списанное
        if not q:
            continue
        if x["purchase_price"] is None:
            missing_price.append(x["title"])
            continue
        parts[x["purchase_currency"]] = round(parts.get(x["purchase_currency"], 0.0) + q * float(x["purchase_price"]), 2)
    hours = 0.0
    for w in db.scalars(select(WorkOrderWork).where(WorkOrderWork.work_order_id == wo.id)).all():
        h = w.actual_hours if w.actual_hours is not None else w.norm_hours
        hours += float(h or 0)
    rate = labor_rate(db)
    return {"basis": "legacy" if closed else "estimate", "parts": parts, "parts_missing_price": missing_price, "hours": round(hours, 2), "labor_rate": rate,
            "labor": round(hours * rate, 2) if rate is not None else None}


# ─────────────── выручка в «Финансах» ───────────────

def _due(db: Session, wo: WorkOrder, act_on: date) -> tuple[Optional[date], str]:
    from ..models import Contract
    from . import settings_service
    c = db.get(Contract, wo.contract_id) if wo.contract_id else None
    for t in (c.payment_terms or []) if c else []:
        d = t.get("offset_days")
        if d not in (None, ""):
            try:
                return act_on + timedelta(days=int(d)), f"по договору: {int(d)} дн. после акта"
            except (TypeError, ValueError):
                pass
    try:
        days = int(settings_service.get(db, "service_payment_days") or 10)
    except Exception:
        days = 10
    return act_on + timedelta(days=days), f"срок оплаты в договоре не указан — по настройке {days} дн. после акта"


def sync_revenue(db: Session, wo: WorkOrder, user_id: Optional[str] = None):
    """Закрытый наряд за счёт клиента по договору → ожидаемое поступление (одна строка на наряд)."""
    from ..models import Client, Contract
    from .finance.obligations import LineSpec, project_lines
    est = approved_estimate(db, wo)
    c = db.get(Contract, wo.contract_id) if wo.contract_id else None
    cl = db.get(Client, wo.client_id)
    specs = []
    if wo.billing == "client" and c is not None and est is not None and est.total is not None:
        act_on = (wo.closed_at or datetime.now(timezone.utc)).date()
        due, due_text = _due(db, wo, act_on)
        active = wo.status == "closed"
        fields = {"deal_id": None, "contract_id": c.id, "legal_entity_id": c.own_entity_id, "counterparty_kind": "client", "counterparty_id": wo.client_id,
                  "counterparty_name_snapshot": ((cl.name if cl else "") or c.cp_name or "")[:255], "direction": "in", "nature": "contractual",
                  "title": f"Сервис: наряд {wo.number}"[:255], "event_code": "service_act", "source_line_no": 1, "legal_due_on": due,
                  "legal_due_text": due_text, "event_on": act_on, "event_is_fact": True, "forecast_on": due}
        amount = Decimal(str(est.total))
        rev = hashlib.sha256(json.dumps({"a": str(amount), "c": est.currency, "d": str(due), "act": active}, sort_keys=True).encode()).hexdigest()
        specs.append(LineSpec(key="act", revision=rev, amount=amount, currency=est.currency, fields=fields,
                              basis={"work_order": wo.number, "estimate_version": est.version, "contract_number": c.number},
                              active=active, reason="" if active else "наряд не закрыт"))
    return project_lines(db, "service_order", wo.id, specs, user_id, None, "наряд больше не за счёт клиента или без договора")


def on_status(db: Session, wo: WorkOrder, kind: str, user_id: Optional[str]) -> None:
    """Вызывается при смене статуса наряда (событие применено)."""
    if kind == "cancel":
        release(db, wo)
        sync_revenue(db, wo, user_id)
    elif kind == "close":
        if not wo.cost_snapshot:
            from ..core.clock import msk_date
            from .finance.plan import _rate
            items = plan(db, wo)
            actual = {}
            for move in write_off(db, wo, user_id):
                key = move["line_id"]
                actual[key] = round(actual.get(key, 0) + move["qty"], 4)
            for x in items:
                x.update(written_off=actual.get(x["line_id"], 0), reserved=0)
            c = _cost(db, wo, items)
            rates = {cur: _rate(db, cur, msk_date(wo.closed_at)) for cur in c["parts"]}
            complete = c["labor"] is not None and not c["parts_missing_price"] and all(r is not None for r in rates.values())
            total = (Decimal(str(c["labor"])) + sum((Decimal(str(amount)) * rates[cur]).quantize(Decimal("0.01"))
                     for cur, amount in c["parts"].items())) if complete else None
            c.update(basis="snapshot", rub_total=str(total) if complete else None, rates={k: str(v) if v is not None else None for k, v in rates.items()})
            wo.cost_snapshot = {"items": items, "cost": c}
        sync_revenue(db, wo, user_id)
        _sync_deal_labour(db, wo, user_id)
    elif kind == "reopen":
        sync_revenue(db, wo, user_id)
        _sync_deal_labour(db, wo, user_id)


def _sync_deal_labour(db: Session, wo: WorkOrder, user_id: Optional[str]) -> None:
    """D-314: закрытый наряд по машине сделки заменяет прогноз работ инженеров за месяц ТО (режим «за закрытые часы»)."""
    from ..models import ClientMachine, Deal
    m = db.get(ClientMachine, wo.machine_id) if wo.machine_id else None
    deal = db.get(Deal, m.deal_id) if m is not None and m.deal_id else None
    if deal is not None and deal.approved_version_id:
        from .finance.sources import sync_calculation
        sync_calculation(db, deal, user_id)
