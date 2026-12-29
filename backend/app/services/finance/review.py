"""Бухгалтер подтверждает только предложенные статьи. Разнесений, проводок и правил пакет не создаёт."""
from collections import defaultdict
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from ...models import AuditLog, FinanceTransaction, FinanceTxCategory, FinTxBudget
from ..deal_service import audit
from . import categories
from .access import Visibility
from .transactions import allocated
from .planfact import tx_date
from .money import s


def conflict():
    raise HTTPException(409, "Состав или состояние операций изменилось. Обновите сверку. Пакет не изменён.")


def locked(db, user, ids):
    vis = Visibility(db, user)
    txs = db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_(ids))
                     .order_by(FinanceTransaction.id).with_for_update()).all()
    if len(txs) != len(ids) or not all(vis.transaction(t) for t in txs):
        raise HTTPException(404, "Операция недоступна")
    used = allocated(db, ids)
    if any(t.status != "posted" or t.reversed_by_id or t.withdrawn_at or t.origin_type in ("fx", "reversal")
           or used[t.id] for t in txs):
        conflict()
    return txs


def versions(db, ids):
    db.flush()
    return {r.transaction_id: [model.__tablename__, getattr(r, "code", None) or r.item_code,
                                r.assigned_by, r.assigned_at.isoformat()]
            for model in (FinanceTxCategory, FinTxBudget)
            for r in db.scalars(select(model).where(model.transaction_id.in_(ids)).with_for_update()).all()}


def apply(db, user, rows):
    ids = [r.id for r in rows]
    txs = locked(db, user, ids)
    if versions(db, ids):
        conflict()
    rs, codes = categories.classify(db, txs, explain=True)
    grouped = defaultdict(list)
    for t, row in zip(txs, sorted(rows, key=lambda r: r.id)):
        if (t.id in rs.legs or codes[t.id] != (row.code, "auto") or row.code == "none"
                or t.account_id != row.account_id
                or (s(t.amount), t.currency, t.direction, tx_date(t).isoformat(), t.counterparty_name or "", t.purpose or "")
                != (row.amount, row.currency, row.direction, row.on, row.party, row.purpose)
                or rs.catalog[row.code]["budget"] != row.budget
                or rs.reasons.get(t.id) != {"confidence": row.confidence, "reason": row.reason}):
            conflict()
        grouped[row.code].append(t)
    for code, group in grouped.items():
        categories.assign(db, user, group, code, False)
    key = str(uuid4())
    audit(db, user.id, None, "finance_review", key, "apply", after=versions(db, ids))
    return {"batch": key, "count": len(ids)}


def undo(db, user, key):
    entry = db.scalar(select(AuditLog).where(AuditLog.entity == "finance_review", AuditLog.entity_id == key,
                      AuditLog.user_id == user.id, AuditLog.action == "apply").with_for_update())
    if not entry:
        raise HTTPException(404, "Пакет не найден")
    if db.scalar(select(AuditLog.id).where(AuditLog.entity == "finance_review", AuditLog.entity_id == key, AuditLog.action == "undo")):
        conflict()
    ids = list(entry.after)
    txs = locked(db, user, ids)
    if versions(db, ids) != entry.after:
        conflict()
    categories.assign(db, user, txs, "", False)
    audit(db, user.id, None, "finance_review", key, "undo", before=entry.after)
    return {"count": len(ids)}
