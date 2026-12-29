"""D-348: «Финансы» → «Обороты» — приход и расход по контрагентам для ФД и ЗГД.

Те же отбор и правила сумм, что на странице «Операции» (txview): только проведённые операции, валюты не складываются,
переводы между своими счетами, депозиты и конвертация не считаются приходом и расходом.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.roles import Role
from ...models import Contract
from . import access, txview
from .money import ZERO, s

KIND = {"client": "клиент", "factory": "поставщик", "other": "прочий контрагент", "own": "компания группы", "person": "физлицо", "none": "без карточки"}


def can_view(user) -> bool:
    return access.can_read(user) and user.has(Role.FD, Role.GD)


def require_view(user) -> None:
    access.require_read(user)
    if not can_view(user):
        raise HTTPException(403, "Обороты и финансовые отчёты открыты финансовому директору и ЗГД")


def _main(f, totals: list[dict]) -> str:
    return f.currency or (totals[0]["currency"] if totals else "RUB")


def _turn(g: dict, cur: str) -> Decimal:
    m = next((t for t in g["totals"] if t["currency"] == cur), None)
    return Decimal(m["in"]) + Decimal(m["out"]) if m else ZERO


def _rank(gs: list[dict], cur: str) -> list[dict]:
    return sorted(gs, key=lambda g: (-_turn(g, cur), -sum(Decimal(t["in"]) + Decimal(t["out"]) for t in g["totals"]), g["title"]))


def counterparties(rows: list, cur: str) -> list[dict]:
    last: dict[str, date] = {}
    for r in rows:   # строки идут от новых к старым
        last.setdefault(r.key, r.on)

    def extra(r) -> dict:
        m = r.match or {}
        kind = txview.kind_of(r)
        return {"inn": txview.inn_of(r.key, r.tx), "url": m.get("url") or "", "kind": kind, "kind_title": KIND.get(kind, ""),
                "card": f"{m['kind']}:{m['id']}" if m.get("id") else "", "last": last[r.key].isoformat()}
    return _rank(txview.groups_of(rows, lambda r: r.key, lambda r: r.party or "Не указан", extra), cur)


def listing(rows: list, hidden: list, f) -> dict:
    totals = txview.totals_of(rows)
    cur = _main(f, totals)
    return {"currency": cur, "totals": totals, "count": len(rows), "hidden": len(hidden), "items": counterparties(rows, cur)}


def detail(db: Session, vis, rows: list, hidden: list, catalog: dict, f) -> dict:
    """Итоги выбранных контрагентов и разрезы: месяцы, статьи, договоры, сами контрагенты."""
    totals = txview.totals_of(rows)
    cur = _main(f, totals)
    cids = {r.tx.contract_id for r in rows if r.tx.contract_id}
    cs = {c.id: c for c in db.scalars(select(Contract).where(Contract.id.in_(cids))).all()} if cids else {}

    def cname(r) -> str:
        c = cs.get(r.tx.contract_id or "")
        if c is None:
            return "Без договора"
        return f"№ {c.cp_number or c.number}" if vis.contract(c.id) else "Договор без доступа"
    months = txview.groups_of(rows, lambda r: r.on.strftime("%Y-%m-01"), lambda r: r.on.strftime("%m.%Y"))
    return {"count": len(rows), "not_counted": sum(1 for r in rows if not r.counted), "currency": cur, "totals": totals,
            "hidden": {"count": len(hidden), "totals": txview.totals_of(hidden)},
            "first": rows[-1].on.isoformat() if rows else None, "last": rows[0].on.isoformat() if rows else None,
            "series": txview.series(rows, f, cur), "months": sorted(months, key=lambda g: g["key"], reverse=True),
            "categories": _rank(txview.groups_of(rows, lambda r: r.code, lambda r: catalog[r.code]["title"]), cur),
            "contracts": _rank(txview.groups_of(rows, lambda r: r.tx.contract_id or "", cname,
                                                lambda r: {"url": f"/legal?tab=contracts&open={r.tx.contract_id}" if r.tx.contract_id and vis.contract(r.tx.contract_id) else ""}), cur),
            "counterparties": counterparties(rows, cur)}


def running(rows: list) -> dict[str, str]:
    """Нарастающий итог по валюте от первой операции отбора; непроведённые его не меняют."""
    acc: dict[str, Decimal] = defaultdict(lambda: ZERO)
    out = {}
    for r in reversed(rows):
        if r.counted:
            acc[r.tx.currency] += r.tx.amount if r.tx.direction == "in" else -r.tx.amount
        out[r.tx.id] = s(acc[r.tx.currency])
    return out


# ---------------------------------------------------------------- выгрузка
def workbook(db: Session, vis, user, rows: list, hidden: list, catalog: dict, f) -> bytes:
    from .export import MAX_ROWS, Book, num
    d = detail(db, vis, rows, hidden, catalog, f)
    ru = lambda x: date.fromisoformat(x).strftime("%d.%m.%Y")   # noqa: E731
    flat = lambda gs: [{**g, **t} for g in gs for t in g["totals"]]   # noqa: E731
    money = [("Валюта", lambda r: r["currency"], 8), ("Приход", lambda r: num(r["in"]), 18), ("Расход", lambda r: num(r["out"]), 18),
             ("Разница", lambda r: num(r["net"]), 18), ("Операций", lambda r: r["n_in"] + r["n_out"], 10)]
    b = Book()
    b.sheet("Обороты", [("Контрагент", lambda r: r["title"], 46), ("ИНН", lambda r: r["inn"], 14), ("Тип", lambda r: r["kind_title"], 20), *money,
                        ("Последняя операция", lambda r: ru(r["last"]), 14)], flat(d["counterparties"]))
    if f.cp_keys:   # выбраны контрагенты — полная выписка по ним
        bal = running(rows)
        items = txview.dtos(db, rows[:MAX_ROWS], catalog)
        b.sheet("Операции", [
            ("Дата", lambda r: ru(r["on"]), 12), ("Контрагент", lambda r: r["party"], 40), ("ИНН", lambda r: r["party_inn"], 14),
            ("Назначение", lambda r: r["purpose"], 80), ("Статья", lambda r: r["category"]["title"], 28),
            ("Приход", lambda r: num(r["amount"]) if r["direction"] == "in" else "", 16), ("Расход", lambda r: num(r["amount"]) if r["direction"] == "out" else "", 16),
            ("Валюта", lambda r: r["currency"], 8), ("Нарастающий итог", lambda r: num(bal[r["id"]]), 18), ("Счёт", lambda r: r["account_title"], 26),
            ("Документ", lambda r: r["external_ref"], 26),
            ("Договор", lambda r: (r["contract"] or {}).get("cp_number") or (r["contract"] or {}).get("number") or "" if vis.contract(r["contract_id"]) else "", 20),
            ("Учтена в суммах", lambda r: r["counted"], 12)], items)
    b.sheet("По месяцам", [("Месяц", lambda r: r["title"], 12), *money], flat(d["months"]))
    b.sheet("По статьям", [("Статья", lambda r: r["title"], 40), *money], flat(d["categories"]))
    b.sheet("По договорам", [("Договор", lambda r: r["title"], 40), *money], flat(d["contracts"]))
    names = "; ".join(g["title"] for g in d["counterparties"][:20]) if f.cp_keys else "все"
    b.notes("turnover", user, {**{k: v for k, v in f.as_dict().items() if k != "cp_key"}, "контрагенты": names}, [
        "Суммы — только проведённые операции: без черновиков, сторно, сторнированных и отозванных",
        "Валюты не складываются. Дата — дата валютирования, без неё — дата проводки по Москве",
        "Нарастающий итог — приход минус расход от первой операции отбора; это не долг: поставки и акты в нём не учтены",
        *(["Переводы между своими счетами, депозиты и конвертация не показаны"] if hidden else []),
    ], [], len(rows) > MAX_ROWS)
    return b.bytes()
