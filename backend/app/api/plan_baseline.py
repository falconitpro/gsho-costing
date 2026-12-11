"""D-321 (этап 6б): снимок плана на подписании контракта — просмотр и пересъёмка после допсоглашения."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import Role
from ..db import get_db
from ..models import DealPlanBaseline, User
from ..services import plan_baseline as pb
from ..services.deal_service import audit
from .common import get_deal_or_404

router = APIRouter(prefix="/api/deals/{deal_id}", tags=["plan-baseline"])

VIEW_ROLES = (Role.FD, Role.GD, Role.CD)


def _names(db: Session) -> dict:
    return {u.id: u.display_name for u in db.scalars(select(User)).all()}


@router.get("/baseline")
def get_baseline(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Действующий снимок плана и история снимков. Сделка уже в исполнении без снимка — снимок снимается задним числом (с пометкой)."""
    deal = get_deal_or_404(db, deal_id, user)
    if not user.has(*VIEW_ROLES):
        raise HTTPException(403, "Снимок плана видят КД, ФД и ЗГД")
    cur = pb.latest(db, deal.id)
    if cur is None and deal.execution_started and deal.approved_version_id:
        cur = pb.freeze(db, deal, None, backfilled=True)
        audit(db, None, deal.id, "plan_baseline", cur.id, "create", after={"seq": cur.seq, "backfilled": True})
        db.commit()
    if cur is None:
        return {"baseline": None, "history": [], "can_rebase": False,
                "hint": "Снимок плана снимается при начале исполнения (контракт подписан)"}
    names = _names(db)
    hist = db.scalars(select(DealPlanBaseline).where(DealPlanBaseline.deal_id == deal.id).order_by(DealPlanBaseline.seq.desc())).all()
    return {"baseline": pb.serialize(cur, names), "can_rebase": user.has(Role.GD),
            "history": [{"id": h.id, "seq": h.seq, "reason": h.reason, "note": h.note, "backfilled": h.backfilled,
                         "created_at": h.created_at.isoformat() if h.created_at else None, "created_by": names.get(h.created_by, "")} for h in hist]}


class RebaseIn(BaseModel):
    note: str = Field(min_length=3, max_length=2000)


@router.post("/baseline", status_code=201)
def rebase(deal_id: str, body: RebaseIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Новый снимок после допсоглашения (ЗГД, с причиной). Прежние снимки не меняются и остаются в истории."""
    deal = get_deal_or_404(db, deal_id, user)
    if not user.has(Role.GD):
        raise HTTPException(403, "Пересъёмку плана делает ЗГД")
    if not deal.execution_started:
        raise HTTPException(409, "Снимок плана снимается при начале исполнения")
    b = pb.freeze(db, deal, user.id, reason="amendment", note=body.note.strip(), force=True)
    audit(db, user.id, deal.id, "plan_baseline", b.id, "create", after={"seq": b.seq, "reason": "amendment", "note": b.note})
    db.commit()
    return {"baseline": pb.serialize(b, _names(db))}


# ------------------------------------------------------------------ D-322 (этап 6в): план/факт относительно снимка
@router.get("/plan-vs-fact")
def plan_vs_fact(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """КД, ФД, ЗГД — полный отчёт (сроки, платежи, деньги по позициям). Остальные — отклонения по срокам, где нужна их причина."""
    from ..models import PlanDeviationNote
    from ..services import plan_vs_fact as pvf
    deal = get_deal_or_404(db, deal_id, user)
    full = user.has(*VIEW_ROLES)
    if full and pb.latest(db, deal.id) is None and deal.execution_started and deal.approved_version_id:
        get_baseline(deal_id, db, user)   # снимок задним числом
    if full and pvf.check(db, deal):
        db.commit()
    names = _names(db)
    notes = db.scalars(select(PlanDeviationNote).where(PlanDeviationNote.deal_id == deal.id).order_by(PlanDeviationNote.created_at)).all()
    mine = {r.value for r in user.roles}
    out = {"full": full, "closed": bool(deal.plan_fact_closed), "closing_summary": deal.closing_summary if full else None,
           "notes": [pvf.serialize_note(n, names, money=full) | {"can_explain": _can_explain(db, user, n)} for n in notes
                     if full or n.kind == "date" or n.role in mine]}
    if full:
        out["report"] = pvf.report(db, deal)
    return out


def _can_explain(db: Session, user: CurrentUser, n) -> bool:
    from ..models import Task
    if n.status == "explained" and not user.has(Role.GD):
        return False
    if user.has(*VIEW_ROLES):
        return True
    t = db.get(Task, n.task_id) if n.task_id else None
    return bool((t and t.assignee_id == user.id) or n.role in {r.value for r in user.roles})


class ExplainIn(BaseModel):
    reason: str = Field(min_length=3, max_length=4000)


@router.post("/plan-vs-fact/notes/{note_id}")
def explain_note(deal_id: str, note_id: str, body: ExplainIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Причина отклонения от плана: ответственный (исполнитель задачи или роль этапа), КД, ФД, ЗГД. Задача закрывается."""
    from ..models import PlanDeviationNote
    from ..services import plan_vs_fact as pvf
    deal = get_deal_or_404(db, deal_id, user)
    n = db.get(PlanDeviationNote, note_id)
    if n is None or n.deal_id != deal.id:
        raise HTTPException(404)
    if not _can_explain(db, user, n):
        raise HTTPException(403, "Причину указывает ответственный за этап, КД, ФД или ЗГД")
    before = n.reason
    pvf.explain(db, n, user.id, body.reason)
    audit(db, user.id, deal.id, "plan_deviation", n.id, "update", before={"reason": before}, after={"reason": n.reason})
    db.commit()
    return pvf.serialize_note(n, _names(db), money=user.has(*VIEW_ROLES))
