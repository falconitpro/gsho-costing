"""D-287: финансовое планирование, этап 5 — бюджет доходов и расходов (БДР).

Строки БДР:
- **Выручка** по направлениям — та же, что в «Выручка план/факт» (отгрузка без НДС).
- **Себестоимость** проданного — только при праве «Себестоимость»:
  * ГШО — себестоимость базового сценария утверждённого расчёта по выигранному предложению × та же доля, что и выручка
    (по документу — пропорционально сумме документа к цене сделки);
  * запчасти — закупочная себестоимость строки заявки × отгруженное количество;
  * сервис — запчасти по закупочной цене и часы × ставка ФОТ по закрытому наряду (если ставка задана; иначе — «нет данных»).
- **Валовая маржа** = выручка − себестоимость.
- **Постоянные расходы** по статьям — банковские операции-расходы, которым присвоена статья (бухгалтер, ФД, ЗГД).
  Операции, разнесённые на обязательства (оплата заводам, логистика по сделкам), — это себестоимость, в статьи не попадают.
  Переводы между своими счетами и компаниями группы (ИНН собственной компании) исключены. Валюта — по курсу ЦБ на дату операции.
- **Операционная прибыль** = валовая маржа − постоянные расходы. **Прочие расходы** (налоги, проценты) — отдельно, ниже.
- План — строки версии плана: себестоимость по направлениям (`cogs`) и статьи (`opex`); пустая ячейка — «план не задан».
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import FinBudgetItem, FinBudgetRule, FinPlanLine, FinTxBudget
from ...core.clock import msk_date
from ..deal_service import audit
from . import plan as fp
from .money import ZERO, dec, s

DEFAULT_ITEMS = [("payroll", "Оплата труда (ФОТ)", "opex", 10), ("payroll_tax", "Налоги и взносы с ФОТ", "opex", 20), ("rent", "Аренда офиса и склада", "opex", 30),
                 ("office", "Офис и хозяйственные расходы", "opex", 40), ("transport", "Транспорт и ГСМ", "opex", 50), ("it", "Связь, IT и программы", "opex", 60),
                 ("marketing", "Маркетинг, выставки, реклама", "opex", 70), ("travel", "Командировки", "opex", 80), ("bank", "Банковские расходы", "opex", 90),
                 ("legal", "Юридические и консультационные услуги", "opex", 100), ("other_opex", "Прочие операционные расходы", "opex", 110),
                 ("taxes", "Налоги (кроме НДС и взносов)", "other", 200), ("interest", "Проценты по кредитам", "other", 210), ("other", "Прочие расходы", "other", 220)]


def ensure_items(db: Session) -> None:
    """Стенд и тесты (схема — create_all): стартовый справочник, как в migrations/091."""
    if db.scalar(select(FinBudgetItem.code).limit(1)) is None:
        # параллельные запросы при первом открытии: вставка без конфликта (иначе — 500 на дубле ключа)
        from sqlalchemy.dialects.postgresql import insert
        db.execute(insert(FinBudgetItem).values([{"code": c, "title": t, "kind": k, "sort": so, "is_active": True} for c, t, k, so in DEFAULT_ITEMS])
                   .on_conflict_do_nothing(index_elements=["code"]))
        db.flush()


def items(db: Session, active_only: bool = True) -> list[FinBudgetItem]:
    ensure_items(db)
    q = select(FinBudgetItem).order_by(FinBudgetItem.sort, FinBudgetItem.title)
    if active_only:
        q = q.where(FinBudgetItem.is_active.is_(True))
    return list(db.scalars(q).all())


# ---------------------------------------------------------------- операции-расходы
def _own_inns(db: Session) -> set[str]:
    from ...models import LegalProfile
    return {p.tax_number.strip() for p in db.scalars(select(LegalProfile).where(LegalProfile.owner_kind == "own")).all() if (p.tax_number or "").strip()}


def cp_key(tx) -> str:
    inn = (tx.counterparty_inn or "").strip()
    return f"inn:{inn}" if inn else ("name:" + " ".join((tx.counterparty_name or "").lower().split()))[:255]


def expense_txs(db: Session, year: int) -> list:
    """Проведённые списания года без разнесения на обязательства, кроме конвертаций, сторно и переводов своим компаниям."""
    from ...models import FinanceAllocation, FinanceTransaction
    from .planfact import tx_date
    y0, y1 = datetime(year, 1, 1, tzinfo=timezone.utc), datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    allocated = set(db.scalars(select(FinanceAllocation.transaction_id).where(FinanceAllocation.status.in_(("provisional", "confirmed")))).all())
    from .categories import not_expense
    own = _own_inns(db)
    allocated |= not_expense(db)   # D-347: человек указал статью вне бюджета — возврат займа, поставщик, компания группы
    out = []
    for t in db.scalars(select(FinanceTransaction).where(FinanceTransaction.direction == "out", FinanceTransaction.status == "posted",
                                                         FinanceTransaction.booked_at >= y0 - timedelta(days=3),
                                                         FinanceTransaction.booked_at < y1 + timedelta(days=3))).all():
        if t.id in allocated or t.withdrawn_at is not None or t.reversed_by_id or t.origin_type in ("fx", "reversal") or (t.counterparty_inn or "").strip() in own:
            continue
        if tx_date(t).year != year:
            continue
        out.append(t)
    return out


def unassigned(db: Session, year: int, limit: int = 300) -> dict:
    ensure_items(db)
    from .planfact import tx_date
    have = set(db.scalars(select(FinTxBudget.transaction_id)).all())
    rules = {r.cp_key: r.item_code for r in db.scalars(select(FinBudgetRule)).all()}
    rows = [t for t in expense_txs(db, year) if t.id not in have]
    rows.sort(key=lambda t: tx_date(t), reverse=True)
    return {"total": len(rows), "items": [{"id": t.id, "on": tx_date(t).isoformat(), "amount": s(dec(t.amount)), "currency": t.currency,
                                           "counterparty": t.counterparty_name, "inn": t.counterparty_inn, "purpose": (t.purpose or "")[:300],
                                           "suggested": rules.get(cp_key(t))} for t in rows[:limit]]}


def assign(db: Session, user, tx_ids: list[str], item_code: str, remember: bool) -> int:
    from ...models import FinanceTransaction
    ensure_items(db)
    it = db.get(FinBudgetItem, item_code)
    if it is None or not it.is_active:
        raise HTTPException(422, "Статья не найдена")
    n = 0
    for tid in tx_ids or []:
        t = db.get(FinanceTransaction, tid)
        if t is None or t.direction != "out":
            raise HTTPException(422, "Операция не найдена или это не списание")
        row = db.get(FinTxBudget, tid)
        if row is None:
            db.add(FinTxBudget(transaction_id=tid, item_code=item_code, auto=False, assigned_by=user.id))
        else:
            row.item_code, row.auto, row.assigned_by, row.assigned_at = item_code, False, user.id, datetime.now(timezone.utc)
        if remember:
            k = cp_key(t)
            r = db.get(FinBudgetRule, k)
            if r is None:
                db.add(FinBudgetRule(cp_key=k, item_code=item_code, created_by=user.id))
            else:
                r.item_code = item_code
        db.flush()   # сессия без autoflush: следующая операция того же контрагента должна увидеть правило
        n += 1
    audit(db, user.id, None, "fin_budget", item_code, "assign", after={"count": n, "remember": remember})
    return n


def auto_assign(db: Session, year: Optional[int] = None) -> int:
    """Запомненные статьи — новым операциям тех же контрагентов (фоновое задание и перед отчётом)."""
    from ...core.clock import today as msk_today
    from .categories import can_remember
    from .counterparties import is_fx
    y = year or msk_today().year
    rules = {r.cp_key: r.item_code for r in db.scalars(select(FinBudgetRule)).all()}
    if not rules:
        return 0
    have = set(db.scalars(select(FinTxBudget.transaction_id)).all())
    n = 0
    for t in expense_txs(db, y):
        if t.id not in have and cp_key(t) in rules and can_remember(t) and not is_fx(t.purpose):
            db.add(FinTxBudget(transaction_id=t.id, item_code=rules[cp_key(t)], auto=True))
            n += 1
    db.flush()
    return n


# ---------------------------------------------------------------- себестоимость проданного
def _deal_cost(db: Session, d) -> Optional[Decimal]:
    from ...models import DealVersion
    from ..execution_service import won_variant
    v = won_variant(d) if d.variants else None
    ver = db.get(DealVersion, d.approved_version_id) if d.approved_version_id else None
    res = ((ver.calc_result or {}).get("variants", {}).get(v.id, {}) if (ver and v) else {}).get("base", {}) or {}
    c = res.get("cost_total_rub")
    return dec(c) if c is not None else None


def cogs_rows(db: Session, user, year: int, revenue_rows: list[dict]) -> list[dict]:
    """Себестоимость к строкам выручки (те же даты и направления). Без суммы — «нет данных»."""
    from ...models import Deal, PartRequestLine, PartShipment, PartShipmentLine, WorkOrder
    from ...api.workplace import _price
    from ..service_stock import cost as wo_cost
    out = []
    y0, y1 = date(year, 1, 1), date(year, 12, 31)
    deals = {}
    for r in revenue_rows:
        if r["line"] != "gsho" or not r["url"].startswith("/deals/"):
            continue
        did = r["url"].split("/")[2].split("?")[0]
        if did not in deals:
            d = db.get(Deal, did)
            deals[did] = (d, _deal_cost(db, d) if d else None, dec(_price(d)) if d and _price(d) is not None else None)
        d, cost, price = deals[did]
        amt = (cost * r["amount"] / price).quantize(Decimal("0.01")) if cost is not None and price and r["amount"] is not None else None
        out.append({"line": "gsho", "on": r["on"], "amount": amt})
    q = (select(PartShipment, PartShipmentLine, PartRequestLine).join(PartShipmentLine, PartShipmentLine.shipment_id == PartShipment.id)
         .join(PartRequestLine, PartRequestLine.id == PartShipmentLine.request_line_id).where(PartShipment.shipped_on >= y0, PartShipment.shipped_on <= y1))
    for sh, sl, rl in db.execute(q).all():
        c = (rl.calc or {}).get("cost")
        out.append({"line": "parts", "on": sh.shipped_on, "amount": (dec(c) * dec(sl.qty)).quantize(Decimal("0.01")) if c is not None and sl.qty else None})
    for wo in db.scalars(select(WorkOrder).where(WorkOrder.status == "closed", WorkOrder.billing == "client", WorkOrder.closed_at.is_not(None))).all():
        on = msk_date(wo.closed_at)
        if not (y0 <= on <= y1):
            continue
        c = wo_cost(db, wo)
        if c.get("basis") == "snapshot":
            out.append({"line": "service", "on": on, "amount": dec(c["rub_total"])})
            continue
        parts = [fp._rub(db, v, cur, on) for cur, v in (c.get("parts") or {}).items()]
        amt = None if c.get("parts_missing_price") or c.get("labor") is None or any(x is None for x in parts) else (sum(parts, ZERO) + dec(c["labor"])).quantize(Decimal("0.01"))
        out.append({"line": "service", "on": on, "amount": amt})
    return out


# ---------------------------------------------------------------- отчёт БДР
def report(db: Session, user, year: int, today: date) -> dict:
    ensure_items(db)
    auto_assign(db, year)
    v = fp.current_version(db, year)
    sales = fp.report(db, user, year, today)
    cur_m = sales["current_month"]
    can_cost = user.can("cost", 1)
    plan = defaultdict(lambda: [None] * 12)
    if v is not None:
        for pl in db.scalars(select(FinPlanLine).where(FinPlanLine.version_id == v.id, FinPlanLine.metric.in_(("cogs", "opex")),
                                                       FinPlanLine.entity_key == "", FinPlanLine.manager_key == "")).all():
            plan[(pl.metric, pl.line)][pl.month - 1] = dec(pl.amount)
    rows: list[dict] = []

    def add(key, title, kind, p: list, f: list, level=1, missing=0):
        f = [x if i < cur_m else None for i, x in enumerate(f)]
        tp = fp._sum(p)
        tf = sum((x for x in f if x is not None), ZERO)
        tp_ytd = fp._sum(p[:cur_m])
        rows.append({"key": key, "title": title, "kind": kind, "level": level, "plan": [s(x) for x in p], "fact": [s(x) for x in f],
                     "year_plan": s(tp), "ytd_plan": s(tp_ytd), "ytd_fact": s(tf), "deviation": s(tf - tp_ytd) if tp_ytd is not None else None, "missing": missing})

    rev = sales["metrics"]["revenue"]
    rev_tot_p = [dec(x) for x in rev["total"]["plan"]]
    rev_tot_f = [dec(x) or ZERO for x in rev["total"]["fact"]]
    add("revenue", "Выручка (без НДС)", "revenue", rev_tot_p, rev_tot_f, 0)
    for ln in rev["lines"]:
        add(f"revenue:{ln['line']}", ln["title"], "revenue", [dec(x) for x in ln["plan"]], [dec(x) or ZERO for x in ln["fact"]], 1)
    cogs_tot_f, cogs_tot_p, missing_cogs = [ZERO] * 12, [None] * 12, 0
    if can_cost:
        crow = cogs_rows(db, user, year, [r for r in fp.fact_rows(db, user, year) if r["metric"] == "revenue" and r["amount"] is not None])
        by = defaultdict(lambda: [ZERO] * 12)
        miss = defaultdict(int)
        for r in crow:
            if r["amount"] is None:
                miss[r["line"]] += 1
                continue
            by[r["line"]][r["on"].month - 1] += r["amount"]
        for ln in fp.METRIC_LINES["revenue"]:
            p = plan[("cogs", ln)]
            for i in range(12):
                cogs_tot_f[i] += by[ln][i]
                if p[i] is not None:
                    cogs_tot_p[i] = (cogs_tot_p[i] or ZERO) + p[i]
        missing_cogs = sum(miss.values())
        add("cogs", "Себестоимость проданного", "cogs", cogs_tot_p, cogs_tot_f, 0, missing_cogs)
        for ln in fp.METRIC_LINES["revenue"]:
            add(f"cogs:{ln}", fp.LINES[ln], "cogs", plan[("cogs", ln)], by[ln], 1, miss[ln])
        gm_p = [(a - b) if a is not None and b is not None else None for a, b in zip(rev_tot_p, cogs_tot_p)]
        add("gross", "Валовая маржа (расчётная)", "gross", gm_p, [a - b for a, b in zip(rev_tot_f, cogs_tot_f)], 0, missing_cogs)
        # Отдельная справка: документ не доказывает полноту себестоимости поставки.
        # Не складываем с оценкой и не объявляем прибыль закрытой по одному документу.
        from ...models import Deal, FinanceRecognitionEvent as E
        from ...core.workflow import POST_WIN_STATUSES
        docs = db.execute(select(E.kind, E.recognized_on, E.amount_rub).join(Deal, Deal.id == E.deal_id)
                          .where(Deal.status.in_(POST_WIN_STATUSES), Deal.archived_at.is_(None), Deal.deleted_at.is_(None),
                                 E.status == "posted", E.basis_type == "primary_document",
                                 E.recognized_on.between(date(year, 1, 1), min(today, date(year, 12, 31))))).all()
        for kind, title in (("revenue", "Выручка ГШО по первичным документам"), ("expense", "Расходы ГШО по первичным документам")):
            values = [None] * 12
            for k, on, amt in docs:
                if k == kind:
                    values[on.month - 1] = (values[on.month - 1] or ZERO) + amt
            add(f"doc:{kind}", title + " (справочно)", "documents", [None] * 12, values, 0)
            if not any(x is not None for x in values):
                rows[-1]["ytd_fact"] = None
    # постоянные и прочие расходы по статьям
    from .planfact import tx_date
    fact_items = defaultdict(lambda: [ZERO] * 12)
    no_rate = 0
    tx_by_id = {t.id: t for t in expense_txs(db, year)}
    for link in db.scalars(select(FinTxBudget)).all():
        t = tx_by_id.get(link.transaction_id)
        if t is None:
            continue
        on = tx_date(t)
        amt = fp._rub(db, t.amount, t.currency, on)
        if amt is None:
            no_rate += 1
            continue
        fact_items[link.item_code][on.month - 1] += amt
    its = items(db, active_only=False)
    for kind, title in (("opex", "Постоянные расходы"), ("other", "Прочие расходы")):
        group = [i for i in its if i.kind == kind and (i.is_active or any(fact_items[i.code]))]
        gp, gf = [None] * 12, [ZERO] * 12
        for i in group:
            p = plan[("opex", i.code)]
            for k in range(12):
                gf[k] += fact_items[i.code][k]
                if p[k] is not None:
                    gp[k] = (gp[k] or ZERO) + p[k]
        add(kind, title, kind, gp, gf, 0)
        for i in group:
            add(f"{kind}:{i.code}", i.title, kind, plan[("opex", i.code)], fact_items[i.code], 1)
        if kind == "opex" and can_cost:
            g = next(r for r in rows if r["key"] == "gross")
            gp2 = [dec(x) for x in g["plan"]]
            gf2 = [dec(x) or ZERO for x in g["fact"]]
            add("ebit", "Операционная прибыль (расчётная)", "ebit", [(a - b) if a is not None and b is not None else None for a, b in zip(gp2, gp)],
                [a - b for a, b in zip(gf2, gf)], 0, missing_cogs)
    un = unassigned(db, year, limit=0)["total"]
    return {"year": year, "months": fp.MONTHS, "current_month": cur_m, "rows": rows, "can_cost": can_cost, "unassigned": un, "no_rate": no_rate,
            "missing_cogs": missing_cogs, "plan_state": sales["plan_state"], "version": sales["version"], "method": METHOD}


METHOD = ("БДР оперативный, не закрытая прибыль. Справочные строки по первичным документам ГШО показаны по дате признания и не прибавляются к итогам. "
          "Выручка — отгрузка без НДС (как в «Выручка план/факт»). Себестоимость — по утверждённому расчёту сделки в той же доле, что выручка; запчасти — "
          "закупочная себестоимость отгруженных строк; сервис — запчасти и часы × ставка ФОТ. Постоянные расходы — банковские списания со статьёй; оплаты "
          "заводам и по сделкам (разнесённые на обязательства) — это себестоимость, в статьи не входят; переводы своим компаниям исключены.")
