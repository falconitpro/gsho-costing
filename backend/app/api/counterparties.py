"""D-265: «Прочие контрагенты» с группами — перевозчики, брокеры, подрядчики, аренда, банки, связь, госорганы и т. п.

Заводят все сотрудники, кроме наблюдателя (как поставщиков); правят автор, ФД, ЗГД, КД, юрист и бухгалтерия.
Реквизиты — по ИНН из реестра (DaData или сервис ФНС). ИНН уникален среди прочих контрагентов и не должен совпадать с клиентом.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy import update as sa_update
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import Role
from ..db import get_db
from ..models import Client, Contract, Counterparty, Factory, RegistryFill
from ..services import counterparty_groups as cg
from ..services.deal_service import audit

router = APIRouter(prefix="/api/refs/counterparties", tags=["counterparties"])
EDITORS = (Role.FD, Role.GD, Role.CD, Role.LAWYER, Role.ACCOUNTANT, Role.PAYROLL, Role.ADMIN)
FIELDS = ("group", "name", "full_name", "inn", "kpp", "ogrn", "address", "director", "legal_status", "okved", "phone", "email", "website", "bank_details", "comment", "is_foreign", "tax_number")


def _writer(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.roles or user.roles <= {Role.OBSERVER}:
        raise HTTPException(403, "Наблюдатель не заводит контрагентов")
    return user


class CounterpartyIn(BaseModel):
    group: str = "other"
    name: str = Field(min_length=1, max_length=255)
    full_name: str = ""
    inn: str = Field(default="", max_length=12)
    kpp: str = Field(default="", max_length=9)
    ogrn: str = Field(default="", max_length=15)
    address: str = ""
    director: str = Field(default="", max_length=255)
    legal_status: str = Field(default="", max_length=32)
    okved: str = Field(default="", max_length=255)
    phone: str = Field(default="", max_length=64)
    email: str = Field(default="", max_length=255)
    website: str = Field(default="", max_length=255)
    bank_details: dict = Field(default_factory=dict)
    comment: str = ""
    is_foreign: bool = False                                  # D-346: без российского ИНН
    tax_number: str = Field(default="", max_length=32)
    registry: dict = Field(default_factory=dict)


def _fills(db: Session) -> dict[str, RegistryFill]:
    return {q.owner_id: q for q in db.scalars(select(RegistryFill).where(RegistryFill.kind == "counterparty")).all()}


def out(db: Session, c: Counterparty, titles: Optional[dict] = None, fills: Optional[dict] = None) -> dict:
    t = titles or cg.titles(db)
    q = fills.get(c.id) if fills is not None else db.scalar(select(RegistryFill).where(RegistryFill.kind == "counterparty", RegistryFill.owner_id == c.id))
    return {"id": c.id, **{k: getattr(c, k) for k in FIELDS}, "group_title": t.get(c.group, c.group), "is_active": c.is_active,
            "registry_checked_at": c.registry_checked_at.isoformat() if c.registry_checked_at else None, "kind": "other",
            "source": c.source, "needs_review": bool(c.needs_review), "suggested_kind": c.suggested_kind,
            "registry_fill": {"status": q.status, "error": q.error} if q is not None else None,
            "created_at": c.created_at.isoformat() if c.created_at else None}


def _check(db: Session, body: CounterpartyIn, cid: Optional[str]) -> None:
    from ..adapters.company_registry import inn_valid
    if body.group not in cg.titles(db):
        raise HTTPException(422, "Неизвестная группа контрагента")
    inn = body.inn.strip()
    if inn and body.is_foreign:
        raise HTTPException(422, "У иностранного контрагента российского ИНН нет — укажите налоговый номер его страны")
    if inn:
        if not inn_valid(inn):
            raise HTTPException(422, "ИНН неверный: проверьте контрольные цифры")
        other = db.scalar(select(Counterparty).where(Counterparty.inn == inn, Counterparty.id != (cid or "")))
        if other is not None:
            raise HTTPException(409, f"Контрагент с ИНН {inn} уже есть: {other.name}")
        cl = db.scalar(select(Client).where(Client.inn == inn))
        if cl is not None:
            raise HTTPException(409, f"ИНН {inn} уже у клиента «{cl.name}» — используйте карточку клиента")
        f = db.scalar(select(Factory).where(Factory.inn == inn))
        if f is not None:
            raise HTTPException(409, f"ИНН {inn} уже у поставщика «{f.short_name or f.name}» — используйте карточку поставщика")


def _apply(c: Counterparty, body: CounterpartyIn) -> None:
    for k in FIELDS:
        v = getattr(body, k)
        setattr(c, k, v.strip() if isinstance(v, str) else v)
    if body.registry:
        c.registry_data, c.registry_checked_at = body.registry, datetime.now(timezone.utc)


@router.get("/groups")
def groups(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return {"items": cg.groups(db)}


@router.get("/guess-group")
def guess_group(purpose: str = "", name: str = "", user: CurrentUser = Depends(get_current_user)):
    return {"group": cg.guess(purpose, name)}


@router.get("")
def items(q: str = "", group: str = "", include_archived: bool = False, review: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    stmt = select(Counterparty).order_by(Counterparty.name)
    if not include_archived:
        stmt = stmt.where(Counterparty.is_active.is_(True))
    if group:
        stmt = stmt.where(Counterparty.group == group)
    if review:   # D-346: созданы из выписок и ещё не проверены
        stmt = stmt.where(Counterparty.needs_review.is_(True))
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Counterparty.name.ilike(like), Counterparty.full_name.ilike(like), Counterparty.inn.like(f"{q.strip()}%")))
    t = cg.titles(db)
    fills = _fills(db)
    rows = [out(db, c, t, fills) for c in db.scalars(stmt).all()]
    counts: dict[str, int] = {}
    to_review = 0
    for c in db.scalars(select(Counterparty).where(Counterparty.is_active.is_(True))).all():
        counts[c.group] = counts.get(c.group, 0) + 1
        to_review += bool(c.needs_review)
    return {"items": rows, "groups": [{**g, "count": counts.get(g["key"], 0)} for g in cg.groups(db)],
            "review_count": to_review, "can_edit": user.has(*EDITORS)}


@router.get("/lookup")
def lookup(inn: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Реквизиты по ИНН (DaData или сервис ФНС) и где этот ИНН уже есть: клиент, поставщик или прочий контрагент."""
    from ..adapters.company_registry import inn_valid
    from .references import _registry_lookup
    inn = inn.strip()
    if not inn_valid(inn):
        raise HTTPException(422, "ИНН неверный: 10 цифр для организации или 12 для ИП, с правильными контрольными цифрами")
    from ..services.finance import counterparties as cps
    have = cps.index(db, [inn]).get(inn) or {}
    existing = have.get("client") or have.get("factory") or have.get("other")
    return {"inn": inn, "existing": existing, "results": _registry_lookup(db, inn, user)}


