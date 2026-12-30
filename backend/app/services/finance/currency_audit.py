"""Только чтение: реквизиты, счёт и валюта строки. Упоминание курса в договоре само по себе не ошибка."""
import re
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from ...models import BankProfile, FinanceAccount, LegalProfile
from .accounts import mask
from .statement_formats import currency_of
from .money import s


def encoded(b):
    if not b or (b.country or "").strip().upper() not in ("", "RU", "RUS", "РОССИЯ", "РФ", "RUSSIA", "РОССИЙСКАЯ ФЕДЕРАЦИЯ"):
        return ""
    return currency_of(b.account or "")


def mismatch(b, a=None):
    code = encoded(b)
    if not b:
        return "Нет банковских реквизитов"
    if code and code != b.currency:
        return f"Номер счёта: {code}, реквизиты: {b.currency}"
    if a and a.currency != b.currency:
        return f"Реквизиты: {b.currency}, финансовый счёт: {a.currency}"
    return ""


def guard(db, a, *, lock=False):
    stmt = select(BankProfile).where(BankProfile.id == a.bank_profile_id)
    b = db.scalar(stmt.with_for_update().execution_options(populate_existing=True) if lock else stmt)
    if reason := mismatch(b, a):
        raise HTTPException(409, reason + ". Проверьте валюту в банке и реквизитах. История не изменена.")


def transfer_hint(t):
    # Формат MT103: не путать рублёвый эквивалент с суммой самого перевода.
    m = re.search(r"[МM][ТT]103.{0,120}?сумма\s+([\d, ]+\.\d{2})\s+([A-Z]{3})\b", t.purpose or "", re.I)
    if m and m[2].upper() != t.currency and Decimal(m[1].replace(",", "").replace(" ", "")) == t.amount:
        return f"МТ103: та же сумма в {m[2].upper()}, запись в {t.currency}"
    return ""


def check_transaction(db, tx):
    if not tx.account_id:
        return
    account = db.get(FinanceAccount, tx.account_id)
    guard(db, account, lock=True)
    if tx.currency != account.currency or transfer_hint(tx):
        raise HTTPException(409, "Проверьте валюту операции по исходной выписке")


def profiles(db, vis, txs):
    pairs = db.execute(select(BankProfile, LegalProfile).join(LegalProfile, LegalProfile.id == BankProfile.profile_id)
                       .where(LegalProfile.owner_kind == "own", LegalProfile.is_active.is_(True), BankProfile.status == "active"))
    profiles = {b.id: b for b, p in pairs if vis.entity(p.owner_id)}
    accs = {a.id: a for a in db.scalars(select(FinanceAccount)) if vis.account(a)}
    used = {a.bank_profile_id for a in accs.values()}
    rows, index = [], {}
    for a in [*accs.values(), None]:
        banks = [profiles.get(a.bank_profile_id)] if a else [b for k, b in profiles.items() if k not in used]
        for b in banks:
            row = {"id": a.id if a else None, "title": (a.title if a else b.bank_name) + " " + (mask(b.account) if b else ""),
                   "account": a.currency if a else None, "profile": b.currency if b else None, "encoded": encoded(b),
                   "issue": mismatch(b, a), "count": 0, "in": Decimal(0), "out": Decimal(0), "alerts": 0}
            if a:
                index[a.id] = row
            rows.append(row)
    issues = {}
    for t in txs:
        r = index.get(t.account_id)
        if not r:
            continue
        r["count"] += 1
        if t.currency == r["account"]:
            r[t.direction] += t.amount
        reason = transfer_hint(t) or ("Валюта операции отличается от счёта" if t.currency != r["account"] else "")
        if reason or r["issue"]:
            issues[t.id] = " · ".join(filter(None, (r["issue"], reason)))
            r["alerts"] += 1
    for r in rows:
        r["in"], r["out"] = s(r["in"]), s(r["out"])
    return rows, issues, accs
