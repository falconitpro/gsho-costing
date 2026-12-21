"""D-341: участники сделки — доступ сотрудника к конкретной сделке сверх его роли.

Уровни: «Просмотр» (открыть и читать сделку; видимость полей — как у менеджера, правка — только то, что разрешает
собственная роль) и «Полный» (работать в сделке как ответственный менеджер). Выдают, меняют и снимают КД и ЗГД.
Срок — включительно; запись не удаляется: снятие — revoked_at, вся история видна в блоке и в журнале сделки.
Проверка — на сервере при каждом запросе (core/auth.get_current_user → CurrentUser.enter_deal, api/common.can_see_deal).
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.clock import today as msk_today
from ..core.roles import ROLE_TITLES, Role
from ..db import get_db
from ..models import Deal, DealParticipant, User
from ..services import security_events as sev
from ..services.deal_service import audit, notify
from .common import get_deal_or_404

router = APIRouter(prefix="/api/deals", tags=["deal-participants"])

LEVEL_TITLES = {"view": "Просмотр", "full": "Полный"}
Level = Literal["view", "full"]


class GrantIn(BaseModel):
    user_id: str
    level: Level = "view"
    valid_to: Optional[date] = None
    comment: str = Field(default="", max_length=500)


class ChangeIn(BaseModel):
    level: Optional[Level] = None
    valid_to: Optional[date] = None
    clear_valid_to: bool = False          # снять срок: доступ без ограничения
    comment: Optional[str] = Field(default=None, max_length=500)


class RevokeIn(BaseModel):
    reason: str = Field(default="", max_length=500)


def _can_manage(user: CurrentUser) -> bool:
    return user.has(Role.CD, Role.GD)


def _need_manage(user: CurrentUser) -> None:
    if not _can_manage(user):
        raise HTTPException(403, "Доступ к сделке выдают и снимают КД и ЗГД")


def _check_valid_to(v: Optional[date]) -> None:
    if v is not None and v < msk_today():
        raise HTTPException(422, "Срок доступа не может быть в прошлом")


def _active(p: DealParticipant) -> bool:
    return p.revoked_at is None and (p.valid_to is None or p.valid_to >= msk_today())


def _state(p: DealParticipant) -> str:
    if p.revoked_at is not None:
        return "revoked"
    return "active" if _active(p) else "expired"


def _payload(p: DealParticipant, names: dict[str, str], users: dict[str, User]) -> dict:
    u = users.get(p.user_id)
    return {
        "id": p.id, "user_id": p.user_id, "user_name": names.get(p.user_id, ""),
        "user_roles": [ROLE_TITLES.get(Role(r), r) for r in ((u.roles if u else None) or []) if r in Role._value2member_map_],
        "user_active": bool(u and u.is_active),
        "level": p.level, "level_title": LEVEL_TITLES.get(p.level, p.level),
        "valid_to": p.valid_to.isoformat() if p.valid_to else None, "comment": p.comment or "",
        "created_by_name": names.get(p.created_by or "", ""), "created_at": p.created_at.isoformat() if p.created_at else None,
        "revoked_at": p.revoked_at.isoformat() if p.revoked_at else None, "revoked_by_name": names.get(p.revoked_by or "", ""),
        "revoke_reason": p.revoke_reason or "", "state": _state(p),
    }


def _get(db: Session, deal: Deal, pid: str) -> DealParticipant:
    p = db.get(DealParticipant, pid)
    if p is None or p.deal_id != deal.id:
        raise HTTPException(404, "Участник не найден")
    if p.revoked_at is not None:
        raise HTTPException(409, "Доступ уже снят — выдайте заново")
    return p


def _text(level: str, valid_to: Optional[date]) -> str:
    return LEVEL_TITLES[level].lower() + (f" до {valid_to:%d.%m.%Y}" if valid_to else " без срока")


@router.get("/{deal_id}/participants")
def list_participants(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    rows = db.scalars(select(DealParticipant).where(DealParticipant.deal_id == deal.id).order_by(DealParticipant.created_at)).all()
    users = {u.id: u for u in db.scalars(select(User)).all()}
    names = {i: u.display_name for i, u in users.items()}
    manage = _can_manage(user)
    out = {
        "manager_id": deal.manager_id, "manager_name": names.get(deal.manager_id, ""),
        "can_manage": manage, "my_access": user.deal_level(deal.id),
        "levels": [{"code": k, "title": t} for k, t in LEVEL_TITLES.items()],
        "items": [_payload(p, names, users) for p in rows if p.revoked_at is None],
        "history": [_payload(p, names, users) for p in rows if p.revoked_at is not None] if manage else [],
    }
    if manage:
        taken = {p.user_id for p in rows if p.revoked_at is None}
        out["candidates"] = [{"id": u.id, "name": u.display_name,
                              "roles": [ROLE_TITLES.get(Role(r), r) for r in (u.roles or []) if r in Role._value2member_map_]}
                             for u in sorted(users.values(), key=lambda x: x.display_name or "")
                             if u.is_active and u.id != deal.manager_id and u.id not in taken
                             and not ({"cd", "gd"} & set(u.roles or []))]
    return out


@router.post("/{deal_id}/participants", status_code=201)
def grant(deal_id: str, body: GrantIn, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _need_manage(user)
    deal = get_deal_or_404(db, deal_id, user)
    if deal.archived_at:
        raise HTTPException(409, "Сделка в архиве — сначала верните её из архива")
    _check_valid_to(body.valid_to)
    target = db.get(User, body.user_id)
    if target is None or not target.is_active:
        raise HTTPException(422, "Сотрудник не найден или его доступ отключён")
    if target.id == deal.manager_id:
        raise HTTPException(422, "Это ответственный менеджер сделки — у него уже полный доступ")
    if {"cd", "gd"} & set(target.roles or []):
        raise HTTPException(422, "КД и ЗГД видят и ведут все сделки — отдельный доступ не нужен")
    if db.scalar(select(DealParticipant.id).where(DealParticipant.deal_id == deal.id, DealParticipant.user_id == target.id,
                                                  DealParticipant.revoked_at.is_(None))):
        raise HTTPException(409, "Сотрудник уже участник сделки — измените уровень или срок в строке участника")
    p = DealParticipant(deal_id=deal.id, user_id=target.id, level=body.level, valid_to=body.valid_to, comment=body.comment.strip(), created_by=user.id)
    db.add(p)
    db.flush()
    after = {"user_id": target.id, "user": target.display_name, "level": p.level, "valid_to": p.valid_to, "comment": p.comment}
    audit(db, user.id, deal.id, "deal_participant", p.id, "grant", None, after)
    sev.record(db, "access", "deal_access_grant", actor_id=user.id, subject_id=target.id, request=request, session_id=user.sid,
               entity_type="deal", entity_id=deal.id, deal_id=deal.id, meta={"level": p.level, "valid_to": str(p.valid_to or "")})
    notify(db, deal, target.id, "deal_access", ["app"], f"{deal.number}: вам открыт доступ к сделке — {_text(p.level, p.valid_to)} ({user.display_name})",
           f"/deals/{deal.id}")
    db.commit()
    return list_participants(deal.id, db, user)


@router.patch("/{deal_id}/participants/{pid}")
def change(deal_id: str, pid: str, body: ChangeIn, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _need_manage(user)
    deal = get_deal_or_404(db, deal_id, user)
    p = _get(db, deal, pid)
    before = {"level": p.level, "valid_to": p.valid_to, "comment": p.comment}
    if body.level is not None:
        p.level = body.level
    if body.clear_valid_to:
        p.valid_to = None
    elif body.valid_to is not None:
        _check_valid_to(body.valid_to)
        p.valid_to = body.valid_to
    if body.comment is not None:
        p.comment = body.comment.strip()
    after = {"level": p.level, "valid_to": p.valid_to, "comment": p.comment}
    if after == before:
        return list_participants(deal.id, db, user)
    audit(db, user.id, deal.id, "deal_participant", p.id, "change", before, after)
    sev.record(db, "access", "deal_access_change", actor_id=user.id, subject_id=p.user_id, request=request, session_id=user.sid,
               entity_type="deal", entity_id=deal.id, deal_id=deal.id, meta={"level": p.level, "valid_to": str(p.valid_to or "")})
    if (before["level"], before["valid_to"]) != (p.level, p.valid_to):
        notify(db, deal, p.user_id, "deal_access", ["app"], f"{deal.number}: доступ к сделке изменён — {_text(p.level, p.valid_to)} ({user.display_name})",
               f"/deals/{deal.id}")
    db.commit()
    return list_participants(deal.id, db, user)


@router.delete("/{deal_id}/participants/{pid}")
def revoke(deal_id: str, pid: str, request: Request, body: Optional[RevokeIn] = None, db: Session = Depends(get_db),
           user: CurrentUser = Depends(get_current_user)):
    _need_manage(user)
    deal = get_deal_or_404(db, deal_id, user)
    p = _get(db, deal, pid)
    reason = ((body.reason if body else "") or "").strip()
    p.revoked_at, p.revoked_by, p.revoke_reason = datetime.now(timezone.utc), user.id, reason
    audit(db, user.id, deal.id, "deal_participant", p.id, "revoke", {"level": p.level, "valid_to": p.valid_to}, {"revoked": True}, reason[:300])
    sev.record(db, "access", "deal_access_revoke", actor_id=user.id, subject_id=p.user_id, request=request, session_id=user.sid,
               entity_type="deal", entity_id=deal.id, deal_id=deal.id, meta={"level": p.level})
    notify(db, deal, p.user_id, "deal_access", ["app"], f"{deal.number}: доступ к сделке снят ({user.display_name})" + (f" — {reason}" if reason else ""))
    db.commit()
    return list_participants(deal.id, db, user)


def revoke_all_for_user(db: Session, user_id: str, by_id: Optional[str], reason: str) -> int:
    """Отключение сотрудника (offboarding): все действующие доступы к сделкам снимаются в той же транзакции."""
    now = datetime.now(timezone.utc)
    n = 0
    for p in db.scalars(select(DealParticipant).where(DealParticipant.user_id == user_id, DealParticipant.revoked_at.is_(None))).all():
        p.revoked_at, p.revoked_by, p.revoke_reason = now, by_id, reason
        n += 1
    return n
