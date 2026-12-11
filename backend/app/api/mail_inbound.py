"""D-325 (этап 2 плана почты): уведомления Microsoft Graph о новых письмах и управление входящими ящиками.

/api/mail/graph/notify — открыт без входа (его вызывает Microsoft 365): проверка адреса (validationToken) и уведомления
с clientState. Тело письма по уведомлению не приходит — CRM забирает его сама по токену приложения.
/api/admin/mail/inbound — состояние, подключение и отключение ящиков (администратор, ЗГД; подключение — с подтверждением).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, require_roles, require_step_up
from ..core.config import get_settings
from ..core.roles import Role
from ..db import get_db
from ..models import MailMailbox
from ..services import mail_inbound as svc
from ..services.deal_service import audit

router = APIRouter(tags=["mail"])
ADMIN = require_roles(Role.ADMIN, Role.GD)
BOXES = {"supply": "pricing", "sales": "sale"}   # пилот — supply@; sales@ — этап 3


@router.post("/api/mail/graph/notify")
async def graph_notify(request: Request, db: Session = Depends(get_db)):
    token = request.query_params.get("validationToken")
    if token is not None:   # Graph проверяет адрес при создании подписки: вернуть токен как есть, text/plain, за 10 с
        return PlainTextResponse(token[:1024])
    try:
        body = await request.json()
    except Exception:   # noqa: BLE001
        raise HTTPException(400, "ожидается JSON")
    items = body.get("value") if isinstance(body, dict) else None
    if not isinstance(items, list) or len(items) > 1000:
        raise HTTPException(400, "ожидается список уведомлений")
    svc.mark_notified(db, [x for x in items if isinstance(x, dict)])
    return Response(status_code=202)


@router.get("/api/admin/mail/inbound")
def inbound_status(db: Session = Depends(get_db), user: CurrentUser = Depends(ADMIN)):
    s = get_settings()
    return {**svc.status(db), "provider": s.mail_provider,
            "boxes": {k: getattr(s, f"mail_{k}_from", "") for k in BOXES}}


class EnableIn(BaseModel):
    box: str = "supply"


@router.post("/api/admin/mail/inbound")
def inbound_enable(body: EnableIn, db: Session = Depends(get_db), user: CurrentUser = Depends(ADMIN)):
    s = get_settings()
    if body.box not in BOXES:
        raise HTTPException(422, "Неизвестный ящик")
    if s.mail_provider != "outlook":
        raise HTTPException(409, "Почта Microsoft 365 не подключена — сначала graph-mail-setup.sh")
    address = (getattr(s, f"mail_{body.box}_from", "") or "").strip().lower()
    if "@" not in address:
        raise HTTPException(409, f"Не задан ящик MAIL_{body.box.upper()}_FROM")
    require_step_up(user)   # подключение ящика — доступ CRM к чтению писем
    mb = svc.enable(db, address, body.box, BOXES[body.box], user.id)
    audit(db, user.id, None, "mail_mailbox", mb.id, "inbound_enabled", after={"address": address})
    db.commit()
    return svc.status(db)


@router.post("/api/admin/mail/inbound/{mb_id}/disable")
def inbound_disable(mb_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(ADMIN)):
    from .. import adapters
    mb = db.get(MailMailbox, mb_id)
    if mb is None:
        raise HTTPException(404)
    svc.disable(db, mb, adapters.graph())
    audit(db, user.id, None, "mail_mailbox", mb.id, "inbound_disabled", after={"address": mb.address})
    db.commit()
    return svc.status(db)


@router.post("/api/admin/mail/inbound/{mb_id}/sync")
def inbound_sync(mb_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(ADMIN)):
    """«Проверить сейчас»: ящик заберётся на ближайшем тике фоновых заданий (до минуты)."""
    mb = db.get(MailMailbox, mb_id)
    if mb is None or not mb.enabled:
        raise HTTPException(404)
    mb.pending = True
    db.commit()
    return svc.status(db)
