"""Юридический блок, этап 1: API юридических профилей контрагентов и компаний группы, банковские профили."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

import os
import shutil
import tempfile
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from ..core.files import safe_filename
from ..core.config import get_settings
from ..core.files import file_response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import Role
from ..db import get_db
from ..models import BankProfile, Client, Contract, Deal, Factory, LegalEntity, LegalProfile
from ..services import legal_profiles as svc
from ..services.deal_service import audit
from ..core.clock import today as msk_today

router = APIRouter(prefix="/api/legal", tags=["legal"])


def _reader(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.can("legal_profiles"):
        raise HTTPException(403, "Юридические профили закрыты для вашей роли")
    return user


def _editor(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.can("legal_profiles", 2):
        raise HTTPException(403, "Юридические профили ведут менеджер, КД, ЗГД, ФД, юрист и администратор")
    return user


# 10.12.2026: в карточках компаний группы заполненное защищено от правки. Менять и удалять заполненное могут ЗГД, ФД, юрист и КД
# (кнопка «Изменить»); офис-менеджер и администратор — заполнять пустые поля, добавлять документы, сканы и счета.
OWN_CHANGERS = (Role.GD, Role.FD, Role.LAWYER, Role.CD)
OWN_FILLERS = OWN_CHANGERS + (Role.ADMIN, Role.CLERK)


def _editor_or_clerk(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not (user.can("legal_profiles", 2) or user.has(Role.CLERK)):
        raise HTTPException(403, "Юридические профили ведут менеджер, КД, ЗГД, ФД, юрист и администратор")
    return user


def _own_editor(user: CurrentUser) -> None:
    """Карточку компании группы ведут ЗГД, ФД, юрист, КД, администратор и офис-менеджер."""
    if not user.has(*OWN_FILLERS):
        raise HTTPException(403, "Карточку компании группы ведут ЗГД, ФД, юрист, КД, администратор и офис-менеджер")


def _guard(user: CurrentUser, owner_kind: str) -> None:
    if owner_kind == "own":
        _own_editor(user)
    elif not user.can("legal_profiles", 2):
        raise HTTPException(403, "Юридические профили контрагентов ведут менеджер, КД, ЗГД, ФД, юрист и администратор")


def can_change_filled(user: CurrentUser) -> bool:
    return user.has(*OWN_CHANGERS)


def _empty(v) -> bool:
    if v is None or v == "" or v is False:
        return True
    if isinstance(v, dict):
        return all(_empty(x) for k, x in v.items() if k not in ("id", "status"))
    if isinstance(v, (list, tuple)):
        return all(_empty(x) for x in v)
    return False


def _keeps(old, new) -> bool:
    """Новое значение только дополняет старое: заполненное не изменено и не удалено."""
    if _empty(old):
        return True
    if isinstance(old, dict):
        new = new if isinstance(new, dict) else {}
        return all(_keeps(v, new.get(k)) for k, v in old.items() if k not in ("status",))
    if isinstance(old, (list, tuple)):
        new = list(new or [])
        for i, o in enumerate(old):
            if _empty(o):
                continue
            oid = o.get("id") if isinstance(o, dict) else None
            n = next((x for x in new if isinstance(x, dict) and x.get("id") == oid), None) if oid else (new[i] if i < len(new) else None)
            if n is None or not _keeps(o, n):
                return False
        return True
    return str(old) == str(new if new is not None else "")


def _check_filled(user: CurrentUser, owner_kind: str, changed: dict) -> None:
    if owner_kind != "own" or can_change_filled(user):
        return
    bad = [k for k, (old, new) in changed.items() if k not in ("lawyer_comment",) and not _keeps(old, new)]
    if bad:
        raise HTTPException(403, "Заполненные поля компании группы меняют только ЗГД, ФД, юрист и КД (кнопка «Изменить»): " + ", ".join(bad))


def _profile(db: Session, pid: str) -> LegalProfile:
    p = db.get(LegalProfile, pid)
    if p is None:
        raise HTTPException(404, "Профиль не найден")
    return p


def _owner_exists(db: Session, kind: str, oid: str) -> str:
    model = {"client": Client, "factory": Factory, "own": LegalEntity}.get(kind)
    if model is None:
        raise HTTPException(422, "owner_kind: client | factory | own")
    o = db.get(model, oid)
    if o is None:
        raise HTTPException(404, "Контрагент не найден")
    return getattr(o, "name", "")


class ProfileIn(BaseModel):
    kind: Optional[str] = None
    title: Optional[str] = None
    is_default: Optional[bool] = None
    country: Optional[str] = None
    names: Optional[dict] = None
    opf: Optional[str] = None
    reg_number: Optional[str] = None
    tax_number: Optional[str] = None
    kpp: Optional[str] = None
    legal_address: Optional[str] = None
    actual_address: Optional[str] = None
    postal_address: Optional[str] = None
    director: Optional[str] = None
    signatory_name: Optional[str] = None
    signatory_position: Optional[str] = None
    signatory_basis: Optional[str] = None
    org_phone: Optional[str] = None
    org_email: Optional[str] = None
    contacts: Optional[list[dict]] = None
    documents: Optional[list[dict]] = None
    powers_of_attorney: Optional[list[dict]] = None
    extra: Optional[dict] = None
    lawyer_comment: Optional[str] = None
    is_active: Optional[bool] = None


class ProfileCreate(ProfileIn):
    owner_kind: str
    owner_id: str


class CheckIn(BaseModel):
    status: str                       # not_checked | checked | issues
    comment: str = ""


class BankIn(BaseModel):
    title: Optional[str] = None
    currency: Optional[str] = None
    country: Optional[str] = None
    beneficiary: Optional[str] = None
    bank_name: Optional[str] = None
    bank_address: Optional[str] = None
    account: Optional[str] = None
    bik: Optional[str] = None
    swift: Optional[str] = None
    corr_account: Optional[str] = None
    corr_bank: Optional[str] = None
    purpose: Optional[str] = None
    status: Optional[str] = None
    valid_from: Optional[date] = None
    valid_to: Optional[date] = None


@router.get("/dictionaries")
def dictionaries(user: CurrentUser = Depends(_reader)):
    return {"owner_kinds": svc.OWNER_KINDS, "profile_kinds": svc.PROFILE_KINDS, "check_status": svc.CHECK_STATUS, "bank_status": svc.BANK_STATUS, "country_fields": svc.COUNTRY_FIELDS}


@router.get("/profiles")
def list_profiles(owner_kind: str, owner_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Профили владельца (первый создаётся автоматически из карточки)."""
    owner_name = _owner_exists(db, owner_kind, owner_id)
    rows = svc.ensure_profiles(db, owner_kind, owner_id)
    db.commit()
    names = svc.user_names(db)
    can_edit = user.has(*OWN_FILLERS) if owner_kind == "own" else user.can("legal_profiles", 2)
    return {"owner_kind": owner_kind, "owner_id": owner_id, "owner_name": owner_name, "items": [svc.profile_payload(p, names) for p in rows],
            "can_edit": can_edit, "can_check": user.has(Role.LAWYER, Role.CD, Role.GD), "can_verify_bank": user.has(Role.FD, Role.LAWYER, Role.CD, Role.GD), "can_delete": user.has(Role.GD),
            # компании группы: заполненные поля заблокированы; «Изменить» — ЗГД, ФД, юрист, КД
            "lock_filled": owner_kind == "own", "can_change_filled": owner_kind != "own" or can_change_filled(user)}


