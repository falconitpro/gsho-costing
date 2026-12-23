"""Стадия контракта и исполнения (задача 2): реквизиты контракта, этапы, фактические даты и платежи, закрытие."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from math import isfinite
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import Role
from ..core.workflow import DealState, DealStatus, close_execution, contract_terms_changed, role_title, start_execution
from ..db import get_db
from ..models import Approval, Client, Deal, ExecutionStage, Task
from ..services import execution_service as ex
from ..services.deal_service import apply_transition, audit, complete_tasks, create_version, sla
from .common import deal_payload, get_deal_or_404, lock_active_deal
from ..core.clock import today as msk_today
from ..services import machine_groups, rf_addons

router = APIRouter(prefix="/api/deals/{deal_id}/execution", tags=["execution"])


@router.put("/machine-groups")
def save_machine_groups(deal_id: str, body: machine_groups.PlanIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = lock_active_deal(db, deal_id, user)
    if not machine_groups.editor(user, deal):
        raise HTTPException(403, "Группы распределяют менеджер сделки, КД или ЗГД")
    db.refresh(deal, with_for_update=True)
    before = deal.machine_group_plan
    deal.machine_group_plan = machine_groups.update(deal, body)
    audit(db, user.id, deal.id, "deal", deal.id, "machine_group_plan", before, deal.machine_group_plan, body.reason.strip())
    db.commit()
    return machine_groups.view(deal, user)


@router.get("/rf-addons")
def get_rf_addons(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Этап 3: доукомплектование в РФ по группам машин принятого КП — договор поставщика, НДС, даты на объекте, проверка срока."""
    deal = get_deal_or_404(db, deal_id, user)
    return rf_addons.view(db, deal, user)


