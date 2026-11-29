"""D-219: прежний вид интерфейса — дата отключения и кто ещё в нём работает."""
from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import clock
from ..core.auth import CurrentUser, get_current_user, require_roles
from ..core.roles import ROLE_TITLES, Role
from ..db import get_db
from ..models import User
from ..services import ui_mode

router = APIRouter(prefix="/api/ui-mode", tags=["ui"])
MANAGE = require_roles(Role.GD, Role.ADMIN)


class ReportIn(BaseModel):
    mode: Literal["new", "legacy"]


@router.post("/report")
def report(body: ReportIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Браузер сообщает, в каком виде открыт CRM (раз за открытие и при переключении). Только вид и дата — без истории."""
    u = db.get(User, user.id)
    if u is not None:
        cur = (u.prefs or {}).get("ui") or {}
        today = clock.today().isoformat()
        if cur.get("mode") != body.mode or cur.get("on") != today:
            u.prefs = {**(u.prefs or {}), "ui": {"mode": body.mode, "on": today}}
            db.commit()
    return ui_mode.policy(db)


@router.get("")
def get_(db: Session = Depends(get_db), _: CurrentUser = Depends(MANAGE)):
    users = []
    for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)).all():
        ui = (u.prefs or {}).get("ui") or {}
        users.append({"id": u.id, "name": u.display_name, "roles": [ROLE_TITLES.get(Role(r), r) for r in (u.roles or []) if r in Role._value2member_map_],
                      "mode": ui.get("mode") or "", "on": ui.get("on") or ""})
    return {**ui_mode.policy(db), "users": users}


class UntilIn(BaseModel):
    legacy_until: date


@router.put("")
def put_(body: UntilIn, db: Session = Depends(get_db), user: CurrentUser = Depends(MANAGE)):
    """Перенести дату или отключить сразу (дата = сегодня). Дата в прошлом — то же, что «сегодня»."""
    from ..core.config import get_settings
    ui_mode.set_until(db, max(body.legacy_until, clock.today()), get_settings().env)
    db.commit()
    return get_(db, user)
