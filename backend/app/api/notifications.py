"""Уведомления «в системе»: значок с числом непрочитанных, список за 30 дней, отметка «прочитано»."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..db import get_db
from ..models import Deal, NotificationLog
from ..services.notification_kinds import INFO_EVENTS, is_action, level

router = APIRouter(prefix="/api/notifications", tags=["notifications"])
EVENT_TITLES = {"assignment": "Поручение", "deputy": "Замещение", "office_ack": "Канцелярия: ознакомиться", "office_due": "Канцелярия: срок", "office_review": "Канцелярия: на рассмотрение", "office_approval": "Канцелярия: на согласование", "office_approval_result": "Канцелярия: итог согласования", "office_assigned": "Канцелярия: назначено", "feed_mention": "Упоминание в обсуждении", "feed_answer": "Ответ на вопрос", "visa_escalated": "Виза передана ЗГД", "logistics_quote": "Ответ логистической компании", "task_overdue_team": "Просрочка в команде", "legal_review": "Юридическая проверка", "legal_doc": "Юридический документ",
                "factory_approval": "Поставщик на утверждение", "client_address": "Адрес клиента на утверждение", "offers_selected": "Заводы отобраны",
                "approved": "Утверждено", "contract": "Договор", "claim": "Платёж или претензия", "poa": "Доверенность", "finance_question": "Вопрос по финансам",
                "file_download_request": "Запрос на скачивание", "file_download_decision": "Скачивание файла", "waiting": "Ожидание клиента",
                "logistics_choice": "Выбор логистики", "negotiation_below_threshold": "Торги ниже порога", "self_approval": "Самоутверждение цены",
                "mirror_offer": "Предложение компании группы", "mirror_changed": "Предложение изменилось", "parts_eta": "Срок поставки ЗЧ",
                "parts_receipt": "Приёмка на склад", "parts_inventory": "Инвентаризация", "parts_margin": "КП по запчастям", "parts_to": "ТО машины",
                "markup_policy": "Наценки", "user_change": "Карточка сотрудника", "task_new": "Задача", "task_overdue": "Просрочена задача", "factory_decision": "Поставщик", "user_change_decision": "Карточка сотрудника", "visa_required": "Нужна виза", "calc_ready": "Расчёт готов", "won": "Выиграна", "execution": "Исполнение", "draft_stale": "Черновик без движения", "draft_archive_warn": "Черновик уйдёт в архив", "draft_auto_archived": "Черновик в архиве", "deal_archived": "Архив", "deal_deleted": "Удаление", "task": "Задача", "task_new": "Задача", "task_overdue": "Просрочка", "legal_doc": "Документы", "acceptance": "Приёмка",
                "rework": "Доработка", "approval": "Утверждение", "parts_sla": "Запчасти", "to_reminder": "ТО машины",
                "backup": "Резервные копии", "security": "Безопасность",
                "access_review": "Пересмотр прав", "security_alert": "Предупреждение безопасности",
                "support_ticket_created": "Поддержка", "support_ticket_assigned": "Поддержка", "support_message_reporter": "Поддержка",
                "support_message_specialist": "Поддержка", "support_waiting_reporter": "Поддержка", "support_resolved": "Поддержка",
                "support_reopened": "Поддержка", "support_unassigned_offboard": "Поддержка"}
# куда ведёт уведомление без сделки (события эксплуатации)
EVENT_ROUTES = {"backup": "/settings?s=backup", "security": "/settings?s=security_admin", "access_review": "/settings?s=access_review",
                "security_alert": "/settings?s=security_audit"}


def _base(db: Session, user: CurrentUser):
    since = datetime.now(timezone.utc) - timedelta(days=30)
    return select(NotificationLog).where(NotificationLog.user_id == user.id, NotificationLog.channel == "app", NotificationLog.at >= since)


@router.get("/unread-count")
def unread_count(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-101: на значке — только уведомления, которые требуют действия; сведения считаются отдельно (info) и значок не зажигают."""
    q = _base(db, user).where(NotificationLog.read_at.is_(None))
    n = db.scalar(select(func.count()).select_from(q.where(NotificationLog.event.not_in(INFO_EVENTS)).subquery()))
    info = db.scalar(select(func.count()).select_from(q.where(NotificationLog.event.in_(INFO_EVENTS)).subquery()))
    # D-217: сколько из требующих действия — срочные (уровень зависит и от текста поручения, поэтому считаем по строкам)
    rows = db.execute(select(NotificationLog.event, NotificationLog.text).where(
        NotificationLog.id.in_(q.where(NotificationLog.event.not_in(INFO_EVENTS)).with_only_columns(NotificationLog.id)))).all()
    urgent = sum(1 for ev, tx in rows if level(ev, tx) == "urgent")
    return {"unread": int(n or 0), "info": int(info or 0), "urgent": urgent}


