"""D-290: реестр «УПД и акты» — признание выручки по первичным документам.

Решение владельца 05.12: «УПД и акты будет вносить вручную бухгалтер, бухгалтер по з/п, ФД, ЗГД, а также обмен с 1С и ЭДО».

- Документ = событие признания выручки (FinanceRecognitionEvent, kind=revenue, basis=primary_document) по выигранной сделке ГШО.
  Механизм признания не меняется (D-014); добавлен общий реестр, ввод для ролей бухгалтерии и загрузка из 1С.
- Сумма — **без НДС** (так считается выручка в плане). При загрузке из 1С: «Сумма без НДС», иначе «Сумма» − «НДС».
- Загрузка из 1С — файл Excel/CSV, выгруженный из отчёта или журнала «Реализация (акты, накладные, УПД)». Колонки ищутся по
  названиям: дата, номер, контрагент, ИНН, договор, сумма, НДС, сумма без НДС, валюта. Сделка подбирается:
  1) номер договора или номер сделки в колонке «Договор»/«Основание»; 2) ИНН клиента — если у клиента ровно одна выигранная сделка.
  Иначе строка остаётся «без сделки» — сделку выбирают вручную. Повторная загрузка того же документа не дублирует (ключ —
  ИНН/контрагент + номер + дата).
- ЭДО: когда будет подключён оператор (ждём доступов, D-268), отправленные клиентам УПД пойдут через тот же разбор (`rows_to_preview`).
- Ввод и сторно — ФД, ЗГД, бухгалтер, бухгалтер по зарплате; видят реестр они же и сотрудники с правом «Финансовое планирование».
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import Deal, FinanceRecognitionEvent
from .money import dec, s

DOC_TYPES = ("УПД", "Акт", "Товарная накладная", "Счёт-фактура", "Прочее")
COLS = {
    "date": ("дата", "date", "дата документа"),
    "number": ("номер", "№", "number", "номер документа"),
    "counterparty": ("контрагент", "покупатель", "клиент", "грузополучатель"),
    "inn": ("инн", "инн контрагента", "инн покупателя"),
    "contract": ("договор", "договор контрагента", "основание", "сделка"),
    "amount": ("сумма", "сумма документа", "сумма с ндс", "всего"),
    "vat": ("ндс", "сумма ндс", "в т.ч. ндс"),
    "net": ("сумма без ндс", "без ндс", "стоимость без ндс"),
    "currency": ("валюта", "валюта документа"),
    "kind": ("вид", "вид документа", "тип", "документ"),
}


def can_enter(user) -> bool:
    from ...core.roles import FINANCE_BOOKKEEPING
    return user.has(*FINANCE_BOOKKEEPING)


def can_view(user) -> bool:
    return can_enter(user) or user.can("fin_plan", 1)


# ---------------------------------------------------------------- реестр
def _deal_title(d: Deal) -> str:
    return f"{d.number} · {d.client.name if d.client else ''}".strip(" ·")


def register(db: Session, year: int) -> list[dict]:
    evs = db.scalars(select(FinanceRecognitionEvent).where(FinanceRecognitionEvent.kind == "revenue").order_by(FinanceRecognitionEvent.recognized_on.desc())).all()
    out = []
    for e in evs:
        if e.recognized_on.year != year:
            continue
        d = db.get(Deal, e.deal_id) if e.deal_id else None
        out.append({"id": e.id, "on": e.recognized_on.isoformat(), "type": e.document_type, "number": e.document_number,
                    "date": e.document_date.isoformat() if e.document_date else None, "amount": s(e.amount), "currency": e.currency, "amount_rub": s(e.amount_rub),
                    "deal": _deal_title(d) if d else "", "deal_url": f"/deals/{d.id}?tab=execution" if d else None, "status": e.status,
                    "source": {"manual": "вручную", "import_1c": "из 1С", "edo": "из ЭДО", "planfact": "из план/факта"}.get(e.source_type, e.source_type),
                    "reversal_reason": e.reversal_reason, "comment": e.comment})
    return out


def deal_options(db: Session, q: str) -> list[dict]:
    """Выигранные сделки для выбора в форме (по номеру, клиенту, номеру договора)."""
    from ...core.workflow import POST_WIN_STATUSES
    t = (q or "").strip().lower()
    res = []
    for d in db.scalars(select(Deal).where(Deal.archived_at.is_(None), Deal.deleted_at.is_(None))).all():
        if d.status not in POST_WIN_STATUSES:
            continue
        hay = f"{d.number} {d.client.name if d.client else ''} {d.contract_number or ''} {(d.client.inn if d.client else '') or ''}".lower()
        if t and t not in hay:
            continue
        res.append({"id": d.id, "title": _deal_title(d), "contract": d.contract_number or ""})
        if len(res) >= 30:
            break
    return res


def create(db: Session, user, deal_id: str, doc_type: str, number: str, doc_date: date, amount_net, currency: str, comment: str,
           source: str = "manual", key: Optional[str] = None) -> FinanceRecognitionEvent:
    from . import recognition as rec
    from ...core.workflow import POST_WIN_STATUSES
    if not can_enter(user):
        raise HTTPException(403, "УПД и акты вносят бухгалтер, бухгалтер по зарплате, ФД и ЗГД")
    d = db.get(Deal, deal_id)
    if d is None or d.deleted_at is not None:
        raise HTTPException(404, "Сделка не найдена")
    if d.status not in POST_WIN_STATUSES:
        raise HTTPException(409, "Выручка признаётся по выигранной сделке")
    if doc_type not in DOC_TYPES:
        raise HTTPException(422, "Вид документа: " + ", ".join(DOC_TYPES))
    if not number.strip():
        raise HTTPException(422, "Укажите номер документа")
    key = key or "doc:" + hashlib.sha256(f"{deal_id}|{doc_type}|{number.strip()}|{doc_date}".encode()).hexdigest()[:40]
    dup = db.scalar(select(FinanceRecognitionEvent).where(FinanceRecognitionEvent.idempotency_key == key))
    if dup is not None:
        return dup
    ev = rec.create(db, user, d, {"kind": "revenue", "amount": amount_net, "currency": currency or "RUB", "fx_on": doc_date, "recognized_on": doc_date,
                                  "basis_type": "primary_document", "document_type": doc_type, "document_number": number.strip()[:64],
                                  "document_date": doc_date, "comment": comment}, key)
    ev.source_type = source
    return ev


def reverse(db: Session, user, ev: FinanceRecognitionEvent, reason: str) -> None:
    from . import recognition as rec
    if not can_enter(user):
        raise HTTPException(403, "Сторнирует бухгалтерия, ФД или ЗГД")
    if ev.kind != "revenue":
        raise HTTPException(409, "Это не документ выручки")
    rec.reverse(db, user, ev, reason)


# ---------------------------------------------------------------- загрузка из 1С
def _num(v) -> Optional[Decimal]:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    t = str(v).replace(" ", "").replace(" ", "").replace(",", ".")
    t = re.sub(r"[^\d.\-]", "", t)
    try:
        return Decimal(t) if t else None
    except InvalidOperation:
        return None


def _date(v) -> Optional[date]:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    t = str(v or "").strip()
    for fmt in ("%d.%m.%Y", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime(t[:19] if "%H" in fmt else t[:10], fmt).date()
        except ValueError:
            continue
    return None


def read_table(data: bytes, filename: str) -> list[list]:
    if filename.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        try:
            wb = load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        except Exception:  # noqa: BLE001
            raise HTTPException(422, "Файл не читается как Excel (.xlsx)")
        return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
    for enc in ("utf-8-sig", "cp1251"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise HTTPException(422, "Не удалось прочитать файл: нужен Excel (.xlsx) или CSV")
    dialect = csv.Sniffer().sniff(text[:2000], delimiters=";,\t") if text.strip() else csv.excel
    return [r for r in csv.reader(io.StringIO(text), dialect)]


def _header(rows: list[list]) -> tuple[int, dict]:
    """Строка заголовка — первая, где нашлись дата, номер и сумма; карта колонок по названиям."""
    for i, r in enumerate(rows[:30]):
        names = [str(x or "").strip().lower().replace("ё", "е") for x in r]
        m = {}
        for key, variants in COLS.items():
            for j, n in enumerate(names):
                if n in variants and key not in m and j not in m.values():
                    m[key] = j
        if {"date", "number"} <= set(m) and ({"amount"} & set(m) or {"net"} & set(m)):
            return i, m
    raise HTTPException(422, "Не нашёл заголовок: нужны колонки «Дата», «Номер» и «Сумма» (или «Сумма без НДС»)")


def rows_to_preview(db: Session, rows: list[list], source: str = "import_1c") -> dict:
    from ...core.workflow import POST_WIN_STATUSES
    from ...models import Client, Contract
    hi, m = _header(rows)
    deals = [d for d in db.scalars(select(Deal).where(Deal.archived_at.is_(None), Deal.deleted_at.is_(None))).all() if d.status in POST_WIN_STATUSES]
    by_contract = {}
    for d in deals:
        for k in (d.contract_number, d.number):
            if k and len(k.strip()) >= 3:
                by_contract[k.strip().lower()] = d
    for c in db.scalars(select(Contract).where(Contract.deal_id.is_not(None))).all():
        d = next((x for x in deals if x.id == c.deal_id), None)
        for k in (c.number, c.cp_number):
            if d and k and len(k.strip()) >= 3:
                by_contract.setdefault(k.strip().lower(), d)
    by_inn: dict[str, list] = {}
    for d in deals:
        inn = (d.client.inn if d.client else "") or ""
        if inn:
            by_inn.setdefault(inn.strip(), []).append(d)
    out = []
    g = lambda r, k: (r[m[k]] if k in m and m[k] < len(r) else None)   # noqa: E731
    for i, r in enumerate(rows[hi + 1:], start=hi + 2):
        if not any(x not in (None, "") for x in r):
            continue
        dt, num = _date(g(r, "date")), str(g(r, "number") or "").strip()
        net = _num(g(r, "net"))
        if net is None:
            amt, vat = _num(g(r, "amount")), _num(g(r, "vat")) or Decimal(0)
            net = (amt - vat) if amt is not None else None
        cur = str(g(r, "currency") or "RUB").strip().upper()[:3] or "RUB"
        cur = {"РУБ": "RUB", "RUR": "RUB"}.get(cur, cur)
        inn = re.sub(r"\D", "", str(g(r, "inn") or ""))
        contract = str(g(r, "contract") or "").strip()
        kind_raw = str(g(r, "kind") or "").lower()
        doc_type = "Акт" if "акт" in kind_raw else ("Товарная накладная" if "наклад" in kind_raw else "УПД")
        err = "" if dt and num and net is not None and net > 0 else ("нет даты" if not dt else "нет номера" if not num else "нет суммы")
        deal, how = None, ""
        low = contract.lower()
        for k, d in by_contract.items():
            if k and k in low:
                deal, how = d, "по договору"
                break
        if deal is None and inn and len(by_inn.get(inn, [])) == 1:
            deal, how = by_inn[inn][0], "по ИНН (у клиента одна сделка)"
        key = "1c:" + hashlib.sha256(f"{inn or str(g(r, 'counterparty') or '').lower()}|{num}|{dt}".encode()).hexdigest()[:40]
        exists = db.scalar(select(FinanceRecognitionEvent.id).where(FinanceRecognitionEvent.idempotency_key == key)) is not None
        out.append({"row": i, "date": dt.isoformat() if dt else None, "number": num, "type": doc_type, "counterparty": str(g(r, "counterparty") or "").strip(),
                    "inn": inn, "contract": contract, "amount_net": s(net) if net is not None else None, "currency": cur,
                    "deal_id": deal.id if deal else None, "deal": _deal_title(deal) if deal else "", "match": how, "key": key,
                    "status": "exists" if exists else ("error" if err else ("ready" if deal else "no_deal")), "error": err})
    return {"rows": out, "total": len(out), "ready": sum(1 for x in out if x["status"] == "ready"), "no_deal": sum(1 for x in out if x["status"] == "no_deal"),
            "exists": sum(1 for x in out if x["status"] == "exists"), "errors": sum(1 for x in out if x["status"] == "error")}


def apply(db: Session, user, rows: list[dict], source: str = "import_1c") -> int:
    """Запись выбранных строк предпросмотра (сделка может быть выбрана вручную)."""
    n = 0
    for r in rows:
        if not r.get("deal_id") or r.get("status") in ("exists", "error"):
            continue
        dt = _date(r.get("date"))
        if dt is None:
            continue
        create(db, user, r["deal_id"], r.get("type") or "УПД", str(r.get("number") or ""), dt, r.get("amount_net"), r.get("currency") or "RUB",
               f"загружено из 1С: {r.get('counterparty', '')} {r.get('contract', '')}".strip(), source=source, key=r.get("key"))
        n += 1
    return n
