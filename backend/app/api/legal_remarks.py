"""D-318 (этап 5в): замечания юриста с ответственными и сводка «кто что ждёт» по сделке."""
from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import Role
from ..db import get_db
from ..models import FeedEntry, LegalRemark, User
from ..services import legal_remarks as lr
from ..services.deal_service import audit, notify
from .common import get_deal_or_404

router = APIRouter(prefix="/api/deals", tags=["legal-remarks"])


def _lawyer(user: CurrentUser) -> bool:
    return user.has(Role.LAWYER, Role.CD, Role.GD)


def _can_answer(user: CurrentUser, deal, r: LegalRemark) -> bool:
    if _lawyer(user) or r.owner_id == user.id or user.has(Role(r.owner_role)):
        return True
    return r.owner_role == Role.MANAGER.value and user.is_manager_of(deal.manager_id)


def _get(db: Session, deal, rid: str) -> LegalRemark:
    r = db.get(LegalRemark, rid)
    if r is None or r.deal_id != deal.id:
        raise HTTPException(404, "Замечание не найдено")
    return r


def _out(db: Session, deal, user: CurrentUser) -> dict:
    rows = lr.remarks(db, deal)
    items = lr.payload(db, rows)
    for it, r in zip(items, rows):
        it["can_answer"] = r.status == "open" and _can_answer(user, deal, r)
    pkg = lr.latest_package(db, deal)
    people = [{"id": u.id, "name": u.display_name, "roles": [x for x in (u.roles or []) if x in lr.OWNERS]}
              for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)).all() if set(u.roles or []) & set(lr.OWNERS)] if _lawyer(user) else []
    return {"items": items, "counts": lr.counts(rows), "severities": lr.SEVERITY, "owners": lr.OWNERS, "statuses": lr.STATUSES,
            "can_edit": _lawyer(user), "people": people,
            "package": {"id": pkg.id, "version_no": pkg.version_no, "findings": len((pkg.snapshot or {}).get("findings") or [])} if pkg else None}


@router.get("/{deal_id}/legal-remarks")
def list_remarks(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not (user.can("legal_docs") or _lawyer(user)):
        raise HTTPException(403, "Замечания юриста закрыты для роли")
    return _out(db, deal, user)


class RemarkIn(BaseModel):
    text: str
    clause: str = ""
    proposal: str = ""
    severity: str = "major"
    owner_role: str = "lawyer"
    owner_id: Optional[str] = None
    due: Optional[date] = None


@router.post("/{deal_id}/legal-remarks", status_code=201)
def add_remark(deal_id: str, body: RemarkIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not _lawyer(user):
        raise HTTPException(403, "Замечания вносит юрист (или КД / ЗГД)")
    r = lr.create(db, deal, user.id, **body.model_dump())
    audit(db, user.id, deal.id, "legal_remark", r.id, "create", after={"no": r.no, "severity": r.severity, "owner": r.owner_role, "text": r.text})
    db.commit()
    return _out(db, deal, user)


@router.post("/{deal_id}/legal-remarks/import")
def import_remarks(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not _lawyer(user):
        raise HTTPException(403, "Переносит замечания юрист (или КД / ЗГД)")
    pkg = lr.latest_package(db, deal)
    if pkg is None:
        raise HTTPException(409, "Нет клиентского юридического пакета с протоколом разногласий")
    res = lr.import_package(db, deal, pkg, user.id)
    if res["added"]:
        db.add(FeedEntry(deal_id=deal.id, kind="system", subject="Замечания юриста",
                         body=f"Из протокола разногласий v{pkg.version_no} перенесено замечаний: {res['added']} — ответственные получили задачи", user_id=user.id))
    audit(db, user.id, deal.id, "legal_remark", pkg.id, "import", after=res)
    db.commit()
    return {**_out(db, deal, user), "result": res}


class PatchIn(BaseModel):
    text: Optional[str] = None
    clause: Optional[str] = None
    proposal: Optional[str] = None
    severity: Optional[str] = None
    owner_role: Optional[str] = None
    owner_id: Optional[str] = None
    due: Optional[date] = None


@router.patch("/{deal_id}/legal-remarks/{rid}")
def patch_remark(deal_id: str, rid: str, body: PatchIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not _lawyer(user):
        raise HTTPException(403, "Менять замечание может юрист (или КД / ЗГД)")
    r = _get(db, deal, rid)
    before = {"severity": r.severity, "owner": r.owner_role, "owner_id": r.owner_id, "due": r.due.isoformat() if r.due else None}
    lr.update(db, deal, r, user.id, body.model_dump(exclude_unset=True))
    audit(db, user.id, deal.id, "legal_remark", r.id, "update", before, {"severity": r.severity, "owner": r.owner_role, "owner_id": r.owner_id,
                                                                          "due": r.due.isoformat() if r.due else None})
    db.commit()
    return _out(db, deal, user)


class TextIn(BaseModel):
    text: str = ""


@router.post("/{deal_id}/legal-remarks/{rid}/answer")
def answer_remark(deal_id: str, rid: str, body: TextIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    r = _get(db, deal, rid)
    if not _can_answer(user, deal, r):
        raise HTTPException(403, "Отвечает ответственный за замечание")
    lr.answer(db, deal, r, user.id, body.text)
    if r.created_by and r.created_by != user.id:
        notify(db, deal, r.created_by, "info", ["app"], f"{deal.number}: ответ на замечание юриста №{r.no} — {r.answer}")
    audit(db, user.id, deal.id, "legal_remark", r.id, "answer", after={"answer": r.answer})
    db.commit()
    return _out(db, deal, user)


@router.post("/{deal_id}/legal-remarks/{rid}/close")
def close_remark(deal_id: str, rid: str, body: TextIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not _lawyer(user):
        raise HTTPException(403, "Закрывает замечание юрист (или КД / ЗГД)")
    r = _get(db, deal, rid)
    lr.close(db, deal, r, user.id, body.text)
    audit(db, user.id, deal.id, "legal_remark", r.id, "close", after={"resolution": r.resolution})
    db.commit()
    return _out(db, deal, user)


@router.post("/{deal_id}/legal-remarks/{rid}/reopen")
def reopen_remark(deal_id: str, rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not _lawyer(user):
        raise HTTPException(403, "Вернуть замечание в работу может юрист (или КД / ЗГД)")
    r = _get(db, deal, rid)
    lr.reopen(db, deal, r, user.id)
    audit(db, user.id, deal.id, "legal_remark", r.id, "reopen")
    db.commit()
    return _out(db, deal, user)


@router.get("/{deal_id}/waiting")
def who_waits(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Сводка «кто что ждёт» по сделке — видит каждый, кому открыта сделка."""
    deal = get_deal_or_404(db, deal_id, user)
    return lr.waiting(db, deal)