@router.post("/profiles", status_code=201)
def create_profile(body: ProfileCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor_or_clerk)):
    _owner_exists(db, body.owner_kind, body.owner_id)
    _guard(user, body.owner_kind)
    existing = svc.ensure_profiles(db, body.owner_kind, body.owner_id)
    data = body.model_dump(exclude_none=True, exclude={"owner_kind", "owner_id"})
    if data.get("kind") and data["kind"] not in svc.PROFILE_KINDS:
        raise HTTPException(422, "Неизвестный тип контрагента")
    p = LegalProfile(owner_kind=body.owner_kind, owner_id=body.owner_id, kind=data.pop("kind", "own" if body.owner_kind == "own" else "other"),
                     is_default=not existing, names=data.pop("names", svc._names()))
    for k, v in data.items():
        setattr(p, k, v)
    if p.is_default:
        for o in existing:
            o.is_default = False
    p.history = [{"at": datetime.now(timezone.utc).isoformat(), "by": user.id, "action": "created", "fields": {}}]
    db.add(p)
    db.flush()
    audit(db, user.id, None, "legal_profile", p.id, "create", after={"owner_kind": body.owner_kind, "owner_id": body.owner_id, "title": p.title})
    db.commit()
    return svc.profile_payload(p, svc.user_names(db))


