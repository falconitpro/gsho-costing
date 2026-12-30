"""Раздел «Финансы», вариант Б: тонкий роутер /api/finance (docs/finance/04_API_и_права.md).

Бизнес-логика — в services/finance. Каждый endpoint проверяет право на функцию и видимость объекта.
Деньги в JSON — строки с двумя знаками. Mutation банковского факта требуют заголовок Idempotency-Key.
"""
from __future__ import annotations

import re

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel, BeforeValidator, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.files import safe_filename
from ..core.auth import CurrentUser, get_current_user
from ..core.roles import Role
from ..db import get_db
from ..models import AuditLog, Contract, FinanceAccount, FinanceAllocation, FinanceBalanceSnapshot, FinanceObligation, FinanceTransaction, FinanceView, LegalEntity
from ..services.finance import access, accounts as acc, obligations as obl, overview as ov, planfact as pf, transactions as txs, txview
from ..services.finance import imports as imp_fields
from ..services.finance.money import ccy, clean, dec, s
from ..services.finance.turnover import can_view as can_turnover
from ..core.clock import today as msk_today

router = APIRouter(prefix="/api/finance", tags=["finance"])

DecimalIn = Annotated[Decimal, BeforeValidator(clean)]   # суммы и курсы из форм: «562 197,66» принимается наравне с «562197.66»


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Конфликт: такая запись уже существует (дубль операции, ключа или счёта)")


def _key(idem: Optional[str], required: bool = True) -> str:
    k = (idem or "").strip()
    if not k:
        if required:
            raise HTTPException(400, "Заголовок Idempotency-Key обязателен для этого действия")
        import uuid
        k = f"auto:{uuid.uuid4()}"
    if len(k) > 120:
        raise HTTPException(400, "Idempotency-Key длиннее 120 символов")
    return k


def _money(v, what: str = "Сумма") -> Decimal:
    try:
        d = dec(v)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if d is None:
        raise HTTPException(422, f"{what}: не указана")
    return d


def _ccy(v) -> str:
    try:
        return ccy(v)
    except ValueError as e:
        raise HTTPException(422, str(e))


# ------------------------------------------------------------------ мета и обзор

