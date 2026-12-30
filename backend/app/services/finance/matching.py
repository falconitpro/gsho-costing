"""Сверка выписок с договорными платежами. Чтение ничего не разносит, варианты не суммируются."""
from collections import Counter, defaultdict
from decimal import Decimal
import hashlib
import json
import re

from fastapi import HTTPException
from sqlalchemy import select

from ...core.clock import today
from ...models import Contract, FinanceAccount, FinanceAllocation, FinanceObligation, FinanceTransaction, FxRate
from ..counterparty_groups import is_bank
from ..deal_service import audit
from . import categories, counterparties, currency_audit, obligations, transactions
from .legacy import ORIGINS
from .money import dec, s, ZERO
from .planfact import tx_date


def in_purpose(c, p):
    return bool(c and any(len(n) >= 4 and re.search(r"(?<![\w/-])" + re.escape(n) + r"(?![\w/-])", p, re.I)
                          for n in (c.number, c.cp_number) if n))


def purpose_rate(text, cur):
    found = re.findall(r"(?:\b" + re.escape(cur) + r"|\bкурс(?:у|ом)?)\s*[:=]?\s*(\d{1,6}[.,]\d{2,8})(?!\d)(?=\s*(?:руб|₽|\)|$))", text, re.I)
    return {Decimal(x.replace(",", ".")) for x in found}


def quote(t, o, rates):
    if t.currency == o.currency:
        return Decimal(1), "", None
    if t.direction != "in" or t.currency != "RUB":
        return None, "Нужна проверка валюты перевода", None
    day = tx_date(t)
    q = rates.get((day, o.currency))
    named = purpose_rate(t.purpose or "", o.currency)
    stated = ", ".join(str(v) for v in sorted(named)) or None
    if not q or q <= 0:
        return None, "Нет курса ЦБ РФ на дату оплаты", stated
    if named and named != {q}:
        return q, "Курс в назначении отличается от ЦБ РФ", stated
    return q, "", stated


