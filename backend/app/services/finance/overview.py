"""Обзор раздела «Финансы» (базовый объём этапа 2–3): доступно по валютам, ближайшие и просроченные платежи, неразнесённое, сверка.
Все показатели — из тех же сервисов, что и реестры (без копий формул)."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import FinanceAccount
from . import accounts as acc
from .money import ZERO, s
from .obligations import ObligationFilter, query


def build(db: Session, vis, as_of: date, horizon_days: int = 30) -> dict:
    # остатки по валютам: неизвестный остаток любого счёта делает итог валюты неполным, а не нулевым
    available: dict[str, dict] = {}
    stale = []
    for a in db.scalars(select(FinanceAccount).where(FinanceAccount.status == "active")).all():
        if not vis.account(a):   # D-246: остатки только по счетам своей области
            continue
        b = acc.balance(db, a)
        cur = available.setdefault(a.currency, {"currency": a.currency, "value": ZERO, "accounts": 0, "unknown": 0})
        cur["accounts"] += 1
        if b["value"] is None:
            cur["unknown"] += 1
            stale.append({"id": a.id, "title": a.title, "currency": a.currency})
        else:
            cur["value"] += b["value"]
    avail = [{"currency": c, "value": s(v["value"]) if v["unknown"] < v["accounts"] else None, "accounts": v["accounts"], "unknown": v["unknown"],
              "status": "confirmed" if v["unknown"] == 0 else ("unknown" if v["unknown"] == v["accounts"] else "partial")} for c, v in sorted(available.items())]

    reg = query(db, vis, ObligationFilter(as_of=as_of, status="open", limit=10_000))
    soon, overdue = defaultdict(lambda: {"in": ZERO, "out": ZERO}), defaultdict(lambda: {"in": ZERO, "out": ZERO})
    upcoming, late, no_date = [], [], 0
    horizon = as_of + timedelta(days=horizon_days)
    for r in reg["items"]:
        rem = Decimal(r["remaining"])
        on = r["legal_due_on"] or r["forecast_on"]
        if r["status"] == "overdue":
            overdue[r["currency"]][r["direction"]] += rem
            late.append(r)
        elif r["status"] == "no_date":
            no_date += 1
        elif on and as_of.isoformat() <= on <= horizon.isoformat():
            soon[r["currency"]][r["direction"]] += rem
            upcoming.append(r)
    from . import reconciliation
    review = reconciliation.build(db, vis.user, vis, as_of)
    queues = review["queues"]
    counts = {q["code"]: q["count"] for q in queues}
    conflicts, needs_rec, provisional = (counts[k] for k in ("source_conflict", "manual_marks", "provisional"))
    unalloc = {}
    for row in review["items"]:
        if row["queue"] == "unallocated":
            u = unalloc.setdefault(row["currency"], {"currency": row["currency"], "count": 0, "amount": ZERO})
            u["count"] += 1
            u["amount"] += Decimal(row["amount"])
    return {
        "as_of": as_of.isoformat(), "horizon_days": horizon_days,
        "available": avail, "stale_accounts": stale, "bank": review["bank"],
        "upcoming": {"by_currency": {c: {k: s(v) for k, v in t.items()} for c, t in sorted(soon.items())}, "items": upcoming[:10], "count": len(upcoming)},
        "overdue": {"by_currency": {c: {k: s(v) for k, v in t.items()} for c, t in sorted(overdue.items())}, "items": late[:10], "count": len(late)},
        "no_date_count": no_date,
        "unallocated": [{**u, "amount": s(u["amount"])} for _, u in sorted(unalloc.items())],
        "reconciliation": {"total": sum(q["count"] for q in queues), "queues": queues,
                           "transactions_needs_reconciliation": needs_rec, "obligation_conflicts": conflicts, "provisional_allocations": provisional},
        "data_quality": {"unknown_balance": bool(stale), "conflicts": conflicts > 0, "unallocated": bool(unalloc)},
    }
