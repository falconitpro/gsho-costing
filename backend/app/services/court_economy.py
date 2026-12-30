"""Судебный расчёт ничего не проводит по счетам, календарю обязательств и БДДС."""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext

from sqlalchemy import select

from ..core import clock
from ..models import (
    CourtRecord,
    FinanceAccount,
    FinanceAllocation,
    FinanceObligation,
    FinanceTransaction,
)
from .court_register import COSTS, require
from .finance.access import Visibility, can_edit, can_read

D = Decimal


def num(v):
    return D(v or "0")


def money(v):
    return format(v.quantize(D(".01"), rounding=ROUND_HALF_UP), "f")


def charge(d):
    if not d["principal"]:
        require(
            not any(d[k] for k in ("start", "end", "rate", "period", "cap")),
            "Для расчёта укажите базу",
        )
        require(num(d["amount"]) > 0, "Введите сумму или ставку и базу")
        return d["amount"], ""
    require(
        not d["amount"] and all(d[k] for k in ("start", "end", "rate", "period")),
        "Выберите один способ начисления. Для ставки нужны обе даты и период",
    )
    require(
        d["title"] in ("Проценты", "Неустойка", "Пени"),
        "Ставка применима только к процентам, пеням и неустойке",
    )
    days = (date.fromisoformat(d["end"]) - date.fromisoformat(d["start"])).days + 1
    require(days > 0, "Конец периода раньше начала")
    divisor = {"За день": 1, "Годовая / 365": 365, "Годовая / 366": 366}[d["period"]]
    with localcontext() as ctx:
        ctx.prec = 48
        total = num(d["principal"]) * num(d["rate"]) * days / 100 / divisor
        if d["cap"]:
            total = min(total, num(d["cap"]))
        require(0 < num(money(total)) < D("1e16"), "Проверьте сумму начисления")
        return money(
            total
        ), f"{d['principal']} × {d['rate']}% × {days} дн. / {divisor}" + (
            f", предел {d['cap']}" if d["cap"] else ""
        )


def scenario(d, as_of=None):
    direction = 1 if d["direction"] == "В нашу пользу" else -1

    def pv(v, day):
        n = max(0, (date.fromisoformat(day) - (as_of or clock.today())).days)
        return v / (1 + num(d["discount"]) * n / 36500)

    expected = num(d["amount"]) * num(d["win"]) * num(d["collect"]) / 10000
    litigation = direction * pv(expected, d["day"]) - num(d["cost"])
    result = {"expected": money(expected), "net": money(litigation)}
    if d["offer"]:
        require(d["offer_day"], "Укажите срок мирового соглашения")
        settlement = direction * pv(num(d["offer"]), d["offer_day"])
        result.update(
            settlement=money(settlement), difference=money(settlement - litigation)
        )
    return result


def is_finance(db, user, obj):
    from ..core.roles import Role

    return (
        user.has(Role.FD, Role.GD)
        and can_read(user)
        and Visibility(db, user).entity(obj.card["entity"] or None)
    )


def applicable(db, obj, tx):
    if (
        not tx
        or tx.status != "posted"
        or tx.reversal_of_id
        or tx.reversed_by_id
        or tx.withdrawn_at
        or not tx.account_id
    ):
        return False
    account = db.get(FinanceAccount, tx.account_id)
    card = obj.card
    if (
        not account
        or account.legal_entity_id != card["entity"]
        or tx.currency != card["currency"]
    ):
        return False
    if tx.contract_id and tx.contract_id != card["contract"]:
        return False
    allocations = db.execute(
        select(FinanceAllocation, FinanceObligation)
        .join(
            FinanceObligation, FinanceAllocation.obligation_id == FinanceObligation.id
        )
        .where(
            FinanceAllocation.transaction_id == tx.id,
            FinanceAllocation.status != "reversed",
        )
    ).all()
    if allocations and (
        not card["contract"]
        or sum(a.amount_tx for a, o in allocations) != tx.amount
        or any(
            a.status != "confirmed" or o.contract_id != card["contract"]
            for a, o in allocations
        )
    ):
        return False
    return bool(
        tx.contract_id
        or allocations
        or (
            not card["contract"]
            and tx.counterparty_name.strip().casefold()
            == card["opponent"].strip().casefold()
        )
    )


def candidates(db, user, obj):
    if not can_edit(user) or not is_finance(db, user, obj) or not obj.card["entity"]:
        return []
    vis = Visibility(db, user)
    if not vis.contract(obj.card["contract"]):
        return []
    q = (
        select(FinanceTransaction)
        .join(FinanceAccount)
        .where(
            FinanceAccount.legal_entity_id == obj.card["entity"],
            FinanceTransaction.currency == obj.card["currency"],
            FinanceTransaction.status == "posted",
        )
    )
    if obj.card["contract"]:
        allocated = (
            select(FinanceAllocation.transaction_id)
            .join(FinanceObligation)
            .where(FinanceObligation.contract_id == obj.card["contract"])
        )
        q = q.where(
            (FinanceTransaction.contract_id == obj.card["contract"])
            | FinanceTransaction.id.in_(allocated)
        )
    else:
        q = q.where(FinanceTransaction.contract_id.is_(None))
    return [
        {
            "id": t.id,
            "name": f"{clock.msk_date(t.booked_at)} · {t.counterparty_name} · {'+' if t.direction == 'in' else '-'}{money(t.amount)} {t.currency} · {t.external_ref}",
        }
        for t in db.scalars(q.order_by(FinanceTransaction.booked_at.desc()).limit(250))
        if applicable(db, obj, t) and vis.transaction(t)
    ]


