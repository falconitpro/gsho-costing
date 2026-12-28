"""D-344: что считать той же банковской операцией.

Номер платёжки не уникален: он повторяется у разных плательщиков, с начала года и у банковских комиссий. Поэтому:
- та же операция — совпадает всё: номер, дата, направление, сумма, контрагент и назначение. Сопоставление один к одному:
  две одинаковые строки выписки — две операции, одна проведённая закрывает только одну из них;
- возможный дубль — номер, направление и сумма те же, а дата, контрагент или назначение отличаются: решает человек;
- всё остальное (в том числе тот же номер с другой суммой) — разные операции.
Одновременную загрузку закрывает блокировка счёта (lock_account): сверка и запись — в одной транзакции.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.clock import msk_date
from ...models import FinanceAccount, FinanceTransaction

BOOKED = (FinanceTransaction.status.in_(("posted", "reversed")), FinanceTransaction.origin_type != "reversal")


def _txt(v: Optional[str]) -> str:
    return " ".join((v or "").split()).lower()


def doc_number(ref: Optional[str]) -> str:
    """Номер документа без даты и счёта: «№ 15 от 01.12.2026, сч. …000777» (выгрузка «в 1С») и «15» (таблица) — один номер."""
    m = re.match(r"^№\s*(.+?) от \d", (ref or "").strip())
    return _txt(m.group(1) if m else ref)


def lock_account(db: Session, account_id: str) -> Optional[FinanceAccount]:
    return db.scalar(select(FinanceAccount).where(FinanceAccount.id == account_id).with_for_update())


def _diff(row: dict, t: FinanceTransaction) -> str:
    out = []
    if row["booked_on"] != msk_date(t.booked_at).isoformat():
        out.append("дата")
    if _txt(row.get("counterparty")) != _txt(t.counterparty_name):
        out.append("контрагент")
    if _txt(row.get("purpose")) != _txt(t.purpose):
        out.append("назначение")
    if _txt(row.get("external_ref")) != _txt(t.external_ref) and not out:
        out.append("запись номера")
    return ", ".join(out)


def classify(db: Session, account_id: str, rows: list[dict]) -> dict[int, tuple[str, str]]:
    """Строки выписки без ошибок → {n: (valid | duplicate | review, причина)}. Смотреть всю выписку сразу: сопоставление один к одному."""
    amounts = {Decimal(r["amount"]) for r in rows}
    if not amounts:
        return {}
    booked = db.scalars(select(FinanceTransaction).where(FinanceTransaction.account_id == account_id, FinanceTransaction.amount.in_(amounts), *BOOKED)
                        .order_by(FinanceTransaction.booked_at, FinanceTransaction.id)).all()
    exact: dict[tuple, list[FinanceTransaction]] = {}
    for t in booked:
        exact.setdefault((_txt(t.external_ref), msk_date(t.booked_at).isoformat(), t.direction, t.amount, _txt(t.counterparty_name), _txt(t.purpose)), []).append(t)
    out: dict[int, tuple[str, str]] = {}
    used: set[str] = set()
    for r in rows:
        same = exact.get((_txt(r.get("external_ref")), r["booked_on"], r["direction"], Decimal(r["amount"]), _txt(r.get("counterparty")), _txt(r.get("purpose"))))
        if same:
            used.add(same.pop(0).id)
            out[r["n"]] = ("duplicate", "")
    near: dict[tuple, list[FinanceTransaction]] = {}
    for t in booked:
        if t.id not in used and t.external_ref:
            near.setdefault((doc_number(t.external_ref), t.direction, t.amount), []).append(t)
    for r in rows:
        if r["n"] in out:
            continue
        like = near.get((doc_number(r.get("external_ref")), r["direction"], Decimal(r["amount"]))) if r.get("external_ref") else None
        if like:
            t = like[0]
            out[r["n"]] = ("review", f"похожа на операцию от {msk_date(t.booked_at):%d.%m.%Y}: номер и сумма те же, отличается {_diff(r, t)}")
        elif r.get("suspect"):
            out[r["n"]] = ("review", r["suspect"])
        else:
            out[r["n"]] = ("valid", "")
    return out


def similar(db: Session, account_id: str, ref: str, direction: str, amount: Decimal, exclude: Iterable[str] = ()) -> Optional[FinanceTransaction]:
    """Проведённая операция счёта с тем же номером, направлением и суммой — для ручного проведения и конвертаций."""
    if not (ref or "").strip():
        return None
    skip, num = set(exclude), doc_number(ref)
    return next((t for t in db.scalars(select(FinanceTransaction).where(FinanceTransaction.account_id == account_id, FinanceTransaction.direction == direction,
                                                                        FinanceTransaction.amount == amount, FinanceTransaction.external_ref != "", *BOOKED))
                 if t.id not in skip and doc_number(t.external_ref) == num), None)
