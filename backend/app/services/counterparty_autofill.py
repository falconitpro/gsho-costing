"""D-346: карточки контрагентов из банковских выписок и фоновое заполнение реквизитов по ИНН.

Карточка создаётся только по проведённой операции и попадает в «Прочие контрагенты» с отметкой «из выписки, проверить»:
- российский контрагент — по настоящему ИНН;
- валютная операция {VO…} — «иностранный контрагент» по наименованию из назначения (в поле ИНН стоит банк-посредник, он не берётся).
Не создаются: компании группы, физлица без ИП и те, кто уже есть среди клиентов, поставщиков или прочих контрагентов.
Реестр (DaData / ФНС) опрашивает только worker, небольшими порциями и без удержания соединения с базой (инцидент D-267).
Заполняются только пустые поля: введённое человеком не меняется.
"""
from __future__ import annotations

import logging
import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models import BankProfile, Client, Counterparty, Factory, LegalProfile, RegistryFill
from .counterparty_groups import guess
from .finance import counterparties as cps

log = logging.getLogger("gsho.autofill")
BATCH, BUDGET_S, PAUSE_MIN = 5, 20, 10          # за один проход (раз в минуту): карточек, секунд; пауза после сбоя источника
_SETTLEMENT = ("405", "406", "407", "408", "031", "032")   # расчётные и казначейские счета; внутренние счета банка (доходы, комиссии) — не реквизиты
_REFUND = re.compile(r"возврат|ошибочно", re.I)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ карточки из операций

def _own_accounts(db: Session) -> set[str]:
    return {re.sub(r"\D", "", a or "") for a in db.scalars(select(BankProfile.account).join(LegalProfile, LegalProfile.id == BankProfile.profile_id)
                                                         .where(LegalProfile.owner_kind == "own")).all()} - {""}


def _bank(rows: list[dict]) -> dict:
    """Самый частый расчётный счёт контрагента в выписке."""
    found = Counter()
    by: dict[str, dict] = {}
    for r in rows:
        b = r.get("cp_bank") or {}
        a = re.sub(r"\D", "", b.get("account") or "")
        if len(a) == 20 and a.startswith(_SETTLEMENT):
            found[a] += 1
            by[a] = {k: b.get(k) or "" for k in ("bank", "bik", "corr_account")} | {"account": a}
    return by[found.most_common(1)[0][0]] if found else {}


def create_from_rows(db: Session, user_id: Optional[str], rows: Iterable[dict]) -> list[Counterparty]:
    """Карточки по строкам {counterparty, counterparty_inn, purpose, direction, cp_bank?}. Возвращает только созданные."""
    own, names, accounts = cps.own_inns(db), cps._own_names(db), _own_accounts(db)
    by: dict[str, list[dict]] = defaultdict(list)
    fx: list[tuple[dict, dict]] = []
    for r in rows:
        inn = r.get("counterparty_inn") or ""
        if re.sub(r"\D", "", (r.get("cp_bank") or {}).get("account") or "") in accounts:
            continue   # перевод между своими счетами
        if cps.skip_reason(inn, r.get("counterparty") or "", r.get("purpose") or "", own, names):
            continue
        who = cps.fx_party(r.get("purpose") or "", r.get("counterparty") or "")
        if who:
            fx.append((who, r))
        else:
            by[inn].append(r)
    have = cps.index(db, by)
    made = []
    for inn, rs in by.items():
        e = have[inn]
        old = db.get(Counterparty, e["other"]["id"]) if e["other"] else None
        if old is not None and not any((old.bank_details or {}).values()) and (bank := _bank(rs)):
            old.bank_details = bank   # карточка создана раньше, когда счёт из выписки не сохранялся
        if any(e.values()):
            continue
        name = Counter(cps.clean_name(r.get("counterparty") or "") for r in rs).most_common(1)[0][0] or f"ИНН {inn}"
        group = Counter(guess(r.get("purpose") or "", r.get("counterparty") or "") for r in rs).most_common(1)[0][0]
        pays_us = all(r.get("direction") == "in" for r in rs) and not all(_REFUND.search(r.get("purpose") or "") for r in rs)
        c = Counterparty(name=name[:255], inn=inn, group=group, bank_details=_bank(rs), source="statement", needs_review=True, created_by=user_id,
                         kpp=next((k for r in rs if len(k := (r.get("cp_bank") or {}).get("kpp") or "") == 9 and k.strip("0")), "") if len(inn) == 10 else "",
                         suggested_kind="client" if pays_us and group not in ("bank", "state", "insurance") else "")
        try:
            with db.begin_nested():
                db.add(c)
                db.flush()
        except IntegrityError:   # тот же ИНН только что завёл другой пользователь
            continue
        _enqueue(db, "counterparty", c.id, inn)
        made.append(c)
    made += _foreign(db, user_id, fx)
    if made:
        from .deal_service import audit
        for c in made:
            audit(db, user_id, None, "counterparty", c.id, "create", after={"name": c.name, "inn": c.inn, "group": c.group, "source": "statement", **({"foreign": True} if c.is_foreign else {})})
    return made