@router.put("/profiles/{pid}")
def update_profile(pid: str, body: ProfileIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor_or_clerk)):
    p = _profile(db, pid)
    _guard(user, p.owner_kind)
    data = body.model_dump(exclude_none=True)
    if data.get("kind") and data["kind"] not in svc.PROFILE_KINDS:
        raise HTTPException(422, "Неизвестный тип контрагента")
    if data.get("is_default"):
        for o in svc.ensure_profiles(db, p.owner_kind, p.owner_id):
            if o.id != p.id:
                o.is_default = False
    if p.owner_kind == "client" and "contacts" in data:
        # D-189: контакты клиента ведутся только в едином справочнике — прежний список профиля только для чтения
        if [x for x in (data["contacts"] or []) if isinstance(x, dict)] != [x for x in (p.contacts or []) if isinstance(x, dict)]:
            raise HTTPException(422, "Контакты клиента ведутся в карточке клиента («Контактные лица»), в профиле — только просмотр")
        data.pop("contacts")
    if "powers_of_attorney" in data:
        data["powers_of_attorney"] = [{k: v for k, v in (d or {}).items() if k != "status"} for d in (data["powers_of_attorney"] or [])]
        if p.owner_kind == "client":
            from ..models import ClientContactLink
            for d in data["powers_of_attorney"]:
                cid = d.get("contact_id")
                if cid and db.scalars(select(ClientContactLink).where(ClientContactLink.contact_id == cid, ClientContactLink.client_id == p.owner_id)).first() is None:
                    raise HTTPException(422, "Представитель по доверенности должен быть контактом этого клиента")
    if "documents" in data:
        import uuid as _uuid
        old_files = {d.get("id"): d.get("file") for d in (p.documents or []) if d.get("file")}
        for d in data["documents"]:
            d.setdefault("id", _uuid.uuid4().hex)
            if d["id"] in old_files and not d.get("file"):
                d["file"] = old_files[d["id"]]          # файл сохраняется при правке строки из формы
    changed = svc.apply_changes(p, data, svc.PROFILE_FIELDS, user.id)
    _check_filled(user, p.owner_kind, changed)
    if changed:
        # правка реквизитов снимает отметку «проверен» — юрист проверит заново
        if p.check_status == "checked" and any(k not in ("title", "is_default", "lawyer_comment", "contacts") for k in changed):
            p.check_status, p.checked_at, p.checked_by = "not_checked", None, None
        audit(db, user.id, None, "legal_profile", p.id, "update", before={k: v[0] for k, v in changed.items()}, after={k: v[1] for k, v in changed.items()})
    db.commit()
    return svc.profile_payload(p, svc.user_names(db))


def _opf(v) -> str:
    """ОПФ из ответа реестра: DaData отдаёт {code, full, short, type} — берём краткую форму."""
    if isinstance(v, dict):
        return v.get("short") or v.get("full") or ""
    return str(v or "")


class FillByInnIn(BaseModel):
    inn: str
    kpp: str = ""          # выбрать филиал по КПП, если у организации их несколько


