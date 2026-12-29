"""D-349: «Финансы» → «Анализ и отчёты» — финансовые отчёты за месяц, квартал, полугодие, год или свой период. ФД и ЗГД.

Своих правил расчёта здесь нет: деньги и статьи — txview (D-347), прибыль и план — «План и бюджет» (D-284…D-287), долги — debt,
внутригрупповые — intragroup, остатки — accounts.balance. Каждый отчёт — таблицы одного вида {title, columns, rows}: их одинаково
показывают экран, Excel и PDF, поэтому цифры в файле и на экране не расходятся. Валюты не складываются.
"""
from __future__ import annotations

import html
import io
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...core.clock import MSK, today as msk_today
from ...models import FinanceAccount, FinanceTransaction, FinPlanExplanation
from . import accounts as acc, plan as fp, txview
from .money import ZERO, dec, s

KINDS = {   # код: (название, что внутри)
    "cash": ("Движение денег", "приход и расход по статьям, валюты отдельно"),
    "pnl": ("Доходы и расходы", "расчётная прибыль: отгрузки, себестоимость и подтверждённые статьи"),
    "plan": ("План и факт", "контрактация, выручка и поступления, причины отклонений"),
    "debt": ("Дебиторка и кредиторка", "кто должен, сроки и просрочка на сегодня"),
    "turnover": ("Обороты контрагентов", "крупнейшие плательщики и получатели"),
    "accounts": ("Счета и остатки", "остаток на начало и конец по каждому счёту"),
    "group": ("Расчёты внутри группы", "платежи и долги между компаниями"),
}
ROMAN = ("I", "II", "III", "IV")
MAX_DAYS = 366 * 5 + 1
SIGN = {"RUB": "₽", "USD": "$", "EUR": "€"}
cur_of = lambda c: SIGN.get(c, c)   # noqa: E731
ru = lambda d: d.strftime("%d.%m.%Y")   # noqa: E731