def scan(db, vis, only=None):
    stmt = select(FinanceTransaction).where(FinanceTransaction.status == "posted", FinanceTransaction.withdrawn_at.is_(None),
        FinanceTransaction.reversed_by_id.is_(None), FinanceTransaction.origin_type.notin_(("fx", "reversal", "fx_fee")))
    if only:
        stmt = stmt.where(FinanceTransaction.id == only)
    txs = [t for t in db.scalars(stmt.order_by(FinanceTransaction.booked_at.desc(), FinanceTransaction.id)) if vis.transaction(t)]
    accounts, issues, accs = currency_audit.profiles(db, vis, txs)
    obs = [o for o in db.scalars(select(FinanceObligation).where(FinanceObligation.is_active.is_(True),
        FinanceObligation.superseded_by_id.is_(None), FinanceObligation.nature != "forecast",
        FinanceObligation.source_type != "calculation", FinanceObligation.sync_status == "ok")) if vis.obligation(o)]
    paid = obligations.paid_map(db, [o.id for o in obs])
    deals, contracts = obligations._related(db, obs)
    by_side = defaultdict(list)
    for o in obs:
        c = contracts.get(o.contract_id)
        if o.contract_id and (not c or c.unconfirmed or c.status not in ("active", "closed") or c.own_entity_id != o.legal_entity_id):
            continue
        if o.amount > paid[o.id]["confirmed"]:
            by_side[o.legal_entity_id, o.direction].append(o)
    marks = defaultdict(list)
    if obs:
        for al, mark in db.execute(select(FinanceAllocation, FinanceTransaction).join(FinanceTransaction,
                FinanceAllocation.transaction_id == FinanceTransaction.id).where(FinanceAllocation.status == "provisional",
                FinanceAllocation.obligation_id.in_([o.id for o in obs]), FinanceTransaction.status == "needs_reconciliation",
                FinanceTransaction.withdrawn_at.is_(None), FinanceTransaction.origin_type.in_(list(ORIGINS)))):
            if vis.transaction(mark):
                marks[al.obligation_id].append((al, mark))
    used = transactions.allocated(db, [t.id for t in txs] + [m.id for pairs in marks.values() for _, m in pairs])
    rs, codes = categories.classify(db, txs)
    parties = counterparties.resolve(db, [{"counterparty_inn": t.counterparty_inn, "counterparty_name": t.counterparty_name,
        "purpose": t.purpose, "direction": t.direction} for t in txs], "counterparty_name")
    days = {tx_date(t) for t in txs}
    rates = {(d, cur): Decimal(str(v)) for d, cur, v in db.execute(select(FxRate.on, FxRate.currency, FxRate.rate)
             .where(FxRate.source == "cbr", FxRate.on.in_(days), FxRate.currency.in_({o.currency for o in obs})))}
    rows, conflicts = [], []
    as_of = today()
    for t, party in zip(txs, parties):
        a = accs.get(t.account_id)
        if not a:
            continue
        base = {"tx": t.id, "on": tx_date(t).isoformat(), "direction": t.direction, "amount": s(t.amount),
                "tx_currency": t.currency, "party": t.counterparty_name, "account_id": a.id}
        if t.id in issues:
            conflicts.append({**base, "reason": issues[t.id]})
        free = t.amount - used[t.id]
        if free <= 0 or t.id in rs.legs or (t.contract_id and not vis.contract(t.contract_id)):
            continue
        through = categories.intermediary(t)
        match = party["match"] or {}
        if party["skip"] in ("own", "person", "fx") or (through is None and any(match.get(k) for k in ("archived", "review", "pending"))):
            continue
        code, how = codes[t.id]
        if code not in (*categories.LINK_REQUIRED, categories.NONE) and not (through and how == "auto" and code == "bank" and not categories.bank_fee(t)):
            continue
        p = t.purpose or ""
        inn = through if through is not None else ("" if counterparties.is_fx(p) else (t.counterparty_inn or "").strip())
        for o in by_side[a.legal_entity_id, t.direction]:
            c = contracts.get(o.contract_id)
            if t.contract_id and o.contract_id != t.contract_id:
                continue
            named = in_purpose(c, p)
            same_inn = bool(c and inn and c.cp_inn and inn == c.cp_inn.strip())
            if through is not None and (not same_inn or not (named or t.contract_id)):
                continue
            if c and inn and c.cp_inn and not same_inn and not (t.direction == "out" and is_bank(t.counterparty_name) and named):
                continue
            if through is None and match.get("id") and o.counterparty_id and match["id"] != o.counterparty_id:
                continue
            same_card = bool(inn and match.get("id") and match["id"] == o.counterparty_id and party["skip"] != "no_inn")
            if not (t.contract_id or same_inn or same_card or (named and (t.id in issues or t.currency != o.currency))):
                continue
            reason = ("Платёж через банк, ИНН из назначения совпал" if through else "Совпадает привязанный договор" if t.contract_id
                      else "Номер договора в назначении" if named else "Совпадает ИНН договора" if same_inn else "Совпадает карточка контрагента")
            state = obligations.status_of(o, paid[o.id], as_of)
            available = state["remaining"] - state["provisional_paid"]
            mark_id = None
            if len(marks[o.id]) == 1:
                al, m = marks[o.id][0]
                if (m.currency == o.currency and m.direction == o.direction and tx_date(m) == tx_date(t)
                        and m.amount == al.amount_obligation == al.amount_tx == used[m.id] == state["provisional_paid"]
                        and state["remaining"] == m.amount):
                    mark_id = m.id
                    available = m.amount
            if available <= 0:
                continue
            q, warning, stated = quote(t, o, rates)
            cross = t.currency != o.currency
            if cross and t.origin_type != "bank_import":
                continue
            if not cross and not mark_id and not only and not (named or t.contract_id or free == available):
                continue
            if cross and not (named or t.contract_id) and not (q and dec(available * q) == free):
                continue
            if not (t.contract_id or same_inn or same_card):
                warning = warning or "Проверьте сторону договора"
            if named and not t.contract_id and not same_inn:
                warning = warning or "Проверьте ИНН плательщика"
            if through is None and party["skip"] == "no_inn" and not t.contract_id:
                warning = warning or "Нет проверенного ИНН"
            if used[t.id] or (paid[o.id]["provisional"] and not mark_id):
                warning = warning or "Уже есть разнесения. Проверьте остаток вручную"
            if not (named or t.contract_id):
                warning = warning or "Проверьте номер договора"
            if a.status != "active":
                warning = "Счёт в архиве"
            currencies = set(re.findall(r"\b(?:USD|EUR|CNY|KZT|AED|HKD|BYN)\b", p.upper()))
            if cross and currencies and currencies != {o.currency}:
                warning = "В назначении другая валюта"
            if t.id in issues:
                warning = issues[t.id]
            expected = dec(available * q) if q else None
            exact = expected == free
            if mark_id and not exact:
                if only and not cross:
                    continue
                warning = warning or "Отметка не совпадает полностью"
            if cross and q and abs(free - expected) == Decimal("0.01"):
                warning = warning or "Разница в одну копейку: сверьте округление по договору"
            if cross and not exact:
                warning = warning or "Проверьте частичную оплату или остаток"
            if through and not exact:
                warning = warning or "Проверьте документы банка-посредника"
            amount = min(expected, free) if q else None
            applied = min(available, dec(amount / q)) if q else None
            if exact:
                applied = available
            if mark_id and (used[t.id] or t.origin_type != "bank_import"):
                warning = warning or "Для замены нужна свободная операция выписки"
            item = obligations.dto(o, state, deals, contracts)
            item.update(**{**base, "amount": s(o.amount)}, bank_amount=base["amount"], mark=mark_id, exact=exact,
                        intermediary=through, client=c.cp_name if c else o.counterparty_name_snapshot,
                        unit=str(q) if cross and q else None, stated=stated, warning=warning,
                        match_reason=reason + (" · точная сумма" if exact else " · частичная оплата" if expected and free < expected else " · сверить сумму"),
                        suggested=s(amount), applied=s(applied), leftover=s(free - amount) if q else None,
                        difference=s(free - expected) if q else None, bank_import=t.origin_type == "bank_import")
            item["version"] = hashlib.sha256(json.dumps([item, p, inn, t.external_ref, t.contract_id, o.source_revision],
                                            sort_keys=True, default=str).encode()).hexdigest()
            rows.append(item)
    exacts = Counter(r["tx"] for r in rows if r["exact"])
    targets = Counter(r["id"] for r in rows if r["exact"])
    for r in rows:
        r["actionable"] = bool(not only and r["exact"] and not r["warning"] and r["bank_import"] and exacts[r["tx"]] == targets[r["id"]] == 1)
        if r["exact"] and not r["warning"] and not r["actionable"]:
            r["warning"] = "Откройте общую сверку" if only else "Проверьте источник или несколько совпадений"
    rows.sort(key=lambda r: (not r["actionable"], not r["exact"], bool(r["warning"]), r["legal_due_on"] or "9999", r["id"]))
    return {"accounts": accounts, "conflicts": conflicts, "items": rows, "checked": len(txs)}


