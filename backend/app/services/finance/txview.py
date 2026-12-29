"""D-347: страница «Операции» — один набор фильтров для списка, итогов, графиков и выгрузки.

Итоги считают только проведённые операции: без черновиков, сторно, сторнированных и отозванных. Валюты не складываются.
Внутренние перемещения (свои счета, депозиты, конвертация) — не приход и не расход: их сумма показывается отдельно.
Дата операции — дата валютирования, без неё — дата проводки по Москве (как в «План и факт»).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Optional

from fastapi import HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import Contract, FinanceAccount, FinanceAllocation, FinanceObligation, FinanceTransaction
from ..counterparty_groups import guess as group_guess
from . import categories as cat
from . import counterparties as cps
from . import transactions as txs
from .money import ZERO, s
from .planfact import tx_date

MAX_GROUPS = 1000


def _amount(v: Optional[str]) -> Optional[Decimal]:
    if not (v or "").strip():
        return None
    try:
        d = Decimal(v.replace(" ", "").replace("\u00a0", "").replace(",", "."))
    except InvalidOperation:
        raise HTTPException(422, "Сумма в фильтре — число, например 100000")
    if not d.is_finite():
        raise HTTPException(422, "Сумма в фильтре — число, например 100000")
    return d


class Filters:
    """Параметры запроса, общие для списка, итогов, выгрузки и массового назначения статьи. Несколько значений — через запятую."""

    def __init__(self, account_id: Optional[str] = None, status: Optional[str] = None, direction: Optional[str] = Query(None, pattern="^(in|out)$"),
                 currency: Optional[str] = None, unallocated: bool = False, date_from: Optional[date] = None, date_to: Optional[date] = None, search: str = "",
                 include_withdrawn: bool = False, origin: Optional[str] = Query(None, pattern="^(manual|legacy|reversal)$"),
                 category: Optional[str] = None, cp_kind: Optional[str] = Query(None, pattern="^(client|factory|other|own|person|none)$"),
                 cp_key: Optional[str] = None, contract: Optional[str] = Query(None, pattern="^(yes|no)$"),
                 amount_min: Optional[str] = None, amount_max: Optional[str] = None, internal: str = Query("show", pattern="^(show|hide|auto|only)$"),
                 contract_id: Optional[str] = None):
        self.accounts = {x for x in (account_id or "").split(",") if x}
        self.status, self.direction, self.currency = status, direction, currency.upper() if currency else None
        self.unallocated, self.date_from, self.date_to, self.search = unallocated, date_from, date_to, (search or "").strip().lower()
        self.include_withdrawn, self.origin = include_withdrawn, origin
        self.categories = {x for x in (category or "").split(",") if x}
        self.cp_kind, self.cp_key, self.contract, self.internal = cp_kind, cp_key, contract, internal
        self.amount_min, self.amount_max = _amount(amount_min), _amount(amount_max)
        self.cp_keys = {x for x in (cp_key or "").split("|") if x}   # несколько контрагентов — через «|»: в ключах этого знака не бывает
        self.contract_id = contract_id or None

    def as_dict(self) -> dict:
        d = {"account_id": ",".join(sorted(self.accounts)), "category": ",".join(sorted(self.categories)), "status": self.status, "direction": self.direction,
             "currency": self.currency, "unallocated": self.unallocated, "date_from": self.date_from and self.date_from.isoformat(),
             "date_to": self.date_to and self.date_to.isoformat(), "search": self.search, "include_withdrawn": self.include_withdrawn, "origin": self.origin,
             "cp_kind": self.cp_kind, "cp_key": self.cp_key, "contract": self.contract, "amount_min": self.amount_min and str(self.amount_min),
             "amount_max": self.amount_max and str(self.amount_max), "internal": self.internal, "contract_id": self.contract_id}
        return {k: v for k, v in d.items() if v not in (None, "", False)}


class Row:
    __slots__ = ("tx", "on", "match", "skip", "payee", "key", "party", "used", "leg", "code", "how", "internal", "counted")


def _party(tx, match: Optional[dict], payee: str) -> str:
    return (match or {}).get("name") or payee or cps.clean_name(tx.counterparty_name)


def load(db: Session, vis, f: Filters) -> tuple[list[Row], list[Row], dict]:
    """→ (операции по фильтру, скрытые внутренние, статьи). Сначала отбор в базе, затем — по вычисляемым признакам."""
    stmt = select(FinanceTransaction)
    for col, val in ((FinanceTransaction.status, f.status), (FinanceTransaction.direction, f.direction), (FinanceTransaction.currency, f.currency)):
        if val:
            stmt = stmt.where(col == val)
    if f.accounts:
        stmt = stmt.where(FinanceTransaction.account_id.in_(f.accounts))
    if not f.include_withdrawn:
        stmt = stmt.where(FinanceTransaction.withdrawn_at.is_(None))
    if f.origin == "legacy":
        stmt = stmt.where(FinanceTransaction.origin_type.like("%_legacy"))
    elif f.origin:
        stmt = stmt.where(FinanceTransaction.origin_type == f.origin)
    if f.contract:
        stmt = stmt.where(FinanceTransaction.contract_id.is_not(None) if f.contract == "yes" else FinanceTransaction.contract_id.is_(None))
    if f.contract_id:
        stmt = stmt.where(FinanceTransaction.contract_id == f.contract_id)
    if f.amount_min is not None:
        stmt = stmt.where(FinanceTransaction.amount >= f.amount_min)
    if f.amount_max is not None:
        stmt = stmt.where(FinanceTransaction.amount <= f.amount_max)
    dated = []
    for t in db.scalars(stmt.order_by(FinanceTransaction.booked_at.desc(), FinanceTransaction.created_at.desc())).all():
        on = tx_date(t)
        if (f.date_from and on < f.date_from) or (f.date_to and on > f.date_to) or not vis.transaction(t):
            continue
        dated.append((t, on))
    dated.sort(key=lambda x: x[1], reverse=True)   # сортировка устойчивая: внутри дня — прежний порядок
    who = cps.resolve(db, [{"counterparty_inn": t.counterparty_inn, "counterparty_name": t.counterparty_name, "purpose": t.purpose, "direction": t.direction}
                           for t, _ in dated], "counterparty_name")
    ids = [t.id for t, _ in dated]
    used = txs.allocated(db, ids)
    kinds: dict[str, str] = {}
    for tid, kind in db.execute(select(FinanceAllocation.transaction_id, FinanceObligation.counterparty_kind)
                                .join(FinanceObligation, FinanceObligation.id == FinanceAllocation.obligation_id)
                                .where(FinanceAllocation.status.in_(("provisional", "confirmed")))).all():
        kinds.setdefault(tid, kind or "other")
    rs = cat.Resolver(db)
    shown, hidden = [], []
    for (t, on), w in zip(dated, who):
        r = Row()
        r.tx, r.on, r.match, r.skip, r.payee, r.used, r.leg = t, on, w["match"], w["skip"], w["payee"], used[t.id], t.id in rs.legs
        r.key, r.party = cat.cp_key(t, w["payee"]), _party(t, w["match"], w["payee"])
        r.code, r.how = rs.of(t, w["match"], w["skip"], r.key, kinds.get(t.id, ""))
        r.internal = r.code in cat.INTERNAL
        r.counted = t.status == "posted" and t.origin_type != "reversal" and not t.reversed_by_id and t.withdrawn_at is None
        if f.unallocated and (r.leg or not r.counted or not cat.needs_work(r.code, r.how, r.used, t.amount)):
            continue
        if f.cp_keys and r.key not in f.cp_keys or f.categories and r.code not in f.categories:
            continue
        if f.cp_kind and kind_of(r) != f.cp_kind:
            continue
        if f.search and not _found(f.search, r):
            continue
        # auto: выбрали статью или контрагента сами — внутренние не прячем: иначе выбор «Депозиты» показал бы пустой список
        if r.internal and (f.internal == "hide" or f.internal == "auto" and not f.categories and not f.cp_keys):
            hidden.append(r)
        elif f.internal != "only" or r.internal:
            shown.append(r)
    return shown, hidden, rs.catalog


def kind_of(r: Row) -> str:
    return (r.match or {}).get("kind") or ("own" if r.skip == "own" else "person" if r.skip == "person" else "none")


def inn_of(key: str, tx) -> str:
    """ИНН контрагента для показа. У {VO…} в выписке стоит ИНН банка-посредника — его контрагенту не приписываем."""
    return "" if key.startswith("fx:") else tx.counterparty_inn or ""


def _found(q: str, r: Row) -> bool:
    t = r.tx
    if q in " ".join([r.party, t.counterparty_name, t.counterparty_inn or "", t.purpose, t.external_ref, t.note]).lower():
        return True
    num = q.replace(" ", "").replace("\u00a0", "").replace(",", ".")
    return num.replace(".", "", 1).isdigit() and str(t.amount).startswith(num)


def dtos(db: Session, rows: list[Row], catalog: dict) -> list[dict]:
    titles = {a.id: a.title for a in db.scalars(select(FinanceAccount)).all()}
    cids = {r.tx.contract_id for r in rows if r.tx.contract_id}
    cs = {c.id: c for c in db.scalars(select(Contract).where(Contract.id.in_(cids))).all()} if cids else {}
    out = []
    for r in rows:
        x = txs.tx_dto(r.tx, r.used, titles.get(r.tx.account_id or "", ""), r.leg)
        c = cs.get(r.tx.contract_id or "")
        x.update({"counterparty": r.match, "cp_skip": r.skip, "cp_payee": r.payee, "on": r.on.isoformat(), "party": r.party, "cp_key": r.key, "party_inn": inn_of(r.key, r.tx),
                  "category": {"code": r.code, "title": catalog[r.code]["title"], "how": r.how}, "internal": r.internal, "counted": r.counted,
                  "can_remember": cat.can_remember(r.tx),
                  "contract": {"id": c.id, "number": c.number, "cp_number": c.cp_number, "unconfirmed": bool(c.unconfirmed),
                               "url": f"/legal?tab=contracts&open={c.id}"} if c else None})
        if not r.match:
            x["cp_group_hint"] = group_guess(r.tx.purpose or "", r.tx.counterparty_name or "")
        out.append(x)
    return out


# ---------------------------------------------------------------- итоги
def totals_of(rows: list[Row]) -> list[dict]:
    """По валютам: приход, расход, разница; рубль первым, затем по обороту."""
    acc: dict[str, dict] = defaultdict(lambda: {"in": ZERO, "out": ZERO, "n_in": 0, "n_out": 0})
    for r in rows:
        if r.counted:
            b = acc[r.tx.currency]
            b[r.tx.direction] += r.tx.amount
            b["n_" + r.tx.direction] += 1
    order = sorted(acc.items(), key=lambda kv: (kv[0] != "RUB", -(kv[1]["in"] + kv[1]["out"])))
    return [{"currency": c, "in": s(b["in"]), "out": s(b["out"]), "net": s(b["in"] - b["out"]), "n_in": b["n_in"], "n_out": b["n_out"]} for c, b in order]


def day_totals(rows: list[Row], days: set[date]) -> dict[str, list[dict]]:
    by: dict[date, list[Row]] = defaultdict(list)
    for r in rows:
        if r.on in days:
            by[r.on].append(r)
    return {d.isoformat(): totals_of(v) for d, v in by.items()}


def groups_of(rows: list[Row], key, title, extra=None) -> list[dict]:
    by: dict[str, list[Row]] = {}
    for r in rows:
        by.setdefault(key(r), []).append(r)
    out = []
    for k, v in by.items():
        out.append({"key": k, "title": title(v[0]), "count": len(v), "totals": totals_of(v), **(extra(v[0]) if extra else {})})
    return out


def _bucket(d: date, step: str) -> tuple[date, date]:
    if step == "day":
        return d, d
    if step == "week":
        a = d - timedelta(days=d.weekday())
        return a, a + timedelta(days=6)
    a = d.replace(day=1)
    return a, (a + timedelta(days=32)).replace(day=1) - timedelta(days=1)


def series(rows: list[Row], f: Filters, currency: str) -> dict:
    """Приход и расход по дням, неделям или месяцам — по длине периода; пустые отрезки тоже показаны."""
    pts = [r for r in rows if r.counted and r.tx.currency == currency]
    if not pts:
        return {"step": "month", "currency": currency, "points": []}
    a, b = f.date_from or min(r.on for r in pts), f.date_to or max(r.on for r in pts)
    days = (b - a).days + 1
    step = "day" if days <= 31 else "week" if days <= 100 else "month"
    acc: dict[date, dict] = {}
    d = a
    while d <= b and len(acc) < 400:
        x, y = _bucket(d, step)
        acc[x] = {"from": max(x, a), "to": min(y, b), "in": ZERO, "out": ZERO}
        d = y + timedelta(days=1)
    for r in pts:
        k = _bucket(r.on, step)[0]
        if k in acc:
            acc[k][r.tx.direction] += r.tx.amount
    return {"step": step, "currency": currency,
            "points": [{"from": p["from"].isoformat(), "to": p["to"].isoformat(), "in": s(p["in"]), "out": s(p["out"])} for p in acc.values()]}


def summary(db: Session, rows: list[Row], hidden: list[Row], catalog: dict, f: Filters) -> dict:
    totals = totals_of(rows)
    main = f.currency or (totals[0]["currency"] if totals else "RUB")
    titles = {a.id: a.title for a in db.scalars(select(FinanceAccount)).all()}

    def rank(gs: list[dict]) -> list[dict]:
        def turn(g):
            m = next((t for t in g["totals"] if t["currency"] == main), None)
            return -(Decimal(m["in"]) + Decimal(m["out"])) if m else ZERO
        return sorted(gs, key=lambda g: (turn(g), g["title"]))
    cp = rank(groups_of(rows, lambda r: r.key, lambda r: r.party or "Не указан",
                      lambda r: {"inn": inn_of(r.key, r.tx), "url": (r.match or {}).get("url") or ""}))
    return {"count": len(rows), "not_counted": sum(1 for r in rows if not r.counted), "currency": main, "totals": totals,
            "hidden": {"count": len(hidden), "totals": totals_of(hidden)}, "series": series(rows, f, main),
            "categories": rank(groups_of(rows, lambda r: r.code, lambda r: catalog[r.code]["title"])),
            "counterparties": cp[:MAX_GROUPS], "counterparties_total": len(cp),
            "accounts": rank(groups_of(rows, lambda r: r.tx.account_id or "", lambda r: titles.get(r.tx.account_id or "", "Счёт не указан")))}


# ---------------------------------------------------------------- выгрузка
def workbook(db: Session, user, rows: list[Row], catalog: dict, f: Filters) -> bytes:
    from .export import MAX_ROWS, Book, num
    items = dtos(db, rows[:MAX_ROWS], catalog)
    how = {"manual": "указана вручную", "rule": "правило контрагента", "auto": "определена автоматически"}
    status = {"posted": "проведена", "draft": "черновик", "needs_reconciliation": "требует сверки", "reversed": "сторнирована"}
    b = Book()
    b.sheet("Операции", [
        ("Дата", lambda r: date.fromisoformat(r["on"]).strftime("%d.%m.%Y"), 12), ("Счёт", lambda r: r["account_title"], 26),
        ("Контрагент", lambda r: r["party"], 40), ("ИНН", lambda r: r["party_inn"], 14), ("Статья", lambda r: r["category"]["title"], 28),
        ("Как определена", lambda r: how[r["category"]["how"]], 22),
        ("Приход", lambda r: num(r["amount"]) if r["direction"] == "in" else "", 16), ("Расход", lambda r: num(r["amount"]) if r["direction"] == "out" else "", 16),
        ("Валюта", lambda r: r["currency"], 8), ("Назначение", lambda r: r["purpose"], 80), ("Номер документа", lambda r: r["external_ref"], 16),
        ("Договор", lambda r: (r["contract"] or {}).get("number") or "", 20), ("Не разнесено", lambda r: num(r["unallocated"]), 16),
        ("Состояние", lambda r: status.get(r["status"], r["status"]), 16)], items)
    tot = [{"what": g["title"], "n": g["count"], **t} for g in summary(db, rows, [], catalog, f)["categories"] for t in g["totals"]]
    b.sheet("По статьям", [("Статья", lambda r: r["what"], 40), ("Валюта", lambda r: r["currency"], 8), ("Приход", lambda r: num(r["in"]), 18),
                          ("Расход", lambda r: num(r["out"]), 18), ("Операций", lambda r: r["n_in"] + r["n_out"], 10)], tot)
    b.notes("transactions", user, f.as_dict(), [
        "«По статьям» — только проведённые операции: без черновиков, сторно, сторнированных и отозванных",
        "Валюты не складываются. Дата — дата валютирования, без неё — дата проводки по Москве",
        "Переводы между своими счетами, депозиты и конвертация — не приход и не расход компании",
    ], [], len(rows) > MAX_ROWS)
    return b.bytes()
