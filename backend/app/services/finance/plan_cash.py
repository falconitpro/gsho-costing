"""D-288: финансовое планирование, этап 6 — бюджет движения денег (БДДС) поверх платёжного календаря.

Статьи движения (одни для плана, факта и календаря):
- поступления: `in_clients` — оплаты клиентов; `in_other` — прочие поступления (не разнесённые на обязательства клиентов);
- выплаты: `out_factory` — заводам и поставщикам оборудования; `out_deal` — логистика, таможня и прочие оплаты по сделкам
  (разнесённые на обязательства не-заводов); `out_opex` — постоянные расходы (списания со статьёй БДР вида «opex»);
  `out_other` — прочие выплаты; налоги и неклассифицированные движения показаны отдельно.
Конвертации, сторно и переводы между своими компаниями не учитываются. Валюта — в рубли по курсу ЦБ на дату операции
(факт) и на сегодня (календарь).

- **Факт** — проведённые банковские операции по дате операции.
- **Календарь** — неоплаченные остатки активных обязательств (договорной срок, иначе ожидаемая дата) по месяцам;
  в текущий месяц переносится только договорная просрочка.
- **План** — строки версии плана (`cash` × статья × месяц). Пустая ячейка — «план не задан».
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import FinPlanLine
from . import plan as fp
from .money import ZERO, dec, s

ITEMS = {"in_clients": "Оплаты клиентов", "in_other": "Прочие поступления", "out_factory": "Заводам и поставщикам оборудования",
         "out_deal": "Логистика, таможня и прочее по сделкам", "out_opex": "Постоянные расходы", "out_tax": "Налоги в бюджет (ЕНП, в т.ч. НДС)",
         "out_other": "Проценты и прочие выплаты"}
TREASURY_INNS = {"7727406020"}   # Казначейство России (ФНС России) — единый налоговый платёж
VAT_RU_PCT = Decimal("22")        # решение владельца 05.12: НДС 22 % — у Берг-Хаус (РФ); у компаний других юрисдикций — свои правила, в прогноз не входят
UNKNOWN = {"in_unknown": "Не классифицировано · приход", "out_unknown": "Не классифицировано · расход"}
INS = ("in_clients", "in_other", "in_unknown")
OUTS = ("out_factory", "out_deal", "out_opex", "out_tax", "out_other", "out_unknown")


def _parts(rub, original, shares):
    """Округляем накопительный итог, чтобы при полной оплате не возникала копейка остатка."""
    total = prev = ZERO
    for share in shares:
        total += share
        current = min(rub, dec(rub * total / original))
        yield current - prev
        prev = current


def _fact(db: Session, year: int, at=None, vis=None, diagnostics=None) -> tuple[dict, int]:
    from ...models import FinanceAllocation, FinanceObligation, FinanceTransaction, FinBudgetItem
    from .plan_pnl import _own_inns
    from .planfact import tx_date
    fact = defaultdict(lambda: [ZERO] * 12)
    no_rate = 0
    own = _own_inns(db)
    kinds = {i.code: i.kind for i in db.scalars(select(FinBudgetItem)).all()}
    allocs = defaultdict(list)
    for al, ob in db.execute(select(FinanceAllocation, FinanceObligation).join(FinanceObligation, FinanceObligation.id == FinanceAllocation.obligation_id)
                             .where(FinanceAllocation.status == "confirmed")).all():
        allocs[al.transaction_id].append((al, ob))
    from .categories import classify, INTERNAL
    txs = [t for t in db.scalars(select(FinanceTransaction).where(FinanceTransaction.status == "posted"))
           if tx_date(t).year == year and (at is None or t.booked_at <= at) and (vis is None or vis.transaction(t))]
    rs, codes = classify(db, txs)
    issues = {}
    if diagnostics is not None and vis:
        from .currency_audit import profiles
        _, issues, _ = profiles(db, vis, txs)
    for t in txs:
        code, how = codes[t.id]
        if t.id in rs.legs or code in (*INTERNAL, "group"):
            continue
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
        # Делим сумму операции, а не всю её стоимость по первой найденной привязке.
        left = amt
        rows = sorted(allocs[t.id], key=lambda pair: pair[0].id)
        for (_, ob), part in zip(rows, _parts(amt, t.amount, (al.amount_tx for al, _ in rows))):
            key = ("in_clients" if ob.counterparty_kind == "client" else "in_other") if t.direction == "in" else (
                "out_factory" if ob.counterparty_kind == "factory" else "out_deal")
            fact[key][m] += part
            left -= part
        key = t.direction + "_unknown"
        if t.direction == "out" and (t.counterparty_inn or "").strip() in TREASURY_INNS:
            key = "out_tax"
        elif not allocs[t.id] and how != "auto" and code != "none":
            if t.direction == "in":
                key = "in_clients" if code == "clients" else "in_other"
            elif code in ("taxes", "payroll_tax"):
                key = "out_tax"
            elif kinds.get(code) == "opex":
                key = "out_opex"
            else:
                key = {"supplier": "out_factory", "logistics": "out_deal"}.get(code, "out_other")
        if diagnostics is not None:
            if t.id in issues:
                diagnostics["conflicts"] += 1
            if left and key.endswith("_unknown"):
                diagnostics["suggested" if how == "auto" and code != "none" else "unknown"] += left
            if t.direction == "in" and left:
                diagnostics["unallocated"] += left
        fact[key][m] += left
    return fact, no_rate


def _calendar(db: Session, year: int, today: date, *, at=None, vis=None, missing=None, risk=None) -> dict:
    """Неоплаченные остатки активных обязательств по месяцам срока; просроченные — в текущем месяце."""
    from ...models import FinanceObligation
    from .liquidity import cutoff, _paid_in_balance, risk_reason
    from .obligations import effective_on
    obs = [o for o in db.scalars(select(FinanceObligation).where(FinanceObligation.is_active.is_(True),
           FinanceObligation.superseded_by_id.is_(None))) if vis is None or vis.obligation(o)]
    paid = _paid_in_balance(db, [o.id for o in obs], at or cutoff(today))
    cal = defaultdict(lambda: [ZERO] * 12)
    for o in obs:
        rest = (dec(o.amount) or ZERO) - paid[o.id]
        if rest <= 0:
            continue
        on = effective_on(o)
        if on is None:
            continue
        if on < today:
            if not o.legal_due_on:
                continue
            on = today
        if on.year != year:
            continue
        amt = fp._rub(db, rest, o.currency, today)
        if amt is None:
            if missing is not None:
                missing[o.currency] += 1
            continue
        if risk is not None and risk_reason(o, today):
            risk[on.month - 1] += amt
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
    from .access import Visibility
    from .liquidity import cutoff
    vis, at = Visibility(db, user), cutoff(today)
    missing, risk = defaultdict(int), [ZERO] * 12
    diagnostics = dict(conflicts=0, suggested=ZERO, unknown=ZERO, unallocated=ZERO)
    fact, no_rate = _fact(db, year, at, vis, diagnostics)
    cal = _calendar(db, year, today, at=at, vis=vis, missing=missing, risk=risk) if year >= today.year else defaultdict(lambda: [ZERO] * 12)
    vat = vat_forecast(db, user, year, today) if year >= today.year else {"months": [ZERO] * 12, "rows": [], "parts_service": ZERO, "next12": []}
    cal["out_tax"] = [cal["out_tax"][i] + vat["months"][i] for i in range(12)]
    cur_m = today.month if today.year == year else (13 if today.year > year else 0)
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
        row(k, (ITEMS | UNKNOWN)[k], "in", plan[k], fact[k], cal[k])
    row("out", "Выплаты", "out", ptotal(OUTS), total(OUTS, fact), total(OUTS, cal), 0)
    for k in OUTS:
        row(k, (ITEMS | UNKNOWN)[k], "out", plan[k], fact[k], cal[k])
    pin, pout = ptotal(INS), ptotal(OUTS)
    fin, fout = total(INS, fact), total(OUTS, fact)
    cin, cout = total(INS, cal), total(OUTS, cal)
    net_p = [(a - b) if a is not None and b is not None else None for a, b in zip(pin, pout)]
    row("net", "Чистый денежный поток", "net", net_p, [a - b for a, b in zip(fin, fout)], [a - b for a, b in zip(cin, cout)], 0)
    control = []
    for i in range(12):
        actual = fin[i] - fout[i] if i < cur_m else ZERO
        tax = vat["months"][i] if i >= cur_m - 1 else ZERO
        calendar = cin[i] - cout[i] + tax if i >= cur_m - 1 else ZERO
        base = actual + calendar - tax
        control.append({"fact": s(actual), "calendar_net": s(calendar), "vat": s(tax), "base": s(base),
                        "risk": s(risk[i]), "cautious": s(base - risk[i]),
                        "delta": s(base - net_p[i]) if net_p[i] is not None and not (missing or no_rate) else None})
    return {"diagnostics": {k: s(v) if k != "conflicts" else v for k, v in diagnostics.items()},
            "control": control, "missing_calendar": missing, "year": year, "months": fp.MONTHS, "current_month": cur_m, "rows": rows, "items": ITEMS, "no_rate": no_rate,
            "vat": {"months": [s(x) for x in vat["months"]], "next12": vat["next12"], "method": VAT_METHOD,
                    "rows": sorted(vat["rows"], key=lambda r: -float(r["amount"] or 0))[:20]},
            "plan_state": "approved" if v is not None and v.status == "approved" else ("draft" if v is not None else "none"), "method": METHOD}


METHOD = ("Факт — проведённые банковские операции по дате, в рублях по курсу ЦБ на дату; конвертации, сторно и переводы своим компаниям исключены. "
          "Календарь — неоплаченные остатки обязательств из платёжного календаря по месяцу срока (просроченные — в текущем месяце), по курсу ЦБ на сегодня. "
          "Истёкшие прогнозы без договорного срока исключены. Неопределённые суммы выделены отдельно. "
          "Если платёж не привязан к обязательству, календарь может включать его повторно.")



# ---------------------------------------------------------------- D-292: прогноз «НДС к уплате» (решение владельца 05.12, вопрос 2)
def vat_forecast(db: Session, user, year: int, today: date) -> dict:
    """НДС к уплате в бюджет по Берг-Хаус (РФ, 22 %), с сегодняшнего дня до конца года, по месяцам:
    - ГШО — график НДС из утверждённого расчёта выигранной сделки (НДС с авансов и отгрузки минус ввозной НДС, уплаченный на таможне;
      к уплате тремя частями до 28-го числа трёх месяцев после квартала) — тот же расчёт, что в экономике сделки;
    - запчасти и сервис — оценка: 22 % × (выручка − себестоимость) отгрузок квартала, тремя частями в следующем квартале.
    Компании других юрисдикций (Киргизия, Китай) не входят."""
    from ...core.workflow import POST_WIN_STATUSES
    from ...models import Contract, Deal, DealVersion
    from ..execution_service import won_variant
    months = [ZERO] * 12
    rows = []
    from ...models import LegalEntity
    ru = {e.id for e in db.scalars(select(LegalEntity)).all() if (e.country or "").upper() in ("RU", "РФ", "РОССИЯ")} or {x for x in [fp.default_entity_id(db)] if x}
    # НДС РФ: продавец — российская компания группы (основная или второе юрлицо); договор с клиентом важнее продавца сделки
    foreign = {d.id for d in db.scalars(select(Deal).where(Deal.seller_entity_id.is_not(None))).all() if d.seller_entity_id not in ru} if ru else set()
    if ru:
        for c in db.scalars(select(Contract).where(Contract.deal_id.is_not(None), Contract.cp_kind == "client", Contract.own_entity_id.is_not(None))).all():
            if c.own_entity_id in ru:
                foreign.discard(c.deal_id)
            else:
                foreign.add(c.deal_id)
    for d in db.scalars(select(Deal).where(Deal.archived_at.is_(None), Deal.deleted_at.is_(None))).all():
        if d.status not in POST_WIN_STATUSES or d.id in foreign or not d.approved_version_id:
            continue
        ver = db.get(DealVersion, d.approved_version_id)
        v = won_variant(d) if d.variants else None
        res = ((ver.calc_result or {}).get("variants", {}).get(v.id, {}) if (ver and v) else {}).get("base", {}) or {}
        for q in (res.get("vat") or {}).get("budget") or []:
            per = Decimal(str(q.get("amount_rub") or 0)) / Decimal(max(len(q.get("dates") or []), 1))
            for on in q.get("dates") or []:
                dt = on if isinstance(on, date) else date.fromisoformat(str(on)[:10])
                if dt >= today and per and (dt - today).days <= 366:
                    if dt.year == year:
                        months[dt.month - 1] += per.quantize(Decimal("0.01"))
                    rows.append({"title": f"{d.number} · {d.client.name if d.client else ''}", "on": dt.isoformat(), "amount": s(per.quantize(Decimal("0.01"))),
                                 "url": f"/deals/{d.id}?tab=economy", "note": f"НДС за {q.get('quarter', '')[:7]} по расчёту сделки"})
    # запчасти и сервис — оценка по отгрузкам текущего квартала
    ps = ZERO
    if user.can("cost", 1):
        from .plan_pnl import cogs_rows
        q = (today.month - 1) // 3
        q0 = date(today.year, q * 3 + 1, 1)
        rev = [r for r in fp.fact_rows(db, user, year) if r["metric"] == "revenue" and r["line"] in ("parts", "service") and r["amount"] is not None
               and r["on"] >= q0 and (r.get("entity_id") in (None, default))]
        cost = sum((x["amount"] for x in cogs_rows(db, user, year, rev) if x["amount"] is not None and x["line"] in ("parts", "service") and x["on"] >= q0), ZERO)
        base = sum((r["amount"] for r in rev), ZERO) - cost
        if base > 0 and year == today.year:
            ps = (base * VAT_RU_PCT / 100).quantize(Decimal("0.01"))
            for k in range(3):
                mi = q * 3 + 3 + k
                y2, m2 = today.year + mi // 12, mi % 12 + 1
                if y2 == year:
                    months[m2 - 1] += (ps / 3).quantize(Decimal("0.01"))
                rows.append({"title": "Запчасти и сервис — НДС с отгрузок квартала (оценка)", "on": date(y2, m2, 28).isoformat(),
                             "amount": s((ps / 3).quantize(Decimal("0.01"))), "url": "/plan?view=pnl", "note": "22 % × (выручка − себестоимость) отгрузок квартала, 1/3"})
    rows.sort(key=lambda x: x["on"])
    nxt = defaultdict(lambda: ZERO)
    for r in rows:
        nxt[r["on"][:7]] += dec(r["amount"]) or ZERO
    return {"months": months, "rows": rows, "parts_service": ps, "next12": [{"month": k, "amount": s(v)} for k, v in sorted(nxt.items())]}


VAT_METHOD = ("НДС к уплате — только Берг-Хаус (РФ, 22 %); у компаний других юрисдикций свои правила. ГШО — график НДС из утверждённого расчёта сделки: "
              "НДС с авансов и отгрузки минус ввозной НДС на таможне, к уплате тремя частями до 28-го числа трёх месяцев после квартала. "
              "Запчасти и сервис — оценка 22 % × (выручка − себестоимость) отгрузок текущего квартала. Факт — платежи в Казначейство (ЕНП) и статьи «Налоги». "
              "Список — на 12 месяцев вперёд, в таблицу года входят только платежи этого года.")