@router.post("/profiles/{pid}/fill-by-inn")
def fill_by_inn(pid: str, body: FillByInnIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor_or_clerk)):
    """Заполнить российский профиль из ЕГРЮЛ/ЕГРИП по ИНН (как в карточке клиента): наименования, ОГРН, КПП, адрес, руководитель.
    Возвращает заполненный профиль и список филиалов, если они есть — можно вызвать повторно с нужным КПП."""
    from ..adapters.company_registry import inn_valid
    from .references import _registry_lookup
    p = _profile(db, pid)
    _guard(user, p.owner_kind)
    inn = body.inn.strip()
    if not inn_valid(inn):
        raise HTTPException(422, "ИНН неверный: проверьте контрольные цифры")
    found = _registry_lookup(db, inn, user)
    if not found:
        raise HTTPException(404, "Организация с таким ИНН в реестре не найдена — заполните реквизиты вручную")
    is_branch = lambda f: (f.get("raw") or {}).get("branch_type") == "BRANCH"   # noqa: E731
    if body.kpp.strip():
        main = next((f for f in found if (f.get("kpp") or "") == body.kpp.strip()), None)
        if main is None:
            raise HTTPException(404, "Подразделение с таким КПП не найдено")
    else:
        main = next((f for f in found if not is_branch(f)), found[0])
    names = dict(p.names or {})
    names["ru"] = {"full": main.get("full_name") or main.get("name") or "", "short": main.get("name") or ""}
    data = {"names": names, "country": "RU", "tax_number": inn, "kpp": main.get("kpp") or "", "reg_number": main.get("ogrn") or "", "legal_address": main.get("address") or "",
            "director": main.get("director") or p.director, "opf": _opf((main.get("raw") or {}).get("opf")) or p.opf}
    if not p.signatory_name and main.get("director"):
        data.update(signatory_name=main["director"], signatory_position=p.signatory_position or "Генеральный директор", signatory_basis=p.signatory_basis or "Устава")
    if p.kind not in ("ru_customer", "own", "intermediary", "other"):
        data["kind"] = "ru_customer"
    changed = svc.apply_changes(p, data, svc.PROFILE_FIELDS, user.id, action="registry")
    _check_filled(user, p.owner_kind, changed)
    if changed:
        p.check_status, p.checked_at, p.checked_by = "not_checked", None, None
    p.extra = {**(p.extra or {}), "registry_status": main.get("status") or "", "registry_checked_on": msk_today().isoformat(), "okved": main.get("okved") or (p.extra or {}).get("okved", "")}
    audit(db, user.id, None, "legal_profile", p.id, "fill_by_inn", after={"inn": inn, "kpp": main.get("kpp"), "source": main.get("source")})
    db.commit()
    branches = [{"kpp": f.get("kpp", ""), "name": f.get("name", ""), "address": f.get("address", "")} for f in found if f is not main and is_branch(f)]
    return {"profile": svc.profile_payload(p, svc.user_names(db)), "registry_status": main.get("status") or "", "branches": branches}


@router.delete("/profiles/{pid}")
def delete_profile(pid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Удаление юридического профиля — только ЗГД. Если профиль уже использован в пакетах документов или выбран в реквизитах контракта сделки —
    удалить нельзя (архив); иначе удаляется вместе с банковскими счетами и файлами сканов. Последний активный профиль владельца не удаляется."""
    from ..models import Deal, LegalPackage
    if not user.has(Role.GD):
        raise HTTPException(403, "Удалить юридический профиль может только ЗГД")
    p = _profile(db, pid)
    used_pkg = db.scalar(select(LegalPackage.id).where((LegalPackage.own_profile_id == p.id) | (LegalPackage.cp_profile_id == p.id)).limit(1))
    used_deal = db.scalar(select(Deal.id).where(Deal.client_requisites_id == p.id).limit(1))
    if used_pkg or used_deal:
        raise HTTPException(409, "Профиль использован в пакетах документов или в реквизитах контракта сделки — удалить нельзя, переведите в архив")
    others = [o for o in svc.ensure_profiles(db, p.owner_kind, p.owner_id) if o.id != p.id and o.is_active]
    if p.is_active and not others:
        raise HTTPException(409, "Это единственный активный профиль — сначала создайте другой или переведите в архив")
    title = p.title
    docs_dir = os.path.join(get_settings().storage_local_root, "_legal", "profiles", p.id)
    if os.path.isdir(docs_dir):
        shutil.rmtree(docs_dir, ignore_errors=True)
    audit(db, user.id, None, "legal_profile", p.id, "delete", before={"owner_kind": p.owner_kind, "owner_id": p.owner_id, "title": title, "banks": len(p.banks), "documents": len(p.documents or [])})
    db.delete(p)
    db.flush()
    if p.is_default and others:
        others[0].is_default = True
    db.commit()
    return {"deleted": True, "message": f"Профиль «{title}» удалён"}


@router.post("/profiles/{pid}/check")
def check_profile(pid: str, body: CheckIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Отметка проверки юристом (или КД/ЗГД): проверен / есть замечания; комментарий юриста."""
    if not user.has(Role.LAWYER, Role.CD, Role.GD):
        raise HTTPException(403, "Проверку профиля отмечает юрист, КД или ЗГД")
    if body.status not in svc.CHECK_STATUS:
        raise HTTPException(422, "status: not_checked | checked | issues")
    p = _profile(db, pid)
    before = p.check_status
    p.check_status, p.checked_at, p.checked_by = body.status, datetime.now(timezone.utc), user.id
    if body.comment.strip():
        p.lawyer_comment = body.comment.strip()
    p.history = list(p.history or []) + [{"at": p.checked_at.isoformat(), "by": user.id, "action": "check", "fields": {"check_status": [before, body.status]}}]
    audit(db, user.id, None, "legal_profile", p.id, "check", before={"status": before}, after={"status": body.status, "comment": body.comment})
    db.commit()
    return svc.profile_payload(p, svc.user_names(db))


@router.post("/profiles/{pid}/banks", status_code=201)
def add_bank(pid: str, body: BankIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor_or_clerk)):
    p = _profile(db, pid)
    _guard(user, p.owner_kind)
    data = body.model_dump(exclude_none=True)
    if data.get("status") and data["status"] not in svc.BANK_STATUS:
        raise HTTPException(422, "status: active | archived")
    if not (data.get("account") or data.get("bank_name")):
        raise HTTPException(422, "Укажите банк или счёт")
    b = BankProfile(profile_id=p.id, **{k: v for k, v in data.items() if k in svc.BANK_FIELDS})
    b.currency = (b.currency or "RUB").upper()[:3]
    b.history = [{"at": datetime.now(timezone.utc).isoformat(), "by": user.id, "action": "created", "fields": {}}]
    db.add(b)
    db.flush()
    audit(db, user.id, None, "bank_profile", b.id, "create", after={"profile": p.id, "bank": b.bank_name, "account": b.account})
    db.commit()
    return svc.bank_payload(b, svc.user_names(db))


