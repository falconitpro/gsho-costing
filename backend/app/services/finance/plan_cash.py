"""D-288: финансовое планирование, этап 6 — бюджет движения денег (БДДС) поверх платёжного календаря.

Статьи движения (одни для плана, факта и календаря):
- поступления: `in_clients` — оплаты клиентов; `in_other` — прочие поступления (не разнесённые на обязательства клиентов);
- выплаты: `out_factory` — заводам и поставщикам оборудования; `out_deal` — логистика, таможня и прочие оплаты по сделкам
  (разнесённые на обязательства не-заводов); `out_opex` — постоянные расходы (списания со статьёй БДР вида «opex»);
  `out_other` — прочие выплаты (налоги, проценты, прочее и списания без статьи).
Конвертации, сторно и переводы между своими компаниями не учитываются. Валюта — в рубли по курсу ЦБ на дату операции
(факт) и на сегодня (календарь).

- **Факт** — проведённые банковские операции по дате операции.
- **Календарь** — неоплаченные остатки активных обязательств (договорной срок, иначе ожидаемая дата) по месяцам;
  просроченные — в текущем месяце. Это уже существующий платёжный календарь, не новый расчёт.
- **План** — строки версии плана (`cash` × статья × месяц). Пустая ячейка — «план не задан».
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import FinPlanLine, FinTxBudget
from . import plan as fp
from .money import ZERO, dec, s

ITEMS = {"in_clients": "Оплаты клиентов", "in_other": "Прочие поступления", "out_factory": "Заводам и поставщикам оборудования",
         "out_deal": "Логистика, таможня и прочее по сделкам", "out_opex": "Постоянные расходы", "out_other": "Налоги, проценты, прочее и без статьи"}
INS = ("in_clients", "in_other")
OUTS = ("out_factory", "out_deal", "out_opex", "out_other")


def _fact(db: Session, year: int) -> tuple[dict, int]:
    from ...models import FinanceAllocation, FinanceObligation, FinanceTransaction, FinBudgetItem
    from .plan_pnl import _own_inns
    from .planfact import tx_date
    fact = defaultdict(lambda: [ZERO] * 12)
    no_rate = 0
    own = _own_inns(db)
    kinds = {i.code: i.kind for i in db.scalars(select(FinBudgetItem)).all()}
    budget = {b.transaction_id: b.item_code for b in db.scalars(select(FinTxBudget)).all()}
    allocs = defaultdict(list)
    for al, ob in db.execute(select(FinanceAllocation, FinanceObligation).join(FinanceObligation, FinanceObligation.id == FinanceAllocation.obligation_id)
                             .where(FinanceAllocation.status.in_(("provisional", "confirmed")))).all():
        allocs[al.transaction_id].append((al, ob))
    for t in db.scalars(select(FinanceTransaction).where(FinanceTransaction.status == "posted")).all():
        if t.withdrawn_at is not None or t.reversed_by_id or t.origin_type in ("fx", "reversal") or (t.counterparty_inn or "").strip() in own:
            continue
        on = tx_date(t)
        if on.year != year:
            continue
        amt = fp._rub(db, t.amount, t.currency, on)
        if amt is None:
            no_rate += 1
            continue
        m = on.month - 1
        if t.direction == "in":
            fact["in_clients" if any(ob.direction == "in" and ob.counterparty_kind == "client" for _, ob in allocs.get(t.id, [])) else "in_other"][m] += amt
            continue
        al = allocs.get(t.id, [])
        if al:
            fact["out_factory" if any(ob.counterparty_kind == "factory" for _, ob in al) else "out_deal"][m] += amt
        elif budget.get(t.id) and kinds.get(budget[t.id]) == "opex":
            fact["out_opex"][m] += amt
        else:
            fact["out_other"][m] += amt
    return fact, no_rate


def _calendar(db: Session, year: int, today: date) -> dict:
    """Неоплаченные остатки активных обязательств по месяцам срока; просроченные — в текущем месяце."""
    from ...models import FinanceAllocation, FinanceObligation
    from .obligations import effective_on
    paid = defaultdict(lambda: ZERO)
    for al in db.scalars(select(FinanceAllocation).where(FinanceAllocation.status.in_(("provisional", "confirmed")))).all():
        paid[al.obligation_id] += dec(al.amount_obligation) or ZERO
    cal = defaultdict(lambda: [ZERO] * 12)
    for o in db.scalars(select(FinanceObligation).where(FinanceObligation.is_active.is_(True), FinanceObligation.superseded_by_id.is_(None))).all():
        rest = (dec(o.amount) or ZERO) - paid[o.id]
        if rest <= 0:
            continue
        on = effective_on(o)
        if on is None:
            continue
        if on < today:
            on = today
        if on.year != year:
            continue
        amt = fp._rub(db, rest, o.currency, today)
        if amt is None:
            continue
        if o.direction == "in":
            key = "in_clients" if o.counterparty_kind == "client" else "in_other"
        else:
            key = "out_factory" if o.counterparty_kind == "factory" else "out_deal"
        cal[key][on.month - 1] += amt
    return cal


def report(db: Session, user, year: int, today: date) -> dict:
    v = fp.current_version(db, year)
    plan = defaultdict(lambda: [None] * 12)
    if v is not None:
        for pl in db.scalars(select(FinPlanLine).where(FinPlanLine.version_id == v.id, FinPlanLine.metric == "cash",
                                                       FinPlanLine.entity_key == "", FinPlanLine.manager_key == "")).all():
            plan[pl.line][pl.month - 1] = dec(pl.amount)
    fact, no_rate = _fact(db, year)
    cal = _calendar(db, year, today) if year >= today.year else defaultdict(lambda: [ZERO] * 12)
    cur_m = today.month if today.year == year else (12 if today.year > year else 0)
    rows = []

    def row(key, title, kind, p, f, c, level=1):
        rows.append({"key": key, "title": title, "kind": kind, "level": level, "plan": [s(x) for x in p],
                     "fact": [s(x) if i < cur_m else None for i, x in enumerate(f)], "calendar": [s(x) if i >= cur_m - 1 else None for i, x in enumerate(c)],
                     "year_plan": s(fp._sum(p)), "ytd_fact": s(sum(f[:cur_m], ZERO))})

    def total(keys, src):
        return [sum((src[k][i] for k in keys), ZERO) for i in range(12)]

    def ptotal(keys):
        out = []
        for i in range(12):
            vals = [plan[k][i] for k in keys if plan[k][i] is not None]
            out.append(sum(vals, ZERO) if vals else None)
        return out
    row("in", "Поступления", "in", ptotal(INS), total(INS, fact), total(INS, cal), 0)
    for k in INS:
        row(k, ITEMS[k], "in", plan[k], fact[k], cal[k])
    row("out", "Выплаты", "out", ptotal(OUTS), total(OUTS, fact), total(OUTS, cal), 0)
    for k in OUTS:
        row(k, ITEMS[k], "out", plan[k], fact[k], cal[k])
    pin, pout = ptotal(INS), ptotal(OUTS)
    fin, fout = total(INS, fact), total(OUTS, fact)
    cin, cout = total(INS, cal), total(OUTS, cal)
    net_p = [(a - b) if a is not None and b is not None else None for a, b in zip(pin, pout)]
    row("net", "Чистый денежный поток", "net", net_p, [a - b for a, b in zip(fin, fout)], [a - b for a, b in zip(cin, cout)], 0)
    return {"year": year, "months": fp.MONTHS, "current_month": cur_m, "rows": rows, "items": ITEMS, "no_rate": no_rate,
            "plan_state": "approved" if v is not None and v.status == "approved" else ("draft" if v is not None else "none"), "method": METHOD}


METHOD = ("Факт — проведённые банковские операции по дате, в рублях по курсу ЦБ на дату; конвертации, сторно и переводы своим компаниям исключены. "
          "Календарь — неоплаченные остатки обязательств из платёжного календаря по месяцу срока (просроченные — в текущем месяце), по курсу ЦБ на сегодня. "
          "Постоянные расходы — списания со статьёй БДР; списания без статьи — в «прочее».")