@router.patch("/rf-addons/{opt_id}")
def patch_rf_addon(deal_id: str, opt_id: str, body: rf_addons.AddonIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = lock_active_deal(db, deal_id, user)
    if not rf_addons.editor(user, deal):
        raise HTTPException(403, "Доукомплектование ведут менеджер, закупки, КД или ЗГД")
    o = rf_addons.get_option(db, deal, opt_id)
    diff = rf_addons.update(db, deal, o, body)
    audit(db, user.id, deal.id, "local_option", o.id, "rf_addon", diff["before"], diff["after"])
    if deal.approved_version_id and diff["before"].get("contract_id") != diff["after"].get("contract_id"):   # D-314: договор опции замещает её прогноз в календаре
        from ..services.finance.sources import sync_calculation
        sync_calculation(db, deal, user.id)
    db.commit()
    return rf_addons.view(db, deal, user)


@router.post("/rf-addons/{opt_id}/exception")
def except_rf_addon(deal_id: str, opt_id: str, body: rf_addons.ExceptionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Поставка комплекта позже машин — только по согласованному условию; основание вносит КД или ЗГД."""
    deal = lock_active_deal(db, deal_id, user)
    o = rf_addons.get_option(db, deal, opt_id)
    before = dict(o.late_exception or {})
    after = rf_addons.set_exception(o, user, body.basis)
    audit(db, user.id, deal.id, "local_option", o.id, "rf_addon_exception", before, after, body.basis)
    db.commit()
    return rf_addons.view(db, deal, user)


@router.delete("/rf-addons/{opt_id}/exception")
def drop_rf_addon_exception(deal_id: str, opt_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = lock_active_deal(db, deal_id, user)
    if not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Согласованное условие снимает КД или ЗГД")
    o = rf_addons.get_option(db, deal, opt_id)
    before = dict(o.late_exception or {})
    o.late_exception = {}
    audit(db, user.id, deal.id, "local_option", o.id, "rf_addon_exception_drop", before, {})
    db.commit()
    return rf_addons.view(db, deal, user)


class ContractIn(BaseModel):
    contract_number: Optional[str] = None
    contract_signed_at: Optional[date] = None
    factory_contract_signed_at: Optional[date] = None
    factory_contract_number: Optional[str] = None
    won_variant_id: Optional[str] = None
    client_requisites_id: Optional[str] = None      # набор реквизитов клиента из карточки клиента (или "card" — из ЕГРЮЛ)


def _single_factory_signing(deal: Deal) -> None:
    positions = ex.supply_positions(deal)
    if len({p.factory_id for p in positions if p.factory_id}) > 1 or len({(p.currency or "CNY").upper() for p in positions}) > 1:
        raise HTTPException(409, "Несколько заводов или валют в поставке: оформите отдельные договоры в юридическом реестре; общий реквизит не создаёт их автоматически")


def _stage_deal(deal: Deal) -> None:
    if deal.status not in (DealStatus.CONTRACT, DealStatus.EXECUTION, DealStatus.CLOSED):
        raise HTTPException(409, "Сделка не на стадии контракта или исполнения")


@router.get("/stages")
def stages(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if deal.status not in (DealStatus.CONTRACT, DealStatus.EXECUTION, DealStatus.CLOSED):
        return {"stages": [], "status": deal.status.value}
    if not deal.archived_at and deal.status != DealStatus.CLOSED and (not db.scalar(select(ExecutionStage.id).where(ExecutionStage.deal_id == deal.id)) or db.scalar(
            select(ExecutionStage.id).where(ExecutionStage.deal_id == deal.id, ExecutionStage.code.in_(ex.CLIENT_PAY),
                                            ExecutionStage.amount_rub_net.is_(None), ExecutionStage.actual_amount.is_(None)))):
        ex.rebuild_stages(db, deal)     # D-120: платежи клиента до перехода на «с НДС в валюте договора» — пересчитать один раз
        db.commit()
    rows = ex.stage_rows(db, deal)
    for r in rows:
        st = db.get(ExecutionStage, r["id"])
        r["can_set"] = st is not None and not deal.archived_at and deal.status != DealStatus.CLOSED and ex.stage_in_scope(deal, st) and ex.can_set(user, st)
        r["in_supply"] = st is not None and ex.stage_in_scope(deal, st)
        r["can_mark_actual"] = r["can_set"] and st.code not in ("contract_signed", "factory_contract", "closing", "factory_acceptance", "factory_preacceptance")
        if not user.can("cost"):
            r.pop("amount", None); r.pop("actual_amount", None); r.pop("amount_rub_net", None)
    from ..services.finance import legacy
    from ..services.finance.access import can_read as fin_read
    fin_ok = fin_read(user)
    marks = legacy.stage_status(db, [r["id"] for r in rows]) if fin_ok else {}
    for r in rows:
        if r["id"] in marks:
            r["finance"] = marks[r["id"]]
    related = []
    if deal.request_group_id:
        from .common import can_see_deal
        for d in db.scalars(select(Deal).where(Deal.request_group_id == deal.request_group_id, Deal.id != deal.id)).all():
            if not can_see_deal(user, d):
                continue
            related.append({"id": d.id, "number": d.number, "status": d.status.value})
    from .references import client_requisites_options
    client = db.get(Client, deal.client_id)
    options = client_requisites_options(client) if client else []
    return {"stages": rows, "machine_groups": machine_groups.view(deal, user), "rf_addons": rf_addons.view(db, deal, user), "status": deal.status.value, "contract_number": deal.contract_number, "contract_signed_at": deal.contract_signed_at,
            "finance_url": f"/finance?tab=calendar&deal_id={deal.id}" if fin_ok else None,
            "factory_contract_signed_at": deal.factory_contract_signed_at, "factory_contract_number": deal.factory_contract_number, "won_variant_id": deal.won_variant_id, "related": related,
            "contract_steps": ex.contract_steps(db, deal), "status_detail": ex.status_detail(deal),
            "client_requisites_id": deal.client_requisites_id, "client_requisites": deal.client_requisites or {},
            "client_locked": ex.client_signed(deal), "factory_locked": ex.factory_signed(deal), "can_amend": user.has(Role.GD, Role.CD),
            "contract_history": _history(db, deal),
            "client_requisites_options": [{"id": o["id"], "title": o["title"], "is_default": o.get("is_default", False), "legal_name": o.get("legal_name", ""), "inn": o.get("inn", ""), "kpp": o.get("kpp", "")} for o in options]}


@router.patch("/contract")
def contract(deal_id: str, body: ContractIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Менеджер вносит номер контракта и даты подписания (с клиентом и с заводом); при альтернативах — выбранное предложение."""
    deal = lock_active_deal(db, deal_id, user)
    _stage_deal(deal)
    if not (user.has(Role.GD) or (user.acts_as_manager(deal)) or user.has(Role.CD)):
        raise HTTPException(403, "Реквизиты контракта вносит менеджер сделки")
    if deal.status == DealStatus.CLOSED:
        raise HTTPException(409, "Закрытая сделка: реквизиты подписанного договора исправляются отдельно с причиной")
    before = {k: getattr(deal, k) for k in ContractIn.model_fields}
    changes = body.model_dump(exclude_none=True)
    was_client_signed = ex.client_signed(deal)
    was_factory_signed = ex.factory_signed(deal)
    requested_variant = changes.get("won_variant_id")
    if requested_variant and requested_variant != deal.won_variant_id:
        if deal.won_variant_id or deal.accepted_kp or was_client_signed or was_factory_signed or deal.execution_started:
            raise HTTPException(409, "Выигранное предложение уже зафиксировано. Измените условия с повторным согласованием")
        v = next((v for v in deal.variants if v.id == requested_variant and v.in_kp), None)
        if not v:
            raise HTTPException(422, "Предложение не найдено в КП сделки")
        if deal.approved_version_id:
            from ..models import DealVersion
            version = db.get(DealVersion, deal.approved_version_id)
            if not version or version.deal_id != deal.id or v.id not in (version.calc_result or {}).get("variants", {}):
                raise HTTPException(409, "Предложение отсутствует в утверждённой версии")
    changes.pop("client_requisites_id", None)
    if was_client_signed and deal.client_requisites and body.client_requisites_id is not None and body.client_requisites_id != (deal.client_requisites_id or ""):
        raise HTTPException(409, "Реквизиты подписанного контракта зафиксированы; изменение оформляется допсоглашением")
    for number_f, date_f in ex.LOCKED_FIELDS.values():
        if date_f in changes:
            if changes[date_f] > msk_today():
                raise HTTPException(422, "Дата подписания договора не может быть в будущем")
            if not str(changes.get(number_f, getattr(deal, number_f)) or "").strip():
                raise HTTPException(422, "Для подписания укажите номер договора")
    for side, fields in ex.LOCKED_FIELDS.items():
        if (ex.client_signed(deal) if side == "client" else ex.factory_signed(deal)):
            for k in fields:
                if k in changes and (str(changes[k] or "").strip() != str(getattr(deal, k) or "").strip()):
                    raise HTTPException(409, f"Договор {'с клиентом' if side == 'client' else 'с заводом'} подписан — номер и дату меняет только ЗГД или КД "
                                             "кнопкой «Изменить подписанный договор» с указанием причины")
                changes.pop(k, None)
    for k, v in changes.items():
        setattr(deal, k, v)
    if not was_factory_signed and deal.factory_contract_signed_at:
        _single_factory_signing(deal)
    if body.client_requisites_id is not None and not (was_client_signed and deal.client_requisites):
        # снимок выбранного набора реквизитов — договор не меняется, если карточку клиента потом поправят
        from .references import client_requisites_options
        client = db.get(Client, deal.client_id)
        chosen = next((o for o in client_requisites_options(client) if o["id"] == body.client_requisites_id), None) if client and body.client_requisites_id else None
        if body.client_requisites_id and chosen is None:
            raise HTTPException(422, "Набор реквизитов клиента не найден")
        deal.client_requisites_id = body.client_requisites_id or None
        deal.client_requisites = chosen or {}
    audit(db, user.id, deal.id, "deal", deal.id, "contract", {k: str(v) for k, v in before.items()}, body.model_dump(mode="json", exclude_none=True))
    ex.rebuild_stages(db, deal)
    if (not was_client_signed and ex.client_signed(deal)) or (not was_factory_signed and ex.factory_signed(deal)):
        from ..services.legal_contracts import sync_deal_signing
        sync_deal_signing(db, deal, user.id)
    db.commit()
    db.refresh(deal)
    return deal_payload(deal, user)


def _history(db: Session, deal: Deal) -> list[dict]:
    from ..models import User
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    return [{**h, "by_name": names.get(h.get("by"), "")} for h in reversed(deal.contract_history or [])]


class AmendIn(BaseModel):
    side: str                         # client | factory
    number: str
    signed_at: date
    reason: str


@router.post("/contract-amend")
def contract_amend(deal_id: str, body: AmendIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Исправление номера или даты подписанного договора — только ЗГД или КД, с причиной; история изменений хранится в сделке."""
    from ..models import FeedEntry
    deal = lock_active_deal(db, deal_id, user)
    _stage_deal(deal)
    if not user.has(Role.GD, Role.CD):
        raise HTTPException(403, "Номер и дату подписанного договора меняет только ЗГД или КД")
    if body.side not in ex.LOCKED_FIELDS:
        raise HTTPException(422, "side: client | factory")
    if not (ex.client_signed(deal) if body.side == "client" else ex.factory_signed(deal)):
        raise HTTPException(409, "Договор ещё не подписан — номер и дату вносит менеджер в реквизитах контракта")
    number, reason = body.number.strip(), body.reason.strip()
    if not number:
        raise HTTPException(422, "Укажите номер договора")
    if body.signed_at > msk_today():
        raise HTTPException(422, "Дата подписания договора не может быть в будущем")
    if len(reason) < 3:
        raise HTTPException(422, "Укажите причину изменения")
    num_f, date_f = ex.LOCKED_FIELDS[body.side]
    old_number, old_date = getattr(deal, num_f) or "", getattr(deal, date_f)
    if old_number == number and old_date == body.signed_at:
        raise HTTPException(422, "Номер и дата не изменились")
    setattr(deal, num_f, number)
    setattr(deal, date_f, body.signed_at)
    code = "client_signed" if body.side == "client" else "factory_signed"
    steps = dict(deal.contract_steps or {})
    if code in steps:
        steps[code] = {**steps[code], "on": body.signed_at.isoformat()}
        deal.contract_steps = steps
    rec = {"side": body.side, "action": "amended", "old_number": old_number, "old_date": str(old_date or ""), "number": number,
           "date": body.signed_at.isoformat(), "reason": reason, "by": user.id, "at": datetime.now(timezone.utc).isoformat()}
    deal.contract_history = list(deal.contract_history or []) + [rec]
    who = "с клиентом" if body.side == "client" else "с заводом"
    from ..services.legal_contracts import sync_deal_signing
    sync_deal_signing(db, deal, user.id)    # D-149: новые номер и дата — и в реестре договоров
    audit(db, user.id, deal.id, "deal", deal.id, "contract_amend", {"number": old_number, "date": str(old_date or "")}, {"number": number, "date": body.signed_at.isoformat(), "reason": reason, "side": body.side})
    db.add(FeedEntry(deal_id=deal.id, kind="system", subject=f"Изменён подписанный договор {who}: № {old_number} от {old_date:%d.%m.%Y} → № {number} от {body.signed_at:%d.%m.%Y}" if old_date
                     else f"Изменён подписанный договор {who}: № {number} от {body.signed_at:%d.%m.%Y}", body=reason, user_id=user.id))
    ex.rebuild_stages(db, deal)      # от дат подписания считаются аванс, срок производства и т. д.
    db.commit()
    db.refresh(deal)
    return {"deal": deal_payload(deal, user), "contract_history": _history(db, deal)}


class ContractStepIn(BaseModel):
    code: str
    done: bool = True
    on: Optional[date] = None
    comment: str = ""
    contract_number: Optional[str] = None       # для «Контракт подписан клиентом»
    factory_contract_number: Optional[str] = None   # для «Контракт с заводом подписан»


@router.post("/contract-step")
def contract_step(deal_id: str, body: ContractStepIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Подэтап заключения контракта выполнен (или отметка снята): задача следующему ответственному, запись в ленту и журнал."""
    from datetime import timedelta
    from ..core.roles import Role as _R
    from ..core.workflow import add_business_days
    from ..models import FeedEntry
    deal = lock_active_deal(db, deal_id, user)
    if deal.status != DealStatus.CONTRACT:
        raise HTTPException(409, "Подэтапы отмечаются на стадии «Заключение контракта»")
    step = next((c for c in ex.CONTRACT_STEPS if c["code"] == body.code), None)
    if step is None:
        raise HTTPException(404, "Неизвестный подэтап")
    is_owner = user.acts_as_manager(deal) or (user.has(_R.CD) and user.manages(deal))
    allowed = user.has(_R.GD) or any(user.has(_R(r)) for r in step["roles"] if r != "manager") or ("manager" in step["roles"] and is_owner)
    if not allowed:
        raise HTTPException(403, f"Подэтап «{step['title']}» отмечают: {', '.join(role_title(r) for r in step['roles'])}")
    on = body.on or msk_today()
    if on > msk_today():
        raise HTTPException(422, "Дата подэтапа не может быть в будущем")
    steps = dict(deal.contract_steps or {})
    signed = {"client_signed": ex.client_signed(deal), "factory_signed": ex.factory_signed(deal)}
    if body.code in signed and signed[body.code]:
        if body.done:
            raise HTTPException(409, "Договор уже подписан — номер и дату меняет ЗГД или КД кнопкой «Изменить подписанный договор»")
        if not body.done and not user.has(_R.GD, _R.CD):
            raise HTTPException(403, "Снять отметку о подписании договора может только ЗГД или КД")
        if not body.done and len(body.comment.strip()) < 3:
            raise HTTPException(422, "Укажите причину снятия отметки о подписании")
    if body.done:
        if body.code == "client_signed":
            number = (body.contract_number or deal.contract_number or "").strip()
            if not number:
                raise HTTPException(422, "Укажите номер контракта")
            deal.contract_number, deal.contract_signed_at = number, on
        if body.code == "factory_signed":
            _single_factory_signing(deal)
            fnum = (body.factory_contract_number or deal.factory_contract_number or "").strip()
            if not fnum:
                raise HTTPException(422, "Укажите номер контракта с заводом")
            deal.factory_contract_number, deal.factory_contract_signed_at = fnum, on
        steps[body.code] = {"done": True, "on": on.isoformat(), "by": user.id, "comment": body.comment}
    else:
        steps.pop(body.code, None)
        if body.code in signed and signed[body.code]:
            side = "client" if body.code == "client_signed" else "factory"
            num_f, date_f = ex.LOCKED_FIELDS[side]
            deal.contract_history = list(deal.contract_history or []) + [{
                "side": side, "action": "unsigned", "old_number": getattr(deal, num_f) or "", "old_date": str(getattr(deal, date_f) or ""),
                "number": getattr(deal, num_f) or "", "date": "", "reason": body.comment.strip(), "by": user.id, "at": datetime.now(timezone.utc).isoformat()}]
            from ..services.legal_contracts import unsign_from_deal
            kept = unsign_from_deal(db, deal, side, body.comment.strip(), user.id)   # D-149: договор из сделки — «на подписании», строки «Финансов» выключены
            if kept:
                body.comment = (body.comment + f" · В реестре остаётся подписанным договор {', '.join(kept)} (оформлен юристом) — проверьте его статус в карточке.").strip()
        if body.code == "client_signed":
            deal.contract_signed_at = None
        if body.code == "factory_signed":
            deal.factory_contract_signed_at = None
    deal.contract_steps = steps
    audit(db, user.id, deal.id, "deal", deal.id, "contract_step", None, {"step": step["title"], "done": body.done, "on": on.isoformat(), "comment": body.comment})
    db.add(FeedEntry(deal_id=deal.id, kind="system", subject=f"Заключение контракта: {step['title']}" + ("" if body.done else " — отметка снята"),
                     body=body.comment, user_id=user.id))
    # задачи: закрываем задачи стадии контракта, ставим задачу следующему ответственному
    complete_tasks(db, deal, block="contract")
    rows = ex.contract_steps(db, deal)
    nxt = next((r for r in rows if r["state"] == "current"), None)
    if nxt:
        days = 5 if nxt["code"] in ("client_review", "factory_signed") else 2
        assignee = deal.manager_id if nxt["task_role"] == "manager" else None
        db.add(Task(deal_id=deal.id, role=nxt["task_role"], assignee_id=assignee, title=f"Заключение контракта: {nxt['title'].lower()}", block="contract",
                    due=add_business_days(msk_today(), days)))
    elif deal.contract_number and deal.contract_signed_at:
        db.add(Task(deal_id=deal.id, role="manager", assignee_id=deal.manager_id, title="Контракт подписан — начать исполнение", block="contract",
                    due=msk_today() + timedelta(days=1)))
    ex.rebuild_stages(db, deal)
    if body.done and body.code in signed:
        from ..services.legal_contracts import sync_deal_signing
        sync_deal_signing(db, deal, user.id)
    db.commit()
    return {"contract_steps": ex.contract_steps(db, deal), "status_detail": ex.status_detail(deal)}


@router.post("/start")
def start(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Контракт подписан → исполнение: этапы и задачи ответственным (в т. ч. заказ и установка опций РФ)."""
    deal = lock_active_deal(db, deal_id, user)
    if not (user.has(Role.GD, Role.CD) or (user.acts_as_manager(deal))):
        raise HTTPException(403)
    if (deal.has_alternatives or deal.won_variant_id) and ex.won_variant(deal) is None:
        raise HTTPException(422, "Укажите действительное выигранное предложение")
    if deal.contract_signed_at and deal.contract_signed_at > msk_today():
        raise HTTPException(422, "Дата подписания договора не может быть в будущем")
    try:
        tr = start_execution(DealState(status=deal.status, service_flag=deal.service_flag), bool(deal.contract_number and deal.contract_signed_at), msk_today())
    except Exception as e:
        raise HTTPException(409, str(e))
    deal.in_execution, deal.execution_started = True, True
    complete_tasks(db, deal, block="contract")
    apply_transition(db, deal, tr, user.id)
    ex.rebuild_stages(db, deal)
    n = ex.create_stage_tasks(db, deal, user.id)
    db.flush()
    from ..services import plan_baseline   # D-321: снимок плана на подписании — неизменяемая точка отсчёта план/факта
    b = plan_baseline.freeze(db, deal, user.id)
    audit(db, user.id, deal.id, "plan_baseline", b.id, "create", after={"seq": b.seq, "reason": b.reason})
    db.commit()
    return {"status": deal.status.value, "tasks_created": n, "baseline_id": b.id}


class ActualIn(BaseModel):
    actual_on: Optional[date] = None
    actual_amount: Optional[float] = None
    note: str = ""


@router.post("/stages/{stage_id}/actual")
def set_actual(deal_id: str, stage_id: str, body: ActualIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Фактическая дата этапа (по ролям) или фактический платёж (ФД): пересчёт плановых дат и платежей от факта."""
    deal = lock_active_deal(db, deal_id, user)
    _stage_deal(deal)
    st = db.get(ExecutionStage, stage_id)
    if st is None or st.deal_id != deal.id:
        raise HTTPException(404)
    if deal.status == DealStatus.CLOSED or not ex.stage_in_scope(deal, st):
        raise HTTPException(409, "Этап закрытой сделки или невыигранной позиции доступен только для просмотра")
    if not ex.can_set(user, st):
        raise HTTPException(403, f"Этап «{st.title}» отмечают: {', '.join(role_title(r) for r in st.responsible_roles)}")
    if st.code == "factory_final" and body.actual_on and st.position_id:
        from .acceptance import position_accepted
        if not position_accepted(db, st.position_id):
            raise HTTPException(409, "Окончательный расчёт с заводом — после приёмки всех машин позиции на заводе (вкладка «Исполнение» → «Приёмка на заводе»)")
    if st.code in ("factory_acceptance", "factory_preacceptance"):
        raise HTTPException(409, "Приёмка на заводе отмечается сама, когда приняты все машины позиции")
    if st.code in ("contract_signed", "factory_contract"):
        raise HTTPException(409, "Подписание отмечайте в реквизитах договора; исправление — отдельным действием с причиной")
    if st.code == "closing":
        raise HTTPException(409, "Закрытие сделки выполняется отдельным действием с проверкой исполнения")
    if body.actual_on and body.actual_on > msk_today():
        raise HTTPException(422, "Фактическая дата не может быть в будущем — для ожидаемой даты используйте «Уточнить дату»")
    if body.actual_on:
        prev = ex.previous_open(db, deal, st, body.actual_on)
        if prev:
            raise HTTPException(409, prev)
    conflict = ex.following_actual_conflict(db, deal, st, body.actual_on)
    if conflict:
        raise HTTPException(409, conflict)
    kind = ex.STAGE_DEFS[st.code]["kind"]
    if kind in ("payment_in", "payment_out"):
        if body.actual_on and (body.actual_amount is None or not isfinite(body.actual_amount) or body.actual_amount <= 0):
            raise HTTPException(422, "Укажите положительную фактическую сумму платежа")
        if not body.actual_on and body.actual_amount is not None:
            raise HTTPException(422, "Укажите дату платежа или снимите сумму вместе с датой")
        # Подтверждённая банковская операция — источник истины; не меняем даже старую отметку и её проекцию.
        from ..services.finance import legacy
        from ..models import FinanceTransaction
        claim = db.scalar(select(FinanceTransaction).where(FinanceTransaction.idempotency_key == f"legacy:execution_legacy:stage:{st.id}").with_for_update())
        if claim and claim.status in ("posted", "reversed"):
            fin = legacy.record(db, user.id, origin_type="execution_legacy", origin_id=f"stage:{st.id}", deal_id=deal.id,
                                direction="in" if kind == "payment_in" else "out", amount=body.actual_amount,
                                currency=(st.currency or "RUB").upper(), on=body.actual_on)
            from ..services.finance.access import can_read
            db.commit()
            return {"ok": True, "stages": ex.stage_rows(db, deal),
                    "finance": {"status": fin["status"], "warning": fin["warning"], "url": f"/finance?tab=liquidity&tx={claim.id}" if can_read(user) else None}}
    elif body.actual_amount is not None:
        raise HTTPException(422, "Для неплатёжного этапа сумма не вводится")
    ex.set_actual(db, deal, st, body.actual_on, body.actual_amount, body.note, user)
    if body.actual_on and st.code in ("contract_signed", "factory_contract"):
        from ..services.legal_contracts import sync_deal_signing
        sync_deal_signing(db, deal, user.id)    # D-146
    ex.push_history(st, "actual", body.actual_on, body.note or ("" if body.actual_on else "факт снят"), user.id)
    fin = None
    kind = ex.STAGE_DEFS[st.code]["kind"]
    if kind in ("payment_in", "payment_out"):   # «Финансы»: факт платёжного этапа — запись «требует сверки», не банковский факт (D-117)
        from ..services.finance import legacy
        fin = legacy.from_stage(db, user.id, deal, st, kind)
    if deal.status == DealStatus.EXECUTION:
        ex.create_stage_tasks(db, deal, user.id)
    db.commit()
    out = {"ok": True, "stages": ex.stage_rows(db, deal)}
    if fin and fin.get("status") != "none":
        from ..services.finance.access import can_read
        out["finance"] = {"status": fin["status"], "warning": fin.get("warning", ""),
                          "url": f"/finance?tab=liquidity&tx={fin['transaction_id']}" if can_read(user) and fin.get("transaction_id") else None}
    return out


class RefineIn(BaseModel):
    refined_on: Optional[date] = None      # пусто — снять уточнение
    note: str = ""


@router.post("/stages/{stage_id}/refine")
def refine(deal_id: str, stage_id: str, body: RefineIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Уточнённая внутренняя дата этапа (без факта): прогноз следующих этапов пересчитывается, базовый план не меняется."""
    deal = lock_active_deal(db, deal_id, user)
    _stage_deal(deal)
    st = db.get(ExecutionStage, stage_id)
    if st is None or st.deal_id != deal.id:
        raise HTTPException(404)
    if deal.status == DealStatus.CLOSED or not ex.stage_in_scope(deal, st):
        raise HTTPException(409, "Этап закрытой сделки или невыигранной позиции доступен только для просмотра")
    if not (ex.can_set(user, st) or user.has(Role.CD)):
        raise HTTPException(403, f"Дату этапа «{st.title}» уточняют: {', '.join(role_title(r) for r in st.responsible_roles)}")
    if st.actual_on:
        raise HTTPException(409, "Этап уже выполнен — уточнять нечего")
    before = st.refined_on
    st.refined_on, st.refined_note = body.refined_on, body.note
    ex.push_history(st, "factory" if st.code in ex.FACTORY_DATE_CODES else "refine", body.refined_on, body.note or ("" if body.refined_on else "уточнение снято"), user.id)
    audit(db, user.id, deal.id, "execution_stage", st.id, "refine", {"refined_on": str(before) if before else None},
          {"refined_on": str(body.refined_on) if body.refined_on else None, "note": body.note})
    db.flush()
    ex.rebuild_stages(db, deal)
    db.commit()
    return {"ok": True, "stages": ex.stage_rows(db, deal)}


class TermsChangedIn(BaseModel):
    reason: str


@router.post("/terms-changed")
def terms_changed(deal_id: str, body: TermsChangedIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Условия контракта отличаются от утверждённого КП → новая версия расчёта, сброс виз, повторная визация."""
    deal = lock_active_deal(db, deal_id, user)
    if not (user.has(Role.GD, Role.CD) or (user.acts_as_manager(deal))):
        raise HTTPException(403)
    try:
        tr = contract_terms_changed(DealState(status=deal.status, service_flag=deal.service_flag, in_execution=True), body.reason, msk_today(), sla(db))
    except Exception as e:
        raise HTTPException(409, str(e))
    for a in db.scalars(select(Approval).where(Approval.deal_id == deal.id, Approval.reset_at.is_(None))).all():
        a.reset_at = datetime.now(timezone.utc)
    deal.contract_terms_changed, deal.in_execution = True, True
    from ..services.contract_price import rebase_for_contract_change
    rebase_for_contract_change(db, deal, user.id)    # D-104: цена после торгов — исходная для повторного утверждения
    create_version(db, deal, "contract_change", user.id)
    apply_transition(db, deal, tr, user.id)
    db.commit()
    return {"status": deal.status.value, "version_no": deal.current_version_no}


class CloseIn(BaseModel):
    reason: str = ""


@router.post("/close")
def close(deal_id: str, body: CloseIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Закрытие сделки после исполнения — только КД (и ЗГД)."""
    deal = lock_active_deal(db, deal_id, user)
    if not user.can("execution_close", 2):
        raise HTTPException(403, "Сделку закрывает коммерческий директор")
    db.refresh(deal, with_for_update=True)
    # незавершённые этапы (кроме необязательной онлайн-приёмки) — закрыть можно только с причиной; список — в журнал
    open_st = [s for s in db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id, ExecutionStage.actual_on.is_(None))).all()
               if s.code not in ("closing", "factory_preacceptance") and ex.stage_in_scope(deal, s)]
    if open_st and len(body.reason.strip()) < 3:
        raise HTTPException(409, "Не завершены этапы: " + "; ".join(s.title for s in sorted(open_st, key=lambda x: x.sort)[:8])
                            + (" …" if len(open_st) > 8 else "") + ". Отметьте их или укажите причину закрытия без них")
    try:
        tr = close_execution(DealState(status=deal.status, service_flag=deal.service_flag),
                             body.reason + (f" (не завершены: {', '.join(s.title for s in open_st)})" if open_st else ""))
    except Exception as e:
        raise HTTPException(409, str(e))
    deal.execution_closed_at = msk_today()
    closing = db.scalar(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id, ExecutionStage.code == "closing"))
    if closing:
        closing.actual_on, closing.done_by = msk_today(), user.id
    complete_tasks(db, deal)
    apply_transition(db, deal, tr, user.id)
    if not deal.plan_fact_closed:   # D-147: поздние счета (логистика, таможня, ПНР) приходят после закрытия — ФД вносит их и закрывает план/факт
        db.add(Task(deal_id=deal.id, role="fd", title="Сделка закрыта — внести последние расходы и закрыть план/факт", block="plan_fact",
                    due=msk_today() + timedelta(days=30)))
    # Сначала фиксируем изменения в текущей транзакции (autoflush отключён).
    # Если парк не обновился, вся операция откатывается и её можно повторить.
    from .parts_fleet import sync_from_deals
    db.flush()
    try:
        created = sync_from_deals(db, deal.id, user.id)
        audit(db, user.id, deal.id, "deal", deal.id, "fleet_sync", after={"created": created})
    except Exception as exc:
        import logging
        logging.getLogger(__name__).exception("fleet_sync failed deal=%s", deal_id)
        db.rollback()
        raise HTTPException(503, "Закрытие отменено. Не удалось обновить парк техники. Повторите после проверки паспортов.") from exc
    db.commit()
    return {"status": deal.status.value}