def _foreign(db: Session, user_id: Optional[str], fx: list[tuple[dict, dict]]) -> list[Counterparty]:
    """Иностранные контрагенты: одна карточка на налоговый номер, счёт или наименование; пустые номер и счёт дополняются."""
    if not fx:
        return []
    idx, named, made, texts = cps.foreign_index(db), cps.named_index(db), [], defaultdict(list)
    for who, r in fx:
        if cps.name_key(who["name"]) in named:
            continue
        c = cps.foreign_card(idx, who)
        if c is None:
            c = Counterparty(name=who["name"], is_foreign=True, source="statement", needs_review=True, created_by=user_id, bank_details={})
            made.append(c)
        c.tax_number = c.tax_number or who["tax"]
        if who["account"] and not (c.bank_details or {}).get("account"):
            c.bank_details = {**(c.bank_details or {}), "account": who["account"], "swift": who["swift"]}
        for k, v in (("tax", who["tax"]), ("account", who["account"]), ("name", cps.name_key(who["name"]))):
            if v:
                idx[k].setdefault(v, c)
        texts[id(c)].append(r)
    for c in made:
        rs = texts[id(c)]
        c.group = Counter(guess(r.get("purpose") or "", c.name) for r in rs).most_common(1)[0][0]
        c.suggested_kind = "client" if all(r.get("direction") == "in" for r in rs) and not all(_REFUND.search(r.get("purpose") or "") for r in rs) else ""
        db.add(c)
    db.flush()
    return made


def backfill(db: Session) -> int:
    """По уже проведённым операциям (выписки, загруженные раньше). Повторный запуск ничего не дублирует."""
    from ..models import FinanceTransaction as T
    rows = [{"counterparty": n, "counterparty_inn": i, "purpose": p, "direction": d} for n, i, p, d in db.execute(
        select(T.counterparty_name, T.counterparty_inn, T.purpose, T.direction).where(T.status == "posted", or_(T.counterparty_inn != "", T.purpose.ilike("%{%VO%")))).all()]
    made = create_from_rows(db, None, rows)
    _link_old_contracts(db)
    if made:
        log.info("counterparties from statements: %s created", len(made))
    return len(made)


def _link_old_contracts(db: Session) -> None:
    """Договоры, внесённые из прежних выписок без карточки (у валютных в названии стоял банк-посредник), — к карточке контрагента."""
    from ..models import Contract
    from ..models import FinanceTransaction as T
    pairs = db.execute(select(T, Contract).join(Contract, Contract.id == T.contract_id).where(
        T.status == "posted", Contract.source == "bank_statement", Contract.unconfirmed.is_(True), Contract.cp_kind == "other", Contract.cp_id.is_(None))).all()
    items = [{"counterparty": t.counterparty_name, "counterparty_inn": t.counterparty_inn, "purpose": t.purpose, "direction": t.direction} for t, _ in pairs]
    for (_, c), w in zip(pairs, cps.resolve(db, items)):
        m = w["match"]
        if c.cp_id or not (m or w["payee"]):
            continue
        if m and m["kind"] != "own":
            c.cp_kind, c.cp_id = m["kind"], m["id"]
        c.cp_name = (m["name"] if m else w["payee"])[:255]


# ------------------------------------------------------------------ очередь заполнения

_CARD = ("full_name", "kpp", "ogrn", "address", "director", "legal_status", "okved")
_FIELDS = {"counterparty": (Counterparty, _CARD), "client": (Client, _CARD), "factory": (Factory, ("kpp", "ogrn", "address"))}
_NEED = ("full_name", "ogrn", "address")        # пусто хотя бы одно — карточку стоит дополнить


def _enqueue(db: Session, kind: str, owner_id: str, inn: str) -> None:
    db.add(RegistryFill(kind=kind, owner_id=owner_id, inn=inn, status="pending", next_at=_now()))


def enqueue_missing(db: Session) -> int:
    """Раз в час: карточки с ИНН и пустыми реквизитами — в очередь; ИНН исправлен — заново."""
    from ..adapters.company_registry import inn_valid
    from ..core.config import get_settings
    have = {(q.kind, q.owner_id): q for q in db.scalars(select(RegistryFill)).all()}
    dadata = bool((get_settings().dadata_api_key or "").strip())
    n = 0
    for kind, (model, fields) in _FIELDS.items():
        need = [getattr(model, f) for f in _NEED if f in fields]
        for c in db.scalars(select(model).where(model.is_active.is_(True), model.inn != "", or_(*[x == "" for x in need]))).all():
            if not inn_valid(c.inn):
                continue
            q = have.get((kind, c.id))
            if q is None:
                _enqueue(db, kind, c.id, c.inn)
            elif q.inn != c.inn or (dadata and q.status == "done" and q.source == "fns" and q.updated_at < _now() - timedelta(days=1)):
                q.inn, q.status, q.attempts, q.next_at, q.error = c.inn, "pending", 0, _now(), ""   # у ФНС нет адреса и ОКВЭД — DaData дополнит
            else:
                continue
            n += 1
    return n


