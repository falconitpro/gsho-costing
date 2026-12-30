"""Импорт банковской выписки (docs/finance/04, раздел 8): preview → confirm.

Форматы (D-247): 1С (1CClientBankExchange — «Выгрузка в 1С» СберБизнеса, ВТБ, Альфы, Т-Банка, Точки и др.), MT940 (SWIFT),
ISO 20022 camt.053 (XML) — services/finance/statement_formats.py; таблицы CSV (`;`, `,`, табуляция; UTF-8 или Windows-1251),
XLSX, XLS (в том числе HTML-таблица с расширением .xls), одна строка — одна операция. Колонки таблицы распознаются по заголовкам
(Дата, Сумма / Приход–Расход / Сумма по дебету–кредиту, Контрагент, Назначение, Номер документа, Валюта), двухуровневые заголовки
(«Счёт: Дебет | Кредит» СберБизнеса) склеиваются; сопоставление можно задать явно. PDF — понятная ошибка с подсказкой.

- preview ничего не проводит; повтор того же файла по счёту, уже подтверждённого, — предупреждение;
- дубль — совпадает вся операция, а не только номер; похожие строки — «возможный дубль», решает человек (D-344, dedup.py);
- confirm создаёт проведённые операции (`origin_type=bank_import`) только из выбранных валидных строк, повтор — тот же результат;
- валюта строки, если указана, должна совпадать с валютой счёта.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Optional
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import Contract, FinanceAccount, FinanceImportBatch, FinanceTransaction
from ..deal_service import audit
from . import dedup
from .money import dec, s

MSK = ZoneInfo("Europe/Moscow")
FIELDS = ("date", "amount", "inflow", "outflow", "direction", "counterparty", "counterparty_inn", "purpose", "external_ref", "currency")
FIELD_TITLES = {"date": "Дата операции", "amount": "Сумма (± или с направлением)", "inflow": "Поступление / Кредит", "outflow": "Списание / Дебет",
                "direction": "Направление (приход/расход)", "counterparty": "Контрагент", "counterparty_inn": "ИНН контрагента", "purpose": "Назначение платежа",
                "external_ref": "Номер документа / ID операции банка", "currency": "Валюта"}
HEADERS = {   # распознавание по подстроке заголовка (нижний регистр); порядок важен — более конкретные раньше
    "inflow": ("сумма по кредиту", "сумма кредит", "оборот по кредиту", "обороты по кредиту", "кредит сумма", "поступлени", "приход", "зачислен",
               "кредит (руб", "кредит,", "кредит", "credit", "收入", "贷方"),
    "outflow": ("сумма по дебету", "сумма дебет", "оборот по дебету", "обороты по дебету", "дебет сумма", "списани", "расход",
                "дебет (руб", "дебет,", "дебет", "debit", "支出", "借方"),
    "date": ("дата операции", "дата проводки", "дата", "date"),
    "amount": ("сумма", "amount"),
    "direction": ("направлен", "тип операции", "вид операции"),
    "counterparty_inn": ("инн контрагента", "инн плательщика", "инн получателя", "инн корреспондента", "инн"),   # D-262: раньше «контрагента»
    "counterparty": ("контрагент", "плательщик / получатель", "плательщик/получатель", "наименование корреспондента", "плательщик", "получатель",
                     "корреспондент", "counterparty", "对方户名", "对方名称"),
    "purpose": ("назначени", "описание", "комментар", "purpose", "description"),
    "external_ref": ("номер документа", "№ документа", "номер п/п", "id операции", "идентификатор", "номер", "№", "reference", "ref"),
    "currency": ("валюта", "currency"),
}
SUMMARY = re.compile(r"итог|всего|оборот|остаток|сальдо|total|balance", re.I)
IN_WORDS = ("приход", "поступ", "зачисл", "кредит", "credit", "in", "+")
OUT_WORDS = ("расход", "списан", "дебет", "debit", "out", "-")


class _HtmlTable:
    """Банки нередко отдают «Excel» как HTML-таблицу с расширением .xls."""

    @staticmethod
    def rows(text: str) -> list[list[str]]:
        from html.parser import HTMLParser

        class P(HTMLParser):
            def __init__(self):
                super().__init__()
                self.out: list[list[str]] = []
                self.row: Optional[list[str]] = None
                self.cell: Optional[list[str]] = None

            def handle_starttag(self, tag, attrs):
                if tag == "tr":
                    self.row = []
                elif tag in ("td", "th") and self.row is not None:
                    self.cell = []
                elif tag == "br" and self.cell is not None:
                    self.cell.append("\n")

            def handle_endtag(self, tag):
                if tag in ("td", "th") and self.row is not None and self.cell is not None:
                    self.row.append(" ".join("".join(self.cell).split()) if "\n" not in "".join(self.cell) else "".join(self.cell).strip())
                    self.cell = None
                elif tag == "tr" and self.row is not None:
                    self.out.append(self.row)
                    self.row = None

            def handle_data(self, data):
                if self.cell is not None:
                    self.cell.append(data)
        p = P()
        p.feed(text)
        return p.out


def _read_table(content: bytes, file_name: str) -> list[list[str]]:
    name = (file_name or "").lower()
    if content[:5] == b"%PDF-" or name.endswith(".pdf"):
        raise HTTPException(422, "PDF-выписку разобрать нельзя: в интернет-банке выгрузите выписку «в 1С» (файл .txt) или в Excel — "
                                 "в СберБизнесе: «Выписка» → «Экспорт» → «1С» или «Excel»")
    if content.lstrip()[:1] == b"<" and not name.endswith(".xml"):
        text = content.decode("utf-8", errors="ignore") if b"utf-8" in content[:2000].lower() else content.decode("cp1251", errors="ignore")
        rows = _HtmlTable.rows(text)
        if rows:
            return rows
    if name.endswith(".xls") or content[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        try:
            import xlrd
            book = xlrd.open_workbook(file_contents=content)
        except Exception:
            raise HTTPException(422, "Не удалось прочитать XLS: сохраните выписку как XLSX или выгрузите «в 1С» (файл .txt)")
        sh = book.sheet_by_index(0)
        out = []
        for r in range(sh.nrows):
            row = []
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_DATE:
                    row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode).date().isoformat())
                elif cell.ctype == xlrd.XL_CELL_NUMBER:
                    row.append(repr(cell.value) if cell.value != int(cell.value) else str(int(cell.value)))
                else:
                    row.append(str(cell.value))
            out.append(row)
        return out
    if name.endswith(".xlsx") or content[:2] == b"PK":
        try:
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception:
            raise HTTPException(422, "Не удалось прочитать XLSX: файл повреждён или это не таблица Excel")
        ws = wb.worksheets[0]
        return [["" if v is None else (v.isoformat() if isinstance(v, (datetime, date)) else str(v)) for v in row] for row in ws.iter_rows(values_only=True)]
    if name.endswith((".csv", ".txt", ".tsv")) or b"\x00" not in content[:2048]:
        for enc in ("utf-8-sig", "cp1251"):
            try:
                text = content.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise HTTPException(422, "Кодировка CSV не распознана: сохраните файл в UTF-8 или Windows-1251")
        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
        except csv.Error:
            class dialect(csv.excel):   # noqa: N801 — локальный диалект, глобальный csv.excel не трогаем
                delimiter = ";" if sample.count(";") >= sample.count(",") else ","
        return [row for row in csv.reader(io.StringIO(text), dialect)]
    raise HTTPException(422, "Формат файла не распознан. Подходят: выгрузка «в 1С» (.txt), Excel (.xlsx, .xls), CSV, MT940, camt.053 (XML)")


def _merge_header(rows: list[list[str]], hdr: int) -> list[str]:
    """Двухуровневый заголовок («Счёт» над «Дебет | Кредит», «Сумма» над «Дебет | Кредит»): объединённая ячейка тянется вправо,
    подзаголовок дописывается: «Счёт Дебет», «Сумма Кредит»."""
    top = [str(h or "").strip() for h in rows[hdr]]
    nxt = [str(h or "").strip() for h in rows[hdr + 1]] if hdr + 1 < len(rows) else []
    if not nxt or not any(re.fullmatch(r"(дебет|кредит|debit|credit|приход|расход)\S*", x.lower()) for x in nxt if x):
        return top
    filled, last = [], ""
    for i in range(max(len(top), len(nxt))):
        t = top[i] if i < len(top) else ""
        last = t or (last if (i < len(nxt) and nxt[i]) else "")
        sub = nxt[i] if i < len(nxt) else ""
        filled.append(f"{last} {sub}".strip() if sub else (t or last))
    return filled


def _header_row(rows: list[list[str]]) -> int:
    for i, row in enumerate(rows[:40]):
        low = [c.strip().lower() for c in _merge_header(rows, i)] if i + 1 < len(rows) else [str(c).strip().lower() for c in row]
        if any(any(k in c for k in HEADERS["date"]) for c in low) and any(any(k in c for k in HEADERS["amount"] + HEADERS["inflow"] + HEADERS["outflow"]) for c in low):
            return i
    raise HTTPException(422, "Не найдена строка заголовков: нужны как минимум колонки «Дата» и «Сумма» (или «Поступление»/«Списание»). Укажите сопоставление колонок вручную.")


def _side_columns(low: list[str]) -> dict[str, int]:
    """D-265: выписки с раздельными колонками сторон (Альфа и др.): «Плательщик», «ИНН плательщика», «Получатель», «ИНН получателя».
    Контрагент строки — другая сторона: для поступления — плательщик, для списания — получатель."""
    out: dict[str, int] = {}
    for side, word in (("payer", "плательщ"), ("payee", "получател")):
        for i, h in enumerate(low):
            if word not in h or "/" in h.replace("ё", "е") and "плательщ" in h and "получател" in h:
                continue   # «Плательщик / получатель» — общая колонка контрагента
            if "инн" in h and f"{side}_inn" not in out:
                out[f"{side}_inn"] = i
            elif not any(w in h for w in ("инн", "кпп", "счет", "счёт", "банк", "бик")) and side not in out:
                out[side] = i
    return out if ("payer" in out and "payee" in out) else {}


def detect_mapping(headers: list[str]) -> dict[str, int]:
    low = [h.strip().lower() for h in headers]
    used: set[int] = set(_side_columns(low).values())
    out: dict[str, int] = {}
    for field in ("inflow", "outflow", "date", "amount", "direction", "currency", "counterparty_inn", "counterparty", "purpose", "external_ref"):
        for kw in HEADERS[field]:
            def ok(i: int, h: str) -> bool:
                if i in used or kw not in h or (field == "date" and "валют" in h):
                    return False
                if field == "counterparty_inn":   # «ИНН контрагента», «Контрагент ИНН», «ИНН/КПП»; «Наименование / ИНН» — это контрагент
                    return "инн" in h and not any(w in h for w in ("наимен", "назван", "фио"))
                if field == "counterparty" and "инн" in h and any("инн" not in x and kw in x for j, x in enumerate(low) if j not in used):
                    return False   # есть колонка без ИНН — она и есть наименование
                return True
            idx = next((i for i, h in enumerate(low) if ok(i, h)), None)
            if idx is not None:
                out[field] = idx
                used.add(idx)
                break
    return out


def _parse_date(v: str) -> Optional[date]:
    v = (v or "").strip()
    if not v:
        return None
    for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d", "%d/%m/%Y", "%Y-%m-%dT%H:%M:%S", "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M"):
        try:
            return datetime.strptime(v[:19], fmt).date()
        except ValueError:
            continue
    if re.fullmatch(r"\d{5}(\.0+)?", v):   # серийная дата Excel
        return date(1899, 12, 30) + timedelta(days=int(float(v)))
    return None


def _num(v: str) -> Optional[Decimal]:
    t = (v or "").strip().replace(" ", "").replace(" ", "")
    if not t:
        return None
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    if t.count(",") == 1 and t.count(".") >= 1 and t.rfind(",") > t.rfind("."):
        t = t.replace(".", "")
    t = t.replace(",", ".") if t.count(",") == 1 and "." not in t else t.replace(",", "")
    try:
        d = dec(t)
    except ValueError:
        return None
    return -d if (neg and d is not None) else d


def _row_key(account_id: str, r: dict) -> str:
    sig = "|".join([account_id, r["booked_on"], r["direction"], r["amount"], r.get("external_ref", ""), r.get("purpose", "")[:200], r.get("counterparty", "")[:100]])
    return hashlib.sha256(sig.encode()).hexdigest()[:40]


def _account_raw(db: Session, account: FinanceAccount) -> str:
    from ...models import BankProfile
    bp = db.get(BankProfile, account.bank_profile_id) if account.bank_profile_id else None
    return (bp.account or "").strip() if bp else ""


def _account_number(db: Session, account: FinanceAccount) -> str:
    return re.sub(r"\D", "", _account_raw(db, account))


def _table_rows(table: list[list[str]], mapping: Optional[dict], account: FinanceAccount, our_number: str) -> tuple[list[dict], dict]:
    """Таблица → строки операций {n, booked_on, direction, amount, counterparty, purpose, external_ref, currency, errors}."""
    if mapping and "header_row" in mapping:
        hdr = int(mapping["header_row"])
    else:
        hdr = _header_row(table)
    merged = _merge_header(table, hdr) if hdr < len(table) else []
    two_level = hdr + 1 < len(table) and merged != [str(h or "").strip() for h in table[hdr]]
    headers = merged
    cols = {k: int(v) for k, v in ((mapping or {}).get("columns") or {}).items() if k in FIELDS and v not in (None, "")} or detect_mapping(headers)
    if "date" not in cols or not ({"amount"} <= set(cols) or {"inflow", "outflow"} & set(cols)):
        raise HTTPException(422, {"message": "Не удалось сопоставить колонки: нужны «Дата» и «Сумма» (или «Поступление»/«Списание»)",
                                  "headers": headers, "detected": cols})
    # СберБизнес: контрагент — в колонке счёта другой стороны («Счёт Дебет» для поступления, «Счёт Кредит» для списания)
    low = [h.lower() for h in headers]
    sides = {} if (mapping and mapping.get("columns")) else _side_columns([h.strip() for h in low])   # D-265: раздельные колонки сторон
    acc_debit = next((i for i, h in enumerate(low) if "счет" in h.replace("ё", "е") and "дебет" in h and i not in cols.values()), None)
    acc_credit = next((i for i, h in enumerate(low) if "счет" in h.replace("ё", "е") and "кредит" in h and i not in cols.values()), None)
    out = []
    start = hdr + (2 if two_level else 1)
    for n, row in enumerate(table[start:], start=start + 1):
        cell = lambda f: (str(row[cols[f]]).strip() if f in cols and cols[f] < len(row) and row[cols[f]] is not None else "")   # noqa: E731
        errs: list[str] = []
        d = _parse_date(cell("date"))
        if d is None:
            if not cell("amount") and not cell("inflow") and not cell("outflow"):
                continue   # пустые строки
            if SUMMARY.search(" ".join(str(x or "") for x in row[:3])):
                continue   # «Итого», «Обороты», «Остаток на конец» внизу выписки — не операции
            errs.append(f"дата не распознана: «{cell('date')}»")
        direction, amount = None, None
        if "inflow" in cols or "outflow" in cols:
            i, o = _num(cell("inflow")), _num(cell("outflow"))
            if i and i > 0 and not (o and o > 0):
                direction, amount = "in", i
            elif o and o > 0 and not (i and i > 0):
                direction, amount = "out", o
        if direction is None and "amount" in cols:
            a = _num(cell("amount"))
            if a is not None and a != 0:
                hint = cell("direction").lower()
                if hint:
                    direction = "in" if any(w in hint for w in IN_WORDS) and not any(w in hint for w in OUT_WORDS[:4]) else ("out" if any(w in hint for w in OUT_WORDS) else None)
                    if direction is None:
                        errs.append(f"направление не распознано: «{cell('direction')}»")
                else:
                    direction = "in" if a > 0 else "out"
                amount = abs(a)
        if amount is None or amount <= 0:
            errs.append("сумма не распознана или равна нулю")
        cp = cell("counterparty")
        inn_raw = ""
        if sides and direction:
            side = "payer" if direction == "in" else "payee"
            at = lambda k: (str(row[sides[k]]).strip() if k in sides and sides[k] < len(row) and row[sides[k]] is not None else "")   # noqa: E731
            cp, inn_raw = cp or at(side), at(f"{side}_inn")
        if not cp and direction and acc_debit is not None and acc_credit is not None:
            other = acc_debit if direction == "in" else acc_credit
            raw = str(row[other]) if other < len(row) else ""
            parts = [x.strip() for x in re.split(r"[\n\r]+", raw) if x.strip()]
            cp = " ".join(x for x in parts if not re.fullmatch(r"[\d\s]{9,25}", x))[:255] or raw.strip()[:255]
            inn_raw = next((x for x in parts if re.fullmatch(r"\d{10}|\d{12}", x)), "")   # D-262: ИНН строкой в колонке счёта
        out.append({"n": n, "booked_on": d.isoformat() if d else "", "direction": direction or "", "amount": amount, "counterparty": cp[:255],
                    "counterparty_inn": cell("counterparty_inn") or inn_raw,
                    "purpose": cell("purpose")[:1000], "external_ref": cell("external_ref")[:128], "currency": cell("currency").upper(), "errors": errs})
    return out, {"header_row": hdr, "columns": cols, "headers": headers, "format": "таблица"}


def preview(db: Session, user, account: FinanceAccount, file_name: str, content: bytes, mapping: Optional[dict] = None,
            number: str = "") -> FinanceImportBatch:
    """number — номер счёта из файла: только если в реквизитах CRM он не указан (счёт выбран вручную)."""
    from . import statement_formats as sf
    if account.status != "active":
        raise HTTPException(409, "Счёт в архиве")
    if not content:
        raise HTTPException(422, "Файл пустой")
    sha = hashlib.sha256(content).hexdigest()
    our_number = _account_number(db, account) or number
    from .currency_audit import guard
    guard(db, account)
    kind = None if (mapping and mapping.get("columns")) else sf.detect(content, file_name)
    warnings: list[str] = []
    if kind:
        res = sf.parse(kind, content, _account_raw(db, account) or number)   # с буквами: IBAN и зарубежные счета
        warnings = res["warnings"]
        raw = [{**r, "n": i} for i, r in enumerate(res["rows"], start=1)]
        meta = {"format": res["format"], "header_row": None, "columns": {}, "headers": [], "bank_totals_ok": res.get("bank_totals_ok")}
        meta["balance_check"] = res.get("balance_check")
        if meta["balance_check"] and "start" in meta["balance_check"]:
            from ...models import FinanceBalanceSnapshot
            meta["balance_check"]["can_open"] = bool(_account_number(db, account)) and not db.scalar(
                select(FinanceBalanceSnapshot.id).where(FinanceBalanceSnapshot.account_id == account.id).limit(1))
        if not raw:
            raise HTTPException(422, f"В файле формата {res['format']} не найдено операций" + (f": {warnings[0]}" if warnings else ""))
    else:
        table = [r for r in _read_table(content, file_name) if any((c or "").strip() for c in r)]
        raw, meta = _table_rows(table, mapping, account, our_number)
    meta["warnings"] = warnings
    return build_batch(db, user, account, file_name, sha, raw, meta)


def build_batch(db: Session, user, account: FinanceAccount, file_name: str, sha: str, raw: list[dict], meta: dict,
                statuses: Optional[dict[int, tuple[str, str]]] = None) -> FinanceImportBatch:
    """Общая часть предпросмотра: строки → проверки валюты, дублей, ИНН, ссылки на договор → пакет. D-266: и для выписки из API банка.
    statuses — готовая сверка с проведёнными, если raw — часть уже сверенной выписки."""
    from .currency_audit import guard
    guard(db, account)
    from . import contract_refs as crf
    from . import counterparties as cps
    meta.setdefault("warnings", [])
    parsed = []
    for x in raw:
        n, errs, amount = x["n"], list(x["errors"]), x["amount"]
        cur = (x.get("currency") or "").upper()
        if cur and cur in ("RUR", "РУБ", "РУБ.", "RUB", "643", "810"):
            cur = "RUB"
        if cur and cur != account.currency:
            errs.append(f"валюта строки {cur} ≠ валюта счёта {account.currency}")
        ref = (x.get("external_ref") or "")[:128]
        r = {"n": n, "booked_on": x["booked_on"], "direction": x["direction"] or "", "amount": s(amount) if amount else "",
             "counterparty": (x.get("counterparty") or "")[:255], "counterparty_inn": cps.inn_of(x.get("counterparty_inn") or "", x.get("counterparty") or ""),
             "purpose": (x.get("purpose") or "")[:1000], "external_ref": ref, "currency": account.currency, "errors": errs}
        r["status"] = "error" if errs else "valid"
        if not errs:
            r["key"] = _row_key(account.id, r)
            if x.get("cp_bank"):
                r["cp_bank"] = x["cp_bank"]
            if x.get("suspect"):
                r["suspect"] = x["suspect"]
        if r["direction"] in ("in", "out"):
            ref = crf.parse(r["purpose"])   # D-263: ссылка на договор в назначении платежа
            if ref:
                r["contract_ref"] = ref
        parsed.append(r)
    if not parsed:
        raise HTTPException(422, "В файле нет строк операций под заголовком")
    if statuses is None:
        statuses = dedup.classify(db, account.id, [r for r in parsed if r["status"] == "valid"])
    for r in parsed:
        if r["status"] == "valid":
            r["status"], r["reason"] = statuses[r["n"]]
    prev = db.scalar(select(FinanceImportBatch).where(FinanceImportBatch.account_id == account.id, FinanceImportBatch.file_sha256 == sha,
                                                      FinanceImportBatch.status == "confirmed"))
    b = FinanceImportBatch(account_id=account.id, file_name=(file_name or "")[:255], file_sha256=sha, mapping=meta,
                           rows=parsed, rows_total=len(parsed), rows_valid=sum(1 for r in parsed if r["status"] == "valid"),
                           rows_duplicates=sum(1 for r in parsed if r["status"] == "duplicate"), rows_errors=sum(1 for r in parsed if r["status"] == "error"),
                           status="preview", created_by=user.id, result={"same_file_confirmed_at": prev.confirmed_at.isoformat() if prev and prev.confirmed_at else None})
    db.add(b)
    db.flush()
    audit(db, user.id, None, "finance_import", b.id, "preview", after={"account_id": account.id, "file": b.file_name, "sha256": sha, "rows": b.rows_total,
                                                                       "valid": b.rows_valid, "duplicates": b.rows_duplicates, "review": rows_review(b), "errors": b.rows_errors})
    return b


def rows_review(b: FinanceImportBatch) -> int:
    return sum(1 for r in b.rows if r["status"] == "review")


def confirm(db: Session, user, b: FinanceImportBatch, rows: Optional[list[int]], key: str, checked: bool = False,
            use_opening: bool = False) -> FinanceImportBatch:
    """Проводит выбранные строки; rows=None — все «к загрузке». «Возможный дубль» проводится, только если выбран явно.
    checked — сверка уже сделана в этой же транзакции под блокировкой счёта (автозагрузка)."""
    a = dedup.lock_account(db, b.account_id)   # параллельная загрузка по счёту ждёт: сверка и запись — вместе
    db.refresh(b)
    if b.status == "confirmed":
        return b   # повтор подтверждения — тот же результат
    if b.status != "preview":
        raise HTTPException(409, "Пакет импорта отменён")
    if (b.mapping.get("balance_check") or {}).get("ok") is False:
        raise HTTPException(409, "Остатки не сходятся. Получите полную выписку и загрузите её заново.")
    other = db.scalar(select(FinanceImportBatch).where(FinanceImportBatch.idempotency_key == key))
    if other is not None and other.id != b.id:
        raise HTTPException(409, "Ключ идемпотентности уже использован другим импортом")
    if a is None or a.status != "active":
        raise HTTPException(409, "Счёт в архиве")
    from .currency_audit import guard
    guard(db, a, lock=True)
    if any(r.get("currency") and r["currency"] != a.currency for r in b.rows if r["status"] != "error"):
        raise HTTPException(409, "Валюта счёта изменилась после просмотра. Повторите проверку.")
    chosen = set(rows) if rows is not None else None
    check = b.mapping.get("balance_check") or {}
    if use_opening:
        from ...models import FinanceBalanceSnapshot
        from .accounts import add_snapshot, balance
        if (not check.get("can_open") or not check.get("ok") or b.rows_errors or rows_review(b)
                or any(r["status"] == "valid" and chosen is not None and r["n"] not in chosen for r in b.rows)
                or db.scalar(select(FinanceBalanceSnapshot.id).where(FinanceBalanceSnapshot.account_id == a.id).limit(1))):
            raise HTTPException(409, "Для первого остатка нужна полная проверенная выписка и счёт без снимков.")
        start = datetime.combine(date.fromisoformat(check["start"]), time.min, tzinfo=MSK) - timedelta(microseconds=1)
        add_snapshot(db, user, a, start, Decimal(check["opening"]), "statement_import", b.id,
                     "На начало дня по выписке " + check["start"], "statement-open:" + b.id)
    created, skipped, errors, undecided, approved = [], 0, 0, 0, []
    fresh = {} if checked else dedup.classify(db, a.id, [r for r in b.rows if r["status"] != "error"])
    pending: list[tuple[FinanceTransaction, dict]] = []
    now = datetime.now(MSK)
    for r in b.rows:
        if chosen is not None and r["n"] not in chosen:
            undecided += r["status"] == "review"
            continue
        if r["status"] == "error":
            errors += 1
            continue
        if r["status"] == "duplicate" or fresh.get(r["n"], ("",))[0] == "duplicate":   # второе — появилась после предпросмотра
            skipped += 1
            continue
        if r["status"] == "review":
            if chosen is None:
                undecided += 1
                continue
            approved.append(r["n"])
        elif fresh.get(r["n"], ("",))[0] == "review":
            raise HTTPException(409, f"Строка {r['n']}: {fresh[r['n']][1]}. Она проведена после предпросмотра — нажмите «Предпросмотр» ещё раз и решите, загружать ли строку")
        ik = f"import:{a.id}:{r['key']}"
        base, k = ik, 1
        while db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.idempotency_key == ik)):   # одинаковые строки — отдельные операции
            k += 1
            ik = f"{base}:{k}"
        booked = datetime.combine(date.fromisoformat(r["booked_on"]), time(12, 0), tzinfo=MSK)
        tx = FinanceTransaction(account_id=a.id, direction=r["direction"], amount=Decimal(r["amount"]), currency=a.currency, booked_at=booked,
                                value_date=date.fromisoformat(r["booked_on"]), counterparty_name=r["counterparty"], counterparty_inn=r.get("counterparty_inn") or "", purpose=r["purpose"],
                                external_ref=r["external_ref"], import_batch_id=b.id, status="posted", origin_type="bank_import", origin_id=f"{b.id}:{r['n']}", idempotency_key=ik,
                                created_by=user.id, posted_by=user.id, posted_at=now)
        db.add(tx)
        db.flush()
        created.append(tx.id)
        if r.get("contract_ref"):
            pending.append((tx, r))
    from ..counterparty_autofill import create_from_rows
    taken = [r for r in b.rows if r["status"] in ("valid", "duplicate") or r["n"] in approved]
    if use_opening:
        db.flush()
        end = datetime.combine(date.fromisoformat(check["end"]), time.max, tzinfo=MSK)
        if balance(db, a, end)["value"] != Decimal(check["closing"]):
            raise HTTPException(409, "После загрузки остаток CRM не совпадает с банком. Операции и остаток не сохранены.")
    cards = create_from_rows(db, user.id, [r for r in taken if chosen is None or r["n"] in chosen or r["status"] == "duplicate"])   # D-346
    registered = _link_contracts(db, user, a, pending)
    b.status, b.confirmed_at, b.idempotency_key = "confirmed", now, key
    b.result = {**(b.result or {}), "created": len(created), "skipped_duplicates": skipped, "errors": errors, "undecided": undecided, "approved_review": approved, "transaction_ids": created,
                "contracts_registered": [{"id": c.id, "number": c.cp_number or c.number} for c in registered],
                "counterparties_created": [{"id": c.id, "name": c.name} for c in cards]}
    audit(db, user.id, None, "finance_import", b.id, "confirm", after={**b.result, "idempotency_key": key})
    return b


def dto(b: FinanceImportBatch, db: Optional[Session] = None) -> dict:
    rows = [{k: v for k, v in r.items() if k not in ("key", "suspect", "cp_bank")} for r in b.rows]
    if db is not None:   # D-262: контрагент по ИНН — клиент или поставщик из справочника; нет в справочнике — предложение завести
        from . import counterparties as cps
        who = cps.resolve(db, rows)
        from . import contract_refs as crf
        from ..counterparty_groups import guess
        for r, w in zip(rows, who):
            r["cp_match"], r["cp_skip"], r["cp_payee"] = w["match"], w["skip"], w["payee"]
            if not r["cp_match"]:   # D-265: подсказка группы для «+ Новый контрагент» (прочий)
                r["cp_group_hint"] = guess(r.get("purpose") or "", r.get("counterparty") or "")
            if r.get("contract_ref"):   # D-263: договор из назначения платежа — сверка с реестром на момент показа
                r["contract"] = _contract_view(db, r)
    return {"id": b.id, "account_id": b.account_id, "file_name": b.file_name, "file_sha256": b.file_sha256, "mapping": b.mapping, "status": b.status,
            "rows_total": b.rows_total, "rows_valid": b.rows_valid, "rows_duplicates": b.rows_duplicates, "rows_errors": b.rows_errors,
            "rows_review": rows_review(b), "summary": _summary(b.rows), "rows": rows, "result": b.result, "fields": FIELD_TITLES,
            "totals": _totals(b.rows), "confirmed_at": b.confirmed_at.isoformat() if b.confirmed_at else None}


def _contract_view(db: Session, r: dict) -> dict:
    from . import contract_refs as crf
    ch = r.get("contract_choice") or {}
    if ch.get("contract_id"):
        c = db.get(Contract, ch["contract_id"])
        if c is not None:
            return {"status": "found", "ref": r["contract_ref"], "contract": crf._brief(c), "choice": ch.get("action")}
    m = crf.match(db, r.get("counterparty_inn") or "", r["contract_ref"]) or {}
    if ch.get("action") in ("later", "not_contract"):
        m = {**m, "choice": ch["action"]}
    return m


def set_inn(b: FinanceImportBatch, n: int, inn: str) -> int:
    """D-265: ИНН указан вручную у строки предпросмотра — и у всех строк выписки с тем же контрагентом без ИНН."""
    if b.status != "preview":
        raise HTTPException(409, "Выписка уже проведена")
    row = next((r for r in b.rows if r["n"] == n), None)
    if row is None:
        raise HTTPException(404, "Строка не найдена")
    name = (row.get("counterparty") or "").strip().lower()
    rows, k = [], 0
    for r in b.rows:
        r = dict(r)
        if r["n"] == n or (name and not r.get("counterparty_inn") and (r.get("counterparty") or "").strip().lower() == name):
            r["counterparty_inn"] = inn
            k += 1
        rows.append(r)
    b.rows = rows
    return k


def set_choice(db: Session, b: FinanceImportBatch, n: int, choice: dict) -> None:
    """Решение по договору строки до проведения; применяется ко всем строкам выписки с той же ссылкой (тот же ИНН и номер)."""
    from . import contract_refs as crf
    if b.status != "preview":
        raise HTTPException(409, "Выписка уже проведена")
    row = next((r for r in b.rows if r["n"] == n), None)
    if row is None or not row.get("contract_ref"):
        raise HTTPException(404, "В строке нет ссылки на договор")
    k = crf.key(row.get("counterparty_inn") or "", row["contract_ref"])
    rows = []
    for r in b.rows:
        r = dict(r)
        if r.get("contract_ref") and crf.key(r.get("counterparty_inn") or "", r["contract_ref"]) == k:
            r["contract_choice"] = choice
        rows.append(r)
    b.rows = rows   # JSON-поле: новое значение, чтобы изменение записалось


def _link_contracts(db: Session, user, account: FinanceAccount, pending: list) -> list:
    """D-263: проведённые операции со ссылкой на договор — к договору реестра. Найден точно или выбран — связь;
    «Это не договор» — без связи; иначе договор вносится с отметкой «не подтверждён» (один на ссылку) и ответственному — напоминание."""
    from . import contract_refs as crf
    made: dict[str, Contract] = {}
    registered = []
    for tx, r in pending:
        ch = r.get("contract_choice") or {}
        if ch.get("action") == "not_contract":
            continue
        if ch.get("contract_id"):
            tx.contract_id = ch["contract_id"]
            continue
        inn, ref = r.get("counterparty_inn") or "", r["contract_ref"]
        m = crf.match(db, inn, ref) or {}
        if m.get("status") == "found":
            tx.contract_id = m["contract"]["id"]
            continue
        k = crf.key(inn, ref)
        if k not in made:
            note = ""
            if m.get("status") == "maybe":
                note = "При загрузке выписки найден похожий договор: " + ", ".join(f"{x['number']} (№ {x['cp_number'] or '—'})" for x in m.get("candidates", []))
            c, new = crf.register(db, user.id, inn=inn, fx_row=r, cp_name=_clean_cp(r.get("counterparty") or ""), direction="income" if r["direction"] == "in" else "expense",
                             number=ref.get("number") or "", on=date.fromisoformat(ref["on"]) if ref.get("on") else None,
                             own_entity_id=account.legal_entity_id, currency=account.currency, note=note)
            made[k] = c
            if new:
                registered.append(c)
        tx.contract_id = made[k].id
    if registered:
        crf.notify_registered(db, registered)
    return registered


def _clean_cp(name: str) -> str:
    return re.sub(r"\(?\s*ИНН[\s:№]*\d{10,12}\s*\)?", "", name).strip()


def _summary(rows: list[dict]) -> dict:
    """Сверка с файлом: число строк, приход и расход — всего и по каждому статусу."""
    out = {k: {"count": 0, "in": Decimal(0), "out": Decimal(0)} for k in ("total", "valid", "duplicate", "review", "error")}
    for r in rows:
        for k in ("total", r["status"]):
            out[k]["count"] += 1
            if r["direction"] in ("in", "out") and r["amount"]:
                out[k][r["direction"]] += Decimal(r["amount"])
    return {k: {"count": v["count"], "in": s(v["in"]), "out": s(v["out"])} for k, v in out.items()}


def _totals(rows: list[dict]) -> dict:
    t = {"in": Decimal(0), "out": Decimal(0)}
    for r in rows:
        if r["status"] == "valid":
            t[r["direction"]] += Decimal(r["amount"])
    return {k: s(v) for k, v in t.items()}