@router.post("", status_code=201)
def create(body: CounterpartyIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_writer)):
    _check(db, body, None)
    c = Counterparty(created_by=user.id)
    _apply(c, body)
    db.add(c)
    db.flush()
    audit(db, user.id, None, "counterparty", c.id, "create", after={"name": c.name, "inn": c.inn, "group": c.group})
    db.commit()
    return out(db, c)


def _get(db: Session, cid: str) -> Counterparty:
    c = db.get(Counterparty, cid)
    if c is None:
        raise HTTPException(404, "Контрагент не найден")
    return c


@router.get("/{cid}")
def card(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = _get(db, cid)
    d = out(db, c)
    d["can_edit"] = user.has(*EDITORS) or c.created_by == user.id
    return d


@router.put("/{cid}")
def update(cid: str, body: CounterpartyIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_writer)):
    c = _get(db, cid)
    if not (user.has(*EDITORS) or c.created_by == user.id):
        raise HTTPException(403, "Правят автор карточки, ФД, ЗГД, КД, юрист и бухгалтерия")
    _check(db, body, c.id)
    before = {k: getattr(c, k) for k in ("name", "inn", "group")}
    _apply(c, body)
    c.needs_review = False   # D-346: человек сохранил карточку — проверена
    audit(db, user.id, None, "counterparty", c.id, "update", before=before, after={k: getattr(c, k) for k in ("name", "inn", "group")})
    db.commit()
    return out(db, c)