# ---------------------------------------------------------------- период
def _month(d: date, n: int) -> date:
    k = d.year * 12 + d.month - 1 + n
    return date(k // 12, k % 12 + 1, 1)


def _whole_months(a: date, b: date) -> int:
    """Число полных месяцев в периоде; 0 — период не из целых месяцев."""
    n = (b.year - a.year) * 12 + b.month - a.month + 1
    return n if a.day == 1 and (b + timedelta(days=1)).day == 1 else 0


def title_of(a: date, b: date) -> str:
    n = _whole_months(a, b)
    if n == 1:
        return f"{fp.MONTHS[a.month - 1]} {a.year}"
    if n == 3 and a.month % 3 == 1:
        return f"{ROMAN[a.month // 3]} кв. {a.year}"
    if n == 6 and a.month in (1, 7):
        return f"{'I' if a.month == 1 else 'II'} полугодие {a.year}"
    if n == 12 and a.month == 1:
        return f"{a.year} год"
    return f"{ru(a)} – {ru(b)}"


class Period:
    def __init__(self, a: date, b: date, compare: str = "prev"):
        if b < a:
            raise HTTPException(422, "Начало периода позже конца")
        if (b - a).days >= MAX_DAYS or a.year < 2000 or b.year > 2100:
            raise HTTPException(422, "Период отчёта — не больше пяти лет")
        self.a, self.b, self.compare = a, b, compare
        n = _whole_months(a, b)
        self.months = [_month(a, i) for i in range((b.year - a.year) * 12 + b.month - a.month + 1)]
        self.prev: Optional[tuple[date, date]] = None
        if compare == "prev":
            self.prev = (_month(a, -n), a - timedelta(days=1)) if n else (a - timedelta(days=(b - a).days + 1), a - timedelta(days=1))
        elif compare == "year":
            back = lambda d: date(d.year - 1, d.month, min(d.day, 28) if d.month == 2 else d.day)   # noqa: E731
            pb = back(b)
            self.prev = (back(a), (_month(pb, 1) - timedelta(days=1)) if n else pb)

    @property
    def title(self) -> str:
        return title_of(self.a, self.b)

    def dto(self) -> dict:
        return {"from": self.a.isoformat(), "to": self.b.isoformat(), "title": self.title, "compare": self.compare,
                "prev": {"from": self.prev[0].isoformat(), "to": self.prev[1].isoformat(), "title": title_of(*self.prev)} if self.prev else None}


def _slices(a: date, b: date, step: int) -> list[dict]:
    """Отрезки по step месяцев внутри периода."""
    out, d = [], a.replace(day=1)
    if step == 3:
        d = date(a.year, (a.month - 1) // 3 * 3 + 1, 1)
    elif step == 12:
        d = date(a.year, 1, 1)
    while d <= b:
        e = _month(d, step) - timedelta(days=1)
        many = a.year != b.year
        t = f"{fp.MONTHS[d.month - 1]}{f' {d.year}' if many else ''}" if step == 1 else f"{ROMAN[d.month // 3]} кв.{f' {d.year}' if many else ''}" if step == 3 else str(d.year)
        out.append({"from": max(d, a), "to": min(e, b), "title": t})
        d = e + timedelta(days=1)
    return out


# ---------------------------------------------------------------- вид таблиц
def _col(title: str, type_: str = "money", **kw) -> dict:
    return {"title": title, "type": type_, **kw}


def _row(cells: list, level: int = 1, **kw) -> dict:
    return {"cells": [s(c) if isinstance(c, Decimal) else c for c in cells], "level": level, **kw}


def _section(title: str, columns: list, rows: list, empty: str = "Данных за период нет", **kw) -> dict:
    return {"title": title, "columns": columns, "rows": rows, "empty": empty, **kw}


# ---------------------------------------------------------------- отчёты
class Reports:
    """Один запрос — одно чтение операций: все отчёты периода считаются из одного набора."""

    def __init__(self, db: Session, user, vis, p: Period, year_table: bool = False):
        self.db, self.user, self.vis, self.p, self.today = db, user, vis, p, msk_today()
        self.year_table = year_table and p.a.year == p.b.year
        a = min([p.a, *([p.prev[0]] if p.prev else []), *([date(p.b.year, 1, 1)] if self.year_table else [])])
        b = max(p.b, date(p.b.year, 12, 31)) if self.year_table else p.b
        f = txview.Filters(direction=None, origin=None, cp_kind=None, contract=None, internal="hide", date_from=a, date_to=b)
        self.rows, self.hidden, self.catalog = txview.load(db, vis, f)
        self.narrow = False
        self._years: dict = {}
        self._balances: Optional[list] = None

    def between(self, a: date, b: date, rows: Optional[list] = None) -> list:
        return [r for r in (self.rows if rows is None else rows) if a <= r.on <= b]

    @property
    def own(self) -> list:
        return self.between(self.p.a, self.p.b)

    # -------------------------------------------- движение денег
    def cash(self) -> dict:
        p = self.p
        if self.year_table:
            sl = _slices(date(p.b.year, 1, 1), date(p.b.year, 12, 31), 3)
            whole, total_title, title = (date(p.b.year, 1, 1), date(p.b.year, 12, 31)), "Год", f"Движение денег по кварталам {p.b.year} года"
        else:
            m, q = (6, 18) if self.narrow else (12, 24)   # на листе PDF помещается меньше колонок, чем на экране и в Excel
            step = 1 if len(p.months) <= m else 3 if len(p.months) <= q else 12
            sl = _slices(p.a, p.b, step)
            whole, total_title, title = (p.a, p.b), "Итого", f"Движение денег: {p.title}"
        single = len(sl) == 1
        prev = p.prev if not self.year_table else None
        cols = [_col("Статья", "text")] + [_col(x["title"], **{"from": x["from"].isoformat(), "to": x["to"].isoformat(), "on": x["from"] <= p.a and p.b <= x["to"] or p.a <= x["from"] and x["to"] <= p.b})
                                           for x in ([] if single else sl)]
        cols.append(_col(p.title if single else total_title, total=True, **{"from": whole[0].isoformat(), "to": whole[1].isoformat()}))
        if prev:
            cols += [_col(title_of(*prev), prev=True, **{"from": prev[0].isoformat(), "to": prev[1].isoformat()}), _col("Изменение", prev=True)]
        spans = ([] if single else [(x["from"], x["to"]) for x in sl]) + [whole] + ([prev] if prev else [])
        acc_: dict = defaultdict(lambda: [ZERO] * len(spans))
        for r in self.rows:
            if not r.counted:
                continue
            for i, (a, b) in enumerate(spans):
                if a <= r.on <= b:
                    acc_[(r.tx.currency, r.tx.direction, r.code)][i] += r.tx.amount
        main = len(spans) - (2 if prev else 1)
        change = lambda v: v + [v[main] - v[main + 1]] if prev else v   # noqa: E731
        currencies = sorted({k[0] for k in acc_}, key=lambda c: (c != "RUB", c)) or ["RUB"]
        sections = []
        for c in currencies:
            rows, tot = [], {}
            for d, name in (("in", "Поступления"), ("out", "Платежи")):
                items = sorted(((code, v) for (cc, dd, code), v in acc_.items() if cc == c and dd == d), key=lambda x: (-x[1][main], self.catalog[x[0]]["title"]))
                tot[d] = [sum((v[i] for _, v in items), ZERO) for i in range(len(spans))]
                rows.append(_row([name, *change(tot[d])], 0, drill={"flow": d}))
                rows += [_row([self.catalog[code]["title"], *change(v)], 1, drill={"flow": d, "article": code}) for code, v in items]
            rows.append(_row(["Чистый поток", *change([x - y for x, y in zip(tot["in"], tot["out"])])], 0, net=True, drill={}))
            sections.append(_section(f"{title}, {cur_of(c)}", cols, rows if len(rows) > 3 else [], currency=c))
        return {"sections": sections, "notes": ["Только проведённые операции. Дата — дата валютирования, без неё — дата проводки.",
                                                "Переводы между своими счетами, депозиты и конвертация не считаются приходом и расходом; платежи компаниям группы — считаются."]}

    # -------------------------------------------- прибыль, план
    def _monthly(self, kind: str, year: int) -> dict:
        if (kind, year) not in self._years:
            if kind == "pnl":
                from .plan_pnl import report
            else:
                from .plan import report
            self._years[(kind, year)] = report(self.db, self.user, year, self.today)
        return self._years[(kind, year)]

    def _months_note(self) -> list[str]:
        return [] if _whole_months(self.p.a, self.p.b) else ["План и прибыль ведутся по месяцам: взяты целые месяцы, в которые попадает период."]

    @staticmethod
    def _add(vals: list) -> Optional[Decimal]:
        have = [dec(v) for v in vals if v is not None]
        return sum(have, ZERO) if have else None

    def pnl(self) -> dict:
        if not self.user.can("fin_plan", 1):
            return {"sections": [], "notes": ["Нет права «Финансовое планирование» — отчёт о доходах и расходах скрыт."]}
        prev = [_month(self.p.prev[0], i) for i in range((self.p.prev[1].year - self.p.prev[0].year) * 12 + self.p.prev[1].month - self.p.prev[0].month + 1)] if self.p.prev else []
        order, seen = [], set()
        for y in sorted({m.year for m in self.p.months}):
            for r in self._monthly("pnl", y)["rows"]:
                if r["key"] not in seen:
                    seen.add(r["key"])
                    order.append(r)

        def val(key: str, part: str, months: list[date]) -> Optional[Decimal]:
            out = []
            for m in months:
                row = next((x for x in self._monthly("pnl", m.year)["rows"] if x["key"] == key), None)
                out.append(row[part][m.month - 1] if row else None)
            return self._add(out)
        rows, any_ = [], False
        for r in order:
            fact, plan, was = val(r["key"], "fact", self.p.months), val(r["key"], "plan", self.p.months), val(r["key"], "fact", prev)
            any_ = any_ or bool(fact or plan)
            if r["level"] and not (fact or plan or was):
                continue
            rows.append(_row([r["title"], fact, plan, fact - plan if fact is not None and plan is not None else None, *([was] if prev else [])], r["level"],
                             net=r["kind"] in ("gross", "ebit")))
        cols = [_col("Показатель", "text"), _col("Факт", total=True), _col("План"), _col("Отклонение"), *([_col(title_of(*self.p.prev), prev=True)] if prev else [])]
        reps = [self._monthly("pnl", y) for y in sorted({m.year for m in self.p.months})]
        notes = ["Это расчётная прибыль для управления, не бухгалтерская. Выручка — отгрузки без НДС, а не поступившие деньги.",
                 "В расходы входят только статьи, подтверждённые человеком или его правилом; определённые автоматически — нет."]
        if any(not x["can_cost"] for x in reps):
            notes.append("Себестоимость и прибыль скрыты: нет права «Себестоимость».")
        miss, un = sum(x["missing_cogs"] for x in reps), sum(x["unassigned"] for x in reps)
        if miss:
            notes.append(f"По {miss} отгрузкам за год нет себестоимости — прибыль завышена.")
        if un:
            notes.append(f"Списаний за год без подтверждённой статьи: {un} — в расходах их нет, прибыль завышена.")
        return {"sections": [_section(f"Доходы и расходы: {self.p.title}, ₽", cols, rows if any_ else [], "За период нет ни отгрузок, ни подтверждённых расходов, ни плана")],
                "notes": notes + self._months_note(), "url": f"/plan?view=pnl&year={self.p.b.year}"}

    def plan(self) -> dict:
        if not self.user.can("fin_plan", 1):
            return {"sections": [], "notes": ["Нет права «Финансовое планирование» — план и факт скрыты."]}
        rows, any_ = [], False
        for m, name in fp.METRICS.items():
            for ln in (None, *fp.METRIC_LINES[m]):
                got = {"plan": [], "fact": []}
                for mon in self.p.months:
                    x = self._monthly("plan", mon.year)["metrics"][m]
                    src = x["total"] if ln is None else next(z for z in x["lines"] if z["line"] == ln)
                    for k in got:
                        got[k].append(src[k][mon.month - 1])
                plan, fact = self._add(got["plan"]), self._add(got["fact"])
                any_ = any_ or bool(plan or fact)
                rows.append(_row([name if ln is None else fp.LINES[ln], plan, fact, fact - plan if fact is not None and plan is not None else None,
                                  round(float(fact / plan * 100), 1) if plan and fact is not None else None], 0 if ln is None else 1))
        states = {self._monthly("plan", y)["plan_state"] for y in {m.year for m in self.p.months}}
        keys = {(m.year, m.month) for m in self.p.months}
        from .plan_explain import dto
        ex = [dto(self.db, e, self.user) for e in self.db.scalars(select(FinPlanExplanation).where(FinPlanExplanation.year.in_({y for y, _ in keys}))
                                                                  .order_by(FinPlanExplanation.year, FinPlanExplanation.month)).all() if (e.year, e.month) in keys]
        cols = [_col("Показатель", "text"), _col("План"), _col("Факт", total=True), _col("Отклонение"), _col("Выполнение, %", "pct")]
        out = [_section(f"План и факт: {self.p.title}, ₽", cols, rows if any_ else [], "За период нет ни плана, ни факта")]
        if ex:
            out.append(_section("Причины отклонений", [_col("Месяц", "text"), _col("Показатель", "text"), _col("Отклонение, ₽"), _col("Причина", "text"), _col("Ответственный", "text"), _col("Состояние", "text")],
                                [_row([e["month_title"], f"{e['metric_title']} · {e['line_title']}", e["deviation"], ". ".join(x for x in (e["reason_title"], e["comment"]) if x) or "не объяснено",
                                       e["responsible"], e["status_title"]]) for e in ex]))
        notes = [fp.DEFINITIONS["contracting"], fp.DEFINITIONS["revenue"], fp.DEFINITIONS["receipts"]]
        if "none" in states:
            notes.insert(0, "План на этот год не внесён.")
        elif "draft" in states:
            notes.insert(0, "План не утверждён: показан последний черновик.")
        return {"sections": out, "notes": notes + self._months_note(), "url": f"/plan?year={self.p.b.year}"}

    # -------------------------------------------- долги
    def debt(self) -> dict:
        from . import debt
        d = debt.build(self.db, self.user, self.vis, self.today)
        out = []
        for k, name in (("in", "Нам должны"), ("out", "Мы должны")):
            rows = [_row(["Всего", c, t["remaining"], t["overdue"], None], 0) for c, t in sorted(d["totals"][k].items(), key=lambda kv: (kv[0] != "RUB", kv[0]))]
            rows += [_row([g["title"], c, t["remaining"], t["overdue"], g["max_days_overdue"] or None]) for g in d["groups"] if g["direction"] == k for c, t in g["by_currency"].items()]
            out.append(_section(f"{name} на {ru(self.today)}", [_col("Контрагент", "text"), _col("Валюта", "text"), _col("Остаток долга", total=True), _col("Просрочено"), _col("Дней просрочки", "int")],
                                rows, "Открытых долгов нет"))
        notes = ["Долги показаны на сегодня, а не на конец прошлого периода: историю остатков долга CRM не хранит.", *d["notes"][:2]]
        if d["undated"]:
            notes.append(f"Без срока оплаты: {len(d['undated'])} — в таблицу не входят.")
        return {"sections": out, "notes": notes, "url": "/finance?tab=debt"}

    # -------------------------------------------- контрагенты, счета, группа
    def turnover(self) -> dict:
        from . import turnover as tn
        rows = self.own
        tot = txview.totals_of(rows)
        items = [_row([g["title"], g["inn"], t["currency"], t["in"], t["out"], t["net"], t["n_in"] + t["n_out"], date.fromisoformat(g["last"]).strftime("%d.%m.%Y")], 1,
                      url=f"/finance?tab=turnover&per=range&since={self.p.a}&till={self.p.b}", who=g["key"])
                 for g in tn.counterparties(rows, tot[0]["currency"] if tot else "RUB") for t in g["totals"]]
        head = [_row(["Всего", "", t["currency"], t["in"], t["out"], t["net"], t["n_in"] + t["n_out"], ""], 0) for t in tot]
        cols = [_col("Контрагент", "text"), _col("ИНН", "text"), _col("Валюта", "text"), _col("Приход"), _col("Расход"), _col("Разница"), _col("Операций", "int"), _col("Последняя", "text")]
        return {"sections": [_section(f"Обороты контрагентов: {self.p.title}", cols, head + items, "Операций за период нет")],
                "notes": ["Обороты по банковским операциям; это не долг: поставки и акты в них не учтены."],
                "url": f"/finance?tab=turnover&per=range&since={self.p.a}&till={self.p.b}"}

    def balances(self) -> list[dict]:
        """Остаток на начало и конец по каждому счёту. Нет подтверждённого остатка раньше этой даты — None, а не ноль."""
        if self._balances is None:
            p = self.p
            start = datetime.combine(p.a, time(0), tzinfo=MSK)
            end = min(datetime.combine(p.b + timedelta(days=1), time(0), tzinfo=MSK), datetime.now(timezone.utc))
            out = []
            T = FinanceTransaction
            for a in self.db.scalars(select(FinanceAccount).order_by(FinanceAccount.title)).all():
                if not self.vis.account(a):
                    continue
                mv = dict(self.db.execute(select(T.direction, func.coalesce(func.sum(T.amount), 0)).where(
                    T.account_id == a.id, T.status.in_(acc.MOVING), T.booked_at > start, T.booked_at <= end).group_by(T.direction)).all())
                if not mv and ((a.archived_on and a.archived_on < p.a) or (a.opened_on and a.opened_on > p.b)):
                    continue   # закрыт до периода или открыт после; дата открытия в карточке бывает позже первых выписок — смотрим и на движения
                x, y = acc.balance(self.db, a, start), acc.balance(self.db, a, end)
                out.append({"id": a.id, "title": a.title, "currency": a.currency, "start": x["value"], "end": y["value"], "in": dec(mv.get("in", 0)), "out": dec(mv.get("out", 0))})
            self._balances = out
        return self._balances

    def accounts(self) -> dict:
        bs = self.balances()
        by: dict = defaultdict(list)
        for b in bs:
            by[b["currency"]].append(b)
        rows = []
        whole = lambda v, k: None if any(x[k] is None for x in v) else sum((x[k] for x in v), ZERO)   # noqa: E731
        differ = 0
        for c, v in sorted(by.items(), key=lambda kv: (kv[0] != "RUB", kv[0])):
            rows.append(_row([f"Всего, {cur_of(c)}", whole(v, "start"), whole(v, "in"), whole(v, "out"), whole(v, "end")], 0))
            for x in v:
                rows.append(_row([x["title"], x["start"], x["in"], x["out"], x["end"]], 1, drill={"account": x["id"], "own": "1"}))
                differ += x["start"] is not None and x["end"] is not None and x["start"] + x["in"] - x["out"] != x["end"]
        cols = [_col("Счёт", "text"), _col("На начало", "balance"), _col("Поступило"), _col("Списано"), _col("На конец", "balance", total=True)]
        notes = ["Здесь учтены все движения по счёту, в том числе переводы между своими счетами, депозиты и конвертация.",
                 "«Нет данных» — на эту дату нет подтверждённого входящего остатка."]
        if differ:
            notes.append(f"Счетов, где внутри периода внесён новый остаток, не равный расчётному: {differ} — проверьте полноту выписок.")
        return {"sections": [_section(f"Счета и остатки: {self.p.title}", cols, rows, "Счетов нет")], "notes": notes, "url": "/finance?tab=liquidity"}

    def group(self) -> dict:
        from . import intragroup, turnover as tn
        rows = [r for r in self.own if r.code == "group"]
        pay = [_row([g["title"], t["currency"], t["in"], t["out"], t["net"], t["n_in"] + t["n_out"]], 1, who=g["key"], url=f"/finance?tab=turnover&per=range&since={self.p.a}&till={self.p.b}")
               for g in tn.counterparties(rows, "RUB") for t in g["totals"]]
        d = intragroup.build(self.db, self.vis, self.today)
        return {"sections": [
            _section(f"Платежи компаниям группы: {self.p.title}", [_col("Компания", "text"), _col("Валюта", "text"), _col("Получено"), _col("Оплачено"), _col("Разница"), _col("Операций", "int")], pay,
                     "Операций со статьёй «Компании группы» за период нет"),
            _section(f"Долги по договорам на {ru(self.today)}", [_col("Кто должен", "text"), _col("Кому", "text"), _col("Валюта", "text"), _col("Сальдо", total=True)],
                     [_row([b["debtor"], b["creditor"], b["currency"], b["net"]]) for b in d["balances"]], "Открытых долгов между компаниями группы нет")],
            "notes": ["Долги считаются по обязательствам из договоров и заказов, а не по выпискам.", *d["warnings"][:5]], "url": "/finance?tab=intragroup"}

    # -------------------------------------------- экран
    def view(self, kind: str) -> dict:
        if kind not in KINDS:
            raise HTTPException(404, "Такого отчёта нет")
        return {"kind": kind, "title": KINDS[kind][0], "period": self.p.dto(), "url": "", **getattr(self, kind)()}

    def tiles(self) -> dict:
        now = {t["currency"]: t for t in txview.totals_of(self.own)}
        was = {t["currency"]: t for t in txview.totals_of(self.between(*self.p.prev))} if self.p.prev else {}
        cs = sorted({*now, *was}, key=lambda c: (c != "RUB", c)) or ["RUB"]
        z = {"in": "0.00", "out": "0.00", "net": "0.00", "n_in": 0, "n_out": 0}
        ends: dict = defaultdict(lambda: {"sum": ZERO, "unknown": 0, "accounts": 0})
        for b in self.balances():
            e = ends[b["currency"]]
            e["accounts"] += 1
            if b["end"] is None:
                e["unknown"] += 1
            else:
                e["sum"] += b["end"]
        return {"flows": [{"currency": c, "now": {k: now.get(c, z)[k] for k in z}, "prev": {k: was.get(c, z)[k] for k in z} if self.p.prev else None} for c in cs],
                "end": [{"currency": c, "value": None if e["unknown"] else s(e["sum"]), "unknown": e["unknown"], "accounts": e["accounts"]}
                        for c, e in sorted(ends.items(), key=lambda kv: (kv[0] != "RUB", kv[0]))]}

    def warnings(self) -> list[dict]:
        out = []
        span = f"per=range&since={self.p.a}&till={self.p.b}"
        bad = [b for b in self.balances() if b["end"] is None or b["start"] is None]
        if bad:
            out.append({"text": f"Нет подтверждённого остатка на начало или конец периода: {len(bad)} из {len(self.balances())} сч.", "url": "/finance?tab=liquidity", "action": "К счетам"})
        rows = self.own
        posted = [r for r in rows if r.counted]
        if not posted:
            out.append({"text": "Нет проведённых внешних операций. Проверьте полноту выписок за период.",
                        "url": f"/finance?tab=operations&{span}&own=1", "action": "К операциям"})
        auto = sum(1 for r in posted if r.how == "auto" and r.code != "none")
        none = sum(1 for r in posted if r.code == "none")
        if auto:
            out.append({"text": f"Статьи определены автоматически: {auto} из {len(posted)} оп. Проверьте их: в прибыль входят только подтверждённые.", "url": f"/finance?tab=operations&{span}", "action": "К операциям"})
        if none:
            out.append({"text": f"Без статьи: {none} оп.", "url": f"/finance?tab=operations&{span}&article=none", "action": "Назначить"})
        wait = [r for r in rows if r.tx.status in ("draft", "needs_reconciliation")]
        for st, name in (("draft", "Черновики"), ("needs_reconciliation", "Требуют сверки")):
            n = sum(1 for r in wait if r.tx.status == st)
            if n:
                out.append({"text": f"{name}: {n} оп. — в суммы не вошли.", "url": f"/finance?tab=operations&{span}&tx_status={st}", "action": "Открыть"})
        if self.p.b >= self.today:
            out.append({"text": "Период ещё не закончился — итоги изменятся.", "url": "", "action": ""})
        return out

    def overview(self) -> dict:
        cash = self.cash()
        last = None if self.own else self.db.scalar(select(func.max(FinanceTransaction.booked_at)).where(
            FinanceTransaction.status == "posted", FinanceTransaction.booked_at < datetime.combine(self.p.a, time(0), tzinfo=MSK)))
        return {"period": self.p.dto(), "count": len(self.own), "last": last.astimezone(MSK).date().isoformat() if last else None, "year_table": self.year_table, "tiles": self.tiles(), "cash": cash, "warnings": self.warnings(),
                "reports": [{"kind": k, "title": t, "hint": h} for k, (t, h) in KINDS.items()]}

    # -------------------------------------------- пакет
    def _pack(self, kinds: list[str]) -> list[dict]:
        self.year_table = False   # в файле — сам период, а не весь год
        return [self.view(k) for k in kinds]

    def xlsx(self, kinds: list[str]) -> tuple[bytes, int]:
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
        from .export import HEAD, Book, num, safe
        b, n, notes = Book(), 0, []
        soft = PatternFill("solid", fgColor="F2F4F7")
        for v in self._pack(kinds):
            ws = b.wb.create_sheet(v["title"][:31])
            widths: dict = {}
            for sec in v["sections"]:
                if ws.max_row > 1:
                    ws.append([])
                ws.append([sec["title"]])
                ws.cell(ws.max_row, 1).font = Font(bold=True, size=13)
                ws.append([c["title"] for c in sec["columns"]])
                for cell in ws[ws.max_row]:
                    cell.font, cell.fill, cell.alignment = Font(bold=True, color="FFFFFF"), HEAD, Alignment(wrap_text=True, vertical="top")
                if not sec["rows"]:
                    ws.append([sec["empty"]])
                for r in sec["rows"]:
                    n += 1
                    ws.append([("нет данных" if c["type"] == "balance" else "") if x is None else num(x) if c["type"] in ("money", "balance", "pct", "int") else safe(x) for x, c in zip(r["cells"], sec["columns"])])
                    for cell, c in zip(ws[ws.max_row], sec["columns"]):
                        if c["type"] in ("money", "balance"):
                            cell.number_format, cell.alignment = "#,##0.00", Alignment(horizontal="right")
                        elif c["type"] == "text":
                            cell.alignment = Alignment(wrap_text=True, vertical="top", indent=r["level"] if cell.column == 1 else 0)
                        if r["level"] == 0:
                            cell.font, cell.fill = Font(bold=True), soft
                for i, c in enumerate(sec["columns"], 1):
                    widths[i] = max(widths.get(i, 0), 44 if i == 1 else 18 if c["type"] != "text" else 40 if c["title"] == "Причина" else 16)
            for i, w in widths.items():
                ws.column_dimensions[get_column_letter(i)].width = w
            ws.freeze_panes = "B1"
            ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            notes += [f"{v['title']}: {x}" for x in v["notes"]]
        prev = title_of(*self.p.prev) if self.p.prev else ""
        b.notes("report", self.user, {"период": self.p.title, "сравнение": prev}, [*[f"Перед выпуском: {w['text']}" for w in self.warnings()], *notes], [], False)
        return b.bytes(), n

    def pdf(self, kinds: list[str]) -> tuple[bytes, int]:
        import pymupdf
        e = html.escape
        n = 0

        def show(x, c: dict) -> str:
            if x is None or x == "":
                return "нет данных" if c["type"] == "balance" else "—" if c["type"] != "text" else ""
            if c["type"] in ("money", "balance"):
                if not Decimal(str(x)) and c["type"] == "money":
                    return "—"
                return f"{Decimal(str(x)).quantize(Decimal(1)):,}".replace(",", "\u00a0").replace("-", "−")
            return e(str(x).replace(".", ",") if c["type"] == "pct" else str(x))
        self.narrow = True
        body, warn = [], self.warnings()
        for i, v in enumerate(self._pack(kinds)):
            body.append(f"<h2{' class=\"brk\"' if i else ''}>{e(v['title'])}</h2>")
            for j, sec in enumerate(v["sections"]):
                long = j and len(v["sections"][j - 1]["rows"]) > 15   # заголовок не остаётся внизу страницы без своей таблицы
                body.append(f"<h3{' class=\"brk\"' if long else ''}>{e(sec['title'])}</h3>")
                if not sec["rows"]:
                    body.append(f"<p class='muted'>{e(sec['empty'])}</p>")
                    continue
                rows = sec["rows"][:PDF_ROWS]
                n += len(rows)
                cls = lambda c: "" if c["type"] == "text" else " class='num'"   # noqa: E731
                head = "<tr>" + "".join(f"<th{cls(c)}>{e(c['title'])}</th>" for c in sec["columns"]) + "</tr>"
                trs = [f"<tr class='l{r['level']}'>" + "".join(f"<td{cls(c)}>{show(x, c)}</td>" for x, c in zip(r["cells"], sec["columns"])) + "</tr>" for r in rows]
                body.append("<table>" + head + "".join(trs) + "</table>")
                if len(sec["rows"]) > PDF_ROWS:
                    body.append(f"<p class='muted'>Показаны первые {PDF_ROWS} строк из {len(sec['rows'])}; все — в пакете Excel.</p>")
            body += [f"<p class='muted'>{e(x)}</p>" for x in v["notes"]]
        prev = f" · сравнение: {title_of(*self.p.prev)}" if self.p.prev else ""
        alert = "<div class='warn'><p><b>Перед выпуском отчёта</b></p>" + "".join(f"<p>{e(w['text'])}</p>" for w in warn) + "</div>" if warn else ""
        doc = f"""<style>{PDF_CSS}</style><h1>Финансовые отчёты: {e(self.p.title)}</h1>
<p class='muted'>ООО «БЕРГ-ХАУС»{e(prev)} · суммы округлены до единиц валюты · сформирован {datetime.now(MSK):%d.%m.%Y %H:%M}, {e(self.user.display_name)}</p>{alert}{''.join(body)}"""
        story, buf = pymupdf.Story(html=doc), io.BytesIO()
        w = pymupdf.DocumentWriter(buf)
        page = pymupdf.paper_rect("a4-l")
        more = 1
        while more:
            dev = w.begin_page(page)
            more, _ = story.place(page + (36, 32, -36, -36))
            story.draw(dev)
            w.end_page()
        w.close()
        out = pymupdf.open("pdf", buf.getvalue())
        for i, pg in enumerate(out, 1):
            pg.insert_text((page.width - 70, page.height - 18), f"{i} / {len(out)}", fontsize=8, color=(.4, .4, .4))
        return out.tobytes(garbage=3, deflate=True), n


PDF_ROWS = 200
PDF_CSS = """body{font-family:sans-serif;font-size:9pt} h1{font-size:16pt;margin:0 0 4pt} h2{font-size:13pt;margin:10pt 0 2pt} .brk{page-break-before:always}
h3{font-size:10pt;margin:8pt 0 2pt} p{margin:2pt 0} table{border-collapse:collapse;width:100%;margin:3pt 0} th{text-align:left;color:#444444}
td,th{border-bottom:0.5pt solid #cccccc;padding:3pt 4pt;vertical-align:top} .num{text-align:right} .l0 td{font-weight:bold} .muted{color:#666666;font-size:8pt}
.warn{color:#8a5a00;margin:5pt 0}"""