def candidates(db, vis, tx):
    result = scan(db, vis, tx.id)
    items = result["items"]
    return {"items": items[:5], "total": len(items), "advance": bool(re.search(r"\b(?:аванс|предоплат)", tx.purpose or "", re.I)),
            "issue": result["conflicts"][0]["reason"] if result["conflicts"] else ""}


def settle(db, vis, user, tid, oid, mark, version):
    """Одно явное решение из реестра. Повтор проверяет ровно тот же снимок, не тело с суммой от клиента."""
    from datetime import date
    from .money import rate
    ids = sorted({tid, mark} if mark else {tid})
    locked = {t.id: t for t in db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_(ids))
              .order_by(FinanceTransaction.id).with_for_update().execution_options(populate_existing=True))}
    tx = locked.get(tid)
    if len(locked) != len(ids) or not all(vis.transaction(t) for t in locked.values()):
        raise HTTPException(404, "Операция не найдена")
    o = db.scalar(select(FinanceObligation).where(FinanceObligation.id == oid).with_for_update())
    if not o or not vis.obligation(o):
        raise HTTPException(404, "Обязательство не найдено")
    key = "settle:" + version
    previous = db.scalar(select(FinanceAllocation).where(FinanceAllocation.idempotency_key == key + ":0"))
    if previous:
        if previous.status == "confirmed" and previous.transaction_id == tid and previous.obligation_id == oid:
            return previous.id
        raise HTTPException(409, "Решение изменилось. Обновите сверку")
    account = db.scalar(select(FinanceAccount).where(FinanceAccount.id == tx.account_id).with_for_update())
    if not account or not vis.account(account) or account.status != "active":
        raise HTTPException(409, "Проверьте счёт")
    currency_audit.guard(db, account, lock=True)
    if o.contract_id:
        db.scalar(select(Contract).where(Contract.id == o.contract_id).with_for_update())
    if tx.currency != o.currency:
        db.scalar(select(FxRate).where(FxRate.on == tx_date(tx), FxRate.currency == o.currency,
                  FxRate.source == "cbr").with_for_update())
    row = next((r for r in scan(db, vis)["items"] if r["actionable"] and r["tx"] == tid and r["id"] == oid
                and r["version"] == version and r["mark"] == mark), None)
    if not row:
        raise HTTPException(409, "Данные изменились или совпадение неоднозначно. Обновите сверку")
    if mark:
        active = list(db.scalars(select(FinanceAllocation).where(FinanceAllocation.transaction_id == mark,
                       FinanceAllocation.status.in_(transactions.ACTIVE_ALLOC)).with_for_update()))
        if len(active) != 1 or active[0].obligation_id != oid or active[0].status != "provisional":
            raise HTTPException(409, "Изменились привязки отметки")
        transactions.withdraw(db, user, mark, "Заменено выпиской: " + tid)
        db.flush()
    item = {"obligation_id": oid, "amount_tx": row["suggested"], "amount_obligation": row["applied"],
            "note": "Сверка по выписке" + (f"; вместо отметки {mark}" if mark else "")}
    if row["unit"]:
        unit = Decimal(row["unit"])
        item.update(fx_on=date.fromisoformat(row["on"]), fx_source=f"ЦБ РФ: {unit} RUB/{o.currency}",
                    fx_rate=rate(Decimal(1) / unit), _settlement_unit=unit)
    result = transactions.allocate(db, user, vis, tid, [item], "confirmed", key)[0]
    audit(db, user.id, o.deal_id, "finance_allocation", result.id, "settle_statement",
          after={"bank": tid, "replaced": mark, "rate": row["unit"], "on": row["on"], "reason": row["match_reason"]})
    return result.id
