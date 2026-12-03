"""D-251: экран «Китай» — сделки, заводы, договоры, сроки и деньги китайского направления на одной странице.

Только чтение и только то, что пользователь и так видит (сделки — can_see_deal, «Финансы» — Visibility, договоры — по
области китайского направления). Ничего не считает заново: статусы задач, этапов и обязательств — из тех же сервисов.
"""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import READ, Role
from ..core.workflow import POST_WIN_STATUSES, STATUS_TITLES, DealStatus
from ..db import get_db
from .common import can_see_deal

router = APIRouter(prefix="/api/china", tags=["china"])

PHASES = [  # фаза → статусы
    ("calc", "Запрос и расчёт", {DealStatus.DRAFT, DealStatus.LOGISTICS_CALC, DealStatus.SERVICE_CALC, DealStatus.CALC_READY, DealStatus.REWORK}),
    ("approval", "Утверждение", {DealStatus.CD_APPROVAL, DealStatus.FD_VISA, DealStatus.GD_VISA}),
    ("kp", "КП у клиента", {DealStatus.APPROVED, DealStatus.KP_SENT}),
    ("contract", "Контракт", {DealStatus.WON, DealStatus.CONTRACT}),
    ("execution", "Исполнение", {DealStatus.EXECUTION}),
]


def _allowed(user: CurrentUser) -> bool:
    return user.has(Role.INTL_CN, Role.GD, Role.CD, Role.FD)


@router.get("/overview")
def overview(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if not _allowed(user):
        raise HTTPException(403, "Экран «Китай» — для руководителя международных проектов, ЗГД, КД и ФД")
    from ..models import Client, Contract, Deal, ExecutionStage, Factory, FactoryOffer, LegalEntity, Task, User
    from ..services.china_scope import china_contract, china_deal, cn_entities, cn_factories
    from ..services.finance.cashview import moscow_today
    from ..services.legal_contracts import LOCKED, STATUSES
    today = moscow_today()

    open_statuses = set().union(*(p[2] for p in PHASES))
    deals = [d for d in db.scalars(select(Deal).where(Deal.status.in_(open_statuses), Deal.archived_at.is_(None))).all()
             if can_see_deal(user, d) and china_deal(d, db)]
    ids = [d.id for d in deals]
    tasks = {}
    for t in db.scalars(select(Task).where(Task.deal_id.in_(ids or ["-"]), Task.done_at.is_(None)).order_by(Task.due)).all():
        tasks.setdefault(t.deal_id, t)
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    clients = {c.id: c.name for c in db.scalars(select(Client).where(Client.id.in_({d.client_id for d in deals} or {"-"}))).all()}

    def row(d: Deal) -> dict:
        t = tasks.get(d.id)
        return {"id": d.id, "number": d.number, "client": clients.get(d.client_id, ""), "status": STATUS_TITLES.get(d.status, d.status.value),
                "manager": names.get(d.manager_id, ""), "kp_due": d.kp_due.isoformat() if d.kp_due and d.status not in POST_WIN_STATUSES else None,
                "task": {"title": t.title, "due": t.due.isoformat(), "who": names.get(t.assignee_id, "") if t.assignee_id else "",
                         "overdue": (today - t.due).days if t.due < today else 0} if t else None}

    phases = [{"key": k, "title": title, "deals": [row(d) for d in sorted(deals, key=lambda x: x.number) if d.status in sts]} for k, title, sts in PHASES]

    # заводы КНР: запросы без ответа по открытым сделкам
    facs = cn_factories(db)
    fnames = {f.id: f.name for f in db.scalars(select(Factory).where(Factory.id.in_(facs or {"-"}))).all()}
    dnum = {d.id: d.number for d in deals}
    waiting = []
    for o in db.scalars(select(FactoryOffer).where(FactoryOffer.deal_id.in_(ids or ["-"]), FactoryOffer.status == "requested",
                                                   FactoryOffer.factory_id.in_(facs or {"-"}))).all():
        sent = o.request_sent_at.date() if o.request_sent_at else None
        waiting.append({"deal_id": o.deal_id, "deal_number": dnum.get(o.deal_id, ""), "factory": fnames.get(o.factory_id, ""), "model": o.model,
                        "sent_on": sent.isoformat() if sent else None, "days": (today - sent).days if sent else None})
    waiting.sort(key=lambda x: -(x["days"] or 0))

    # сроки этапов исполнения: просроченные и на ближайшие 14 дней
    stages = []
    for s in db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id.in_(ids or ["-"]), ExecutionStage.actual_on.is_(None))).all():
        on = s.refined_on or s.planned_on
        if on and on <= today + timedelta(days=14):
            stages.append({"deal_id": s.deal_id, "deal_number": dnum.get(s.deal_id, ""), "title": s.title, "on": on.isoformat(),
                           "overdue": (today - on).days if on < today else 0})
    stages.sort(key=lambda x: x["on"])

    # договоры китайского направления
    soon = today + timedelta(days=60)
    contracts = {"signing": [], "no_scan": [], "expiring": []}
    if user.can("legal_docs", READ) or user.has(Role.INTL_CN):
        for c in db.scalars(select(Contract).where(Contract.status.notin_(("cancelled", "terminated")), Contract.doc_type != "amendment")).all():
            if not china_contract(db, c):
                continue
            it = {"id": c.id, "number": c.number or "без номера", "title": c.cp_name or c.title, "url": f"/legal?tab=contracts&open={c.id}"}
            if c.status in ("draft", "legal_review", "approval", "approved", "signing"):
                contracts["signing"].append({**it, "status": STATUSES.get(c.status, c.status)})
            if c.status in LOCKED and not any(f.get("kind") == "signed_scan" for f in (c.files or [])):
                contracts["no_scan"].append(it)
            if c.status == "active" and c.valid_to and today <= c.valid_to <= soon:
                contracts["expiring"].append({**it, "valid_to": c.valid_to.isoformat()})

    # деньги: открытые обязательства китайских компаний и сделок направления — просроченные и на 30 дней вперёд
    money = None
    from ..services.finance import access
    if access.can_read(user):
        from ..models.finance import FinanceObligation
        from ..services.finance import obligations as obl
        ents = cn_entities(db)
        oids = [o.id for o in db.scalars(select(FinanceObligation).where(FinanceObligation.is_active.is_(True))).all()
                if (o.legal_entity_id in ents) or (o.deal_id in set(ids))]
        res = obl.query(db, access.Visibility(db, user), obl.ObligationFilter(as_of=today, status="open", date_to=today + timedelta(days=30), ids=oids, limit=30))
        money = {"items": res["items"], "total": res["total"], "totals": res["totals"],
                 "overdue": sum(1 for x in res["items"] if x["status"] == "overdue"), "url": "/finance?tab=calendar"}

    return {"today": today.isoformat(), "deals_total": len(deals), "phases": phases, "factories_waiting": waiting[:30],
            "stages": stages[:30], "stages_overdue": sum(1 for s in stages if s["overdue"]), "contracts": contracts, "money": money,
            "entities": sorted(e.name for e in db.scalars(select(LegalEntity).where(LegalEntity.id.in_(cn_entities(db) or {"-"}))).all())}
