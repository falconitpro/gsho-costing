"""Подбор для ручной проверки. Ни совпадение суммы, ни аванс сами по себе не закрывают долг."""
import re
from decimal import Decimal

from sqlalchemy import select

from ...core.clock import today
from ...models import FinanceAccount, FinanceObligation, Contract
from . import categories, counterparties, obligations, transactions
from .fx import leg_ids
from .money import s


def candidates(db, vis, tx):
    empty = {"items": [], "advance": False, "total": 0}
    if (tx.status != "posted" or tx.withdrawn_at or tx.reversed_by_id or tx.origin_type in ("fx", "reversal")
            or not tx.account_id or not vis.transaction(tx) or tx.id in leg_ids(db, [tx.id])):
        return empty
    account = db.get(FinanceAccount, tx.account_id)
    free = tx.amount - transactions.allocated(db, [tx.id])[tx.id]
    if free <= 0 or not account or not vis.account(account):
        return empty
    _, codes = categories.classify(db, [tx])
    if codes[tx.id][0] not in (*categories.LINK_REQUIRED, categories.NONE):
        return empty
    advance = bool(re.search(r"\b(?:аванс|предоплат)", tx.purpose or "", re.I))
    party = counterparties.resolve(db, [{"counterparty_inn": tx.counterparty_inn,
        "counterparty_name": tx.counterparty_name, "purpose": tx.purpose, "direction": tx.direction}],
        "counterparty_name")[0]
    match = party["match"] or {}
    if party["skip"] in ("own", "person", "fx") or any(match.get(k) for k in ("archived", "review", "pending")):
        return empty
    inn = "" if counterparties.is_fx(tx.purpose) else (tx.counterparty_inn or "").strip()
    # В VO карточка может быть найдена только по названию, ИНН банка не идентифицирует получателя.
    if not tx.contract_id and (not inn or party["skip"] == "no_inn"):
        return {**empty, "advance": advance}
    stmt = select(FinanceObligation).where(
        FinanceObligation.is_active.is_(True), FinanceObligation.superseded_by_id.is_(None),
        FinanceObligation.legal_entity_id == account.legal_entity_id, FinanceObligation.currency == tx.currency,
        FinanceObligation.direction == tx.direction, FinanceObligation.sync_status == "ok",
        FinanceObligation.nature != "forecast", FinanceObligation.source_type != "calculation")
    if tx.contract_id:
        stmt = stmt.where(FinanceObligation.contract_id == tx.contract_id)
    rows = [o for o in db.scalars(stmt) if vis.obligation(o)]
    paid = obligations.paid_map(db, [o.id for o in rows])
    deals, contracts = obligations._related(db, rows)
    ranked = []
    for o in rows:
        contract: Contract | None = contracts.get(o.contract_id)
        if o.contract_id and (not contract or contract.unconfirmed or contract.status not in ("active", "closed")
                              or contract.own_entity_id != account.legal_entity_id):
            continue
        if contract and inn and contract.cp_inn and inn != contract.cp_inn.strip():
            continue
        if match.get("id") and o.counterparty_id and match["id"] != o.counterparty_id:
            continue
        if tx.contract_id:
            strength, reason = 0, "Совпадает привязанный договор"
        elif contract and inn and inn == contract.cp_inn:
            strength, reason = 1, "Совпадает ИНН договора"
        elif match.get("id") and match["id"] == o.counterparty_id:
            strength, reason = 1, "Совпадает карточка контрагента"
        else:
            continue
        item = obligations.dto(o, obligations.status_of(o, paid[o.id], today()), deals, contracts)
        available = Decimal(item["available"])
        if available <= 0:
            continue
        amount = min(free, available)
        mode = "точная сумма" if free == available else ("частичная оплата" if free < available else "остаток платежа не распределён")
        item.update(match_reason=f"{reason} · {mode}", suggested=s(amount), leftover=s(free - amount))
        ranked.append(((strength, free != available, item["legal_due_on"] or "9999", o.id), item))
    ranked.sort(key=lambda pair: pair[0])
    return {"items": [item for _, item in ranked[:5]], "advance": advance, "total": len(ranked)}
