"""D-345: одно поле «Выписки» — CRM сама определяет счёт, банк и компанию по номеру счёта, записанному в файле.

Файл → счета в нём → счёт «Финансов» с тем же номером в реквизитах компании → предпросмотр по каждому счёту (ничего не проводится).
По названию банка или имени файла счёт не подбирается: нет точного совпадения — выбирает человек.
Статусы: ready — предпросмотр готов; empty — операций за период нет; no_account — реквизиты есть, счёт в «Финансах» не заведён;
unknown — такого номера в CRM нет (или он не виден пользователю); choose — номер не найден в файле или подходит несколько счетов;
error — файл не разобран.
"""
from __future__ import annotations

import re

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import BankProfile, FinanceAccount, LegalEntity, LegalProfile
from . import imports as imp
from . import statement_formats as sf
from .accounts import mask


def _table_accounts(content: bytes, file_name: str) -> list[dict]:
    """Таблица: номер — в шапке над заголовком, иначе единственный счёт, который есть в каждой строке (СберБизнес: дебет или кредит)."""
    table = [r for r in imp._read_table(content, file_name) if any((c or "").strip() for c in r)]
    nums = lambda rows: [set(re.findall(r"(?<!\d)[24]\d{19}(?!\d)", " \n".join(re.sub(r"(?<=\d)[ \u00a0](?=\d)", "", str(c or "")) for c in r))) for r in rows]  # noqa: E731
    try:
        hdr = imp._header_row(table)
    except HTTPException:
        hdr = min(len(table), 15)
    found = set().union(*nums(table[:hdr])) if hdr else set()
    if len(found) != 1:
        body = [x for x in nums(table[hdr + 1:]) if x]
        common = set.intersection(*body) if len(body) > 1 else set()
        found = (found & common) or common if len(common) == 1 else found
    if len(found) != 1:   # ни одного или несколько — не угадываем
        return []
    n = found.pop()
    return [{"number": n, "currency": sf.currency_of(n), "bank": "", "from": "", "to": ""}]


def _own(db: Session) -> list[tuple[BankProfile, LegalEntity]]:
    return db.execute(select(BankProfile, LegalEntity).join(LegalProfile, LegalProfile.id == BankProfile.profile_id)
                      .join(LegalEntity, LegalEntity.id == LegalProfile.owner_id)
                      .where(LegalProfile.owner_kind == "own", LegalProfile.is_active.is_(True), BankProfile.status == "active", BankProfile.account != "")).all()


def upload(db: Session, user, vis, file_name: str, content: bytes) -> list[dict]:
    """Счета файла со статусом; для ready — номер пакета предпросмотра и сверка."""
    if not content:
        return [{"status": "error", "message": "Файл пустой"}]
    kind = sf.detect(content, file_name)
    try:
        found = sf.accounts_in(kind, content) if kind else _table_accounts(content, file_name)
    except HTTPException as e:
        return [{"status": "error", "message": _msg(e)}]
    if not found:
        return [{"status": "choose", "message": "Номер счёта в файле не найден — выберите счёт", "options": []}]
    own = _own(db)
    active = {a.bank_profile_id: a for a in db.scalars(select(FinanceAccount).where(FinanceAccount.status == "active", FinanceAccount.bank_profile_id.is_not(None)))}
    return [_one(db, user, vis, file_name, content, kind, x, own, active) for x in found]


def _msg(e: HTTPException) -> str:
    return e.detail if isinstance(e.detail, str) else (e.detail or {}).get("message") or "Файл не разобран"


def _one(db: Session, user, vis, file_name: str, content: bytes, kind, x: dict, own: list, active: dict) -> dict:
    out = {"account_masked": mask(x["number"]), "number": x["number"], "bank": x["bank"], "currency": x["currency"], "from": x["from"], "to": x["to"]}
    if kind:
        rows = sf.parse(kind, content, x["number"])["rows"]
        days = sorted(r["booked_on"] for r in rows if r["booked_on"])
        if days:
            out["from"], out["to"] = out["from"] or days[0], out["to"] or days[-1]
    else:
        rows = None
    match = [(b, e) for b, e in own if sf.same_account(x["number"], b.account) and vis.entity(e.id)]
    if len(match) > 1 and x["currency"]:   # один номер на несколько валют
        match = [(b, e) for b, e in match if (b.currency or "").upper() == x["currency"]] or match
    if len(match) == 1:
        b, e = match[0]
        out.update(bank=b.bank_name or out["bank"], company=e.name, currency=(b.currency or "").upper() or out["currency"])
    if rows is not None and not rows:
        return {**out, "status": "empty"}
    accs = [active[b.id] for b, _ in match if b.id in active and vis.account_id(active[b.id].id)]
    if len(accs) > 1:
        return {**out, "status": "choose", "message": "Этот номер указан у нескольких счетов — выберите нужный", "options": [a.id for a in accs]}
    if not accs:
        if len(match) == 1:
            b, e = match[0]
            return {**out, "status": "no_account", "message": "Счёт есть в реквизитах компании, но не добавлен в «Финансы»", "bank_profile_id": b.id, "legal_entity_id": e.id}
        return {**out, "status": "unknown", "message": "Счёта с таким номером нет в реквизитах компаний, доступных вам"}
    a = accs[0]
    out.update(account_id=a.id, account_title=a.title)
    try:
        b = imp.preview(db, user, a, file_name, content)
    except HTTPException as err:   # таблица с нераспознанными заголовками — сопоставление колонок вручную
        return {**out, "status": "choose", "message": _msg(err), "options": [a.id]}
    if not out["from"]:
        days = sorted(r["booked_on"] for r in b.rows if r["booked_on"])
        out["from"], out["to"] = (days[0], days[-1]) if days else ("", "")
    return {**out, "status": "ready", "import_id": b.id, "summary": imp._summary(b.rows), "warnings": b.mapping.get("warnings") or [],
            "bank_totals_ok": b.mapping.get("bank_totals_ok")}