def _fill(db: Session, q: RegistryFill, found: list[dict]) -> str:
    model, fields = _FIELDS[q.kind]
    c = db.get(model, q.owner_id)
    if c is None or not c.is_active or c.inn != q.inn:
        return "skipped"
    found = [f for f in found if f.get("inn") == q.inn]
    if not found:
        return "not_found"
    main = next((f for f in found if (f.get("raw") or {}).get("branch_type") != "BRANCH"), found[0])
    data = {**main, "legal_status": main.get("status") or ""}
    changed = {}
    for k in fields:
        v, size = str(data.get(k) or "").strip(), getattr(getattr(model, k).type, "length", None)
        if v and not (getattr(c, k) or "").strip():
            changed[k] = v[:size] if size else v
    if q.kind == "counterparty" and c.needs_review and main.get("name") and (len(q.inn) == 10 or "ИП" in main["name"]):   # имя из выписки; ФНС пишет предпринимателя без «ИП»
        changed["name"] = main["name"][:255]
    for k, v in changed.items():
        setattr(c, k, v)
    if q.kind != "factory":
        c.registry_data, c.registry_checked_at = main, _now()
    if q.kind in ("client", "factory"):
        _fill_profiles(db, q, main)
    q.source = main.get("source") or ""
    if changed:
        from .deal_service import audit
        audit(db, None, None, q.kind, c.id, "registry_fill", after={"fields": sorted(changed), "source": q.source})
    return "done"


def _fill_profiles(db: Session, q: RegistryFill, main: dict) -> None:
    """Юридические профили: те же правила — только пустое; проверенный юристом профиль и филиал с другим КПП не трогаем."""
    from . import legal_profiles as svc
    for p in db.scalars(select(LegalProfile).where(LegalProfile.owner_kind == q.kind, LegalProfile.owner_id == q.owner_id, LegalProfile.tax_number == q.inn,
                                                   LegalProfile.is_active.is_(True), LegalProfile.check_status != "checked")).all():
        if p.kpp and main.get("kpp") and p.kpp != main["kpp"]:
            continue
        ru = (p.names or {}).get("ru") or {}
        data = {k: v for k, v in {"kpp": main.get("kpp"), "reg_number": main.get("ogrn"), "legal_address": main.get("address"),
                                  "director": main.get("director")}.items() if v and not getattr(p, k)}
        if not ru.get("full") and main.get("full_name"):
            data["names"] = {**(p.names or {}), "ru": {"full": main["full_name"], "short": ru.get("short") or main.get("name") or ""}}
        svc.apply_changes(p, data, svc.PROFILE_FIELDS, None, action="registry")


def drain(limit: int = BATCH) -> int:
    """Проход worker: по одной карточке; пока ждём реестр, соединение с базой свободно. Источник не ответил — вся очередь ждёт."""
    from .. import adapters
    from ..adapters.company_registry import RegistryNotConfigured
    from ..db import SessionLocal
    from ..models import IntegrationLog
    t0, n = time.monotonic(), 0
    while n < limit and time.monotonic() - t0 < BUDGET_S:
        with SessionLocal() as db:
            q = db.scalars(select(RegistryFill).where(RegistryFill.status == "pending", or_(RegistryFill.next_at.is_(None), RegistryFill.next_at <= _now()))
                           .order_by(RegistryFill.next_at.nulls_first(), RegistryFill.id).limit(1)).first()
            if q is None:
                return n
            qid, inn = q.id, q.inn
        found, error, reg = [], "", None
        try:
            reg = adapters.company_registry()
            found = [x.as_dict() for x in reg.find_by_inn(inn)]
        except RegistryNotConfigured:
            return n   # источник не подключён: очередь ждёт, ошибкой не считается
        except Exception as e:   # noqa: BLE001 — капча, лимит, сеть
            error = str(e)[:300] or type(e).__name__
        with SessionLocal() as db:
            q = db.get(RegistryFill, qid)
            if q is None or q.status != "pending" or q.inn != inn:
                continue
            db.add(IntegrationLog(system="registry", operation="autofill", ok=not error, details={"provider": getattr(reg, "name", ""), "inn": inn, "found": len(found), **({"error": error} if error else {})}))
            q.attempts += 1
            if error:
                q.error = error
                db.execute(update(RegistryFill).where(RegistryFill.status == "pending", RegistryFill.next_at <= _now()).values(next_at=_now() + timedelta(minutes=PAUSE_MIN))
                           .execution_options(synchronize_session=False))
                q.next_at = _now() + timedelta(minutes=min(PAUSE_MIN * 2 ** min(q.attempts, 8), 24 * 60))
                db.commit()
                return n
            q.status, q.error, q.next_at = _fill(db, q, found), "", None
            db.commit()
            n += 1
    return n
