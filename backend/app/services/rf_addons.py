"""Этап 3: доукомплектование в РФ по группам машин принятого КП.

Опция РФ (LocalOption) привязывается к группе машин своей строки принятого КП (этап 2), к договору с поставщиком
(расходный договор юридического блока по этой сделке), получает ставку НДС, плановую и фактическую дату поставки
и приёмки на объекте. Правило по умолчанию: комплект поставлен и принят на объекте не позже плановой поставки
своей группы машин. Позже — только по согласованному условию: основание вносит КД или ЗГД, оно пишется в журнал.
Модуль ничего не меняет в договоре с клиентом, КП, скидках и платежах.
"""
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from ..core.roles import Role
from ..models import Contract, LocalOption
from .accepted_kp import active

VAT_RATES = (0.0, 5.0, 7.0, 10.0, 20.0, 22.0)   # 0 — без НДС / 0 %; 5 и 7 — УСН с НДС


class AddonIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    group_label: Optional[str] = Field(default=None, max_length=100)
    contract_id: Optional[str] = Field(default=None, max_length=36)
    vat_rate: Optional[float] = None
    site_planned_on: Optional[date] = None
    site_accepted_on: Optional[date] = None
    clear: list[str] = Field(default_factory=list, max_length=5)   # поля, которые нужно очистить


class ExceptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    basis: str = Field(min_length=5, max_length=500)


CLEARABLE = {"group_label", "contract_id", "vat_rate", "site_planned_on", "site_accepted_on"}


def editor(user, deal) -> bool:
    return user.can("local_options", 2) or user.has(Role.CD, Role.GD)


def lines_by_position(deal) -> dict[str, dict]:
    """Строка принятого КП для каждой позиции: порядок строк — как при выпуске КП (позиции варианта по порядку ввода)."""
    a = active(deal)
    if not a:
        return {}
    items = (a.get("offer") or {}).get("items") or []
    variant = next((v for v in deal.variants if v.id == a.get("variant_id")), None)
    if variant is None:
        return {}
    positions = [p for p in deal.positions if not variant.position_ids or p.id in variant.position_ids]
    if len(positions) != len(items):
        return {}
    out = {}
    for p, it in zip(positions, items):
        if int(it.get("qty") or 0) != int(p.qty or 1):
            return {}       # состав позиций изменился после принятия КП — сопоставление ненадёжно
        out[p.id] = {"n": it["n"], "designation": it.get("designation", "")}
    return out


def _groups(deal) -> list[dict]:
    a = active(deal)
    plan = deal.machine_group_plan or {}
    if not a or not plan.get("groups"):
        return []
    from .machine_groups import snapshot_key
    return plan["groups"] if plan.get("snapshot") == snapshot_key(a) else []


def deal_contracts(db, deal) -> list[Contract]:
    rows = db.scalars(select(Contract).where(Contract.direction == "expense", Contract.doc_type == "contract")).all()
    return [c for c in rows if c.deal_id == deal.id or deal.id in (c.deal_ids or [])]


def _contract_brief(c: Contract) -> dict:
    return {"id": c.id, "number": c.number or c.cp_number or "без номера", "cp_name": c.cp_name, "status": c.status,
            "vat_mode": c.vat_mode, "vat_rate": c.vat_rate, "signed_on": c.signed_on}