@router.get("/meta")
def meta(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    ents = [{"id": e.id, "code": e.code, "name": e.name, "currency": e.currency} for e in db.scalars(select(LegalEntity).order_by(LegalEntity.name)).all()]
    currencies = sorted({c for (c,) in db.execute(select(FinanceObligation.currency).distinct()).all()} | {a.currency for a in db.scalars(select(FinanceAccount)).all()})
    return {"can_edit": access.can_edit(user), "can_manage": can_turnover(user), "entities": ents, "currencies": currencies, "today": msk_today().isoformat(),
            "tabs": ["overview", "calendar", "debt", "liquidity"] + (["economy"] if (user.can("finance_analytics", 1) and user.can("cost", 1)) else []) + ["exposure", "reconciliation"], "import_fields": imp_fields.FIELD_TITLES, "statuses": obl.STATUS_TITLES}


@router.get("/overview")
def overview(as_of: Optional[date] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    return ov.build(db, access.Visibility(db, user), as_of or msk_today())


@router.get("/planfact")
def planfact(as_of: Optional[date] = None, currency: Optional[str] = None, direction: Optional[str] = Query(None, pattern="^(in|out)$"),
             back: int = Query(5, ge=0, le=24), forward: int = Query(2, ge=0, le=12),
             db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-167: план/факт по месяцам и сравнение с прошлым периодом (определения — в ответе, раздел definitions)."""
    access.require_read(user)
    return pf.build(db, access.Visibility(db, user), as_of or msk_today(), back=back, forward=forward,
                    currency=currency.upper() if currency else None, direction=direction)


@router.get("/planfact/items")
def planfact_items(period: str = Query(..., pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$"), currency: str = Query(..., min_length=3, max_length=3),
                   direction: str = Query(..., pattern="^(in|out)$"), kind: str = Query(..., pattern="^(plan|fact)$"), as_of: Optional[date] = None,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Расшифровка ячейки план/факт: обязательства (план) или разнесённые оплаты (факт) за месяц."""
    access.require_read(user)
    if not 1 <= int(period[:4]) <= 9999:
        raise HTTPException(422, "Некорректный год")
    return pf.items(db, access.Visibility(db, user), as_of or msk_today(), period, currency.upper(), direction, kind)


# ------------------------------------------------------------------ обязательства

@router.get("/obligations")
def obligations(as_of: Optional[date] = None, direction: Optional[str] = Query(None, pattern="^(in|out)$"), currency: Optional[str] = None,
                legal_entity_id: Optional[str] = None, deal_id: Optional[str] = None, contract_id: Optional[str] = None, status: Optional[str] = None,
                source_type: Optional[str] = Query(None, pattern="^(contract|purchase_order|batch|calculation|penalty|warranty_claim|claim)$"),
                date_from: Optional[date] = None, date_to: Optional[date] = None, search: str = "", include_inactive: bool = False, reconciliation: bool = False,
                limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    f = obl.ObligationFilter(as_of=as_of or msk_today(), direction=direction, currency=currency.upper() if currency else None, legal_entity_id=legal_entity_id,
                             deal_id=deal_id, contract_id=contract_id, source_type=source_type, status=status, date_from=date_from, date_to=date_to, search=search.strip(),
                             include_inactive=include_inactive, reconciliation=reconciliation, limit=limit, offset=offset)
    return obl.query(db, access.Visibility(db, user), f)


def _obligation(db: Session, user: CurrentUser, oid: str) -> tuple[FinanceObligation, access.Visibility]:
    vis = access.Visibility(db, user)
    o = db.get(FinanceObligation, oid)
    if o is None or not vis.obligation(o):
        raise HTTPException(404, "Обязательство не найдено")
    return o, vis


@router.get("/undated")
def undated(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Ожидаемые суммы без согласованной даты (запчасти): отдельный блок, не входит в датированный календарь (D-018, D-124)."""
    access.require_read(user)
    from ..services.finance.sources import parts_undated
    return {"parts": parts_undated(db, user)}


@router.get("/obligations/{oid}")
def obligation_card(oid: str, as_of: Optional[date] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Карточка: строка реестра + разнесения с операциями + история синхронизации. Юридические условия — только чтение."""
    access.require_read(user)
    o, vis = _obligation(db, user, oid)
    row = obl.query(db, vis, obl.ObligationFilter(as_of=as_of or msk_today(), ids=[o.id], include_inactive=True, limit=1))["items"][0]
    allocs = db.scalars(select(FinanceAllocation).where(FinanceAllocation.obligation_id == o.id).order_by(FinanceAllocation.created_at)).all()
    tx_by = {t.id: t for t in db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_([a.transaction_id for a in allocs] or ["-"]))).all()}
    hist = db.scalars(select(AuditLog).where(AuditLog.entity == "finance_obligation", AuditLog.entity_id == o.id).order_by(AuditLog.at.desc()).limit(50)).all()
    basis = o.basis_snapshot or {}
    return {**row, "terms_text": basis.get("terms_text", ""), "event_source": basis.get("event_source", ""), "pending": basis.get("pending"),
            "allocations": [txs.alloc_dto(a, tx_by.get(a.transaction_id)) for a in allocs],
            "history": [{"at": h.at.isoformat(), "action": h.action, "user_id": h.user_id, "before": h.before, "after": h.after, "comment": h.comment} for h in hist],
            "readonly_note": "Сумма и срок редактируются в договоре (доп. соглашением). Здесь — только проекция строки графика."}


@router.get("/obligations/{oid}/explanation")
def obligation_explanation(oid: str, as_of: Optional[date] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    o, vis = _obligation(db, user, oid)
    day = as_of or msk_today()
    allocs = db.scalars(select(FinanceAllocation).where(FinanceAllocation.obligation_id == o.id)).all()
    st = obl.status_of(o, obl.paid_map(db, [o.id])[o.id], day)
    return {
        "value": s(st["remaining"]), "currency": o.currency, "as_of": day.isoformat(),
        "formula": "остаток = max(сумма обязательства − Σ подтверждённых разнесений, 0); временные разнесения показываются отдельно и в оплату не входят",
        "amount": s(o.amount), "status": st["status"], "status_rule": "просрочка — только от юридического срока; прогнозная дата её не отменяет",
        "included": [{"id": a.id, "transaction_id": a.transaction_id, "amount": s(a.amount_obligation), "status": a.status} for a in allocs if a.status == "confirmed"],
        "excluded": [{"id": a.id, "transaction_id": a.transaction_id, "amount": s(a.amount_obligation), "reason": "временное разнесение — требует подтверждения" if a.status == "provisional" else f"сторнировано: {a.reverse_reason}"}
                     for a in allocs if a.status != "confirmed"],
        "source": {"type": o.source_type, "id": o.source_id, "line_key": o.source_line_key, "revision": o.source_revision, "synced_at": o.synced_at.isoformat() if o.synced_at else None,
                   "url": obl.source_url(o)},
        "dates": {"legal_due_on": o.legal_due_on.isoformat() if o.legal_due_on else None, "legal_due_text": o.legal_due_text,
                  "forecast_on": o.forecast_on.isoformat() if o.forecast_on else None, "event_on": o.event_on.isoformat() if o.event_on else None, "event_is_fact": o.event_is_fact},
        "flags": st["flags"], "fx": [{"allocation_id": a.id, "rate": str(a.fx_rate), "on": a.fx_on.isoformat() if a.fx_on else None, "source": a.fx_source} for a in allocs if a.fx_rate],
    }


@router.post("/sync")
def sync(dry_run: bool = True, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Пересборка проекции подписанных договоров. По умолчанию dry-run — только отчёт, без изменений."""
    access.require_edit(user)
    # dry-run: вся пересборка (обязательства → признание → старые отметки) выполняется целиком и откатывается одним rollback,
    # чтобы отчёт пробного прогона совпадал с настоящей сборкой (связь старой отметки с только что собранной строкой — D-147)
    rep = obl.rebuild(db, user.id, dry_run=False)
    rep["dry_run"] = dry_run
    from ..services.finance import recognition as rec   # старые факты по статьям план/факта → события признания (один раз)
    rep["recognition_migrated"] = rec.migrate_planfact(db, user.id)
    from ..services.finance import legacy as leg   # отметки оплаты, сделанные до включения раздела → «требует сверки» (D-147)
    rep["legacy_marks"] = leg.inventory(db, user.id)
    if not dry_run:
        _commit(db)
    else:
        db.rollback()
    return rep


# ------------------------------------------------------------------ ликвидность

@router.get("/liquidity")
def liquidity(as_of: Optional[date] = None, horizon_days: int = Query(90, ge=7, le=730), group_by: str = Query("week", pattern="^(day|week)$"),
              currency: Optional[str] = None, legal_entity_id: Optional[str] = None, account_id: Optional[str] = None, threshold: DecimalIn = Decimal(0),
              exclude_intragroup: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Прогноз остатков по валютам от подтверждённого остатка; неизвестный остаток — null, не ноль.
    exclude_intragroup — сводный прогноз группы без платежей между компаниями группы (D-163)."""
    access.require_read(user)
    from ..services.finance import liquidity as liq
    return liq.build(db, access.Visibility(db, user), as_of or msk_today(), horizon_days, group_by, currency, legal_entity_id, account_id, _money(threshold, "Порог"),
                     exclude_intragroup=exclude_intragroup)


@router.get("/liquidity/explanation")
def liquidity_explanation(currency: str, on: date, as_of: Optional[date] = None, group_by: str = Query("week", pattern="^(day|week)$"),
                          horizon_days: int = Query(90, ge=7, le=730), exclude_intragroup: bool = False,
                          db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    from ..services.finance import liquidity as liq
    return liq.explain_point(db, access.Visibility(db, user), as_of or msk_today(), _ccy(currency), on, group_by, horizon_days, exclude_intragroup)


@router.get("/intragroup")
def intragroup(as_of: Optional[date] = None, currency: Optional[str] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Внутригрупповые расчёты: кто из компаний группы кому должен — по парам и валютам, сальдо пар (D-162)."""
    access.require_read(user)
    from ..services.finance import intragroup as ig
    return ig.build(db, access.Visibility(db, user), as_of or msk_today(), _ccy(currency) if currency else None)


# ------------------------------------------------------------------ импорт выписки

@router.post("/imports/preview", status_code=201)
async def import_preview(account_id: str = Form(...), file: UploadFile = File(...), mapping: str = Form(""), number: str = Form(""),
                         db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Разбор CSV/XLSX: строки, ошибки, дубли, итоги. Ничего не проводит."""
    access.require_edit(user)
    import json
    from ..services.finance import imports as imp
    try:
        m = json.loads(mapping) if mapping.strip() else None
    except ValueError:
        raise HTTPException(422, "Сопоставление колонок — JSON")
    b = imp.preview(db, user, _account(db, account_id, user), file.filename or "", await file.read(), m, number[:64])
    _commit(db)
    return imp.dto(b, db)


@router.post("/imports/upload", status_code=201)
async def import_upload(file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-345: файл без выбора счёта — счета, банк и компания определяются по номеру в файле; по каждому — предпросмотр. Ничего не проводит."""
    access.require_edit(user)
    from ..services.finance import statement_upload as up
    items = up.upload(db, user, access.Visibility(db, user), file.filename or "", await file.read())
    _commit(db)
    return {"file_name": file.filename or "", "items": items}


class ImportConfirmIn(BaseModel):
    use_opening: bool = False
    rows: Optional[list[int]] = None   # номера строк файла; пусто — все валидные


def _import(db: Session, iid: str, user: Optional[CurrentUser] = None):
    from ..models import FinanceImportBatch
    b = db.get(FinanceImportBatch, iid)
    if b is None or (user is not None and not access.Visibility(db, user).account_id(getattr(b, "account_id", None))):
        raise HTTPException(404, "Импорт не найден")
    return b


@router.get("/imports/{iid}")
def import_get(iid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    from ..services.finance import imports as imp
    return imp.dto(_import(db, iid, user), db)


@router.post("/imports/{iid}/confirm")
def import_confirm(iid: str, body: ImportConfirmIn, idem: Optional[str] = Header(None, alias="Idempotency-Key"),
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    from ..services.finance import imports as imp
    b = imp.confirm(db, user, _import(db, iid, user), body.rows, _key(idem), use_opening=body.use_opening)
    _commit(db)
    return imp.dto(b, db)


# ------------------------------------------------------------------ D-265: ИНН контрагента вручную (в выписке его не было)

class InnIn(BaseModel):
    inn: str


def _valid_inn(v: str) -> str:
    from ..adapters.company_registry import inn_valid
    inn = re.sub(r"\D", "", v or "")
    if not inn_valid(inn):
        raise HTTPException(422, "ИНН неверный: 10 цифр для организации или 12 для ИП, с правильными контрольными цифрами")
    return inn


@router.post("/imports/{iid}/rows/{n}/inn")
def import_row_inn(iid: str, n: int, body: InnIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    from ..services.finance import imports as imp
    b = _import(db, iid, user)
    k = imp.set_inn(b, n, _valid_inn(body.inn))
    _commit(db)
    out = imp.dto(b, db)
    out["inn_rows"] = k
    return out


@router.post("/transactions/{tid}/counterparty-inn")
def transaction_inn(tid: str, body: InnIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """ИНН у операции без ИНН — и у других операций того же контрагента (по наименованию) без ИНН; связь с карточкой — по ИНН."""
    access.require_edit(user)
    from ..services.deal_service import audit
    tx = _tx_scoped(db, user, tid)
    inn = _valid_inn(body.inn)
    if tx.counterparty_inn and tx.counterparty_inn != inn:
        raise HTTPException(409, "У операции уже есть ИНН из выписки")
    same = [tx]
    if (tx.counterparty_name or "").strip():
        same += [t for t in db.scalars(select(FinanceTransaction).where(FinanceTransaction.counterparty_name == tx.counterparty_name,
                                                                    FinanceTransaction.counterparty_inn == "", FinanceTransaction.id != tx.id)).all()]
    for t in same:
        t.counterparty_inn = inn
    audit(db, user.id, None, "finance_transaction", tx.id, "counterparty_inn", after={"inn": inn, "operations": len(same)})
    _commit(db)
    return {"inn": inn, "operations": len(same)}


# ------------------------------------------------------------------ D-263: договор из назначения платежа

class RowContractIn(BaseModel):
    action: str = Field(pattern="^(link|later|not_contract|clear)$")
    contract_id: Optional[str] = None


@router.post("/imports/{iid}/rows/{n}/contract")
def import_row_contract(iid: str, n: int, body: RowContractIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Решение по договору строки до проведения: «Да, это он» (link), «Позже», «Это не договор» или отменить решение.
    Применяется ко всем строкам выписки с той же ссылкой."""
    access.require_edit(user)
    from ..services.finance import imports as imp
    b = _import(db, iid, user)
    if body.action == "link":
        c = db.get(Contract, body.contract_id or "")
        if c is None:
            raise HTTPException(404, "Договор не найден")
        choice = {"action": "link", "contract_id": c.id}
    else:
        choice = {} if body.action == "clear" else {"action": body.action}
    imp.set_choice(db, b, n, choice)
    from ..services.deal_service import audit
    audit(db, user.id, None, "finance_import", b.id, "contract_choice", after={"row": n, **choice})
    _commit(db)
    return imp.dto(b, db)


@router.post("/imports/{iid}/rows/{n}/contract/create")
async def import_row_contract_create(iid: str, n: int, number: str = Form(""), signed_on: Optional[date] = Form(None), kind: str = Form(""),
                                     subject: str = Form(""), amount: Optional[float] = Form(None), file: Optional[UploadFile] = File(None),
                                     db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Внести сейчас»: короткая карточка договора из строки выписки (номер, дата, вид, предмет, скан). Контрагент — по ИНН строки.
    Скан и все данные — договор подтверждается сразу, если вносит юрист, ЗГД или ответственный; иначе ждёт подтверждения."""
    access.require_edit(user)
    from ..api.legal_contracts import _can_confirm, save_file
    from ..services.finance import contract_refs as crf
    from ..services.finance import imports as imp
    b = _import(db, iid, user)
    if b.status != "preview":
        raise HTTPException(409, "Выписка уже проведена")
    row = next((r for r in b.rows if r["n"] == n), None)
    if row is None or not row.get("contract_ref"):
        raise HTTPException(404, "В строке нет ссылки на договор")
    number = number.strip() or (row["contract_ref"].get("number") or "")
    on = signed_on or (date.fromisoformat(row["contract_ref"]["on"]) if row["contract_ref"].get("on") else None)
    if not number and not on:
        raise HTTPException(422, "Укажите номер или дату договора")
    if on and on > msk_today():
        raise HTTPException(422, "Дата договора в будущем")
    from ..services import legal_contracts as legal
    if kind and kind not in legal.KINDS:
        raise HTTPException(422, "Неизвестный вид договора")
    a = db.get(FinanceAccount, b.account_id)
    c, new = crf.register(db, user.id, inn=row.get("counterparty_inn") or "", fx_row=row, cp_name=imp._clean_cp(row.get("counterparty") or ""),
                          direction="income" if row["direction"] == "in" else "expense", number=number, on=on, own_entity_id=a.legal_entity_id if a else None,
                          kind=kind, subject=subject.strip()[:2000], amount=amount, currency=a.currency if a else "RUB", confirmed_now=True)
    if not new and c.unconfirmed:   # такой договор уже внесён (неподтверждённым) — дополняем его
        if subject.strip() and not (c.subject or "").strip():
            c.subject = subject.strip()[:2000]
        if amount and not c.amount:
            c.amount = amount
    if file is not None and file.filename:
        save_file(db, c, user.id, file.filename, await file.read(), "signed_scan", "из строки банковской выписки")
    confirmed = False
    if c.unconfirmed and not crf.missing_for_confirm(c) and _can_confirm(user, c):
        crf.confirm(db, c, user.id)
        confirmed = True
    elif new:
        crf.notify_registered(db, [c])
    imp.set_choice(db, b, n, {"action": "create", "contract_id": c.id})
    from ..services.deal_service import audit
    audit(db, user.id, None, "contract", c.id, "create_from_statement", after={"number": c.number, "cp_number": c.cp_number, "confirmed": confirmed, "import": b.id})
    _commit(db)
    out = imp.dto(b, db)
    out["created_contract"] = {"id": c.id, "number": c.number, "cp_number": c.cp_number, "unconfirmed": bool(c.unconfirmed), "new": new,
                               "missing": crf.missing_for_confirm(c) if c.unconfirmed else []}
    return out


# ------------------------------------------------------------------ D-266: автоматическая загрузка выписки из банка

class BankConnIn(BaseModel):
    provider: str = Field(pattern="^(sber_api|alfa_api|demo)$")
    enabled: bool = False
    mode: str = Field(default="auto", pattern="^(auto|preview)$")   # D-268: auto — исправные строки проводятся сами


def _bank_admin(user: CurrentUser) -> None:
    access.require_edit(user)
    if not user.has(Role.FD, Role.GD):
        raise HTTPException(403, "Подключают банк к счёту ФД и ЗГД")


@router.get("/bank-connections")
def bank_connections(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    from ..models.finance import BankConnection
    from ..services.finance import bank_sync as bs
    vis = access.Visibility(db, user)
    conns = {c.account_id: c for c in db.scalars(select(BankConnection)).all()}
    items = [bs.dto(db, conns.get(a.id), a) for a in db.scalars(select(FinanceAccount).where(FinanceAccount.status == "active").order_by(FinanceAccount.title)).all()
             if vis.account(a)]
    provs = []
    for code, title in bs.PROVIDERS.items():
        ok, why = bs.provider(code).ready()
        if code == "demo" and not ok:
            continue
        provs.append({"code": code, "title": title, "ready": ok, "note": why})
    return {"items": items, "providers": provs, "can_manage": access.can_edit(user) and user.has(Role.FD, Role.GD), "can_sync": access.can_edit(user)}


@router.put("/bank-connections/{account_id}")
def bank_connection_set(account_id: str, body: BankConnIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _bank_admin(user)
    from ..models.finance import BankConnection
    from ..services.deal_service import audit
    from ..services.finance import bank_sync as bs
    a = _account(db, account_id, user)
    if body.provider == "demo" and not bs.provider("demo").ready()[0]:
        raise HTTPException(422, "Демо-подключение — только на тестовом стенде")
    c = db.scalar(select(BankConnection).where(BankConnection.account_id == a.id))
    if c is None:
        c = BankConnection(account_id=a.id, provider=body.provider, created_by=user.id)
        db.add(c)
    elif c.provider != body.provider:
        c.provider, c.token_blob, c.token_kid, c.loaded_through = body.provider, "", "", None   # другой банк — доступ получать заново
    c.enabled, c.mode = body.enabled, body.mode
    db.flush()
    audit(db, user.id, None, "bank_connection", c.id, "set", after={"account": a.title, "provider": c.provider, "enabled": c.enabled, "mode": c.mode})
    _commit(db)
    return bs.dto(db, c, a)


@router.post("/bank-connections/{account_id}/sync")
def bank_connection_sync(account_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    from ..models.finance import BankConnection
    from ..services.finance import bank_sync as bs
    a = _account(db, account_id, user)
    c = db.scalar(select(BankConnection).where(BankConnection.account_id == a.id))
    if c is None:
        raise HTTPException(404, "Банк к счёту не подключён")
    r = bs.sync(db, c, force_today=True)
    _commit(db)
    return {**bs.dto(db, c, a), "result": r}


@router.get("/bank-connections/{account_id}/sber/authorize")
def bank_sber_authorize(account_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Адрес входа уполномоченного лица в СберБизнес: после согласия банк вернёт код на /api/finance/bank/sber/callback."""
    _bank_admin(user)
    import secrets as _s
    from ..models.finance import BankConnection
    from ..services.finance import bank_sync as bs
    a = _account(db, account_id, user)
    c = db.scalar(select(BankConnection).where(BankConnection.account_id == a.id, BankConnection.provider == "sber_api"))
    if c is None:
        raise HTTPException(404, "Сначала выберите для счёта «Сбербанк — Sber API»")
    p = bs.SberApiProvider()
    ok, why = p.ready()
    if not ok:
        raise HTTPException(409, f"Sber API не настроен на сервере: {why}")
    c.oauth_state = _s.token_urlsafe(24)
    _commit(db)
    return {"url": p.authorize_url(c.oauth_state)}


@router.get("/bank/sber/callback")
def bank_sber_callback(code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from fastapi.responses import RedirectResponse
    from ..models.finance import BankConnection
    from ..services.deal_service import audit
    from ..services.finance import bank_sync as bs
    from ..services.mfa import encrypt
    c = db.scalar(select(BankConnection).where(BankConnection.oauth_state == state)) if state else None
    if error or c is None or not code:
        return RedirectResponse("/finance?tab=liquidity&bank=error", status_code=303)
    _bank_admin(user)
    try:
        tok = bs.SberApiProvider().exchange_code(code)
    except bs.BankNotReady as e:
        c.last_error, c.oauth_state = str(e)[:500], ""
        _commit(db)
        return RedirectResponse("/finance?tab=liquidity&bank=error", status_code=303)
    c.token_blob, c.token_kid = encrypt(tok.get("refresh_token") or "")
    c.oauth_state, c.last_error = "", ""
    audit(db, user.id, None, "bank_connection", c.id, "authorized", after={"provider": c.provider})
    _commit(db)
    return RedirectResponse("/finance?tab=liquidity&bank=ok", status_code=303)


# ------------------------------------------------------------------ конвертация валют

class FxIn(BaseModel):
    sell_account_id: str
    buy_account_id: str
    sell_amount: DecimalIn
    buy_amount: DecimalIn
    rate: DecimalIn                       # единиц проданной валюты за 1 единицу купленной
    rate_source: str = ""
    executed_at: datetime
    external_ref: str = ""
    comment: str = ""
    sell_transaction_id: Optional[str] = None   # связать с уже проведёнными операциями (например, из выписки)
    buy_transaction_id: Optional[str] = None
    fee_amount: Optional[DecimalIn] = None      # комиссия банка — отдельное списание со счёта продажи


@router.get("/fx-operations")
def fx_list(account_id: Optional[str] = None, currency: Optional[str] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    from ..models import FinanceFxOperation
    from ..services.finance import fx
    stmt = select(FinanceFxOperation).order_by(FinanceFxOperation.executed_at.desc())
    vis = access.Visibility(db, user)
    rows = [o for o in db.scalars(stmt).all() if (vis.account_id(o.sell_account_id) or vis.account_id(o.buy_account_id))
            and (not account_id or account_id in (o.sell_account_id, o.buy_account_id))
            and (not currency or currency.upper() in (o.sell_currency, o.buy_currency))]
    return {"items": [fx.dto(db, o) for o in rows], "can_edit": access.can_edit(user)}


@router.post("/fx-operations", status_code=201)
def fx_create(body: FxIn, idem: Optional[str] = Header(None, alias="Idempotency-Key"), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Конвертация: две ноги (списание проданной, зачисление купленной валюты) — новые или уже проведённые; не выручка и не расход."""
    access.require_edit(user)
    _account(db, body.sell_account_id, user)   # D-246: оба счёта — в области пользователя
    _account(db, body.buy_account_id, user)
    from ..services.finance import fx
    from ..services.finance.money import rate as to_rate
    try:
        r = to_rate(body.rate)
    except ValueError as e:
        raise HTTPException(422, str(e))
    op = fx.create(db, user, sell_account_id=body.sell_account_id, buy_account_id=body.buy_account_id, sell_amount=_money(body.sell_amount), buy_amount=_money(body.buy_amount),
                   rate=r, rate_source=body.rate_source, executed_at=body.executed_at, external_ref=body.external_ref, comment=body.comment, key=_key(idem),
                   sell_transaction_id=body.sell_transaction_id, buy_transaction_id=body.buy_transaction_id,
                   fee_amount=_money(body.fee_amount, "Комиссия") if body.fee_amount not in (None, "") else None)
    _commit(db)
    return fx.dto(db, op)


@router.post("/fx-operations/{fid}/reverse")
def fx_reverse(fid: str, body: ReasonIn, idem: Optional[str] = Header(None, alias="Idempotency-Key"), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    from ..models import FinanceFxOperation
    from ..services.finance import fx
    o = db.get(FinanceFxOperation, fid)
    if o is not None and not access.Visibility(db, user).account_id(o.sell_account_id):
        raise HTTPException(404, "Конвертация не найдена")
    op = fx.reverse(db, user, fid, body.reason, _key(idem))
    _commit(db)
    return fx.dto(db, op)


# ------------------------------------------------------------------ счета и остатки

class AccountIn(BaseModel):
    legal_entity_id: str
    bank_profile_id: str
    title: str = ""
    currency: Optional[str] = None
    note: str = ""


class ReasonIn(BaseModel):
    reason: str = ""


class SnapshotIn(BaseModel):
    as_of: datetime
    boundary: str = Field("instant", pattern="^(instant|start|end)$")
    amount: DecimalIn
    source: str = Field("manual", pattern="^(manual|statement_import|migration)$")
    external_ref: str = ""
    note: str = ""


def _account(db: Session, aid: str, user: Optional[CurrentUser] = None, edit: bool = False) -> FinanceAccount:
    a = db.get(FinanceAccount, aid)
    if a is None or (user is not None and not access.Visibility(db, user).account(a)):
        raise HTTPException(404, "Счёт не найден")   # D-246: счёт другой компании для области «Китай» не раскрывается
    return a


def _tx_scoped(db: Session, user: CurrentUser, tid: str) -> FinanceTransaction:
    """D-246: операция по счёту вне области пользователя — 404."""
    tx = db.get(FinanceTransaction, tid)
    if tx is None or not access.Visibility(db, user).transaction(tx):
        raise HTTPException(404, "Операция не найдена")
    return tx


@router.get("/accounts")
def accounts_list(include_archived: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    stmt = select(FinanceAccount).order_by(FinanceAccount.currency, FinanceAccount.title)
    if not include_archived:
        stmt = stmt.where(FinanceAccount.status == "active")
    ents = {e.id: e for e in db.scalars(select(LegalEntity)).all()}
    vis = access.Visibility(db, user)
    return {"items": [acc.dto(db, a, ents) for a in db.scalars(stmt).all() if vis.account(a)], "can_edit": access.can_edit(user)}


@router.get("/accounts/options")
def account_options(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    vis = access.Visibility(db, user)
    return {"items": [x for x in acc.own_banks(db) if vis.entity(x.get("legal_entity_id"))]}


@router.post("/accounts", status_code=201)
def account_create(body: AccountIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    if not access.Visibility(db, user).entity(body.legal_entity_id):
        raise HTTPException(403, "Счета этой компании заводит финансовый директор")
    a = acc.create(db, user, body.legal_entity_id, body.bank_profile_id, body.title, body.currency, body.note)
    _commit(db)
    return acc.dto(db, a)


@router.post("/accounts/{aid}/archive")
def account_archive(aid: str, body: ReasonIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    a = acc.archive(db, user, _account(db, aid, user), body.reason)
    _commit(db)
    return acc.dto(db, a)


@router.get("/accounts/{aid}/balance-snapshots")
def snapshots(aid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    a = _account(db, aid, user)
    rows = db.scalars(select(FinanceBalanceSnapshot).where(FinanceBalanceSnapshot.account_id == a.id).order_by(FinanceBalanceSnapshot.as_of.desc())).all()
    return {"account": acc.dto(db, a), "items": [acc.snapshot_dto(x) for x in rows]}


@router.post("/accounts/{aid}/balance-snapshots", status_code=201)
def snapshot_add(aid: str, body: SnapshotIn, idem: Optional[str] = Header(None, alias="Idempotency-Key"),
                 db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    a = _account(db, aid, user)
    moment = body.as_of
    if body.boundary != "instant":
        from datetime import time, timedelta
        from zoneinfo import ZoneInfo
        # Снимок включительный: в 00:00:00 операция уже принадлежит новому дню.
        day = moment.date() + timedelta(days=int(body.boundary == "end"))
        moment = datetime.combine(day, time.min, tzinfo=ZoneInfo("Europe/Moscow")) - timedelta(microseconds=1)
    snap = acc.add_snapshot(db, user, a, moment, _money(body.amount), body.source, body.external_ref, body.note, _key(idem))
    _commit(db)
    return {**acc.snapshot_dto(snap), "account": acc.dto(db, a)}


# ------------------------------------------------------------------ банковские операции и разнесение

class TransactionIn(BaseModel):
    account_id: Optional[str] = None
    direction: str = Field(pattern="^(in|out)$")
    amount: DecimalIn
    currency: str
    booked_at: datetime
    value_date: Optional[date] = None
    counterparty_name: str = ""
    purpose: str = ""
    external_ref: str = ""
    note: str = ""


class ReverseIn(BaseModel):
    reason: str
    booked_at: Optional[datetime] = None


class AllocItem(BaseModel):
    obligation_id: str
    amount_tx: DecimalIn
    amount_obligation: Optional[DecimalIn] = None
    fx_rate: Optional[DecimalIn] = None
    fx_on: Optional[date] = None
    fx_source: Optional[str] = None
    note: str = ""


class AllocIn(BaseModel):
    items: list[AllocItem]
    status: str = Field("provisional", pattern="^(provisional|confirmed)$")


def _tx_out(db: Session, vis: access.Visibility, tx: FinanceTransaction) -> dict:
    a = db.get(FinanceAccount, tx.account_id) if tx.account_id else None
    from ..services.finance.fx import leg_ids
    out = txs.tx_dto(tx, txs.allocated(db, [tx.id])[tx.id], a.title if a else "", tx.id in leg_ids(db, [tx.id]))
    allocs = db.scalars(select(FinanceAllocation).where(FinanceAllocation.transaction_id == tx.id).order_by(FinanceAllocation.created_at)).all()
    obs = {o.id: o for o in db.scalars(select(FinanceObligation).where(FinanceObligation.id.in_([x.obligation_id for x in allocs] or ["-"]))).all()}
    shown = [x for x in allocs if obs.get(x.obligation_id) and vis.obligation(obs[x.obligation_id])]
    out["allocations"] = [txs.alloc_dto(x, ob=obs[x.obligation_id]) for x in shown]
    out["hidden_allocations"] = len(allocs) - len(shown)
    _with_counterparty(db, [out])
    from ..services.finance.categories import Resolver, can_remember, cp_key
    kinds = [obs[x.obligation_id].counterparty_kind or "other" for x in allocs if x.status in ("provisional", "confirmed") and x.obligation_id in obs]
    key, rs = cp_key(tx, out["cp_payee"]), Resolver(db)
    code, how = rs.of(tx, out["counterparty"], out["cp_skip"], key, kinds[0] if kinds else "")
    out.update({"category": {"code": code, "title": rs.catalog[code]["title"], "how": how}, "cp_key": key, "on": pf.tx_date(tx).isoformat(),
                "party": txview._party(tx, out["counterparty"], out["cp_payee"]), "party_inn": txview.inn_of(key, tx), "can_remember": can_remember(tx)})
    return out


def _with_counterparty(db: Session, items: list[dict]) -> None:
    """D-262: карточка контрагента по ИНН операции (клиент или поставщик); нет в справочнике — None. D-263: договор по ссылке."""
    from ..services.finance import counterparties as cps
    who = cps.resolve(db, items, "counterparty_name")
    cids = {x["contract_id"] for x in items if x.get("contract_id")}
    cs = {c.id: c for c in db.scalars(select(Contract).where(Contract.id.in_(cids))).all()} if cids else {}
    for x, w in zip(items, who):
        x["counterparty"], x["cp_skip"], x["cp_payee"] = w["match"], w["skip"], w["payee"]
        if not x["counterparty"]:
            from ..services.counterparty_groups import guess
            x["cp_group_hint"] = guess(x.get("purpose") or "", x.get("counterparty_name") or "")
        c = cs.get(x.get("contract_id") or "")
        x["contract"] = {"id": c.id, "number": c.number, "cp_number": c.cp_number, "unconfirmed": bool(c.unconfirmed),
                         "url": f"/legal?tab=contracts&open={c.id}"} if c else None


def _can_categorize(user: CurrentUser) -> bool:
    """Статью указывают те же, кто ведёт статьи расходов в БДР: бухгалтер, ФД, ЗГД."""
    from ..core.roles import FINANCE_BOOKKEEPING
    return user.can("fin_plan", 2) or user.has(*FINANCE_BOOKKEEPING)


@router.get("/transactions")
def transactions_list(f: txview.Filters = Depends(), limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                      db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    rows, _, catalog = txview.load(db, access.Visibility(db, user), f)
    page = rows[offset:offset + limit]
    out = {"total": len(rows), "limit": limit, "offset": offset, "items": txview.dtos(db, page, catalog), "days": txview.day_totals(rows, {r.on for r in page}),
           "can_edit": access.can_edit(user), "can_categorize": _can_categorize(user), "can_turnover": can_turnover(user)}
    db.commit()   # справочник статей мог появиться при первом обращении
    return out


@router.get("/transactions/summary")
def transactions_summary(f: txview.Filters = Depends(), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-347: итоги, движение по времени, статьи, контрагенты и счета — по тем же фильтрам, что и список."""
    access.require_read(user)
    rows, hidden, catalog = txview.load(db, access.Visibility(db, user), f)
    out = txview.summary(db, rows, hidden, catalog, f)
    out["catalog"] = [c for c in catalog.values() if not c.get("archived")]
    db.commit()
    return out


@router.get("/transactions/export")
def transactions_export(f: txview.Filters = Depends(), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from urllib.parse import quote
    from fastapi.responses import Response
    from ..core.download_audit import note
    from ..services.deal_service import audit as _audit
    access.require_read(user)
    rows, _, catalog = txview.load(db, access.Visibility(db, user), f)
    data = txview.workbook(db, user, rows, catalog, f)
    filters = {k: v for k, v in f.as_dict().items() if k not in ("search", "cp_key")}   # в поиске могут быть имена и ИНН — в журнал не пишем
    note(entity_type="finance_transactions", row_count=len(rows), filters=filters)
    _audit(db, user.id, None, "finance_export", "transactions", "export", after={"kind": "transactions", "rows": len(rows), "filters": filters})
    db.commit()
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(f'Операции_{msk_today().isoformat()}.xlsx')}"})


class ReviewRow(BaseModel):
    account_id: Optional[str] = Field(...)
    confidence: str
    reason: str
    id: str
    code: str
    amount: str
    currency: str
    direction: str
    on: str
    party: str
    purpose: str
    budget: bool


def _review_access(user):
    access.require_edit(user)
    if not _can_categorize(user):
        raise HTTPException(403, "Нет права на обработку статей")


@router.post("/review/apply")
def review_apply(rows: Annotated[list[ReviewRow], Field(min_length=1, max_length=100)],
                 db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.finance import review
    _review_access(user)
    result = review.apply(db, user, rows)
    _commit(db)
    return result


@router.post("/review/{key}/undo")
def review_undo(key: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.finance import review
    _review_access(user)
    result = review.undo(db, user, key)
    _commit(db)
    return result


class CategoryIn(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=500)
    all: bool = False                    # все операции по фильтрам запроса
    expected: Optional[int] = None       # сколько операций видел человек: изменилось — не назначаем вслепую
    code: str = Field("", max_length=24)  # пусто — вернуть автоматическую
    remember: bool = False


@router.post("/transactions/category")
def transactions_category(body: CategoryIn, f: txview.Filters = Depends(), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-347: статья одной или нескольким операциям; remember — и всем прочим операциям этих контрагентов, включая будущие."""
    from ..services.finance import categories
    access.require_read(user)
    if not _can_categorize(user):
        raise HTTPException(403, "Статьи операциям указывают бухгалтер, ФД и ЗГД")
    if body.all:
        rows, _, _ = txview.load(db, access.Visibility(db, user), f)
        if body.expected is not None and body.expected != len(rows):
            raise HTTPException(409, "Список операций изменился — обновите страницу и повторите")
        chosen = [r.tx for r in rows]
    else:
        chosen = [_tx_scoped(db, user, i) for i in dict.fromkeys(body.ids)]
    if not chosen:
        raise HTTPException(422, "Выберите операции")
    n = categories.assign(db, user, chosen, body.code, body.remember)
    _commit(db)
    return {"assigned": n}


class ViewIn(BaseModel):
    title: str = Field(..., max_length=80)
    query: str = Field(..., max_length=1000)


@router.get("/transactions/views")
def tx_views(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    return [{"id": v.id, "title": v.title, "query": v.query}
            for v in db.scalars(select(FinanceView).where(FinanceView.user_id == user.id).order_by(FinanceView.created_at)).all()]


@router.post("/transactions/views", status_code=201)
def tx_view_save(body: ViewIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Личный набор фильтров; то же название — заменить."""
    access.require_read(user)
    title = " ".join(body.title.split())
    if not title:
        raise HTTPException(422, "Укажите название")
    v = db.scalar(select(FinanceView).where(FinanceView.user_id == user.id, FinanceView.title == title))
    if v is None:
        v = FinanceView(user_id=user.id, title=title, query=body.query)
        db.add(v)
    else:
        v.query = body.query
    _commit(db)
    return {"id": v.id, "title": v.title, "query": v.query}


@router.delete("/transactions/views/{vid}", status_code=204)
def tx_view_delete(vid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    v = db.get(FinanceView, vid)
    if v is None or v.user_id != user.id:
        raise HTTPException(404, "Набор фильтров не найден")
    db.delete(v)
    db.commit()


@router.get("/transactions/{tid}")
def transaction_card(tid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    tx = _tx_scoped(db, user, tid)
    return _tx_out(db, access.Visibility(db, user), tx)


@router.post("/transactions", status_code=201)
def transaction_create(body: TransactionIn, idem: Optional[str] = Header(None, alias="Idempotency-Key"),
                       db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Ручная запись: draft (со счётом) или «требует сверки» (без счёта). Проведение — отдельным действием."""
    access.require_edit(user)
    if access.Visibility(db, user).entities is not None:
        if not body.account_id:
            raise HTTPException(422, "Укажите счёт китайской компании")
        _account(db, body.account_id, user)
    tx, _ = txs.create(db, user, account_id=body.account_id, direction=body.direction, amount=_money(body.amount), currency=_ccy(body.currency),
                       booked_at=body.booked_at, value_date=body.value_date, counterparty_name=body.counterparty_name, purpose=body.purpose,
                       external_ref=body.external_ref, note=body.note, key=_key(idem, required=False))
    _commit(db)
    return _tx_out(db, access.Visibility(db, user), tx)


class TxContractIn(BaseModel):
    contract_id: str = Field("", max_length=36)   # пусто — отвязать


@router.get("/settlements")
def settlements(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.finance import matching
    access.require_edit(user)
    return matching.scan(db, access.Visibility(db, user))


class SettlementIn(BaseModel):
    tx: str
    obligation: str
    mark: Optional[str] = None
    version: str = Field(pattern="^[0-9a-f]{64}$")


@router.post("/settlements/confirm")
def settle_statement(body: SettlementIn, idem: Optional[str] = Header(None, alias="Idempotency-Key"),
                     db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.finance import matching
    access.require_edit(user)
    if _key(idem) != body.version:
        raise HTTPException(409, "Ключ не соответствует версии сверки")
    result = matching.settle(db, access.Visibility(db, user), user, body.tx, body.obligation, body.mark, body.version)
    _commit(db)
    return {"allocation": result}


@router.get("/transactions/{tid}/matches")
def transaction_matches(tid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.finance.matching import candidates
    access.require_edit(user)
    return candidates(db, access.Visibility(db, user), _tx_scoped(db, user, tid))


@router.get("/transactions/{tid}/contract-options")
def transaction_contract_options(tid: str, search: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-347: договоры для привязки к операции: сначала этого контрагента, по поиску — любые видимые."""
    access.require_edit(user)
    tx = _tx_scoped(db, user, tid)
    from ..services.finance import counterparties as cps
    vis = access.Visibility(db, user)
    w = cps.resolve(db, [{"counterparty_inn": tx.counterparty_inn, "counterparty_name": tx.counterparty_name, "purpose": tx.purpose, "direction": tx.direction}], "counterparty_name")[0]
    cid = (w["match"] or {}).get("id") or ""
    inn = "" if cps.is_fx(tx.purpose) else tx.counterparty_inn or ""
    q = search.strip().lower()
    out = []
    for c in db.scalars(select(Contract).where(Contract.status != "cancelled", Contract.doc_type == "contract").order_by(Contract.signed_on.desc().nullslast())).all():
        mine = bool((cid and c.cp_id == cid) or (inn and c.cp_inn == inn))
        if (q in f"{c.number} {c.cp_number} {c.cp_name} {c.title}".lower() if q else mine) and vis.contract(c.id):
            out.append((not mine, {"id": c.id, "number": c.number, "cp_number": c.cp_number, "cp_name": c.cp_name, "signed_on": c.signed_on.isoformat() if c.signed_on else None, "mine": mine}))
    out.sort(key=lambda x: x[0])
    return [x for _, x in out[:20]]


@router.post("/transactions/{tid}/contract")
def transaction_contract(tid: str, body: TxContractIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    from ..services.deal_service import audit
    tx = _tx_scoped(db, user, tid)
    vis = access.Visibility(db, user)
    if tx.contract_id and not vis.contract(tx.contract_id):
        raise HTTPException(403, "Договор операции закрыт для вашей роли")
    if body.contract_id and (db.get(Contract, body.contract_id) is None or not vis.contract(body.contract_id)):
        raise HTTPException(404, "Договор не найден")
    before, tx.contract_id = tx.contract_id, body.contract_id or None
    audit(db, user.id, None, "finance_transaction", tx.id, "contract", before={"contract_id": before}, after={"contract_id": tx.contract_id})
    _commit(db)
    return _tx_out(db, vis, tx)


@router.post("/transactions/{tid}/post")
def transaction_post(tid: str, force: bool = False, idem: Optional[str] = Header(None, alias="Idempotency-Key"),
                     db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    _tx_scoped(db, user, tid)
    tx = txs.post(db, user, tid, _key(idem), force)
    _commit(db)
    return _tx_out(db, access.Visibility(db, user), tx)


@router.post("/transactions/{tid}/reverse")
def transaction_reverse(tid: str, body: ReverseIn, idem: Optional[str] = Header(None, alias="Idempotency-Key"),
                        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    _tx_scoped(db, user, tid)
    rev = txs.reverse(db, user, tid, body.reason, body.booked_at, _key(idem))
    _commit(db)
    vis = access.Visibility(db, user)
    return {"reversal": _tx_out(db, vis, rev), "original": _tx_out(db, vis, db.get(FinanceTransaction, tid))}


class AssignIn(BaseModel):
    account_id: str
    external_ref: Optional[str] = None


@router.post("/transactions/{tid}/assign-account")
def transaction_assign_account(tid: str, body: AssignIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Сверка: указать реальный счёт (и банковский номер) для записи «требует сверки». Проведение — отдельно."""
    access.require_edit(user)
    if access.Visibility(db, user).entities is not None:   # D-246: «требует сверки» без счёта — сверяет ФД
        _tx_scoped(db, user, tid)
        _account(db, body.account_id, user)
    tx = txs.assign_account(db, user, tid, body.account_id, body.external_ref)
    _commit(db)
    return _tx_out(db, access.Visibility(db, user), tx)


@router.post("/transactions/{tid}/withdraw")
def transaction_withdraw(tid: str, body: ReasonIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Отозвать непроведённую запись (дубль, не платёж). Запись и история остаются."""
    access.require_edit(user)
    _tx_scoped(db, user, tid)
    tx = txs.withdraw(db, user, tid, body.reason)
    _commit(db)
    return _tx_out(db, access.Visibility(db, user), tx)


@router.post("/transactions/{tid}/allocations", status_code=201)
def transaction_allocate(tid: str, body: AllocIn, idem: Optional[str] = Header(None, alias="Idempotency-Key"),
                         db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    _tx_scoped(db, user, tid)
    vis = access.Visibility(db, user)
    items = [i.model_dump() for i in body.items]
    txs.allocate(db, user, vis, tid, items, body.status, _key(idem))
    _commit(db)
    return _tx_out(db, vis, db.get(FinanceTransaction, tid))


@router.post("/allocations/{alid}/confirm")
def allocation_confirm(alid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    vis = access.Visibility(db, user)
    _al = db.get(FinanceAllocation, alid)
    if _al is not None:
        _tx_scoped(db, user, _al.transaction_id)
    al = txs.confirm_allocation(db, user, vis, alid)
    _commit(db)
    return txs.alloc_dto(al)


@router.post("/allocations/{alid}/reverse")
def allocation_reverse(alid: str, body: ReasonIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_edit(user)
    vis = access.Visibility(db, user)
    _al = db.get(FinanceAllocation, alid)
    if _al is not None:
        _tx_scoped(db, user, _al.transaction_id)
    al = txs.reverse_allocation(db, user, vis, alid, body.reason)
    _commit(db)
    return txs.alloc_dto(al)


# ------------------------------------------------------------------ экономика сделок и признание (этап 5)

def _require_economy(user: CurrentUser) -> None:
    from ..core.roles import READ
    if not (user.can("finance_analytics", READ) and user.can("cost", READ)):
        raise HTTPException(403, "Экономика сделки: нужны права «Финансовая аналитика» и «Себестоимость»")


@router.get("/economy/deals")
def economy_deals(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    _require_economy(user)
    from ..services.finance import economy
    return {"deals": economy.list_deals(db, user, access.Visibility(db, user))}


@router.get("/deals/{deal_id}/economy")
def deal_economy(deal_id: str, as_of: Optional[date] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """План / текущий прогноз / факт P&L / факт cash по сделке. Раздел «Финансы» не обязателен: тот же отчёт открывается из карточки сделки."""
    _require_economy(user)
    from .common import get_deal_or_404
    from ..services.finance import economy
    deal = get_deal_or_404(db, deal_id, user)
    return economy.build(db, access.Visibility(db, user), deal, as_of or msk_today())


@router.get("/deals/{deal_id}/economy/explanation")
def deal_economy_explanation(deal_id: str, metric: str, scenario: str = "base", cost_item_code: Optional[str] = None,
                             db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Трассировка показателя экономики: формула, значение, включённые/исключённые строки, курсы, версия, ссылки (D-144)."""
    _require_economy(user)
    from .common import get_deal_or_404
    from ..services.finance import economy
    deal = get_deal_or_404(db, deal_id, user)
    return economy.explain(db, access.Visibility(db, user), deal, metric, scenario, cost_item_code)


class RecognitionIn(BaseModel):
    kind: str = Field(pattern="^(revenue|expense)$")
    amount: DecimalIn
    currency: str = "RUB"
    fx_rate: Optional[DecimalIn] = None
    fx_on: Optional[date] = None
    fx_source: str = ""
    recognized_on: Optional[date] = None
    cost_item_code: Optional[str] = None
    position_id: Optional[str] = None
    obligation_id: Optional[str] = None
    basis_type: str = "primary_document"
    document_type: str = ""
    document_number: str = ""
    document_date: Optional[date] = None
    attachment_id: Optional[str] = None
    comment: str = ""


deal_router = APIRouter(prefix="/api/deals", tags=["finance"])


@deal_router.get("/{deal_id}/finance/recognition-events")
def recognition_list(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from .common import get_deal_or_404
    from ..services.finance import recognition as rec
    deal = get_deal_or_404(db, deal_id, user)
    return {"events": rec.list_for(db, user, deal), "all": rec.can_view_all(user)}


@deal_router.post("/{deal_id}/finance/recognition-events", status_code=201)
def recognition_create(deal_id: str, body: RecognitionIn, idem: Optional[str] = Header(None, alias="Idempotency-Key"),
                       db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Признание выручки (ФД/ЗГД) или расхода по статье (по правам ввода план/факта). Деньги не двигает."""
    from .common import get_deal_or_404
    from ..services.finance import recognition as rec
    deal = get_deal_or_404(db, deal_id, user)
    key = _key(idem)
    dup = db.scalar(select(rec.FinanceRecognitionEvent).where(rec.FinanceRecognitionEvent.idempotency_key == key))
    if dup is not None:
        if dup.deal_id != deal.id:
            raise HTTPException(409, "Idempotency-Key уже использован для другой сделки")
        return rec.dto(dup)
    rec.check_create(user, deal, body.kind, body.cost_item_code)
    ev = rec.create(db, user, deal, body.model_dump(), key)
    _commit(db)
    return rec.dto(ev)


@router.post("/recognition-events/{eid}/reverse")
def recognition_reverse(eid: str, body: ReasonIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from .common import can_see_deal
    from ..models import Deal, FinanceRecognitionEvent
    from ..services.finance import recognition as rec
    ev = db.get(FinanceRecognitionEvent, eid)
    deal = db.get(Deal, ev.deal_id) if ev and ev.deal_id else None
    if ev is None or deal is None or not can_see_deal(user, deal) or not (rec.can_view_all(user) or ev.created_by == user.id):
        raise HTTPException(404, "Событие не найдено")
    rec.check_reverse(user, deal, ev)
    rec.reverse(db, user, ev, body.reason)
    _commit(db)
    return rec.dto(ev)


# ------------------------------------------------------------------ обеспечение и неустойки (этап 5)

@router.get("/debt")
def debt(as_of: Optional[date] = None, direction: Optional[str] = Query(None, pattern="^(in|out)$"), group_by: str = Query("counterparty", pattern="^(counterparty|deal)$"),
         currency: Optional[str] = None, legal_entity_id: Optional[str] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Дебиторка и кредиторка: остатки по валютам, ageing от юридического срока, группы, отдельно — без согласованной даты (D-143)."""
    access.require_read(user)
    from ..services.finance import debt as dbt
    return dbt.build(db, user, access.Visibility(db, user), as_of or msk_today(), direction, group_by, _ccy(currency) if currency else None, legal_entity_id)


@router.get("/legal-exposure")
def legal_exposure(deal_id: Optional[str] = None, contract_id: Optional[str] = None, direction: Optional[str] = Query(None, pattern="^(receivable|payable)$"),
                   status: Optional[str] = None, kind: Optional[str] = Query(None, pattern="^(security|penalty)$"), as_of: Optional[date] = None,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Обеспечение и неустойки из юридического блока — только чтение; начисляемые суммы отделены от предъявленных/признанных и от прогноза."""
    access.require_read(user)
    from ..services.finance import exposure
    vis = access.Visibility(db, user)
    if deal_id and not vis.deal(deal_id):
        raise HTTPException(404, "Сделка не найдена")
    if contract_id and not vis.contract(contract_id):
        raise HTTPException(404, "Договор не найден")
    return exposure.build(db, user, vis, as_of or msk_today(), deal_id, contract_id, direction, status, kind)


# ------------------------------------------------------------------ сверка и уточнения (этап 6)

@router.get("/reconciliation")
def reconciliation(queue: Optional[str] = None, deal_id: Optional[str] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    from ..services.finance import reconciliation as rec
    if queue and queue not in rec.QUEUES:
        raise HTTPException(422, "Очередь: " + ", ".join(rec.QUEUES))
    vis = access.Visibility(db, user)
    if deal_id and not vis.deal(deal_id):
        raise HTTPException(404, "Сделка не найдена")
    data = rec.build(db, user, vis, msk_today(), queue, deal_id)
    data["can_review"] = access.can_edit(user) and _can_categorize(user)
    return data


class QuestionIn(BaseModel):
    subject_type: str
    subject_id: str
    assignee_id: str
    question: str
    due_on: Optional[date] = None


class AnswerIn(BaseModel):
    answer: str = ""


class ReviewIn(BaseModel):
    decision: str = Field(pattern="^(verified|rejected)$")
    review_comment: str = ""
    source_update_ref: str = ""


def _question(db: Session, qid: str):
    from ..models import FinanceQuestion
    q = db.get(FinanceQuestion, qid)
    if q is None:
        raise HTTPException(404, "Вопрос не найден")
    return q


def _can_see_full(db: Session, user: CurrentUser, q) -> bool:
    return access.can_read(user) and access.Visibility(db, user).deal(q.deal_id)


@router.get("/questions/my")
def questions_my(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Вопросы, назначенные пользователю (и замещаемым). Права на раздел не нужно — только свой ограниченный контекст."""
    from ..models import FinanceQuestion
    from ..services.finance import questions as qs
    rows = db.scalars(select(FinanceQuestion).where(FinanceQuestion.assignee_id.in_({user.id, *user.acting_for})).order_by(FinanceQuestion.created_at.desc())).all()
    return {"items": [qs.scoped_dto(db, q) for q in rows]}


@router.get("/questions/assignees")
def question_assignees(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    from ..models import User
    return {"items": [{"id": u.id, "name": u.display_name, "roles": list(u.roles or [])} for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)).all()]}


@router.get("/questions/context")
def question_context(subject_type: str, subject_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Что увидит ответственный — показывается перед отправкой (05, раздел 13)."""
    access.require_read(user)
    from ..services.finance import questions as qs
    sub = qs.subject(db, user, access.Visibility(db, user), subject_type, subject_id)
    return {"title": sub["title"], "fields": {k: v for k, v in sub["context"].items() if v not in (None, "")}}


@router.get("/questions")
def questions_list(status: Optional[str] = None, assignee_id: Optional[str] = None, deal_id: Optional[str] = None, subject_type: Optional[str] = None,
                   subject_id: Optional[str] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    from ..models import FinanceQuestion
    from ..services.finance import questions as qs
    q = select(FinanceQuestion).order_by(FinanceQuestion.created_at.desc())
    for col, val in ((FinanceQuestion.status, status), (FinanceQuestion.assignee_id, assignee_id), (FinanceQuestion.deal_id, deal_id),
                     (FinanceQuestion.subject_type, subject_type), (FinanceQuestion.subject_id, subject_id)):
        if val:
            q = q.where(col == val)
    vis = access.Visibility(db, user)
    return {"items": [qs.full_dto(db, user, vis, x) for x in db.scalars(q.limit(500)).all() if vis.deal(x.deal_id)], "statuses": qs.STATUS}


@router.post("/questions", status_code=201)
def question_create(body: QuestionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    access.require_read(user)
    from ..services.finance import questions as qs
    vis = access.Visibility(db, user)
    q = qs.create(db, user, vis, body.model_dump())
    _commit(db)
    return qs.full_dto(db, user, vis, q)


@router.get("/questions/{qid}")
def question_get(qid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.finance import questions as qs
    q = _question(db, qid)
    if _can_see_full(db, user, q):
        return qs.full_dto(db, user, access.Visibility(db, user), q)
    if qs.is_assignee(user, q):
        return qs.scoped_dto(db, q)
    raise HTTPException(404, "Вопрос не найден")


@router.post("/questions/{qid}/answer")
def question_answer(qid: str, body: AnswerIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.finance import questions as qs
    q = qs.answer(db, user, _question(db, qid), body.answer)
    _commit(db)
    return qs.scoped_dto(db, q)


@router.post("/questions/{qid}/files", status_code=201)
async def question_file(qid: str, file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Файл к ответу: загружает ответственный, пока ответ не дан (или отклонён)."""
    import os
    import uuid as _uuid
    from datetime import timezone as _tz
    from ..core.config import get_settings
    from ..core.files import read_limited
    from ..services.finance import questions as qs
    q = _question(db, qid)
    if not qs.is_assignee(user, q):
        raise HTTPException(404, "Вопрос не найден")
    if q.status not in ("open", "rejected"):
        raise HTTPException(409, "Ответ уже дан — файл добавить нельзя")
    name = safe_filename(file.filename, "file")
    ext = os.path.splitext(name)[1].lower()
    if ext not in (".pdf", ".jpg", ".jpeg", ".png", ".xlsx", ".xls", ".csv", ".docx", ".doc", ".zip"):
        raise HTTPException(422, "Файл: PDF, JPG, PNG, XLSX, XLS, CSV, DOCX, DOC или ZIP")
    data = read_limited(file)
    d = os.path.join(get_settings().storage_local_root, "_finance", "questions", q.id)
    os.makedirs(d, exist_ok=True)
    fid = _uuid.uuid4().hex
    with open(os.path.join(d, f"{fid}{ext}"), "wb") as f:
        f.write(data)
    q.files = [*(q.files or []), {"id": fid, "name": name[:200], "size": len(data), "uploaded_by": user.id, "uploaded_at": datetime.now(_tz.utc).isoformat()}]
    from ..services.deal_service import audit as _audit
    _audit(db, user.id, q.deal_id, "finance_question", q.id, "file", after={"name": name[:200], "size": len(data)})
    _commit(db)
    return qs.scoped_dto(db, q)


@router.get("/questions/{qid}/files/{fid}")
def question_file_get(qid: str, fid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    import os
    from ..core.config import get_settings
    from ..core.files import file_response
    from ..services.finance import questions as qs
    q = _question(db, qid)
    if not (_can_see_full(db, user, q) or qs.is_assignee(user, q)):
        raise HTTPException(404, "Вопрос не найден")
    f = next((x for x in (q.files or []) if x["id"] == fid), None)
    d = os.path.join(get_settings().storage_local_root, "_finance", "questions", q.id)
    path = next((os.path.join(d, x) for x in (os.listdir(d) if os.path.isdir(d) else []) if x.startswith(fid)), None) if f else None
    if not path:
        raise HTTPException(404, "Файл не найден")
    return file_response(path, f["name"], inline=False)


@router.post("/questions/{qid}/review")
def question_review(qid: str, body: ReviewIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Проверка ответа ФД/ЗГД. «Данные исправлены» — только со ссылкой на фактическое изменение источника (source_update_ref)."""
    access.require_edit(user)
    from ..services.finance import questions as qs
    q = _question(db, qid)
    if not _can_see_full(db, user, q):
        raise HTTPException(404, "Вопрос не найден")
    qs.review(db, user, q, body.decision, body.review_comment, body.source_update_ref)
    _commit(db)
    return qs.full_dto(db, user, access.Visibility(db, user), q)


@router.post("/questions/{qid}/close")
def question_close(qid: str, body: ReasonIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.finance import questions as qs
    q = _question(db, qid)
    if not _can_see_full(db, user, q):
        raise HTTPException(404, "Вопрос не найден")
    if not (q.asked_by == user.id or access.can_edit(user)):
        raise HTTPException(403, "Закрыть вопрос может автор, ФД или ЗГД")
    qs.close(db, user, q, body.reason)
    _commit(db)
    return qs.full_dto(db, user, access.Visibility(db, user), q)


# ------------------------------------------------------------------ экспорт XLSX (этап 6)

@router.get("/export")
def export_xlsx(kind: str = Query(..., pattern="^(obligations|debt|liquidity|economy|reconciliation)$"), format: str = Query("xlsx", pattern="^xlsx$"),
                as_of: Optional[date] = None, direction: Optional[str] = Query(None, pattern="^(in|out)$"), currency: Optional[str] = None,
                legal_entity_id: Optional[str] = None, deal_id: Optional[str] = None, contract_id: Optional[str] = None, status: Optional[str] = None,
                source_type: Optional[str] = Query(None, pattern="^(contract|purchase_order|batch|calculation|penalty|warranty_claim|claim)$"), date_from: Optional[date] = None,
                date_to: Optional[date] = None, search: str = "", include_inactive: bool = False, reconciliation: bool = False,
                group_by: Optional[str] = Query(None, pattern="^(counterparty|deal|day|week)$"), horizon_days: int = Query(90, ge=7, le=730), queue: Optional[str] = None,
                db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """XLSX из тех же read-сервисов и с теми же правами, что и экран (D-145). Клиент передаёт только фильтры; выгрузка записывается в журнал."""
    from urllib.parse import quote
    from fastapi.responses import Response
    from ..services.deal_service import audit as _audit
    from ..services.finance import export as ex
    if kind == "economy":
        _require_economy(user)
        access.require_read(user)
    else:
        access.require_read(user)
    vis = access.Visibility(db, user)
    if deal_id and not vis.deal(deal_id):
        raise HTTPException(404, "Сделка не найдена")
    params = {"as_of": as_of or msk_today(), "direction": direction, "currency": _ccy(currency) if currency else None, "legal_entity_id": legal_entity_id,
              "deal_id": deal_id, "contract_id": contract_id, "status": status, "source_type": source_type, "date_from": date_from, "date_to": date_to,
              "search": search.strip(), "include_inactive": include_inactive, "reconciliation": reconciliation, "horizon_days": horizon_days, "queue": queue,
              "group_by": group_by if kind != "liquidity" or group_by in ("day", "week") else "week"}
    if kind == "debt" and group_by not in (None, "counterparty", "deal"):
        raise HTTPException(422, "group_by для задолженности: counterparty | deal")
    data, name, n, did = ex.build(db, user, vis, kind, params)
    from ..core.download_audit import note   # журнал выгрузок: число строк и фильтры по белому списку (04 §7.2)
    note(entity_type="finance_" + kind, row_count=n, deal_id=did or deal_id,
         filters={k: (v.isoformat() if isinstance(v, date) else v) for k, v in params.items() if v not in (None, "", False)})
    _audit(db, user.id, did or deal_id, "finance_export", kind, "export",
           after={"kind": kind, "rows": n, "filters": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in params.items() if v not in (None, "", False)}})
    db.commit()
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
