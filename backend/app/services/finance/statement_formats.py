"""D-247: банковские выписки в стандартных форматах банков (кроме таблиц — их разбирает imports.py).

- 1С (1CClientBankExchange, «Выгрузка в 1С»): СберБизнес, ВТБ, Альфа-Банк, Т-Банк, Точка, Райффайзен и почти все банки РФ.
  Текст Windows-1251 / UTF-8, секции «СекцияДокумент=… КонецДокумента». Направление — по номеру нашего счёта:
  получатель = наш счёт — поступление, плательщик = наш счёт — списание.
- MT940 (SWIFT): выписки иностранных и китайских банков. Поля :60F: (валюта), :61: (дата, D/C, сумма, ссылка), :86: (детали).
- ISO 20022 camt.053 (XML): Ntry — сумма, CdtDbtInd, дата проводки, ссылки, контрагент, назначение.

Каждая строка результата — {booked_on, direction, amount, counterparty, purpose, external_ref, currency, errors}; проверки дублей и
валюты — общие (imports.preview). Неизвестный формат — None (тогда файл разбирается как таблица).
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Optional


def _text(content: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    return content.decode("latin-1")


def _dec(v: str) -> Optional[Decimal]:
    t = (v or "").strip().replace(" ", "").replace(" ", "")
    if not t:
        return None
    t = t.replace(",", ".")
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    return d.quantize(Decimal("0.01"))


def _d(v: str) -> Optional[date]:
    v = (v or "").strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime(v[:10], fmt).date()
        except ValueError:
            continue
    return None


def _acc(v: str) -> str:
    return re.sub(r"\D", "", v or "")


def _row(booked: Optional[date], direction: str, amount: Optional[Decimal], counterparty: str, purpose: str, ref: str, currency: str = "", inn: str = "") -> dict:
    errs = []
    if booked is None:
        errs.append("дата не распознана")
    if amount is None or amount <= 0:
        errs.append("сумма не распознана или равна нулю")
    if direction not in ("in", "out"):
        errs.append("направление не определено")
    return {"booked_on": booked.isoformat() if booked else "", "direction": direction if direction in ("in", "out") else "", "amount": amount,
            "counterparty": (counterparty or "").strip()[:255], "purpose": re.sub(r"\s+", " ", purpose or "").strip()[:1000],
            "external_ref": (ref or "").strip()[:128], "currency": (currency or "").upper(), "counterparty_inn": re.sub(r"\D", "", inn or "")[:12], "errors": errs}


def _alnum(v: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", (v or "").upper())


def same_account(raw: str, known: str) -> bool:
    """Тот же счёт: номер целиком; вокруг него допускаются БИК / SWIFT и валюта («044525225/40702…», «40702…RUB» в MT940)."""
    k = _alnum(known)
    if len(k) < 6:
        return False
    parts = [_alnum(x) for x in re.split(r"[/\s]", raw or "")] + [_alnum(raw)]
    return any(x == k or re.sub(r"[A-Z]{3}$", "", x) == k for x in parts)


def _several(numbers: list[str]) -> bool:
    return len({_alnum(x) for x in numbers if _alnum(x)}) > 1


NOT_IN_FILE = "в файле несколько счетов, выбранного среди них нет"


RU_CURRENCY = {"810": "RUB", "643": "RUB", "156": "CNY", "840": "USD", "978": "EUR", "344": "HKD", "784": "AED", "398": "KZT", "933": "BYN"}


def currency_of(number: str) -> str:
    """Валюта российского счёта — знаки 6–8 номера из 20 цифр."""
    n = _acc(number)
    return RU_CURRENCY.get(n[5:8], "") if len(n) == 20 and n == _alnum(number) else ""


def accounts_in(kind: str, content: bytes) -> list[dict]:
    """D-345: счета, по которым составлен файл: номер, валюта, банк, период — только то, что записано в самом файле."""
    out: dict[str, dict] = {}

    def add(number: str, currency: str = "", bank: str = "", start: str = "", end: str = "") -> None:
        if not _alnum(number):
            return
        x = out.setdefault(_alnum(number), {"number": number.strip(), "currency": "", "bank": "", "from": "", "to": ""})
        for k, v in (("currency", currency or currency_of(number)), ("bank", bank), ("from", start), ("to", end)):
            x[k] = x[k] or v
    iso = lambda v: d.isoformat() if (d := _d(v)) else ""  # noqa: E731
    text = _text(content).replace("\r", "")
    if kind == "1c":
        head = dict(ln.split("=", 1) for ln in text.split("СекцияДокумент", 1)[0].split("СекцияРасчСчет", 1)[0].split("\n") if "=" in ln)
        for n in re.findall(r"^РасчСчет=(.+)$", text, re.M):
            add(n, start=iso(head.get("ДатаНачала", "")), end=iso(head.get("ДатаКонца", "")))
        for doc in re.findall(r"СекцияДокумент=(.*?)КонецДокумента", text, re.S):   # банк счёта — из реквизитов документа
            if all(x["bank"] for x in out.values()):
                break
            d = {k.strip(): v.strip() for k, _, v in (ln.partition("=") for ln in doc.split("\n"))}
            for n, side in zip(_doc_accounts(d), ("Плательщик", "Получатель")):
                if n in out:
                    add(n, bank=d.get(f"{side}Банк1", ""))
    elif kind == "mt940":
        cur = ""
        for tag, val in re.findall(r"^:(25|60F):(.*)$", text, re.M):
            if tag == "25":
                cur = val
                add(cur)
            elif len(val) >= 10:
                add(cur, currency=val[7:10])
    else:
        import xml.etree.ElementTree as ET
        try:
            root = ET.fromstring(content)
        except ET.ParseError:
            return []
        ln = lambda x: x.tag.split("}", 1)[-1]  # noqa: E731
        for st in (x for x in root.iter() if ln(x) == "Stmt"):
            a = next((x for x in st if ln(x) == "Acct"), None)
            if a is None:
                continue
            g = lambda el, *names: next((x.text.strip() for x in el.iter() if ln(x) in names and x.text and x.text.strip()), "")  # noqa: E731
            ident = next((x for x in a if ln(x) == "Id"), a)
            svcr = next((x for x in a if ln(x) == "Svcr"), None)
            per = next((x for x in st if ln(x) == "FrToDt"), None)
            add(g(ident, "IBAN") or g(ident, "Id"), g(a, "Ccy"), g(svcr, "Nm") if svcr is not None else "",
                iso(g(per, "FrDtTm", "FrDt")) if per is not None else "", iso(g(per, "ToDtTm", "ToDt")) if per is not None else "")
    return list(out.values())


# ------------------------------------------------------------------ 1С: 1CClientBankExchange

def _doc_accounts(d: dict[str, str]) -> tuple[str, str]:
    return _acc(d.get("ПлательщикСчет") or d.get("ПлательщикРасчСчет")), _acc(d.get("ПолучательСчет") or d.get("ПолучательРасчСчет"))


def _ru(v: Decimal) -> str:
    return f"{v:,.2f}".replace(",", " ").replace(".", ",")


def _turnover(lines: list[str], ours: str) -> Optional[dict[str, Decimal]]:
    """Сумма «ВсегоПоступило» / «ВсегоСписано» по секциям счёта (бывает секция на каждый день). None — банк их не указал."""
    out, found, sec = {"in": Decimal(0), "out": Decimal(0)}, False, None
    for ln in lines:
        t = ln.strip()
        if t == "СекцияРасчСчет":
            sec = {}
        elif t == "КонецРасчСчет" and sec is not None:
            i, o = _dec(sec.get("ВсегоПоступило", "")), _dec(sec.get("ВсегоСписано", ""))
            if ours and _acc(sec.get("РасчСчет", "")) == ours and i is not None and o is not None:
                out["in"], out["out"], found = out["in"] + i, out["out"] + o, True
            sec = None
        elif sec is not None and "=" in t:
            k, _, v = t.partition("=")
            sec[k.strip()] = v.strip()
    return out if found else None


def _check_balance(result, opening, closing):
    """Проверяем исходный файл целиком, до исключения повторных строк и ручного выбора."""
    if opening is None or closing is None:
        return result
    rows = result["rows"]
    if any(r["errors"] for r in rows):
        result["warnings"].append("Остатки не проверены: есть ошибки в строках выписки.")
        return result
    expected = opening + sum((r["amount"] if r["direction"] == "in" else -r["amount"] for r in rows), Decimal(0))
    delta = expected - closing
    result["balance_check"] = {"opening": str(opening), "closing": str(closing), "expected": str(expected), "delta": str(delta), "ok": delta == 0}
    if delta:
        result["warnings"].append(f"Остатки не сходятся: рассчитано {_ru(expected)}, в выписке {_ru(closing)}, разница {_ru(delta)}. Проведение заблокировано.")
    return result


def _check_1c(result, text, ours, head):
    parts = []
    for block in re.findall(r"(?ms)^СекцияРасчСчет\s*$(.*?)^КонецРасчСчет\s*$", text.replace("\r", "")):
        sec = {k.strip(): v.strip() for k, _, v in (line.partition("=") for line in block.splitlines())}
        if ours and _acc(sec.get("РасчСчет")) == ours:
            parts.append(sec)
    if not parts:
        return result
    if len(parts) > 1:
        if not all(_d(p.get("ДатаНачала", "")) for p in parts):
            return result
        parts.sort(key=lambda p: _d(p["ДатаНачала"]))
        for a, b in zip(parts, parts[1:]):
            end_a = _d(a.get("ДатаКонца", ""))
            if (not end_a or end_a < _d(a["ДатаНачала"]) or (_d(b["ДатаНачала"]) - end_a).days != 1
                    or _dec(a.get("КонечныйОстаток")) is None
                    or _dec(a.get("КонечныйОстаток")) != _dec(b.get("НачальныйОстаток"))):
                result["warnings"].append("Разрыв между секциями выписки. Проверьте последовательность остатков.")
                return result
    _check_balance(result, _dec(parts[0].get("НачальныйОстаток")), _dec(parts[-1].get("КонечныйОстаток")))
    start = _d(parts[0].get("ДатаНачала") or head.get("ДатаНачала", ""))
    end = _d(parts[-1].get("ДатаКонца") or head.get("ДатаКонца", ""))
    if (start and end and start <= end and result.get("balance_check", {}).get("ok") and not result["warnings"]
            and all(start.isoformat() <= r["booked_on"] <= end.isoformat() for r in result["rows"])):
        result["balance_check"].update(start=start.isoformat(), end=end.isoformat())
    return result


def parse_1c(content: bytes, our_account: str) -> dict:
    text = _text(content)
    lines = [ln.rstrip("\r") for ln in text.split("\n")]
    head: dict[str, str] = {}
    docs: list[dict[str, str]] = []
    cur: Optional[dict[str, str]] = None
    for ln in lines:
        if "=" not in ln:
            if ln.strip() == "КонецДокумента" and cur is not None:
                docs.append(cur)
                cur = None
            continue
        k, _, v = ln.partition("=")
        k, v = k.strip(), v.strip()
        if k == "СекцияДокумент":
            cur = {"_kind": v}
            continue
        if cur is not None:
            cur[k] = v
        else:
            head.setdefault(k, v)
    file_accounts = {_acc(v) for k, v in head.items() if k == "РасчСчет"} | {_acc(ln.split("=", 1)[1]) for ln in lines if ln.startswith("РасчСчет=")}
    file_accounts.discard("")
    ours = _acc(our_account)
    warnings = []
    if not ours:
        if len(file_accounts) == 1:
            ours = next(iter(file_accounts))
            warnings.append(f"Номер счёта в CRM не указан — использован счёт из выписки …{ours[-4:]}. Укажите номер в реквизитах компании.")
        else:
            warnings.append("Номер счёта в CRM не указан — направление определяется по номеру счёта; укажите его в реквизитах компании.")
    elif file_accounts and ours not in file_accounts:
        warnings.append(f"В выписке счёт …{', …'.join(a[-4:] for a in sorted(file_accounts))}, а выбран счёт …{ours[-4:]} — проверьте, тот ли счёт выбран.")
    rows = []
    own_seen: set[tuple] = set()
    own_side: set[tuple] = set()   # перевод между счетами файла: чьей стороной он записан (заполнена дата списания или поступления)
    for d in docs:
        pr, pe = _doc_accounts(d)
        for side, k in (("out", "ДатаСписано"), ("in", "ДатаПоступило")):
            if d.get(k):
                own_side.add((side, d.get("Номер", ""), d.get("Дата", ""), pr, pe))
    for d in docs:
        payer, payee = _doc_accounts(d)
        if ours in file_accounts and ours not in (payer, payee):
            continue   # документ другого счёта: в файле несколько счетов
        if payer in file_accounts and payee in file_accounts and payer != payee:
            # D-344: ВТБ пишет перевод между своими счетами дважды — от имени каждого счёта, при конвертации — в разных валютах.
            # Берём запись своей стороны; чужую пропускаем, только если своя в файле есть.
            side, mine, theirs = ("out", "ДатаСписано", "ДатаПоступило") if payer == ours else ("in", "ДатаПоступило", "ДатаСписано")
            if not d.get(mine) and d.get(theirs) and (side, d.get("Номер", ""), d.get("Дата", ""), payer, payee) in own_side:
                continue
        if ours and payee == ours and payer != ours:
            direction, booked = "in", _d(d.get("ДатаПоступило") or d.get("Дата", ""))
            cp, cp_inn = d.get("Плательщик1") or d.get("Плательщик") or "", d.get("ПлательщикИНН", "")
        elif ours and payer == ours and payee != ours:
            direction, booked = "out", _d(d.get("ДатаСписано") or d.get("Дата", ""))
            cp, cp_inn = d.get("Получатель1") or d.get("Получатель") or "", d.get("ПолучательИНН", "")
        elif ours and payer == ours and payee == ours:
            continue   # перевод между своими счетами в одном файле — встретится дважды; пропускаем
        else:
            direction, booked = "", _d(d.get("Дата", ""))
            cp, cp_inn = d.get("Получатель1") or d.get("Плательщик1") or "", ""
        cp = re.sub(r"^ИНН\s*\d+\s*", "", cp).strip()
        cp = f"{cp} (ИНН {cp_inn})" if cp_inn and cp_inn not in cp else cp
        num, dt = d.get("Номер", ""), d.get("Дата", "")
        other = payer if direction == "in" else payee
        # номера платёжек у разных плательщиков совпадают — в ключ входит окончание счёта другой стороны
        ref = f"№ {num} от {dt}" + (f", сч. …{other[-6:]}" if other else "") if num else ""
        rows.append(_row(booked, direction, _dec(d.get("Сумма", "")), cp, d.get("НазначениеПлатежа", ""), ref, inn=cp_inn))   # D-262: ИНН — отдельным полем
        side = {"in": "Плательщик", "out": "Получатель"}.get(direction)
        if side:   # D-346: реквизиты другой стороны — для карточки контрагента
            rows[-1]["cp_bank"] = {"bank": d.get(side + "Банк1", "")[:255], "bik": d.get(side + "БИК", "")[:9], "account": other,
                                   "corr_account": d.get(side + "Корсчет", "")[:20], "kpp": re.sub(r"\D", "", d.get(side + "КПП", ""))[:9]}
        if payer in file_accounts and payee in file_accounts:   # перевод между счетами одного файла бывает записан в секции каждого счёта
            sig = (num, dt, d.get("Сумма", ""), payer, payee, d.get("НазначениеПлатежа", ""))
            if sig in own_seen:
                rows[-1]["suspect"] = "перевод между своими счетами записан в файле дважды — проверьте, одна это операция или две"
            own_seen.add(sig)
    if (bank := _turnover(lines, ours)) is not None:   # D-344: обороты, которые указал банк, — независимая проверка полноты
        got = {k: sum((r["amount"] for r in rows if r["direction"] == k and r["amount"]), Decimal(0)) for k in ("in", "out")}
        diff = [f"{t}: в строках {_ru(got[k])}, по данным банка {_ru(bank[k])}" for k, t in (("in", "поступления"), ("out", "списания")) if got[k] != bank[k]]
        if diff:
            warnings.append("Обороты не сходятся с итогами банка в файле — " + "; ".join(diff) + ". Проверьте строки до загрузки.")
        return _check_1c({"format": "1С (1CClientBankExchange)", "rows": rows, "warnings": warnings, "bank_totals_ok": not diff}, text, ours, head)
    return _check_1c({"format": "1С (1CClientBankExchange)", "rows": rows, "warnings": warnings}, text, ours, head)


# ------------------------------------------------------------------ MT940 (SWIFT)

_61 = re.compile(r"^(\d{6})(\d{4})?(R?[CD])([A-Z])?([\d,]+)([A-Z]\w{3})?([^/]*)(//.*)?$")


def parse_mt940(content: bytes, our_account: str = "") -> dict:
    text = _text(content).replace("\r", "")
    tags: list[tuple[str, str]] = []
    for ln in text.split("\n"):
        m = re.match(r"^:(\d{2}[A-Z]?):(.*)$", ln)
        if m:
            tags.append((m.group(1), m.group(2)))
        elif tags and not ln.startswith("-}") and ln.strip() not in ("-", ""):
            tags[-1] = (tags[-1][0], tags[-1][1] + "\n" + ln)
    currency, rows, last = "", [], None
    balances = []
    several = _several([v.split("\n")[0] for t, v in tags if t == "25"])
    skip = False
    for tag, val in tags:
        if tag == "25":   # D-345: в файле выписки по нескольким счетам — берём свою
            skip, last = several and not same_account(val.split("\n")[0], our_account), None
        elif skip:
            continue
        elif tag in ("60F", "60M", "62F", "62M") and len(val) >= 10:
            if tag.startswith("60"):
                currency = val[7:10]
            value = _dec(val[10:].split("\n")[0])
            if val[0] in "CD" and value is not None:
                balances.append((tag[:2], val[7:10], value if val[0] == "C" else -value))
        elif tag == "61":
            first = val.split("\n")[0]
            m = _61.match(first.strip())
            if not m:
                rows.append(_row(None, "", None, "", first, ""))
                last = rows[-1]
                continue
            yymmdd, _, dc, _, amt, _, ref, bankref = m.groups()
            try:
                booked = datetime.strptime(yymmdd, "%y%m%d").date()
            except ValueError:
                booked = None
            direction = "in" if dc in ("C", "RD") else "out"
            ref_full = (ref or "").strip()
            if ref_full in ("NONREF", ""):
                ref_full = (bankref or "").strip("/ ") or ""
            last = _row(booked, direction, _dec(amt), "", "\n".join(val.split("\n")[1:]), ref_full, currency)
            rows.append(last)
        elif tag == "86" and last is not None:
            details = val.replace("\n", " ")
            subs = dict(re.findall(r"\?(\d{2})([^?]*)", details))
            if subs:   # структурированный :86: (немецкий/китайский вариант): ?20–?29 назначение, ?32–?33 контрагент
                last["purpose"] = " ".join(subs.get(f"{i:02d}", "") for i in range(20, 30)).strip()[:1000] or last["purpose"]
                last["counterparty"] = (subs.get("32", "") + subs.get("33", "")).strip()[:255]
            else:
                m = re.search(r"/(?:NAME|ORDP|BENM)/([^/]+)", details)
                if m:
                    last["counterparty"] = m.group(1).strip()[:255]
                last["purpose"] = re.sub(r"\s+", " ", details).strip()[:1000]
    result = {"format": "MT940 (SWIFT)", "rows": rows, "warnings": [NOT_IN_FILE] if several and not rows else []}
    if [b[0] for b in balances] == ["60", "62"] and balances[0][1] == balances[1][1]:
        _check_balance(result, balances[0][2], balances[1][2])
    return result


# ------------------------------------------------------------------ ISO 20022 camt.053

def parse_camt053(content: bytes, our_account: str = "") -> dict:
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        return {"format": "camt.053 (ISO 20022)", "rows": [], "warnings": ["XML повреждён"]}

    def strip(tag: str) -> str:
        return tag.split("}", 1)[-1]

    def find(el, path: str):
        cur = [el]
        for part in path.split("/"):
            cur = [c for x in cur for c in list(x) if strip(c.tag) == part]
            if not cur:
                return None
        return cur[0]

    def txt(el, path: str) -> str:
        x = find(el, path) if el is not None else None
        return (x.text or "").strip() if x is not None and x.text else ""

    rows = []
    stmts = [x for x in root.iter() if strip(x.tag) == "Stmt"] or [root]
    num = {id(x): txt(x, "Acct/Id/IBAN") or txt(x, "Acct/Id/Othr/Id") for x in stmts}
    several = _several(list(num.values()))
    if several:   # D-345: берём только выбранный счёт
        stmts = [x for x in stmts if same_account(num[id(x)], our_account)]
    for ntry in (y for x in stmts for y in x.iter()):
        if strip(ntry.tag) != "Ntry":
            continue
        amt_el = find(ntry, "Amt")
        amount = _dec(amt_el.text if amt_el is not None else "")
        cur = amt_el.get("Ccy", "") if amt_el is not None else ""
        direction = "in" if txt(ntry, "CdtDbtInd") == "CRDT" else "out" if txt(ntry, "CdtDbtInd") == "DBIT" else ""
        booked = _d(txt(ntry, "BookgDt/Dt") or txt(ntry, "BookgDt/DtTm") or txt(ntry, "ValDt/Dt"))
        ref = txt(ntry, "AcctSvcrRef") or txt(ntry, "NtryRef") or txt(ntry, "NtryDtls/TxDtls/Refs/EndToEndId")
        party = "Dbtr" if direction == "in" else "Cdtr"
        cp = txt(ntry, f"NtryDtls/TxDtls/RltdPties/{party}/Nm") or txt(ntry, f"NtryDtls/TxDtls/RltdPties/{party}/Pty/Nm")
        purpose = " ".join(x.text.strip() for x in ntry.iter() if strip(x.tag) == "Ustrd" and x.text) or txt(ntry, "AddtlNtryInf")
        rows.append(_row(booked, direction, amount, cp, purpose, ref, cur))
    result = {"format": "camt.053 (ISO 20022)", "rows": rows, "warnings": [NOT_IN_FILE] if several and not rows else []}
    if len(stmts) == 1:
        balances = {}
        for el in stmts[0]:
            if strip(el.tag) != "Bal":
                continue
            code, sign, amt = txt(el, "Tp/CdOrPrtry/Cd"), txt(el, "CdtDbtInd"), _dec(txt(el, "Amt"))
            if code in ("OPBD", "CLBD") and amt is not None and sign in ("DBIT", "CRDT"):
                if code in balances or any(r["currency"] != find(el, "Amt").get("Ccy") for r in rows):
                    return result
                balances[code] = amt if sign == "CRDT" else -amt
        _check_balance(result, balances.get("OPBD"), balances.get("CLBD"))
    return result


# ------------------------------------------------------------------ определение формата

def detect(content: bytes, file_name: str) -> Optional[str]:
    head = content[:4096]
    low = (file_name or "").lower()
    try:
        h = _text(head)
    except Exception:   # noqa: BLE001
        h = ""
    if "1CClientBankExchange" in h:
        return "1c"
    if head.lstrip().startswith(b"<?xml") or low.endswith(".xml"):
        if b"camt.053" in content[:2000] or b"BkToCstmrStmt" in content[:4000]:
            return "camt053"
        return None
    if re.search(r"^:20:", h, re.M) and re.search(r"^:6[01][FM]?:", h, re.M) or low.endswith((".sta", ".mt940", ".940")):
        return "mt940"
    return None


def parse(kind: str, content: bytes, our_account: str) -> dict:
    if kind == "1c":
        return parse_1c(content, our_account)
    if kind == "mt940":
        return parse_mt940(content, our_account)
    return parse_camt053(content, our_account)