def row(o: LocalOption, line: Optional[dict], groups: list[dict], contracts: dict[str, Contract]) -> dict:
    own = [g for g in groups if line and g["line"] == line["n"]]
    group = next((g for g in own if g["label"] == o.group_label), None)
    if group is None and len(own) == 1 and not o.group_label:
        group = own[0]                      # одна группа у строки — привязка очевидна
    deadline = date.fromisoformat(group["planned_delivery"]) if group and group.get("planned_delivery") else None
    contract = contracts.get(o.contract_id) if o.contract_id else None
    vat = o.vat_rate if o.vat_rate is not None else (contract.vat_rate if contract and contract.vat_mode != "none" else (0.0 if contract and contract.vat_mode == "none" else None))
    issues = []
    if line is None:
        issues.append("Позиция не найдена в принятом КП")
    elif not own:
        issues.append("План групп машин не сохранён")
    elif group is None:
        issues.append("Выберите группу машин")
    elif deadline is None:
        issues.append("У группы нет плановой даты поставки")
    if not o.contract_id:
        issues.append("Нет договора с поставщиком")
    elif contract is None:
        issues.append("Договор поставщика не найден в этой сделке")
    if vat is None:
        issues.append("Не указана ставка НДС")
    if not o.site_planned_on and not o.site_accepted_on:
        issues.append("Нет плановой даты поставки на объект")
    check_on = o.site_accepted_on or o.site_planned_on
    late_days = (check_on - deadline).days if deadline and check_on and check_on > deadline else 0
    exc = o.late_exception or {}
    if late_days and not exc.get("basis"):
        issues.append(f"Позже поставки группы на {late_days} дн. — нужен перенос или согласованное условие")
    state = "late" if late_days and not exc.get("basis") else ("exception" if late_days else ("ok" if not issues else "incomplete"))
    return {"id": o.id, "position_id": o.position_id, "name": o.name, "qty": o.qty, "per_unit": o.per_unit, "supplier": o.supplier,
            "status": o.status, "line": line["n"] if line else None, "designation": line["designation"] if line else "",
            "groups": [g["label"] for g in own], "group_label": group["label"] if group else (o.group_label or ""),
            "deadline": deadline, "contract": _contract_brief(contract) if contract else None, "contract_id": o.contract_id,
            "vat_rate": vat, "vat_from_contract": o.vat_rate is None and vat is not None,
            "site_planned_on": o.site_planned_on, "site_accepted_on": o.site_accepted_on, "late_days": late_days,
            "exception": exc or None, "state": state, "issues": issues}


def view(db, deal, user) -> Optional[dict]:
    if not active(deal):
        return None
    opts = db.scalars(select(LocalOption).where(LocalOption.deal_id == deal.id).order_by(LocalOption.created_at)).all()
    lines, groups = lines_by_position(deal), _groups(deal)
    contracts = {c.id: c for c in deal_contracts(db, deal)}
    rows = [row(o, lines.get(o.position_id), groups, contracts) for o in opts]
    return {"rows": rows, "editable": editor(user, deal), "can_except": user.has(Role.CD, Role.GD),
            "contracts": [_contract_brief(c) for c in contracts.values()], "vat_rates": list(VAT_RATES),
            "summary": {"total": len(rows), "ok": sum(r["state"] in ("ok", "exception") for r in rows),
                        "late": sum(r["state"] == "late" for r in rows)}}


def get_option(db, deal, opt_id) -> LocalOption:
    o = db.get(LocalOption, opt_id)
    if o is None or o.deal_id != deal.id:
        raise HTTPException(404, "Опция РФ не найдена в этой сделке")
    return o


def update(db, deal, o: LocalOption, body: AddonIn) -> dict:
    if not active(deal):
        raise HTTPException(409, "Доукомплектование привязывается к группам после принятия КП")
    changes = body.model_dump(exclude_unset=True, exclude={"clear"})
    bad = set(body.clear) - CLEARABLE
    if bad:
        raise HTTPException(422, "Очистить можно только группу, договор, НДС и даты")
    if "group_label" in changes:
        line = lines_by_position(deal).get(o.position_id)
        labels = [g["label"] for g in _groups(deal) if line and g["line"] == line["n"]]
        if changes["group_label"] not in labels:
            raise HTTPException(422, "Такой группы машин нет у строки КП этой позиции")
    if changes.get("contract_id") and changes["contract_id"] not in {c.id for c in deal_contracts(db, deal)}:
        raise HTTPException(422, "Выберите расходный договор поставщика по этой сделке")
    if "vat_rate" in changes and changes["vat_rate"] is not None and float(changes["vat_rate"]) not in VAT_RATES:
        raise HTTPException(422, "Ставка НДС: 0, 5, 7, 10, 20 или 22 %")
    before = {k: getattr(o, k) for k in CLEARABLE}
    for k, v in changes.items():
        if v is not None:
            setattr(o, k, v)
    for k in body.clear:
        setattr(o, k, "" if k == "group_label" else None)
    after = {k: getattr(o, k) for k in CLEARABLE}
    return {"before": before, "after": after}


def set_exception(o: LocalOption, user, basis: str) -> dict:
    if not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Согласованное условие по сроку вносит КД или ЗГД")
    o.late_exception = {"basis": basis, "by": user.id, "by_name": getattr(user, "display_name", ""),
                        "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    return o.late_exception
