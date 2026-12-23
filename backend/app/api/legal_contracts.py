"""Реестр договоров (юридический блок): карточка, условия оплаты по событиям, сроки исполнения, неустойки, файлы, доп. соглашения.
Завести договор может любой сотрудник (становится куратором); подписанный договор меняется только доп. соглашением."""
from __future__ import annotations

import os
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.files import safe_filename
from ..core.auth import CurrentUser, get_current_user
from ..core.config import get_settings
from ..core.files import file_response
from ..core.roles import Role
from ..db import get_db
from ..models import Client, Contract, ContractRiskReview, Deal, Factory, LegalEntity
from ..services import legal_contracts as svc
from ..services.deal_service import audit
from .common import can_see_deal
from ..core.clock import today as msk_today

router = APIRouter(prefix="/api", tags=["legal"])

ALL_SEE = tuple(Role(r) for r in svc.CONTRACT_ALL_SEE)   # единый список — services.legal_contracts.can_see
EDIT_ROLES = (Role.LAWYER, Role.GD, Role.CD, Role.FD)
CONFIRM_ROLES = (Role.GD, Role.FD, Role.CD)   # решение владельца 17.12: ранее подписанный договор подтверждает ЗГД, ФД или КД — в том числе внесённый юристом


def _can_see(db: Session, user: CurrentUser, c: Contract) -> bool:
    return svc.can_see(db, user, c)


def _can_edit(user: CurrentUser, c: Contract) -> bool:
    if c.unconfirmed:   # D-263: договор из выписки дозаполняют куратор, юрист, бухгалтерия, ФД, КД и ЗГД — пока не подтверждён
        return user.has(*EDIT_ROLES, Role.ACCOUNTANT, Role.PAYROLL) or c.curator_id == user.id or c.created_by == user.id
    if c.status in svc.LOCKED:
        return user.has(Role.LAWYER, Role.GD)          # подписанный: только служебные поля (файлы, оригинал, примечание); условия — доп. соглашением
    if user.has(Role.INTL_CN):   # D-246: проект договора китайской стороны — правит руководитель международных проектов (Китай)
        from ..services.china_scope import china_side_contract
        if china_side_contract(c):
            return True
    return user.has(*EDIT_ROLES) or c.curator_id == user.id or c.created_by == user.id


def _can_risk(user: CurrentUser, c: Contract) -> bool:
    # Не расширяем видимость реестра: внутренние заключения доступны только ответственным и руководителям.
    return user.has(*EDIT_ROLES) or c.curator_id == user.id or c.created_by == user.id


def _plain(v):
    return v.isoformat() if isinstance(v, date) else v


def _out(db: Session, user: CurrentUser, c: Contract) -> dict:
    """Карточка + что может сделать текущий пользователь (визы, регистрация подписанного, подпись)."""
    mine = c.curator_id == user.id or c.created_by == user.id
    return {**svc.payload(db, c), "can_edit": _can_edit(user, c), "can_risk_review": _can_risk(user, c), "can_edit_number": user.has(Role.GD, Role.CD),
            "my_steps": [x["title"] for x in svc.user_steps(c, user.roles)], "can_register": _can_edit(user, c) and c.status in ("draft", "legal_review", "approval"),
            "register_needs_confirm": not user.has(*CONFIRM_ROLES),
            "can_sign": user.has(Role.LAWYER, Role.GD, Role.CD, Role.FD) or mine, "can_correct": c.status in svc.LOCKED and user.has(Role.GD),
            "can_delete": (c.status not in svc.LOCKED or c.unconfirmed) and user.has(Role.GD),
            "finance_url": _finance_url(user, c), **_statement_info(db, user, c)}


def _statement_info(db: Session, user: CurrentUser, c: Contract) -> dict:
    """D-263: отметка «не подтверждён», чего не хватает, кто ответственный, срок и платежи из выписок по договору."""
    from ..models import FinanceAccount, FinanceTransaction
    from ..services.finance import contract_refs as crf
    from ..services.finance.access import can_read
    out: dict = {"unconfirmed": bool(c.unconfirmed), "can_confirm": _can_confirm(user, c)}
    if c.unconfirmed:
        remind_on, escalate_on = crf.due_dates(db, c)
        out.update({"unconfirmed_since": c.unconfirmed_since.isoformat() if c.unconfirmed_since else None, "confirm_due": remind_on.isoformat(),
                    "escalate_on": escalate_on.isoformat(), "confirm_missing": crf.missing_for_confirm(c), "curator_name": crf._name(db, c.curator_id)})
    if can_read(user):
        titles = {a.id: a.title for a in db.scalars(select(FinanceAccount)).all()}
        out["statement_payments"] = [{"id": t.id, "booked_at": t.booked_at.isoformat(), "direction": t.direction, "amount": str(t.amount), "currency": t.currency,
                                      "purpose": t.purpose, "account_title": titles.get(t.account_id or "", ""), "url": f"/finance?tab=liquidity&tx={t.id}"}
                                     for t in db.scalars(select(FinanceTransaction).where(FinanceTransaction.contract_id == c.id, FinanceTransaction.withdrawn_at.is_(None))
                                                         .order_by(FinanceTransaction.booked_at)).all()]
    return out


def _finance_url(user: CurrentUser, c: Contract):
    """Ссылка в «Финансы» на строки графика подписанного договора — только тем, кому раздел доступен (без мёртвых ссылок)."""
    from ..services.finance.access import can_read
    from ..services.finance.obligations import eligible
    target = c
    return f"/finance?tab=calendar&contract_id={target.id}" if can_read(user) and eligible(target) else None


def _finance_sync(db: Session, c: Contract, user_id: str) -> None:
    """Раздел «Финансы»: проекция строк графика подписанного договора обновляется в той же транзакции, что и договор.
    Доп. соглашение меняет условия основного договора — пересобирается и он."""
    from ..services.finance.obligations import sync_contract
    sync_contract(db, c, user_id)
    if c.parent_id:
        parent = db.get(Contract, c.parent_id)
        if parent is not None:
            sync_contract(db, parent, user_id)


def _get(db: Session, cid: str, user: CurrentUser) -> Contract:
    c = db.get(Contract, cid)
    if c is None or not _can_see(db, user, c):
        raise HTTPException(404, "Договор не найден")
    return c


def _files_dir(cid: str) -> str:
    d = os.path.join(get_settings().storage_local_root, "_legal", "contracts", cid)
    os.makedirs(d, exist_ok=True)
    return d


_imported = {"done": False}


class ContractIn(BaseModel):
    doc_type: Optional[str] = None
    parent_id: Optional[str] = None
    kind: Optional[str] = None
    direction: Optional[str] = None
    cp_number: Optional[str] = None
    title: Optional[str] = None
    subject: Optional[str] = None
    own_entity_id: Optional[str] = None
    own_profile_id: Optional[str] = None
    own_bank_id: Optional[str] = None
    signatory: Optional[dict] = None
    cp_kind: Optional[str] = None
    cp_id: Optional[str] = None
    cp_name: Optional[str] = None
    cp_inn: Optional[str] = None
    cp_profile_id: Optional[str] = None
    deal_id: Optional[str] = None
    deal_ids: Optional[list[str]] = None
    amount: Optional[float] = None
    currency: Optional[str] = None
    vat_mode: Optional[str] = None
    vat_rate: Optional[float] = None
    price_type: Optional[str] = None
    fx_clause: Optional[str] = None
    signed_on: Optional[date] = None
    effective_from: Optional[date] = None
    valid_to: Optional[date] = None
    auto_renew: Optional[bool] = None
    payment_terms: Optional[list[dict]] = None
    performance_terms: Optional[list[dict]] = None
    penalties: Optional[list[dict]] = None
    liability_cap_pct: Optional[float] = None
    security: Optional[dict] = None
    warranty: Optional[dict] = None
    law: Optional[dict] = None
    sign_method: Optional[str] = None
    edo: Optional[dict] = None
    original: Optional[dict] = None
    notes: Optional[str] = None
    curator_id: Optional[str] = None
    lawyer_id: Optional[str] = None
    client_order: Optional[bool] = None
    is_framework: Optional[bool] = None         # разовый / рамочный — можно поменять и во время исполнения (D-168)
    correction_reason: Optional[str] = None     # ЗГД исправляет ошибку в подписанном договоре — причина обязательна