def _bank(db: Session, bid: str) -> tuple[BankProfile, LegalProfile]:
    b = db.get(BankProfile, bid)
    if b is None:
        raise HTTPException(404, "Банковский профиль не найден")
    return b, _profile(db, b.profile_id)


@router.put("/banks/{bid}")
def update_bank(bid: str, body: BankIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor_or_clerk)):
    b, p = _bank(db, bid)
    _guard(user, p.owner_kind)
    data = body.model_dump(exclude_none=True)
    if data.get("status") and data["status"] not in svc.BANK_STATUS:
        raise HTTPException(422, "status: active | archived")
    if "currency" in data:
        data["currency"] = data["currency"].upper()[:3]
    changed = svc.apply_changes(b, data, svc.BANK_FIELDS, user.id)
    _check_filled(user, p.owner_kind, changed)
    if changed and any(k in ("account", "bank_name", "bik", "swift", "corr_account", "beneficiary") for k in changed):
        b.verified, b.verified_at, b.verified_by = False, None, None       # изменились реквизиты — проверка заново
    if changed:
        audit(db, user.id, None, "bank_profile", b.id, "update", before={k: v[0] for k, v in changed.items()}, after={k: v[1] for k, v in changed.items()})
    db.commit()
    return svc.bank_payload(b, svc.user_names(db))


@router.post("/banks/{bid}/archive")
def archive_bank(bid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor_or_clerk)):
    b, p = _bank(db, bid)
    _guard(user, p.owner_kind)
    if p.owner_kind == "own" and not can_change_filled(user):
        raise HTTPException(403, "Удалять и архивировать данные компании группы могут ЗГД, ФД, юрист или КД")
    svc.apply_changes(b, {"status": "archived", "valid_to": b.valid_to or msk_today()}, svc.BANK_FIELDS, user.id, action="archived")
    audit(db, user.id, None, "bank_profile", b.id, "archive")
    db.commit()
    return svc.bank_payload(b, svc.user_names(db))