@router.post("/{cid}/archive")
def archive(cid: str, active: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(_writer)):
    c = _get(db, cid)
    if not user.has(*EDITORS):
        raise HTTPException(403, "В архив переносят ФД, ЗГД, КД, юрист и бухгалтерия")
    if active and c.inn:   # после перевода в клиенты или поставщики вторая карточка с тем же ИНН не нужна
        _check(db, CounterpartyIn(group=c.group if c.group in cg.titles(db) else "other", name=c.name, inn=c.inn), c.id)
    c.is_active = active
    audit(db, user.id, None, "counterparty", c.id, "restore" if active else "archive", after={"name": c.name})
    db.commit()
    return out(db, c)


# ------------------------------------------------------------------ D-346: карточка из выписки — проверить или перевести

@router.post("/{cid}/reviewed")
def reviewed(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_writer)):
    c = _get(db, cid)
    if not (user.has(*EDITORS) or c.created_by == user.id):
        raise HTTPException(403, "Проверяют автор карточки, ФД, ЗГД, КД, юрист и бухгалтерия")
    if c.needs_review:
        c.needs_review = False
        audit(db, user.id, None, "counterparty", c.id, "reviewed", after={"name": c.name, "inn": c.inn})
        db.commit()
    return out(db, c)


class ConvertIn(BaseModel):
    to: Literal["client", "factory"]


CLIENT_CREATORS = (Role.MANAGER, Role.CD, Role.GD, Role.FD, Role.ACCOUNTANT, Role.PAYROLL, Role.ADMIN)   # те же, кто заводит клиентов


@router.post("/{cid}/convert")
def convert(cid: str, body: ConvertIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_writer)):
    """Прочий контрагент → клиент или поставщик: реквизиты и банк переносятся, прежняя карточка — в архив, договоры — на новую.
    Операции переходят сами: связь по ИНН."""
    from . import references as refs
    c = _get(db, cid)
    if not user.has(*EDITORS) or (body.to == "client" and not user.has(*CLIENT_CREATORS)):
        raise HTTPException(403, "Переводят ФД, ЗГД, КД и бухгалтерия" + ("" if body.to == "client" else ", юрист"))
    if not c.is_active:
        raise HTTPException(409, "Карточка в архиве")
    if c.is_foreign and body.to == "client":
        raise HTTPException(422, "Иностранного контрагента можно перевести только в поставщики: карточке клиента нужен российский ИНН")
    if not c.inn and not c.is_foreign:
        raise HTTPException(422, "Укажите ИНН: по нему операции связываются с карточкой")
    bank = {k: v for k, v in (c.bank_details or {}).items() if v}
    c.is_active, c.needs_review = False, False
    where = "клиенты" if body.to == "client" else "поставщики"
    c.comment = f"{c.comment}\nПереведён в {where}".strip()
    audit(db, user.id, None, "counterparty", c.id, "convert", after={"to": body.to, "name": c.name, "inn": c.inn})
    # создание фиксирует обе карточки одной транзакцией; отказ (ИНН или имя заняты) отменяет и архив
    if body.to == "client":
        new = refs.create_client(refs.ClientIn(name=c.name, inn=c.inn, address=c.address, full_name=c.full_name, kpp=c.kpp, ogrn=c.ogrn, director=c.director,
                                               legal_status=c.legal_status, okved=c.okved, registry=c.registry_data or {}), db=db, user=user)
        if bank:
            db.get(Client, new["id"]).requisites = [{"id": str(uuid4()), "title": "Основной", "is_default": True, "bank_name": bank.get("bank", ""), "bik": bank.get("bik", ""),
                                                     "account": bank.get("account", ""), "corr_account": bank.get("corr_account", "")}]
    else:
        new = refs.create_factory(refs.FactoryIn(name=c.name, short_name=c.name[:128], inn=c.inn, kpp=c.kpp, ogrn=c.ogrn, address=c.address, **({"country": "", "uscc": c.tax_number} if c.is_foreign else {"country": "RU", "default_currency": "RUB"}),
                                                 bank_details=bank), db=db, user=user)
    db.execute(sa_update(Contract).where(Contract.cp_kind == "other", Contract.cp_id == cid).values(cp_kind=body.to, cp_id=new["id"]))
    db.commit()
    url = f"/legal?tab=counterparties&type=clients&client={new['id']}" if body.to == "client" else f"/legal?tab=counterparties&type=suppliers&factory={new['id']}"
    return {"kind": body.to, "id": new["id"], "name": new["name"], "url": url, "pending": new.get("approval_status") == "pending"}