def bind(db, user, obj, d, record):
    tid = d["transaction"]
    if not tid:
        require(
            num(d["amount"]) > 0 and d["day"] and d.get("files"),
            "Для ручного факта нужны дата, сумма и подтверждающий документ",
        )
        return
    require(
        can_edit(user) and is_finance(db, user, obj),
        "Операцию привязывает ФД или ЗГД с доступом к финансам",
    )
    tx = db.get(FinanceTransaction, tid, with_for_update=True)
    vis = Visibility(db, user)
    require(
        applicable(db, obj, tx)
        and vis.transaction(tx)
        and vis.contract(obj.card["contract"]),
        "Операция не подходит для этого дела",
    )
    require(
        tx.direction == ("in" if d["direction"] == "В нашу пользу" else "out"),
        "Направление операции не совпадает",
    )
    require(
        not db.scalar(
            select(CourtRecord.id).where(
                CourtRecord.transaction_id == tid, CourtRecord.id != record.id
            )
        ),
        "Операция уже учтена",
    )
    d.update(amount=money(tx.amount), day=clock.msk_date(tx.booked_at).isoformat())
    record.transaction_id = tid


def paid(db, obj, r):
    return r.state == "Подтверждено" and (
        not r.transaction_id
        or applicable(db, obj, db.get(FinanceTransaction, r.transaction_id))
    )


def totals(db, obj, records):
    results = {}
    for side in ("В нашу пользу", "С нас"):
        claim = cost = award = fact = unconfirmed = D(0)
        for r in records:
            data = r.data
            if r.state == "Отменено" or data.get("direction") != side:
                continue
            value = num(data.get("total") or data.get("amount"))
            if r.kind == "money":
                if data["title"] in COSTS:
                    cost += value
                else:
                    claim += value
            if r.kind == "award":
                award += value
            if r.kind == "payment":
                if paid(db, obj, r):
                    fact += value
                else:
                    unconfirmed += value
        results[side] = {
            "claim": money(claim),
            "cost": money(cost),
            "award": money(award),
            "paid": money(fact),
            "pending": money(unconfirmed),
            "balance": money(max(D(0), award - fact)),
            "excess": money(max(D(0), fact - award)),
        }
    return results


def distribution(rows):
    result = []
    for p in rows:
        if p.kind != "procedure":
            continue
        related = [r for r in rows if r.data.get("parent") == p.id]
        pool = sum(
            (
                num(r.data["amount"]) - num(r.data["deduction"])
                for r in related
                if r.kind == "estate" and r.data["state"] == "Средства к распределению"
            ),
            D(0),
        )
        creditors = [
            r.data
            for r in related
            if r.kind == "creditor" and r.data["state"] == "Включено"
        ]
        free = [d for d in creditors if not d["secured"]]
        remaining = pool
        own = D(0)
        queues = []
        for rank in sorted({int(d["queue"]) for d in free}):
            group = [d for d in free if int(d["queue"]) == rank]

            def balance(d):
                return num(d["amount"]) - num(d["paid_amount"])

            due = sum(map(balance, group), D(0))
            share = min(remaining, due) / due if due else D(0)
            our = sum((balance(d) * share for d in group if d["our"]), D(0))
            queues.append({"rank": rank, "due": money(due), "our": money(our)})
            own += our
            remaining -= min(remaining, due)
        result.append(
            {
                "title": p.data["title"],
                "pool": money(pool),
                "our": money(own),
                "queues": queues,
                "excluded": len(creditors) - len(free),
                "votes": money(sum((num(d["votes"]) for d in creditors), D(0))),
                "our_votes": money(
                    sum((num(d["votes"]) for d in creditors if d["our"]), D(0))
                ),
            }
        )
    return result


def contract_context(db, user, obj):
    cid = obj.card["contract"]
    if not cid or not is_finance(db, user, obj):
        return []
    vis = Visibility(db, user)
    if not vis.contract(cid):
        return []
    from .finance.obligations import effective_on, paid_map

    obs = [
        o
        for o in db.scalars(
            select(FinanceObligation).where(
                FinanceObligation.contract_id == cid,
                FinanceObligation.is_active.is_(True),
            )
        )
        if vis.obligation(o)
    ]
    allocated = paid_map(db, [o.id for o in obs])
    return [
        {
            "title": o.title,
            "amount": money(o.amount),
            "currency": o.currency,
            "day": effective_on(o),
            "deal": o.deal_id,
            "confirmed": money(allocated.get(o.id, {}).get("confirmed", D(0))),
        }
        for o in obs
    ]
