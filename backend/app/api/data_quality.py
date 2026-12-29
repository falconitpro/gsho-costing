"""D-249: «Качество данных» — что не заполнено в справочниках и учёте, кто отвечает, куда нажать.

Только чтение: экран считает пробелы и ведёт на существующие страницы, где их закрывают. Права не расширяет —
каждый видит проверки своего участка (ЗГД и администратор — все).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import ROLE_TITLES, Role
from ..db import get_db

router = APIRouter(prefix="/api/data-quality", tags=["data-quality"])
log = logging.getLogger("gsho.data_quality")

AREAS = {"finance": "Финансы", "legal": "Договоры и юрлица", "refs": "Клиенты, заводы, каталог", "team": "Сотрудники и задачи"}
# кто видит участок (кроме ЗГД и администратора — им видно всё)
AREA_ROLES = {"finance": {Role.FD}, "legal": {Role.LAWYER, Role.FD}, "refs": {Role.CD, Role.PURCHASING}, "team": set()}


def _names(rows, attr="name", n=5) -> list[str]:
    return [str(getattr(r, attr) or "—") for r in rows[:n]]


def _fin_accounts(db: Session) -> dict:
    from ..models import LegalEntity
    from ..models.finance import FinanceAccount
    has = set(db.scalars(select(FinanceAccount.legal_entity_id).where(FinanceAccount.status == "active")).all())
    rows = [e for e in db.scalars(select(LegalEntity).where(LegalEntity.is_active.is_(True)).order_by(LegalEntity.name)).all() if e.id not in has]
    return {"count": len(rows), "sample": _names(rows)}


def _fin_reconciliation(db: Session) -> dict:
    from ..models.finance import FinanceObligation, FinanceTransaction
    n = (db.scalar(select(func.count(FinanceTransaction.id)).where(FinanceTransaction.status == "needs_reconciliation", FinanceTransaction.withdrawn_at.is_(None))) or 0) \
        + (db.scalar(select(func.count(FinanceObligation.id)).where(FinanceObligation.sync_status == "conflict")) or 0)
    return {"count": int(n), "sample": []}


def _legal_no_scan(db: Session) -> dict:
    from ..models import Contract
    from ..services.legal_contracts import LOCKED
    rows = [c for c in db.scalars(select(Contract).where(Contract.status.in_(LOCKED), Contract.doc_type != "amendment")).all()
            if not any(f.get("kind") == "signed_scan" for f in (c.files or []))]
    return {"count": len(rows), "sample": list(dict.fromkeys(str(c.number or "без номера") for c in rows))[:5]}


def _legal_unconfirmed(db: Session) -> dict:
    """D-263: договоры, внесённые из банковских выписок, без подтверждённых реквизитов и скана."""
    from ..models import Contract
    rows = db.scalars(select(Contract).where(Contract.unconfirmed.is_(True), Contract.status != "cancelled", Contract.source == "bank_statement").order_by(Contract.created_at)).all()
    return {"count": len(rows), "sample": list(dict.fromkeys(f"{c.cp_number or c.number} — {c.cp_name}" for c in rows))[:5]}


def _legal_registered_unconfirmed(db: Session) -> dict:
    """Подписанные вне системы договоры, зарегистрированные без маршрута и ещё не подтверждённые ЗГД, ФД или КД."""
    from ..models import Contract
    rows = db.scalars(select(Contract).where(Contract.unconfirmed.is_(True), Contract.status != "cancelled", Contract.source != "bank_statement").order_by(Contract.created_at)).all()
    return {"count": len(rows), "sample": list(dict.fromkeys(f"{c.cp_number or c.number} — {c.cp_name}" for c in rows))[:5]}


def _legal_entity_profile(db: Session) -> dict:
    from ..models import LegalEntity, LegalProfile
    has = set(db.scalars(select(LegalProfile.owner_id).where(LegalProfile.owner_kind == "own")).all())
    rows = [e for e in db.scalars(select(LegalEntity).where(LegalEntity.is_active.is_(True)).order_by(LegalEntity.name)).all() if e.id not in has]
    return {"count": len(rows), "sample": _names(rows)}


def _factories_no_country(db: Session) -> dict:
    from ..models import Factory
    rows = db.scalars(select(Factory).where(Factory.is_active.is_(True), func.coalesce(Factory.country, "") == "").order_by(Factory.name)).all()
    return {"count": len(rows), "sample": _names(rows)}


def _factories_ru_no_inn(db: Session) -> dict:
    from ..models import Factory
    rows = db.scalars(select(Factory).where(Factory.is_active.is_(True), Factory.country == "RU", func.coalesce(Factory.inn, "") == "").order_by(Factory.name)).all()
    return {"count": len(rows), "sample": _names(rows)}


def _factories_pending(db: Session) -> dict:
    from ..models import Factory
    rows = db.scalars(select(Factory).where(Factory.approval_status == "pending").order_by(Factory.name)).all()
    return {"count": len(rows), "sample": _names(rows)}


def _clients_no_manager(db: Session) -> dict:
    from ..models import Client
    rows = db.scalars(select(Client).where(Client.is_active.is_(True), Client.manager_id.is_(None)).order_by(Client.name)).all()
    return {"count": len(rows), "sample": _names(rows)}


def _clients_not_checked(db: Session) -> dict:
    from ..models import Client
    rows = [c for c in db.scalars(select(Client).where(Client.is_active.is_(True), Client.registry_checked_at.is_(None)).order_by(Client.name)).all()
            if (c.inn or "").isdigit() and len(c.inn) in (10, 12)]   # российские ИНН; иностранные клиенты в реестре ФНС не сверяются
    return {"count": len(rows), "sample": _names(rows)}


def _machine_types_pending(db: Session) -> dict:
    from ..models import MachineType
    rows = db.scalars(select(MachineType).where(MachineType.status == "pending").order_by(MachineType.name)).all()
    return {"count": len(rows), "sample": _names(rows)}


def _deal_types_outside_catalog(db: Session) -> dict:
    """D-352: прежние сделки, где тип позиции не совпадает с каталогом. Проверка ничего не меняет."""
    from ..services.machine_binding import legacy_report
    rows = legacy_report(db)
    return {"count": len(rows), "sample": [f"{r['deal']}: {r['machine_type'] or 'без типа'} — {r['issue']}" for r in rows[:5]]}


def _catalog_unclassified_models(db: Session) -> dict:
    """Approved models must point to an approved classifier type within a section; never rewrite historical links."""
    from ..models import EquipmentModel, MachineType
    rows = db.scalars(select(EquipmentModel).outerjoin(MachineType, EquipmentModel.machine_type_id == MachineType.id)
                      .where(EquipmentModel.status == "approved", or_(MachineType.id.is_(None), MachineType.status != "approved",
                                                                   MachineType.section_id.is_(None)))
                      .order_by(EquipmentModel.model, EquipmentModel.id)).all()
    return {"count": len(rows), "sample": _names(rows, "model")}


def _applicability_unverified(db: Session) -> dict:
    """Same active / unverified scope as the applicability queue; count links, not parts."""
    from ..models import Part, PartApplicability
    count = db.scalar(select(func.count(PartApplicability.id)).join(Part, Part.id == PartApplicability.part_id)
                      .where(Part.status == "active", PartApplicability.status == "unverified")) or 0
    return {"count": int(count), "sample": []}


def _fleet_no_responsible(db: Session) -> dict:
    from ..models import ClientMachine
    rows = db.scalars(select(ClientMachine).where(ClientMachine.active.is_(True), ClientMachine.responsible_id.is_(None)).order_by(ClientMachine.created_at)).all()
    return {"count": len(rows), "sample": [f"{m.model} {m.serial}".strip() for m in rows[:5]]}


def _fleet_no_start(db: Session) -> dict:
    """Машины без даты, от которой считается гарантия (поставка или ввод — по основанию машины) и без даты окончания вручную."""
    from ..models import ClientMachine
    rows = [m for m in db.scalars(select(ClientMachine).where(ClientMachine.active.is_(True), ClientMachine.warranty_until.is_(None))).all()
            if not (m.commissioned_on if m.warranty_basis == "commissioning" else m.delivered_on)]
    return {"count": len(rows), "sample": [f"{m.model} {m.serial}".strip() for m in rows[:5]]}


def _users_no_roles(db: Session) -> dict:
    from ..models import User
    rows = [u for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)).all() if not (u.roles or [])]
    return {"count": len(rows), "sample": _names(rows, "display_name")}


def _roles_uncovered(db: Session) -> dict:
    """Открытые задачи на роль, у которой нет ни одного активного сотрудника, или помеченные «передать» (исполнитель отключён)."""
    from ..models import Task, User
    active_roles = {r for u in db.scalars(select(User).where(User.is_active.is_(True))).all() for r in (u.roles or [])}
    rows = [t for t in db.scalars(select(Task).where(Task.done_at.is_(None))).all()
            if t.needs_reassignment or (t.assignee_id is None and t.role not in active_roles)]
    per: dict[str, int] = {}
    for t in rows:
        per[t.role] = per.get(t.role, 0) + 1
    title = lambda r: ROLE_TITLES.get(Role(r), r) if r in Role._value2member_map_ else r   # noqa: E731
    return {"count": len(rows), "sample": [f"{title(r)} — {n}" for r, n in sorted(per.items(), key=lambda x: -x[1])], "more": 0}


# key, участок, заголовок, что сделать, кто отвечает, куда, важность (bad — мешает процессу или деньгам), функция
CHECKS: list[tuple[str, str, str, str, str, str, str, Callable[[Session], dict]]] = [
    ("fin_accounts", "finance", "Компании группы без банковского счёта в «Финансах»",
     "Заведите счёт (банк берётся из реквизитов компании) — без него не грузятся выписки и не считаются остатки", "ФД", "/finance?tab=liquidity", "bad", _fin_accounts),
    ("fin_reconciliation", "finance", "Записи «требует сверки»", "Разберите операции и обязательства с расхождениями", "ФД", "/finance?tab=reconciliation", "warn", _fin_reconciliation),
    ("legal_no_scan", "legal", "Подписанные договоры без скана", "Загрузите подписанный скан в карточку договора", "Юрист", "/legal?tab=contracts&flag=no_scan", "warn", _legal_no_scan),
    ("legal_unconfirmed", "legal", "Договоры из банковских выписок не подтверждены", "Заполните реквизиты, приложите скан и нажмите «Подтвердить»",
     "Ответственный, юрист", "/legal?tab=contracts&flag=unconfirmed", "warn", _legal_unconfirmed),
    ("legal_registered_unconfirmed", "legal", "Ранее подписанные договоры ждут подтверждения", "Проверьте реквизиты и скан, нажмите «Подтвердить регистрацию»",
     "ЗГД, ФД, КД", "/legal?tab=contracts&flag=unconfirmed", "warn", _legal_registered_unconfirmed),
    ("legal_entity_profile", "legal", "Компании группы без реквизитов", "Заполните реквизиты компании — они подставляются в договоры и счета", "Юрист, ФД", "/catalog?s=entities", "bad", _legal_entity_profile),
    ("factories_no_country", "refs", "Заводы без страны", "Укажите страну — от неё зависят валюта, маршрут и доступ направления «Китай»", "Закупки", "/factories", "bad", _factories_no_country),
    ("factories_ru_no_inn", "refs", "Российские поставщики без ИНН", "Найдите поставщика по ИНН — реквизиты заполнятся сами", "Закупки", "/factories", "warn", _factories_ru_no_inn),
    ("factories_pending", "refs", "Заводы ждут утверждения", "Утвердите или отклоните новых поставщиков", "КД", "/factories", "warn", _factories_pending),
    ("clients_no_manager", "refs", "Клиенты без ответственного менеджера", "Назначьте менеджера в карточке клиента", "КД", "/counterparties?type=clients", "warn", _clients_no_manager),
    ("clients_not_checked", "refs", "Клиенты не сверены с реестром ФНС", "Откройте карточку и нажмите «Проверить по ИНН»", "Менеджер клиента", "/counterparties?type=clients", "warn", _clients_not_checked),
    ("machine_types_pending", "refs", "Типы техники ждут утверждения", "Утвердите или объедините предложенные менеджерами типы", "ЗГД", "/catalog?s=equipment&t=pending", "warn", _machine_types_pending),
    ("deal_types_outside_catalog", "refs", "Прежние сделки с типом не из каталога", "Проверьте список. Тип меняет менеджер в позиции или ЗГД, если работа уже идёт", "Менеджер, ЗГД",
     "/catalog?s=equipment&t=pending", "warn", _deal_types_outside_catalog),
    ("catalog_unclassified_models", "refs", "Утверждённые модели без утверждённого вида классификатора",
     "Сопоставьте модель с утверждённым видом в разделе классификатора; не заменяйте исторические записи", "КД", "/catalog?s=equipment", "warn", _catalog_unclassified_models),
    ("applicability_unverified", "refs", "Неподтверждённые связи применимости ЗИП",
     "Проверьте связи «деталь — модель» в очереди применимости и укажите основание", "Закупки, сервис, КД", "/catalog?s=applicability", "warn", _applicability_unverified),
    ("fleet_no_start", "refs", "Машины парка без даты поставки или ввода", "Укажите дату — без неё гарантия не считается", "Сервис, менеджер",
     "/fleet", "warn", _fleet_no_start),
    # D-328: «машины без ответственного» — не проверка качества данных (ответственный по машине почти никогда не нужен)
    ("users_no_roles", "team", "Сотрудники без роли", "Назначьте роль — без неё сотрудник ничего не видит", "Администратор", "/settings?s=team", "bad", _users_no_roles),
    ("roles_uncovered", "team", "Задачи, которые некому выполнить", "Назначьте сотрудника на роль или передайте задачи (исполнитель отключён)", "Администратор, ЗГД", "/settings?s=team", "bad", _roles_uncovered),
]


def visible_areas(user: CurrentUser) -> list[str]:
    if user.has(Role.GD, Role.ADMIN):
        return list(AREAS)
    return [a for a, roles in AREA_ROLES.items() if any(user.has(r) for r in roles)]


def collect(db: Session, user: CurrentUser) -> dict:
    areas = visible_areas(user)
    out = {a: [] for a in areas}
    for key, area, title, hint, owner, url, sev, fn in CHECKS:
        if area not in out:
            continue
        try:
            r = fn(db)
            item = {"key": key, "title": title, "hint": hint, "owner": owner, "url": url, "severity": sev, "count": r["count"], "sample": r["sample"],
                    "more": r.get("more", max(0, r["count"] - len(r["sample"]))), "error": False}
        except Exception:   # noqa: BLE001 — одна сломанная проверка не роняет экран
            db.rollback()
            log.exception("check %s", key)
            item = {"key": key, "title": title, "hint": hint, "owner": owner, "url": url, "severity": sev, "count": None, "sample": [], "more": 0, "error": True}
        item["status"] = "error" if item["error"] else "fail" if item["count"] else "pass"
        out[area].append(item)
    blocks = [{"key": a, "title": AREAS[a], "checks": out[a]} for a in areas]
    open_ = [c for b in blocks for c in b["checks"] if c["count"]]
    errors = sum(c["error"] for b in blocks for c in b["checks"])
    return {"errors": errors, "generated_at": datetime.now(timezone.utc).isoformat(), "issues": len(open_), "bad": sum(1 for c in open_ if c["severity"] == "bad"),
            "checked": sum(len(b["checks"]) for b in blocks), "areas": blocks}


def summary(db: Session) -> dict:
    """D-256: сводка для рабочего места и утренней сводки ЗГД (владелец отвечает за качество данных): все участки."""
    issues = []
    errors = 0
    for key, area, title, hint, owner, url, sev, fn in CHECKS:
        try:
            n = fn(db)["count"]
        except Exception:   # noqa: BLE001
            db.rollback()
            log.exception("check %s", key)
            errors += 1
            issues.append({"key": key, "title": title + " — проверка недоступна", "count": None,
                           "severity": "bad", "owner": "Поддержка", "status": "error"})
            continue
        if n:
            issues.append({"key": key, "title": title, "count": n, "owner": owner, "severity": sev})
    issues.sort(key=lambda x: (x["severity"] != "bad", -(x["count"] or 0)))
    return {"checked": len(CHECKS) - errors, "total": len(CHECKS), "errors": errors, "issues": len(issues), "bad": sum(1 for i in issues if i["severity"] == "bad"), "items": issues, "url": "/data-quality"}


@router.get("")
def data_quality(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if not visible_areas(user):
        raise HTTPException(403, "«Качество данных» — для ЗГД, администратора, ФД, КД, юриста и закупок")
    return collect(db, user)