@router.post("/banks/{bid}/verify")
def verify_bank(bid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Отметка «реквизиты проверены» — ФД, юрист, КД или ЗГД (защита от подмены реквизитов)."""
    if not user.has(Role.FD, Role.LAWYER, Role.CD, Role.GD):
        raise HTTPException(403, "Банковские реквизиты подтверждают ФД, юрист, КД или ЗГД")
    b, _ = _bank(db, bid)
    b.verified, b.verified_at, b.verified_by = True, datetime.now(timezone.utc), user.id
    b.history = list(b.history or []) + [{"at": b.verified_at.isoformat(), "by": user.id, "action": "verified", "fields": {}}]
    audit(db, user.id, None, "bank_profile", b.id, "verify")
    db.commit()
    return svc.bank_payload(b, svc.user_names(db))


@router.get("/own")
def own_companies(db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Карточка БЕРГ-ХАУС: компании группы с юридическими профилями и банковскими профилями."""
    names = svc.user_names(db)
    out = []
    for e in db.scalars(select(LegalEntity).order_by(LegalEntity.sells_to_clients.desc(), LegalEntity.name)).all():
        rows = svc.ensure_profiles(db, "own", e.id)
        docs = [d for p in rows if p.is_active for d in (p.documents or [])]
        soon = (msk_today() + timedelta(days=30)).isoformat()
        now = msk_today().isoformat()
        stats = {"docs": len(docs), "no_scan": sum(1 for d in docs if not d.get("file")),
                 "expired": sum(1 for d in docs if d.get("valid_until") and str(d["valid_until"])[:10] < now),
                 "expiring": sum(1 for d in docs if d.get("valid_until") and now <= str(d["valid_until"])[:10] <= soon),
                 "contracts": db.scalar(select(func.count()).select_from(Contract).where(Contract.own_entity_id == e.id, Contract.parent_id.is_(None))) or 0,
                 "deals": db.scalar(select(func.count()).select_from(Deal).where(Deal.seller_entity_id == e.id, Deal.deleted_at.is_(None), Deal.archived_at.is_(None))) or 0}
        out.append({"id": e.id, "code": e.code, "name": e.name, "country": e.country, "currency": e.currency, "sells_to_clients": e.sells_to_clients, "is_active": e.is_active,
                    "is_default_seller": e.is_default_seller, "warehouse": e.warehouse, "is_employer": e.is_employer, "doc_prefix": e.doc_prefix, "notes": e.notes,
                    "channels": e.channels or {}, "stats": stats, "profiles": [svc.profile_payload(p, names) for p in rows]})
    db.commit()
    return {"items": out, "can_edit": user.has(*OWN_FILLERS), "can_change_filled": can_change_filled(user),
            "can_poa": user.can("legal_docs") or user.has(Role.FD), "can_contracts": user.can("legal_docs") or user.has(Role.FD),
            "can_manage": user.has(Role.CD, Role.GD, Role.ADMIN), "can_set_default": user.has(Role.GD)}


@router.post("/own/{entity_id}/default-seller")
def set_default_seller(entity_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Продавец по умолчанию для новых сделок — задаёт ЗГД. Уже заведённые сделки не меняются."""
    if not user.has(Role.GD):
        raise HTTPException(403, "Продавца по умолчанию задаёт ЗГД")
    e = db.get(LegalEntity, entity_id)
    if e is None:
        raise HTTPException(404, "Компания не найдена")
    if not e.is_active or not e.sells_to_clients:
        raise HTTPException(422, "Продавцом по умолчанию может быть только действующая компания с отметкой «продаёт клиентам»")
    before = [x.id for x in db.scalars(select(LegalEntity).where(LegalEntity.is_default_seller.is_(True))).all()]
    for x in db.scalars(select(LegalEntity).where(LegalEntity.is_default_seller.is_(True))).all():
        x.is_default_seller = False
    db.flush()
    e.is_default_seller = True
    audit(db, user.id, None, "legal_entity", e.id, "default_seller", before={"default": before}, after={"default": e.id, "name": e.name})
    db.commit()
    return {"ok": True, "id": e.id}


# ------------------------------------------------------------------ автозаполнение по ИНН, сканы документов, карточка компании

def _docs_dir(pid: str) -> str:
    d = os.path.join(get_settings().storage_local_root, "_legal", "profiles", pid)
    os.makedirs(d, exist_ok=True)
    return d


DOC_EXT = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".docx", ".doc", ".zip"}


@router.post("/profiles/{pid}/documents", status_code=201)
async def upload_profile_document(pid: str, file: UploadFile = File(...), title: str = Form(""), number: str = Form(""), issued_on: str = Form(""), valid_until: str = Form(""),
                                  doc_id: str = Form(""), db: Session = Depends(get_db), user: CurrentUser = Depends(_editor_or_clerk)):
    """Скан документа компании (устав, свидетельство, лицензия, доверенность, карточка предприятия…): файл хранится при профиле.
    doc_id — приложить файл к уже существующей строке документов; иначе создаётся новая строка."""
    p = _profile(db, pid)
    _guard(user, p.owner_kind)
    name = safe_filename(file.filename, "scan")
    ext = os.path.splitext(name)[1].lower()
    if ext not in DOC_EXT:
        raise HTTPException(422, "Допустимые файлы: PDF, JPG, PNG, TIFF, DOCX, ZIP")
    fid = uuid.uuid4().hex
    path = os.path.join(_docs_dir(p.id), f"{fid}{ext}")
    with open(path, "wb") as f:
        shutil.copyfileobj(file.file, f)
    docs = [dict(d) for d in (p.documents or [])]   # копии строк: иначе правка вложенного словаря не попадает в UPDATE
    row = next((d for d in docs if d.get("id") == doc_id), None) if doc_id else None
    if row is not None and row.get("file") and p.owner_kind == "own" and not can_change_filled(user):
        raise HTTPException(403, "Заменить приложенный скан компании группы могут ЗГД, ФД, юрист или КД")
    if row is None:
        row = {"id": uuid.uuid4().hex, "title": title.strip() or os.path.splitext(name)[0], "number": number.strip(), "issued_on": issued_on, "valid_until": valid_until}
        docs.append(row)
    row["file"] = {"id": fid, "name": name, "size": os.path.getsize(path), "uploaded_by": user.id, "uploaded_at": datetime.now(timezone.utc).isoformat()}
    p.documents = docs
    p.history = list(p.history or []) + [{"at": datetime.now(timezone.utc).isoformat(), "by": user.id, "action": "document", "fields": {"documents": ["", f"{row['title']}: {name}"]}}]
    audit(db, user.id, None, "legal_profile", p.id, "document_upload", after={"title": row["title"], "file": name})
    db.commit()
    return svc.profile_payload(p, svc.user_names(db))


@router.get("/profiles/{pid}/documents/{fid}")
def download_profile_document(pid: str, fid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    p = _profile(db, pid)
    row = next((d for d in (p.documents or []) if (d.get("file") or {}).get("id") == fid), None)
    if row is None:
        raise HTTPException(404, "Файл не найден")
    d = _docs_dir(p.id)
    path = next((os.path.join(d, f) for f in os.listdir(d) if f.startswith(fid)), None)
    if not path or not os.path.isfile(path):
        raise HTTPException(404, "Файл не найден на сервере")
    return file_response(path, row["file"]["name"], inline=True)


@router.delete("/profiles/{pid}/documents/{fid}")
def delete_profile_document(pid: str, fid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor_or_clerk)):
    """Убрать файл из строки документа (сама строка остаётся); файл на диске удаляется только КД/ЗГД/админом, иначе отвязывается."""
    p = _profile(db, pid)
    _guard(user, p.owner_kind)
    if p.owner_kind == "own" and not can_change_filled(user):
        raise HTTPException(403, "Удалять и архивировать данные компании группы могут ЗГД, ФД, юрист или КД")
    docs = [dict(d) for d in (p.documents or [])]   # копии строк: иначе правка вложенного словаря не попадает в UPDATE
    row = next((d for d in docs if (d.get("file") or {}).get("id") == fid), None)
    if row is None:
        raise HTTPException(404, "Файл не найден")
    name = row["file"]["name"]
    row.pop("file", None)
    p.documents = docs
    if user.has(Role.CD, Role.GD, Role.ADMIN):
        d = _docs_dir(p.id)
        for f in os.listdir(d):
            if f.startswith(fid):
                os.remove(os.path.join(d, f))
    audit(db, user.id, None, "legal_profile", p.id, "document_remove", before={"file": name})
    db.commit()
    return svc.profile_payload(p, svc.user_names(db))


@router.get("/profiles/{pid}/card")
def company_card(pid: str, fmt: str = "docx", db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Карточка компании для отправки контрагенту: реквизиты, действующие банковские счета, подписант, контакты — DOCX или PDF."""
    from ..services.legal_card import build_company_card, to_pdf
    p = _profile(db, pid)
    d = tempfile.mkdtemp()
    ru = (p.names or {}).get("ru") or {}
    stem = ("Карточка компании — " + (ru.get("short") or ru.get("full") or p.title or "профиль")).replace("/", "-").replace('"', "")[:120]
    path = os.path.join(d, stem + ".docx")
    build_company_card(p, list(p.banks), path)
    if fmt == "pdf":
        pdf = to_pdf(path, d)
        if not pdf:
            shutil.rmtree(d, ignore_errors=True)
            raise HTTPException(501, "PDF недоступен: на сервере нет LibreOffice")
        path = pdf
    audit(db, user.id, None, "legal_profile", p.id, "card_export", after={"format": fmt})
    db.commit()
    return file_response(path, os.path.basename(path), inline=(fmt == "pdf"), background=BackgroundTask(shutil.rmtree, d, True))