@router.get("")
def list_notifications(limit: int = 50, kind: str = "all", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """kind: action — требуют действия, info — для сведения, all — все (как раньше)."""
    q = _base(db, user)
    if kind == "action":
        q = q.where(NotificationLog.event.not_in(INFO_EVENTS))
    elif kind == "info":
        q = q.where(NotificationLog.event.in_(INFO_EVENTS))
    rows = db.scalars(q.order_by(NotificationLog.at.desc()).limit(min(limit, 200))).all()
    # D-217: непрочитанные срочные — первыми, дальше по времени
    rows = sorted(rows, key=lambda r: (not (r.read_at is None and level(r.event, r.text) == "urgent"),))
    cnt = unread_count(db, user)
    deals = {d.id: d.number for d in db.scalars(select(Deal).where(Deal.id.in_({r.deal_id for r in rows if r.deal_id}))).all()} if rows else {}
    return {"unread": cnt["unread"], "info_unread": cnt["info"], "urgent_unread": cnt["urgent"],
            "items": [{"id": r.id, "at": r.at.isoformat() if r.at else None, "event": r.event, "event_title": EVENT_TITLES.get(r.event, r.event),
                       "text": r.text, "deal_id": r.deal_id, "deal_number": deals.get(r.deal_id, ""), "url": r.link or EVENT_ROUTES.get(r.event), "read": r.read_at is not None, "action": is_action(r.event),
                       "level": level(r.event, r.text)} for r in rows]}


class ReadIn(BaseModel):
    ids: Optional[list[str]] = None   # пусто — все


@router.post("/read")
def mark_read(body: ReadIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    q = update(NotificationLog).where(NotificationLog.user_id == user.id, NotificationLog.channel == "app", NotificationLog.read_at.is_(None))
    if body.ids:
        q = q.where(NotificationLog.id.in_(body.ids))
    db.execute(q.values(read_at=datetime.now(timezone.utc)))
    db.commit()
    return unread_count(db, user)


class SettingsIn(BaseModel):
    digest: bool


@router.get("/settings")
def get_settings_(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-217, D-253: утренняя сводка на почту в 9:15 МСК — по умолчанию включена, сотрудник может отключить."""
    from ..models import User
    u = db.get(User, user.id)
    n = ((u.prefs if u else None) or {}).get("notify", {})
    return {"digest": bool(n.get("digest", True)), "digest_hour": DIGEST_HOUR, "digest_time": f"{DIGEST_HOUR}:{DIGEST_MINUTE:02d}",
            "email": (u.email if u else "")}


@router.put("/settings")
def put_settings(body: SettingsIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..models import User
    u = db.get(User, user.id)
    prefs = dict(u.prefs or {})
    n = dict(prefs.get("notify") or {})
    n["digest"] = body.digest
    prefs["notify"] = n
    u.prefs = prefs
    db.commit()
    return get_settings_(db, user)


from ..services.notify_digest import DIGEST_HOUR, DIGEST_MINUTE  # noqa: E402