TERMS_FIELDS = {"client_order", "kind", "direction", "amount", "currency", "vat_mode", "vat_rate", "price_type", "fx_clause", "payment_terms", "performance_terms", "penalties", "liability_cap_pct",
                "security", "warranty", "law", "own_entity_id", "cp_id", "cp_name", "cp_kind", "subject", "valid_to", "effective_from", "auto_renew"}
LOCKED_OK = {"original", "notes", "edo", "lawyer_id", "curator_id", "deal_ids", "title", "is_framework"}   # можно править у подписанного договора
NUMBER_FIELDS = {"cp_number", "signed_on"}                                                   # у подписанного — только ЗГД или КД


@router.get("/legal/contracts/catalog")
def contracts_catalog(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return {**svc.catalog(), "penalty_defaults": svc.penalty_defaults(db)}


@router.get("/legal/contracts")
def contracts_registry(kind: str = "", status: str = "", direction: str = "", entity_id: str = "", cp_id: str = "", deal_id: str = "", q: str = "", include_children: bool = False,
                       flag: str = Query("", pattern="^(|no_scan|overdue|expiring|no_terms|unconfirmed)$"),
                       db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Реестр договоров группы: фильтры, сводка (действуют, проекты, истекают, без скана, без условий оплаты)."""
    if not _imported["done"]:
        if svc.import_from_deals(db):
            db.commit()
        if svc.link_packages(db):
            db.commit()
        _imported["done"] = True
    stmt = select(Contract).order_by(Contract.created_at.desc())
    if not include_children:
        stmt = stmt.where(Contract.parent_id.is_(None))
    for col, val in ((Contract.kind, kind), (Contract.status, status), (Contract.direction, direction), (Contract.own_entity_id, entity_id), (Contract.cp_id, cp_id), (Contract.deal_id, deal_id)):
        if val:
            stmt = stmt.where(col == val)
    names = svc._names(db)
    ents = {e.id: e.name for e in db.scalars(select(LegalEntity)).all()}
    rows = [c for c in db.scalars(stmt).all() if _can_see(db, user, c)]
    items = [svc.payload(db, c, names, ents, full=False) for c in rows]
    if q:
        ql = q.lower()
        items = [x for x in items if ql in f"{x['number']} {x['cp_number']} {x['cp_name']} {x['subject']} {x['title']} {x['deal_number']}".lower()]
    pen_in = pen_out = 0.0
    overdue = 0
    by_id = {c.id: c for c in rows}
    for it in items:
        c = by_id[it["id"]]
        if c.status != "active" or c.direction == "none":
            continue
        ob = svc.obligations(db, c)
        t = ob["totals"]
        it["exec"] = {"overdue": t["overdue_payments"] + t["overdue_performance"], "pen_in": t["receivable"] + t["receivable_accruing"], "pen_out": t["payable"] + t["payable_accruing"]}
        overdue += 1 if it["exec"]["overdue"] else 0
        pen_in += svc.to_rub(db, it["exec"]["pen_in"], c.currency) or 0
        pen_out += svc.to_rub(db, it["exec"]["pen_out"], c.currency) or 0
    summary = {"total": len(items), "overdue": overdue, "penalties_in_rub": round(pen_in, 2), "penalties_out_rub": round(pen_out, 2), "active": sum(1 for x in items if x["status"] == "active"), "draft": sum(1 for x in items if x["status"] not in svc.LOCKED and x["status"] != "cancelled"),
               "expiring": sum(1 for x in items if x["status"] == "active" and x["days_to_expiry"] is not None and 0 <= x["days_to_expiry"] <= 30),
               "no_scan": sum(1 for x in items if x["status"] in svc.LOCKED and not x["has_scan"]),
               "no_terms": sum(1 for x in items if x["direction"] in ("income", "expense") and not x["terms_text"]),
               "unconfirmed": sum(1 for x in items if x.get("unconfirmed"))}
    flt = {"no_scan": lambda x: x["status"] in svc.LOCKED and not x["has_scan"], "overdue": lambda x: bool((x.get("exec") or {}).get("overdue")),
           "expiring": lambda x: x["status"] == "active" and x["days_to_expiry"] is not None and 0 <= x["days_to_expiry"] <= 30,
           "no_terms": lambda x: x["direction"] in ("income", "expense") and not x["terms_text"], "unconfirmed": lambda x: bool(x.get("unconfirmed"))}.get(flag)
    if flt:   # D-150: сводка — по всему реестру, список — по отметке
        items = [x for x in items if flt(x)]
    de = svc.default_entity(db)
    return {"items": items, "summary": summary, "entities": [{"id": k, "name": v} for k, v in ents.items()], "default_entity_id": de.id if de else None,
            "can_create": True, "can_manage": user.has(*EDIT_ROLES)}


@router.get("/legal/contracts/export.xlsx")
def contracts_xlsx(registry: dict = Depends(contracts_registry)):
    """Используем тот же набор строк, права и фильтры, что в реестре."""
    from io import BytesIO
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "Договоры"
    sheet.freeze_panes = "C2"
    columns = [
        ("number", "Договор", 22), ("cp_name", "Контрагент", 36), ("subject", "Предмет", 46),
        ("kind_title", "Вид", 25), ("direction_title", "Направление", 18), ("own_entity_name", "Компания", 30),
        ("amount", "Сумма", 20), ("currency", "Валюта", 12), ("status_title", "Статус", 22),
        ("signed_on", "Подписан", 16), ("valid_to", "Действует до", 16), ("curator_name", "Куратор", 26),
        ("pending_text", "Ожидает", 28), ("late_count", "Просрочено обязательств", 28),
        ("scan", "Скан", 12), ("terms_text", "Условия оплаты", 60), ("deal_number", "Сделка", 20),
        ("cp_number", "Номер контрагента", 24),
    ]
    for j, (_, title, width) in enumerate(columns, 1):
        sheet.column_dimensions[get_column_letter(j)].width = width
        head = sheet.cell(1, j, title)
        head.font = Font(bold=True, color="FFFFFF")
        head.fill = PatternFill("solid", fgColor="19324C")
    for i, item in enumerate(registry["items"], 2):
        data = dict(item, pending_text=", ".join(item.get("pending") or []),
                    late_count=(item.get("exec") or {}).get("overdue"), scan="Есть" if item.get("has_scan") else "Нет")
        for j, (key, _, _) in enumerate(columns, 1):
            value = data.get(key)
            cell = sheet.cell(i, j)
            if isinstance(value, str):
                cell.value = ILLEGAL_CHARACTERS_RE.sub("", value)
                cell.data_type = "s"  # Внешние реквизиты никогда не исполняются как формулы.
            else:
                cell.value = value
            if key == "amount":
                cell.number_format = "#,##0.00"
    sheet.auto_filter.ref = sheet.dimensions
    buffer = BytesIO()
    book.save(buffer)
    return Response(content=buffer.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename=contracts.xlsx", "Cache-Control": "no-store"})


@router.get("/deals/{deal_id}/contracts")
def deal_contracts(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    d = db.get(Deal, deal_id)
    if d is None or not can_see_deal(user, d):
        raise HTTPException(404, "Сделка не найдена")
    rows = [c for c in db.scalars(select(Contract).where(Contract.deal_id == deal_id).order_by(Contract.created_at)).all()
            if not c.mirror_kind or svc.can_see(db, user, c)]
    names = svc._names(db)
    return {"items": [svc.payload(db, c, names, full=False) for c in rows]}


def _apply(c: Contract, data: dict, db: Session) -> dict:
    changes = {}
    if "kind" in data and data["kind"] not in svc.KINDS:
        raise HTTPException(422, "Неизвестный вид договора")
    if "direction" in data and data["direction"] not in svc.DIRECTIONS:
        raise HTTPException(422, "Направление: income | expense | none")
    if "sign_method" in data and data["sign_method"] not in ("paper", "edo"):
        raise HTTPException(422, "Способ подписания: paper | edo")
    for k in ("payment_terms", "performance_terms", "penalties"):
        if k in data:
            data[k] = [dict(x, no=i + 1) if k == "payment_terms" else dict(x) for i, x in enumerate(data[k] or [])]
    for p in data.get("penalties") or []:
        if p.get("reason") not in svc.PENALTY_REASONS or p.get("rate_kind") not in svc.RATE_KINDS or p.get("payer") not in svc.PENALTY_PAYERS:
            raise HTTPException(422, "Неустойка: укажите кто платит, за что и вид ставки")
    for l in data.get("payment_terms") or []:
        if l.get("event") and l["event"] not in svc.EVENTS:
            raise HTTPException(422, f"Неизвестное событие оплаты: {l['event']}")
    if data.get("cp_kind") == "client" and data.get("cp_id"):
        cl = db.get(Client, data["cp_id"])
        if cl is None:
            raise HTTPException(404, "Клиент не найден")
        data.setdefault("cp_inn", cl.inn)
    if data.get("cp_kind") == "factory" and data.get("cp_id") and db.get(Factory, data["cp_id"]) is None:
        raise HTTPException(404, "Поставщик не найден")
    for k, v in data.items():
        old = getattr(c, k)
        if isinstance(v, str):
            v = v.strip()
        if k == "currency" and v:
            v = v.upper()
        if old != v:
            changes[k] = {"from": old.isoformat() if isinstance(old, date) else old, "to": v.isoformat() if isinstance(v, date) else v} if k not in ("payment_terms", "penalties", "performance_terms") else "изменено"
            setattr(c, k, v)
    return changes


@router.post("/legal/contracts", status_code=201)
def create_contract(body: ContractIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Новый договор (проект). Заводит любой сотрудник — он становится куратором; номер присваивается сразу по компании и году."""
    data = body.model_dump(exclude_none=True)
    kind = data.get("kind") or "other"
    if kind not in svc.KINDS:
        raise HTTPException(422, "Неизвестный вид договора")
    direction = data.get("direction") or svc.KINDS[kind]["direction"]
    parent = None
    if data.get("parent_id"):
        parent = _get(db, data["parent_id"], user)
        for k in ("own_entity_id", "cp_kind", "cp_id", "cp_name", "cp_inn", "deal_id", "currency"):
            data.setdefault(k, getattr(parent, k))
        kind, direction = parent.kind, parent.direction
        if data.get("doc_type") not in ("amendment", "specification"):
            data["doc_type"] = "amendment"
    if data.get("deal_id"):
        d = db.get(Deal, data["deal_id"])
        if d is None or not can_see_deal(user, d):
            raise HTTPException(404, "Сделка не найдена")
        data.setdefault("deal_ids", [d.id])
    if "own_entity_id" not in body.model_fields_set and not parent:   # D-244: компания не передана — Берг-Хаус (явный null — без компании, как раньше)
        de = svc.default_entity(db)
        if de is not None:
            data["own_entity_id"] = de.id
    ent = db.get(LegalEntity, data["own_entity_id"]) if data.get("own_entity_id") else None
    num, seq = svc.next_number(db, ent, direction, msk_today())
    if parent:
        k = db.scalars(select(Contract).where(Contract.parent_id == parent.id)).all()
        num, seq = f"{parent.number}/{'ДС' if data['doc_type'] == 'amendment' else 'СП'}-{len(k) + 1}", None
    c = Contract(kind=kind, direction=direction, number=num, seq=seq, created_by=user.id, curator_id=data.pop("curator_id", None) or user.id, status="draft", source="manual",
                 doc_type=data.pop("doc_type", None) or "contract", parent_id=data.pop("parent_id", None))
    if "penalties" not in data and not parent:
        data["penalties"], cap = svc.default_penalties(db, direction)
        data.setdefault("liability_cap_pct", cap)
    data.setdefault("law", {"claim_days": 30, "pre_trial": True})
    data.pop("kind", None)
    data.pop("direction", None)
    _apply(c, data, db)
    svc.hist(c, user.id, "created", "проект" + (f" к договору {parent.number}" if parent else ""))
    db.add(c)
    db.flush()
    audit(db, user.id, c.deal_id, "contract", c.id, "create", after={"number": c.number, "kind": c.kind, "cp": svc.cp_display(db, c)})
    db.commit()
    return _out(db, user, c)


@router.get("/legal/contracts/{cid}")
def get_contract(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = _get(db, cid, user)
    return _out(db, user, c)


@router.delete("/legal/contracts/{cid}")
def delete_contract(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Удалить ошибочно заведённый проект договора — только ЗГД и только до подписания (решение владельца).
    Нельзя, если есть доп. соглашения или спецификации, претензии или строки в «Финансах». Снимок договора — в журнале."""
    if not user.has(Role.GD):
        raise HTTPException(403, "Удалять проекты договоров может ЗГД")
    c = _get(db, cid, user)
    if c.status in svc.LOCKED and not c.unconfirmed:   # D-263: ошибочно распознанный договор из выписки ЗГД удаляет
        raise HTTPException(409, "Договор подписан — удалить нельзя; расторжение или изменение — доп. соглашением")
    from ..models import ContractClaim
    from ..models.finance import FinanceObligation
    kids = db.scalars(select(Contract.number).where(Contract.parent_id == c.id)).all()
    if kids:
        raise HTTPException(409, f"Сначала удалите доп. соглашения и спецификации к договору: {', '.join(k or '—' for k in kids)}")
    if db.scalar(select(ContractClaim.id).where(ContractClaim.contract_id == c.id).limit(1)):
        raise HTTPException(409, "По договору есть претензии — удалить нельзя")
    if db.scalar(select(FinanceObligation.id).where(FinanceObligation.contract_id == c.id).limit(1)):
        raise HTTPException(409, "По договору есть строки в «Финансах» — удалить нельзя")
    from .common import serialize
    snap = {k: v for k, v in serialize(c).items() if k not in ("history",)}
    audit(db, user.id, c.deal_id, "contract", c.id, "delete", before=snap, after=None)
    if c.unconfirmed:   # платежи из выписки остаются, связь с договором снимается
        from ..models import FinanceTransaction
        for t in db.scalars(select(FinanceTransaction).where(FinanceTransaction.contract_id == c.id)).all():
            t.contract_id = None
    db.delete(c)
    db.commit()
    return {"ok": True, "deleted": c.number}


@router.put("/legal/contracts/{cid}")
def update_contract(cid: str, body: ContractIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = _get(db, cid, user)
    data = body.model_dump(exclude_unset=True)
    for k in ("doc_type", "parent_id"):
        data.pop(k, None)
    reason = (data.pop("correction_reason", None) or "").strip()
    only_number = bool(data) and all(k in NUMBER_FIELDS for k in data)
    if not (_can_edit(user, c) or (c.status in svc.LOCKED and only_number and user.has(Role.CD))):
        raise HTTPException(403, "Править договор могут куратор, юрист, ФД, КД и ЗГД; подписанный — юрист и ЗГД, условия — только доп. соглашением")
    if c.status in svc.LOCKED and not c.unconfirmed:   # D-263: неподтверждённый из выписки — реквизиты дозаполняются без доп. соглашения
        bad = [k for k in data if k not in LOCKED_OK and k not in NUMBER_FIELDS and getattr(c, k) != data[k]]
        if bad and not user.has(Role.GD):
            raise HTTPException(409, "Договор подписан — условия меняются доп. соглашением; ошибку в данных исправляет ЗГД")
        if bad and len(reason) < 5:
            raise HTTPException(422, "Исправление подписанного договора: укажите, какая ошибка исправляется")
        num = [k for k in data if k in NUMBER_FIELDS and getattr(c, k) != data[k]]
        if num and not user.has(Role.GD, Role.CD):
            raise HTTPException(403, "Номер и дату подписанного договора меняет только ЗГД или КД")
    in_route = c.status in svc.IN_ROUTE
    if in_route:
        terms = [k for k in data if k in TERMS_FIELDS and getattr(c, k) != data[k]]
        if terms and not user.has(Role.LAWYER, Role.GD):
            raise HTTPException(409, "Договор на согласовании: условия меняют юрист или ЗГД. Чтобы поправить самому — верните договор на доработку")
    correction = c.status in svc.LOCKED and not c.unconfirmed and user.has(Role.GD) and bool(reason)
    before = {k: _plain(getattr(c, k)) for k in data} if correction else {}
    changes = _apply(c, data, db)
    if correction and changes:
        after = {k: _plain(getattr(c, k)) for k in changes}
        svc.hist(c, user.id, "correction", f"исправление ошибки (ЗГД): {reason} · поля: " + ", ".join(changes.keys()), {k: {"from": before.get(k), "to": after[k]} for k in changes})
        audit(db, user.id, c.deal_id, "contract", c.id, "correction", before={k: before.get(k) for k in changes}, after={**after, "reason": reason})
        svc.notify_users(db, c, [c.curator_id or "", *[u.id for u in svc.role_users(db, "lawyer")]],
                         f"ЗГД исправил данные подписанного договора {c.number} ({svc.cp_display(db, c)}): {reason}")
        if "signed_on" in changes or "cp_number" in changes:
            svc.apply_signed_to_deal(db, c, overwrite=True, user_id=user.id)
        _finance_sync(db, c, user.id)
        db.commit()
        return _out(db, user, c)
    if in_route and any(k in TERMS_FIELDS for k in changes):
        if svc.reset_visas(db, c, user.id, "изменены условия: " + ", ".join(k for k in changes if k in TERMS_FIELDS)):
            svc.notify_pending(db, c)
    if changes:
        svc.hist(c, user.id, "edited", ", ".join(changes.keys()), {k: v for k, v in changes.items() if k not in TERMS_FIELDS or k in ("amount", "currency")})
        audit(db, user.id, c.deal_id, "contract", c.id, "update", after={"fields": list(changes.keys())})
    db.commit()
    return _out(db, user, c)


@router.post("/legal/contracts/{cid}/pull-terms")
def pull_terms(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Перенести цену и условия оплаты из утверждённого расчёта сделки (клиент — выигранное предложение; завод — условия позиции)."""
    c = _get(db, cid, user)
    if not _can_edit(user, c) or c.status in svc.LOCKED:
        raise HTTPException(409, "Условия подписанного договора меняются доп. соглашением")
    if not c.deal_id:
        raise HTTPException(409, "Договор не привязан к сделке")
    deal = db.get(Deal, c.deal_id)
    if c.direction == "income":
        lines, amount, cur = svc.deal_client_terms(deal, db)
    else:
        lines, amount, cur = svc.deal_factory_terms(deal, c.cp_id or "")
    c.payment_terms, c.amount, c.currency = lines, amount, cur
    svc.hist(c, user.id, "pull_terms", f"цена и условия оплаты из расчёта сделки {deal.number}")
    db.commit()
    return _out(db, user, c)


class RecognizeIn(BaseModel):
    file_id: Optional[str] = None


@router.post("/legal/contracts/{cid}/recognize")
def recognize_contract(cid: str, body: RecognizeIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-232: распознать файл договора ИИ — только предложения для полей карточки; применяет человек обычным сохранением (PUT)."""
    from ..adapters.llm import LLMNotConfigured, LLMProviderError
    from ..services import contract_recognize as cr
    c = _get(db, cid, user)
    if not _can_edit(user, c) or c.status in svc.LOCKED:
        raise HTTPException(409, "Распознавание заполняет карточку договора до подписания; подписанный меняется доп. соглашением")
    try:
        res = cr.recognize(db, user.id, c, _files_dir(c.id), body.file_id)
    except LLMNotConfigured as e:
        raise HTTPException(409, f"ИИ недоступен: {e}")
    except LLMProviderError as e:
        raise HTTPException(502, f"Модель не ответила: {e}")
    except (ValueError, KeyError) as e:
        raise HTTPException(422, str(e))
    svc.hist(c, user.id, "ai_recognize", f"распознан файл {res['file']['name']}: предложений {len(res['proposals'])}")
    db.commit()
    return res


# ------------------------------------------------------------------ отдельный внутренний анализ рисков
from ..services import contract_risk as risk  # noqa: E402
from ..adapters.llm import LLMNotConfigured, LLMProviderError  # noqa: E402


def _risk_contract(db, cid, user):
    c = _get(db, cid, user)
    if not _can_risk(user, c):
        raise HTTPException(403, "Внутренний анализ доступен куратору, автору, юристу, ФД, КД и ЗГД")
    return c


def _risk_row(db, cid, rid):
    row = db.get(ContractRiskReview, rid)
    if not row or row.contract_id != cid:
        raise HTTPException(404, "Заключение не найдено")
    return row


def _risk_out(row, details=False, user_id=None):
    # После перезапуска сервера прерванная проверка не выдаётся за законченную.
    status = row.status
    if status == "running" and row.updated_at < datetime.now(timezone.utc) - timedelta(minutes=45):
        status = "interrupted"
    result = row.result or {}
    source = {k: v for k, v in row.source.items() if k != "run_token"}
    public_result = {k: v for k, v in result.items() if k not in ("checkpoint", "ocr_checkpoint")}
    return {"id": row.id, "source": source, "status": status, "created_at": row.created_at.isoformat(),
            "coverage": result.get("coverage", {}), "count": len(result.get("findings", [])),
            "can_resume": row.created_by == user_id and status in ("interrupted", "partial", "failed") and bool(source.get("documents")),
            **({"result": public_result} if details else {})}


@router.get("/legal/contracts/{cid}/risk-reviews")
def list_risk_reviews(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = _risk_contract(db, cid, user)
    rows = db.scalars(select(ContractRiskReview).where(ContractRiskReview.contract_id == cid)
                      .order_by(ContractRiskReview.created_at.desc(), ContractRiskReview.id.desc()).limit(30)).all()
    provider_info = {"provider": "", "model": "", "ocr_provider": "", "ocr_model": "", "available": False, "availability_reason": ""}
    try:
        llm = risk.provider(db, user.id)
        provider_info.update(provider=llm.name, model=llm.model, available=True)
        from ..services import ai_gateway as gw
        try:
            ocr = gw.llm_for(db, user.id, "legal_ocr")
            provider_info.update(ocr_provider=ocr.name, ocr_model=ocr.model)
        except (LLMNotConfigured, LLMProviderError):
            pass
    except (LLMNotConfigured, LLMProviderError) as exc:
        provider_info["availability_reason"] = risk.review_error_message(exc)
    return {"files": [{k: f.get(k) for k in ("id", "name", "kind", "version", "uploaded_at")}
                      for f in c.files or [] if risk.supported(f)], "reviews": [_risk_out(r, user_id=user.id) for r in rows],
            "roles": risk.ROLES, "limits": risk.limits_for(db), "modes": risk.MODES, **provider_info}


class RiskRunIn(BaseModel):
    file_id: str
    attachment_ids: list[str] = Field(default_factory=list, max_length=50)
    mode: str = "full"
    consent: bool = False
    provider: str
    model: str
    ocr_provider: str = ""
    ocr_model: str = ""


@router.post("/legal/contracts/{cid}/risk-reviews", status_code=202)
def start_risk_review(cid: str, body: RiskRunIn, background: BackgroundTasks, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = _risk_contract(db, cid, user)
    if not body.consent:
        raise HTTPException(422, "Подтвердите передачу текста настроенным сервисам ИИ")
    c = db.scalar(select(Contract).where(Contract.id == cid).with_for_update().execution_options(populate_existing=True))
    if not c or not _can_see(db, user, c) or not _can_risk(user, c):
        raise HTTPException(403, "Нет доступа к договору")
    for previous in db.scalars(select(ContractRiskReview).where(ContractRiskReview.contract_id == cid,
                                                                 ContractRiskReview.status == "running").with_for_update().execution_options(populate_existing=True)).all():
        if _risk_out(previous)["status"] == "running":
            raise HTTPException(409, "Анализ уже выполняется")
        previous.status = "interrupted"
    directory = _files_dir(cid)
    if body.mode not in risk.MODES:
        raise HTTPException(422, "Неизвестный режим проверки")
    ids = [body.file_id, *body.attachment_ids]
    if len(set(ids)) != len(ids):
        raise HTTPException(422, "Не выбирайте один документ дважды")
    limits = risk.limits_for(db)
    try:
        documents = []
        for file_id in ids:
            f, path = risk.source_file(c.files or [], file_id, directory, limits)
            documents.append({**{k: f.get(k) for k in ("id", "name", "kind", "version", "uploaded_at")},
                              "sha256": risk.digest(path)})
        llm = risk.provider(db, user.id)
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    except OSError:
        raise HTTPException(422, "Файл договора или приложения недоступен")
    except (LLMNotConfigured, LLMProviderError) as exc:
        raise HTTPException(409, risk.review_error_message(exc))
    if (llm.name, llm.model) != (body.provider, body.model):
        raise HTTPException(409, "Настройки ИИ изменились. Обновите вкладку и подтвердите заново")
    # OCR использует только отдельно подтверждённый настроенный маршрут.
    token = str(uuid.uuid4())
    row = ContractRiskReview(contract_id=cid, created_by=user.id, status="running", result={},
                             source={**documents[0], "documents": documents, "limits": limits, "mode": body.mode,
                                     "run_token": token, "provider": llm.name, "model": llm.model,
                                     "ocr_provider": body.ocr_provider, "ocr_model": body.ocr_model})
    db.add(row)
    db.commit()
    background.add_task(risk.run, row.id, directory, token)
    return _risk_out(row, user_id=user.id)


class RiskResumeIn(BaseModel):
    consent: bool = False
    provider: str
    model: str
    ocr_provider: str = ""
    ocr_model: str = ""


@router.post("/legal/contracts/{cid}/risk-reviews/{rid}/resume", status_code=202)
def resume_risk_review(cid: str, rid: str, body: RiskResumeIn, background: BackgroundTasks,
                       db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _risk_contract(db, cid, user)
    if not body.consent:
        raise HTTPException(422, "Подтвердите повторную передачу текста выбранных документов в ИИ")
    c = db.scalar(select(Contract).where(Contract.id == cid).with_for_update().execution_options(populate_existing=True))
    if not c or not _can_see(db, user, c) or not _can_risk(user, c):
        raise HTTPException(403, "Нет доступа к договору")
    row = db.scalar(select(ContractRiskReview).where(ContractRiskReview.id == rid, ContractRiskReview.contract_id == cid)
                    .with_for_update().execution_options(populate_existing=True))
    if not row:
        raise HTTPException(404, "Заключение не найдено")
    if row.created_by != user.id:
        raise HTTPException(403, "Продолжить проверку может её автор")
    if not _risk_out(row, user_id=user.id)["can_resume"]:
        raise HTTPException(409, "Проверку нельзя продолжить; при необходимости запустите новую")
    for previous in db.scalars(select(ContractRiskReview).where(ContractRiskReview.contract_id == cid,
                                                                 ContractRiskReview.status == "running")).all():
        if _risk_out(previous)["status"] == "running":
            raise HTTPException(409, "Анализ уже выполняется")
        if previous.id != row.id:
            previous.status = "interrupted"
    source = row.source
    if any(source.get(k, "") != getattr(body, k) for k in ("provider", "model", "ocr_provider", "ocr_model")):
        raise HTTPException(409, "Маршруты ИИ изменились. Создайте новое заключение")
    if (source.get("limits") or {}) != risk.limits_for(db):
        raise HTTPException(409, "Лимиты изменились. Запустите новую проверку документов")
    try:
        llm = risk.provider(db, user.id)
        if (llm.name, llm.model) != (body.provider, body.model):
            raise ValueError("Маршрут изменился")
        for item in source["documents"]:
            _, path = risk.source_file(c.files or [], item["id"], _files_dir(cid), source.get("limits"))
            if risk.digest(path) != item["sha256"]:
                raise ValueError("Документ изменился")
    except (ValueError, OSError):
        raise HTTPException(409, "Исходники или маршрут изменились. Запустите новую проверку")
    except (LLMNotConfigured, LLMProviderError) as exc:
        raise HTTPException(409, risk.review_error_message(exc))
    token = str(uuid.uuid4())
    row.source = {**source, "run_token": token}
    row.status = "running"
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    background.add_task(risk.run, row.id, _files_dir(cid), token)
    return _risk_out(row, user_id=user.id)


@router.get("/legal/contracts/{cid}/risk-reviews/{rid}")
def get_risk_review(cid: str, rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _risk_contract(db, cid, user)
    return _risk_out(_risk_row(db, cid, rid), True, user.id)


@router.get("/legal/contracts/{cid}/risk-reviews/{rid}/compare")
def compare_risk_review(cid: str, rid: str, previous: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _risk_contract(db, cid, user)
    a, b = _risk_row(db, cid, previous), _risk_row(db, cid, rid)
    if a.id == b.id or a.status not in ("complete", "partial") or b.status not in ("complete", "partial"):
        raise HTTPException(422, "Выберите два завершённых заключения")
    return risk.comparison(a.result, b.result)


@router.get("/legal/contracts/{cid}/risk-reviews/{rid}/report")
def risk_report(cid: str, rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _risk_contract(db, cid, user)
    row = _risk_row(db, cid, rid)
    if row.status not in ("complete", "partial"):
        raise HTTPException(422, "Заключение не готово")
    return Response(risk.internal_report(row.source, row.result, row.status),
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": "attachment; filename=internal-risk-report.docx", "Cache-Control": "no-store"})


class RiskProtocolIn(BaseModel):
    edits: dict[str, str]
    confirmed: bool = False


@router.post("/legal/contracts/{cid}/risk-reviews/{rid}/protocol")
def risk_protocol(cid: str, rid: str, body: RiskProtocolIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _risk_contract(db, cid, user)
    row = _risk_row(db, cid, rid)
    if not body.confirmed or row.status not in ("complete", "partial") or not 1 <= len(body.edits) <= 100 or any(
        not t.strip() or len(t) > 4000 for t in body.edits.values()
    ):
        raise HTTPException(422, "Проверьте редакции и подтвердите подготовку проекта")
    try:
        data = risk.protocol(row.result, body.edits)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": "attachment; filename=protocol-draft.docx", "Cache-Control": "no-store"})


class StatusIn(BaseModel):
    status: str
    comment: str = ""


@router.post("/legal/contracts/{cid}/status")
def set_status(cid: str, body: StatusIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Передать на подпись (после согласования), отметить подписанным (дата, скан, при ЭДО — файл ЭДО), исполнен, расторгнут, аннулировать проект.
    Уже подписанный вне системы договор юрист или ЗГД регистрирует сразу, минуя маршрут."""
    c = _get(db, cid, user)
    to = body.status
    allowed = {"draft": {"active", "cancelled"}, "legal_review": {"active", "cancelled"}, "approval": {"active", "cancelled"}, "approved": {"signing", "active", "cancelled"},
               "signing": {"active", "cancelled"}, "active": {"closed", "terminated"}}
    if to not in allowed.get(c.status, set()):
        raise HTTPException(409, f"Из статуса «{svc.STATUSES.get(c.status)}» нельзя перейти в «{svc.STATUSES.get(to, to)}»")
    curator = c.curator_id == user.id or c.created_by == user.id
    signers = user.has(Role.LAWYER, Role.GD, Role.CD, Role.FD) or curator
    if to == "cancelled":
        if not (_can_edit(user, c)):
            raise HTTPException(403, "Аннулировать проект могут куратор, юрист, ФД, КД и ЗГД")
    elif to == "signing":
        if not signers:
            raise HTTPException(403, "Передают на подпись куратор, юрист, ФД, КД или ЗГД")
    elif to == "active" and c.status in ("draft", "legal_review", "approval"):
        if not _can_edit(user, c):
            raise HTTPException(403, "Зарегистрировать подписанный договор могут куратор, автор, юрист, ФД, КД или ЗГД")
    elif to == "active":
        if not signers:
            raise HTTPException(403, "Отмечают куратор, юрист, ФД, КД или ЗГД")
    elif not user.has(Role.LAWYER, Role.GD, Role.CD, Role.FD):
        raise HTTPException(403, "Отмечают юрист, ФД, КД или ЗГД")
    if to == "active":
        chk = svc.check(c)
        if chk["errors"]:
            raise HTTPException(422, {"message": "Договор заполнен не полностью", "errors": chk["errors"]})
        if not c.signed_on:
            raise HTTPException(422, {"message": "Укажите дату подписания", "errors": ["Не указана дата подписания"]})
        if not any(f.get("kind") == "signed_scan" for f in (c.files or [])):
            raise HTTPException(422, {"message": "Загрузите подписанный скан", "errors": ["Нет подписанного скана — он обязателен и при подписании в ЭДО"]})
        # D-331: ранее подписанный договор регистрируется без файла ЭДО (решение владельца 17.12); после согласования — с ним
        if c.sign_method == "edo" and c.status in ("approved", "signing") and not any(f.get("kind") == "edo" for f in (c.files or [])):
            raise HTTPException(422, {"message": "Загрузите файл ЭДО", "errors": ["Подписание в ЭДО: загрузите подписанный файл с ЭП или квитанции оператора"]})
    if to in ("terminated", "cancelled") and len(body.comment.strip()) < 3:
        raise HTTPException(422, "Укажите причину")
    before = c.status
    c.status = to
    note = ""
    registered = to == "active" and before in ("draft", "legal_review", "approval")
    if registered:   # подписан вне системы: без маршрута; подтверждает ЗГД, ФД или КД (сами они — сразу)
        if user.has(*CONFIRM_ROLES):
            c.confirmed_by, c.confirmed_at = user.id, datetime.now(timezone.utc)
            note = " (зарегистрирован подписанный, без маршрута согласования)"
        else:
            c.unconfirmed, c.unconfirmed_since = True, svc.msk_today()
            note = " (зарегистрирован подписанный, без маршрута согласования; ждёт подтверждения ЗГД, ФД или КД)"
    if to == "active" and not c.unconfirmed:   # ждёт подтверждения: в сделку и основной договор — после подтверждения
        note += _apply_signed(db, c, user.id)
    if to == "active":
        svc.notify_users(db, c, [c.curator_id or ""] if c.curator_id != user.id else [], f"Договор {c.number} ({svc.cp_display(db, c)}) подписан и действует")
    if to == "signing":
        svc.notify_users(db, c, [c.curator_id or ""] if c.curator_id != user.id else [], f"Договор {c.number} передан на подпись")
    svc.hist(c, user.id, "status", f"{svc.STATUSES.get(before)} → {svc.STATUSES.get(to)}" + note + (f": {body.comment.strip()}" if body.comment.strip() else ""))
    audit(db, user.id, c.deal_id, "contract", c.id, "status", {"status": before}, {"status": to, "comment": body.comment})
    if registered and c.unconfirmed:
        from ..services.finance import contract_refs as crf
        crf.notify_registered_signed(db, c, user.id)
    _finance_sync(db, c, user.id)
    db.commit()
    return _out(db, user, c)


def _apply_signed(db: Session, c: Contract, user_id: str) -> str:
    """Подписанный договор: дата и номер — в сделку; доп. соглашение — изменения в основной договор."""
    svc.apply_signed_to_deal(db, c, user_id=user_id)
    changed = svc.apply_amendment(db, c, user_id)
    return " · изменения внесены в основной договор: " + ", ".join(changed) if changed else ""


class CommentIn(BaseModel):
    comment: str = ""


class VisaIn(BaseModel):
    decision: str = "approve"     # approve | reject
    comment: str = ""


@router.post("/legal/contracts/{cid}/submit")
def submit(cid: str, body: Optional[CommentIn] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Отправить проект на согласование: юрист → затем параллельно ФД, КД (закупки под заказы клиентов), ЗГД (дороже порога)."""
    c = _get(db, cid, user)
    if c.status != "draft":
        raise HTTPException(409, "На согласование отправляется проект")
    if not _can_edit(user, c):
        raise HTTPException(403, "Отправляет куратор договора, юрист, ФД, КД или ЗГД")
    chk = svc.check(c)
    if chk["errors"]:
        raise HTTPException(422, {"message": "Договор заполнен не полностью", "errors": chk["errors"]})
    svc.start_route(db, c, user.id)
    comment = (body.comment.strip() if body else "")
    svc.hist(c, user.id, "submitted", "на согласование: " + " → ".join(x["title"] for x in c.approval["steps"]) + (f" · {comment}" if comment else ""))
    svc.notify_pending(db, c)
    audit(db, user.id, c.deal_id, "contract", c.id, "submit", after={"route": [x["code"] for x in c.approval["steps"]]})
    db.commit()
    return _out(db, user, c)


@router.post("/legal/contracts/{cid}/visa")
def visa(cid: str, body: VisaIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = _get(db, cid, user)
    mine = svc.user_steps(c, set(user.roles))
    if not mine:
        wait = ", ".join(x["title"] for x in svc.pending_steps(c))
        raise HTTPException(403, f"Сейчас визу ставит: {wait}" if wait else "Договор не на согласовании")
    if body.decision not in ("approve", "reject"):
        raise HTTPException(422, "Решение: approve | reject")
    if body.decision == "reject" and len(body.comment.strip()) < 3:
        raise HTTPException(422, "Укажите, что исправить")
    now = datetime.now(timezone.utc).isoformat()
    codes = {x["code"] for x in mine}
    a = dict(c.approval)
    a["steps"] = [{**x, "decision": body.decision, "by": user.id, "at": now, "comment": body.comment.strip()} if x["code"] in codes else x for x in a["steps"]]
    c.approval = a
    titles = ", ".join(svc.STEP_TITLES[x] for x in codes)
    if body.decision == "reject":
        c.status = "draft"
        svc.hist(c, user.id, "visa", f"{titles}: на доработку — {body.comment.strip()}")
        svc.notify_users(db, c, [c.curator_id or "", a.get("submitted_by") or ""], f"Договор {c.number} возвращён на доработку ({titles}): {body.comment.strip()}")
    else:
        svc.hist(c, user.id, "visa", f"{titles}: согласовано" + (f" — {body.comment.strip()}" if body.comment.strip() else ""))
        if not svc.pending_steps(c):
            c.status = "approved"
            svc.notify_users(db, c, [c.curator_id or "", a.get("submitted_by") or ""], f"Договор {c.number} ({svc.cp_display(db, c)}) согласован — можно передавать на подпись")
        elif c.status == "legal_review" and "lawyer" in codes:
            c.status = "approval"
            svc.notify_pending(db, c)
    audit(db, user.id, c.deal_id, "contract", c.id, "visa", after={"steps": sorted(codes), "decision": body.decision, "comment": body.comment})
    db.commit()
    return _out(db, user, c)


@router.post("/legal/contracts/{cid}/recall")
def recall(cid: str, body: Optional[CommentIn] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Вернуть с согласования / подписания в проект (куратор, юрист, ЗГД) — например, чтобы поправить условия самому."""
    c = _get(db, cid, user)
    if c.status not in svc.IN_ROUTE:
        raise HTTPException(409, "Договор не на согласовании")
    if not (_can_edit(user, c)):
        raise HTTPException(403)
    before = c.status
    c.status = "draft"
    comment = (body.comment.strip() if body else "")
    svc.hist(c, user.id, "recalled", f"{svc.STATUSES.get(before)} → проект" + (f": {comment}" if comment else ""))
    db.commit()
    return _out(db, user, c)


class FactIn(BaseModel):
    kind: str                         # pay | perf | pen
    key: str                          # pay: № платежа; perf: № срока; pen: ключ неустойки
    paid_on: Optional[date] = None
    done_on: Optional[date] = None
    amount: Optional[float] = None
    status: Optional[str] = None      # pen: claimed | recognized | paid | waived
    on: Optional[date] = None
    due_on: Optional[date] = None     # pen: ожидаемая дата оплаты неустойки
    comment: str = ""
    clear: bool = False


@router.get("/legal/contracts/{cid}/obligations")
def contract_obligations(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return svc.obligations(db, _get(db, cid, user))


@router.post("/legal/contracts/{cid}/facts")
def contract_fact(cid: str, body: FactIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Исполнение договора: оплата платежа (ФД, юрист, ЗГД, куратор), исполнение срока (куратор, юрист, КД, ФД, ЗГД),
    решение по неустойке — предъявлена, признана, оплачена, не взыскиваем (юрист, ФД, ЗГД; «не взыскиваем» — с причиной)."""
    c = _get(db, cid, user)
    if c.status not in svc.LOCKED:
        raise HTTPException(409, "Исполнение отмечается по подписанному договору")
    curator = c.curator_id == user.id or c.created_by == user.id
    if body.kind == "pay":
        if not (user.has(Role.FD, Role.LAWYER, Role.GD) or curator):
            raise HTTPException(403, "Оплату отмечают ФД, юрист, ЗГД или куратор")
        if not body.clear and not body.paid_on:
            raise HTTPException(422, "Укажите дату оплаты")
        data, txt = {"paid_on": body.paid_on.isoformat() if body.paid_on else None, "amount": body.amount, "comment": body.comment.strip(), "by": user.id, "clear": body.clear}, "оплата"
    elif body.kind == "perf":
        if not (user.has(Role.FD, Role.LAWYER, Role.GD, Role.CD) or curator):
            raise HTTPException(403, "Исполнение отмечают куратор, юрист, КД, ФД или ЗГД")
        if not body.clear and not body.done_on:
            raise HTTPException(422, "Укажите дату исполнения")
        data, txt = {"done_on": body.done_on.isoformat() if body.done_on else None, "comment": body.comment.strip(), "by": user.id, "clear": body.clear}, "исполнение"
    elif body.kind == "pen":
        if not user.has(Role.FD, Role.LAWYER, Role.GD):
            raise HTTPException(403, "Решение по неустойке принимают юрист, ФД или ЗГД")
        if not body.clear and body.status not in svc.PEN_MANUAL:
            raise HTTPException(422, "Статус неустойки: " + ", ".join(svc.PEN_MANUAL))
        if body.status == "waived" and len(body.comment.strip()) < 3:
            raise HTTPException(422, "Укажите, почему неустойку не взыскиваем")
        if body.amount is not None and body.amount < 0:
            raise HTTPException(422, "Сумма не может быть отрицательной")
        data = {"status": body.status, "amount": body.amount, "on": (body.on or msk_today()).isoformat(), "due_on": body.due_on.isoformat() if body.due_on else None,
                "comment": body.comment.strip(), "by": user.id, "clear": body.clear}
        txt = "неустойка: " + (svc.PEN_STATUS.get(body.status or "", "") if not body.clear else "решение снято")
    else:
        raise HTTPException(422, "kind: pay | perf | pen")
    svc.set_fact(c, body.kind, body.key, data)
    svc.hist(c, user.id, "fact", f"{txt} · {body.key}" + (" — снято" if body.clear else "") + (f" · {body.comment.strip()}" if body.comment.strip() else ""))
    audit(db, user.id, c.deal_id, "contract", c.id, "fact", after=body.model_dump(mode="json"))
    fin = None
    if body.kind == "pay":   # «Финансы»: старая отметка оплаты — запись «требует сверки», не банковский факт (D-117)
        from ..services.finance import legacy
        fin = legacy.from_contract_pay(db, user.id, c, body.key, data)
    if body.kind == "pen":   # «Финансы»: предъявленная/признанная неустойка — строка реестра (D-132)
        db.flush()
        _finance_sync(db, c, user.id)
    db.commit()
    out = _out(db, user, c)
    if fin and fin.get("status") != "none":
        from ..services.finance.access import can_read
        out["finance"] = {"status": fin["status"], "warning": fin.get("warning", ""),
                          "url": f"/finance?tab=liquidity&tx={fin['transaction_id']}" if can_read(user) and fin.get("transaction_id") else None}
    return out


@router.get("/legal/contracts/{cid}/packages")
def contract_packages(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Юридические пакеты договора (вместо отдельного реестра пакетов): версии, документы, статусы, подписанные сканы."""
    from ..services import legal_packages as lp
    c = _get(db, cid, user)
    names = lp.user_names(db)
    d = db.get(Deal, c.deal_id) if c.deal_id else None
    is_mgr = bool(d and user.acts_as_manager(d))
    def can(to: str) -> bool:
        allowed = lp.TRANSITION_ROLES.get(to, set())
        return any(user.has(Role(r)) for r in allowed if r != "manager") or ("manager" in allowed and is_mgr)
    items = []
    for p in svc.contract_packages(db, c):
        x = lp.package_payload(p, names)
        x["actions"] = [{"to": t, "title": lp.STATUS_TITLES.get(t, t)} for t in x["next_statuses"] if can(t)]
        x["can_scan"] = p.status in ("approved", "signed") and (user.has(Role.LAWYER, Role.CD, Role.GD) or is_mgr)
        x["linked"] = p.id == c.package_id
        items.append(x)
    return {"items": items, "deal_id": c.deal_id}


@router.get("/legal/contracts-inbox")
def inbox(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Мои договоры к действию: визы, на подпись, без скана, истекающие (для рабочего места)."""
    return svc.inbox(db, user)


def save_file(db: Session, c: Contract, user_id: str, filename: Optional[str], content: bytes, kind: str, note: str = "") -> dict:
    """Файл договора: проверка вида и расширения, запись, версия, история и журнал (без commit)."""
    if kind not in svc.FILE_KINDS:
        raise HTTPException(422, "Вид файла: " + ", ".join(svc.FILE_KINDS))
    name = safe_filename(filename, "file")
    if os.path.splitext(name)[1].lower() not in (".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".docx", ".doc", ".xlsx", ".zip", ".sig", ".xml", ".p7s"):
        raise HTTPException(422, "Файл: PDF, JPG, PNG, TIFF, DOCX, XLSX, ZIP или файлы ЭДО (SIG, XML, P7S)")
    fid = uuid.uuid4().hex
    dst = os.path.join(_files_dir(c.id), f"{fid}{os.path.splitext(name)[1].lower()}")
    with open(dst, "wb") as f:
        f.write(content)
    version = sum(1 for x in (c.files or []) if x.get("kind") == kind) + 1
    rec = {"id": fid, "kind": kind, "name": name, "size": os.path.getsize(dst), "version": version, "uploaded_by": user_id,
           "uploaded_at": datetime.now(timezone.utc).isoformat(), "note": note.strip()}
    c.files = list(c.files or []) + [rec]
    svc.hist(c, user_id, "file", f"{svc.FILE_KINDS[kind]} v{version}: {name}")
    audit(db, user_id, c.deal_id, "contract", c.id, "file", after={"kind": kind, "file": name})
    return rec


@router.post("/legal/contracts/{cid}/files", status_code=201)
async def upload_file(cid: str, file: UploadFile = File(...), kind: str = Form("draft"), note: str = Form(""), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = _get(db, cid, user)
    if not (_can_edit(user, c) or c.curator_id == user.id or user.has(Role.LAWYER, Role.GD)):
        raise HTTPException(403, "Загружают куратор, юрист, ФД, КД и ЗГД")
    if file.size is not None and file.size > risk.UPLOAD_MAX_BYTES:
        raise HTTPException(413, "Максимальный размер файла договора — 100 МБ")
    content = await file.read(risk.UPLOAD_MAX_BYTES + 1)
    if len(content) > risk.UPLOAD_MAX_BYTES:
        raise HTTPException(413, "Максимальный размер файла договора — 100 МБ")
    save_file(db, c, user.id, file.filename, content, kind, note)
    db.commit()
    return _out(db, user, c)


# ------------------------------------------------------------------ D-263: договор из банковской выписки — подтверждение реквизитов

def _can_confirm(user: CurrentUser, c: Contract) -> bool:
    """Из выписки — юрист, ЗГД или ответственный (куратор), решение владельца 04.12.
    Зарегистрированный подписанный вне системы — только ЗГД, ФД или КД, решение владельца 17.12."""
    if not c.unconfirmed:
        return False
    if c.source != "bank_statement":
        return user.has(*CONFIRM_ROLES)
    return user.has(Role.LAWYER, Role.GD) or c.curator_id == user.id or c.curator_id in getattr(user, "acting_for", set())


class ServiceTermsIn(BaseModel):
    rates: list[dict] = []
    sla: list[dict] = []


@router.put("/legal/contracts/{cid}/service-terms")
def set_service_terms(cid: str, body: ServiceTermsIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-271: сервисные условия договора — ставки нормо-часа и категории срока реакции. Переносятся из текста договора,
    поэтому вносятся и в действующий договор: юрист, ЗГД, КД или тот, кто может править договор (права на реестр не расширяются)."""
    from ..services import service_contracts as scs
    c = _get(db, cid, user)
    if not (user.has(Role.LAWYER, Role.GD, Role.CD) or _can_edit(user, c)):
        raise HTTPException(403, "Сервисные условия вносят юрист, ЗГД или КД")
    if c.direction == "expense":
        raise HTTPException(422, "Сервисные условия — у договора с клиентом (доходного)")
    try:
        terms = scs.clean_terms(body.model_dump(), c.currency)
    except scs.ServiceContractError as e:
        raise HTTPException(422, str(e))
    before = c.service_terms or {}
    c.service_terms = terms
    svc.hist(c, user.id, "service_terms", f"Сервисные условия: ставок {len(terms['rates'])}, категорий срока реакции {len(terms['sla'])}")
    audit(db, user.id, c.deal_id, "contract", c.id, "service_terms", before=before, after=terms)
    db.commit()
    return svc.payload(db, c)


@router.post("/legal/contracts/{cid}/confirm")
def confirm_statement_contract(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.finance import contract_refs as crf
    c = _get(db, cid, user)
    if not c.unconfirmed:
        raise HTTPException(409, "Договор уже подтверждён")
    if not _can_confirm(user, c):
        raise HTTPException(403, "Подтверждают юрист, ЗГД или ответственный за договор" if c.source == "bank_statement" else "Регистрацию подписанного договора подтверждают ЗГД, ФД или КД")
    miss = crf.missing_for_confirm(c)
    if miss:
        raise HTTPException(422, "Для подтверждения не хватает: " + ", ".join(miss))
    crf.confirm(db, c, user.id)
    if not crf.from_statement(c):   # зарегистрированный подписанный: теперь — в сделку и основной договор
        note = _apply_signed(db, c, user.id)
        if note:
            svc.hist(c, user.id, "status", note.lstrip(" ·"))
    audit(db, user.id, c.deal_id, "contract", c.id, "confirm_statement" if crf.from_statement(c) else "confirm_registered", after={"number": c.number, "cp_number": c.cp_number})
    _finance_sync(db, c, user.id)   # теперь график платежей (если заполнен) попадает в «Финансы»
    db.commit()
    return _out(db, user, c)


@router.get("/legal/contracts/{cid}/files/{fid}")
def download_file(cid: str, fid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = _get(db, cid, user)
    f = next((x for x in (c.files or []) if x["id"] == fid), None)
    if f is None:
        raise HTTPException(404, "Файл не найден")
    d = _files_dir(c.id)
    path = next((os.path.join(d, x) for x in os.listdir(d) if x.startswith(fid)), None)
    if not path:
        raise HTTPException(404, "Файл не найден на сервере")
    return file_response(path, f["name"], inline=True)


@router.delete("/legal/contracts/{cid}/files/{fid}")
def delete_file(cid: str, fid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    c = _get(db, cid, user)
    f = next((x for x in (c.files or []) if x["id"] == fid), None)
    if f is None:
        raise HTTPException(404)
    if f["kind"] in ("signed_scan", "edo") and c.status in svc.LOCKED:
        raise HTTPException(409, "Подписанный экземпляр не удаляется — загрузите новую версию с причиной")
    if not _can_edit(user, c):
        raise HTTPException(403)
    c.files = [x for x in c.files if x["id"] != fid]
    d = _files_dir(c.id)
    for x in os.listdir(d):
        if x.startswith(fid):
            os.remove(os.path.join(d, x))
    svc.hist(c, user.id, "file_removed", f["name"])
    db.commit()
    return _out(db, user, c)


@router.post("/legal/contracts/{cid}/check")
def check_contract(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return svc.check(_get(db, cid, user))

