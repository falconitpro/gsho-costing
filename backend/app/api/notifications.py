"""Уведомления «в системе»: значок с числом непрочитанных, список за 30 дней, отметка «прочитано»."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..core.task_policy import visible_notices
from ..core.auth import CurrentUser, get_current_user
from ..db import get_db
from ..models import Deal, NotificationLog
from ..services import task_reminders as rem
from ..services import wechat
from ..services.notification_kinds import INFO_EVENTS, is_action, level

router = APIRouter(prefix="/api/notifications", tags=["notifications"])
EVENT_TITLES = {"machine_type": "Тип машины", "assignment": "Поручение", "deputy": "Замещение", "office_ack": "Канцелярия: ознакомиться", "office_due": "Канцелярия: срок", "office_review": "Канцелярия: на рассмотрение", "office_approval": "Канцелярия: на согласование", "office_approval_result": "Канцелярия: итог согласования", "office_assigned": "Канцелярия: назначено", "feed_mention": "Упоминание в обсуждении", "feed_answer": "Ответ на вопрос", "visa_escalated": "Виза передана ЗГД", "logistics_quote": "Ответ логистической компании", "task_overdue_team": "Просрочка в команде", "legal_review": "Юридическая проверка", "legal_doc": "Юридический документ",
                "factory_approval": "Поставщик на утверждение", "client_address": "Адрес клиента на утверждение", "offers_selected": "Заводы отобраны",
                "approved": "Утверждено", "contract": "Договор", "claim": "Платёж или претензия", "poa": "Доверенность", "finance_question": "Вопрос по финансам",
                "file_download_request": "Запрос на скачивание", "file_download_decision": "Скачивание файла", "waiting": "Ожидание клиента",
                "logistics_choice": "Выбор логистики", "negotiation_below_threshold": "Торги ниже порога", "self_approval": "Самоутверждение цены",
                "mirror_offer": "Предложение компании группы", "mirror_changed": "Предложение изменилось", "parts_eta": "Срок поставки ЗЧ",
                "parts_receipt": "Приёмка на склад", "parts_inventory": "Инвентаризация", "parts_margin": "КП по запчастям", "parts_to": "ТО машины",
                "markup_policy": "Наценки", "user_change": "Карточка сотрудника", "task_new": "Задача", "work_task_assigned": "Задача", "work_task_watch": "Наблюдатель задачи", "work_task_due": "Срок задачи", "work_task_done": "Задача выполнена", "task_reminder": "Напоминание о сроке", "task_overdue": "Просрочена задача", "factory_decision": "Поставщик", "user_change_decision": "Карточка сотрудника", "visa_required": "Нужна виза", "calc_ready": "Расчёт готов", "won": "Выиграна", "execution": "Исполнение", "draft_stale": "Черновик без движения", "draft_archive_warn": "Черновик уйдёт в архив", "draft_auto_archived": "Черновик в архиве", "deal_archived": "Архив", "deal_deleted": "Удаление", "task": "Задача", "task_new": "Задача", "task_overdue": "Просрочка", "legal_doc": "Документы", "acceptance": "Приёмка",
                "rework": "Доработка", "approval": "Утверждение", "parts_sla": "Запчасти", "to_reminder": "ТО машины",
                "backup": "Резервные копии", "security": "Безопасность",
                "finance_report_ready": "Финансовые отчёты",
                "access_review": "Пересмотр прав", "security_alert": "Предупреждение безопасности",
                "support_ticket_created": "Поддержка", "support_ticket_assigned": "Поддержка", "support_message_reporter": "Поддержка",
                "support_message_specialist": "Поддержка", "support_waiting_reporter": "Поддержка", "support_resolved": "Поддержка",
                "support_reopened": "Поддержка", "support_unassigned_offboard": "Поддержка"}
# куда ведёт уведомление без сделки (события эксплуатации)
EVENT_ROUTES = {"backup": "/settings?s=backup", "security": "/settings?s=security_admin", "access_review": "/settings?s=access_review",
                "security_alert": "/settings?s=security_audit", "machine_type": "/catalog?s=equipment"}


def _base(db: Session, user: CurrentUser):
    since = datetime.now(timezone.utc) - timedelta(days=30)
    q = select(NotificationLog).where(NotificationLog.user_id == user.id, NotificationLog.channel == "app", NotificationLog.at >= since)
    return visible_notices(db, user, q)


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
    now = datetime.now(timezone.utc)
    # D-217: непрочитанные срочные — первыми, дальше по времени
    rows = sorted(rows, key=lambda r: (not (r.read_at is None and level(r.event, r.text) == "urgent"),))
    cnt = unread_count(db, user)
    deals = {d.id: d.number for d in db.scalars(select(Deal).where(Deal.id.in_({r.deal_id for r in rows if r.deal_id}))).all()} if rows else {}
    return {"unread": cnt["unread"], "info_unread": cnt["info"], "urgent_unread": cnt["urgent"],
            "items": [{"id": r.id, "at": r.at.isoformat() if r.at else None, "event": r.event, "event_title": EVENT_TITLES.get(r.event, r.event),
                       "text": r.text, "deal_id": r.deal_id, "deal_number": deals.get(r.deal_id, ""), "url": r.link or EVENT_ROUTES.get(r.event), "read": r.read_at is not None, "action": is_action(r.event),
                       "level": level(r.event, r.text),
                       "snoozed_until": r.popup_snooze_until.isoformat() if r.popup_snooze_until and r.popup_snooze_until > now and r.read_at is None else None}
                      for r in rows]}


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


POPUP_DAYS = 7   # окно показывается неделю; дальше уведомление остаётся в колокольчике


@router.get("/popups")
def popups(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Всплывающие окна о задачах и поручениях: непрочитанные, не закрытые, не отложенные; свежие — первыми (до 5)."""
    now = datetime.now(timezone.utc)
    q = select(NotificationLog).where(
        NotificationLog.user_id == user.id, NotificationLog.channel == "app", NotificationLog.popup.is_(True),
        NotificationLog.read_at.is_(None), NotificationLog.popup_closed_at.is_(None),
        (NotificationLog.at >= now - timedelta(days=POPUP_DAYS)) | NotificationLog.popup_snooze_until.is_not(None),   # отложенное — и старше недели
        (NotificationLog.popup_snooze_until.is_(None)) | (NotificationLog.popup_snooze_until <= now))
    q = visible_notices(db, user, q)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(q.order_by(NotificationLog.at.desc()).limit(5)).all()   # свежие — сверху; остальные ждут в колокольчике
    deals = {d.id: d.number for d in db.scalars(select(Deal).where(Deal.id.in_({r.deal_id for r in rows if r.deal_id}))).all()} if rows else {}
    return {"total": int(total), "items": [{
        "id": r.id, "at": r.at.isoformat() if r.at else None, "event": r.event, "event_title": EVENT_TITLES.get(r.event, r.event),
        "text": r.text, "url": (f"/deals/{r.deal_id}" if r.deal_id and not r.link else r.link), "deal_number": deals.get(r.deal_id, ""),
        "level": level(r.event, r.text)} for r in rows]}


class PopupIn(BaseModel):
    ids: list[str]
    action: str = "close"          # close — закрыть окно (в колокольчике остаётся); read — прочитано; snooze — отложить;
    minutes: int = 60              # tomorrow — отложить на завтра: окно и уведомление вернутся завтра в 9:00 МСК


def tomorrow_morning(db: Session, user: CurrentUser, now: datetime) -> datetime:
    """Завтра в 9:00 МСК; если на это время у сотрудника тихие часы — после их окончания."""
    from ..core.clock import MSK
    from ..models import User
    at = datetime.combine(now.astimezone(MSK).date() + timedelta(days=1), rem.MORNING, tzinfo=MSK)
    return rem.quiet_end(rem.settings_of(db.get(User, user.id)), at) or at.astimezone(timezone.utc)


@router.post("/popups")
def popup_action(body: PopupIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if body.action not in ("close", "read", "snooze", "tomorrow") or not body.ids:
        raise HTTPException(422, "Неверное действие")
    now = datetime.now(timezone.utc)
    if body.action == "tomorrow":
        # Перенос на следующий день: уведомление снова непрочитанное и завтра всплывёт окном, даже если окна раньше не было.
        vals = {"popup": True, "popup_closed_at": None, "read_at": None, "popup_snooze_until": tomorrow_morning(db, user, now)}
    else:
        vals = {"close": {"popup_closed_at": now}, "read": {"popup_closed_at": now, "read_at": now},
                "snooze": {"popup_snooze_until": now + timedelta(minutes=max(5, min(body.minutes, 24 * 60)))}}[body.action]
    db.execute(update(NotificationLog).where(NotificationLog.user_id == user.id, NotificationLog.channel == "app",
                                             NotificationLog.id.in_(body.ids[:50])).values(**vals))
    db.commit()
    return popups(db, user)


class SettingsIn(BaseModel):
    digest: Optional[bool] = None
    task_email: Optional[bool] = None   # дублировать задачи и поручения на почту (по умолчанию — да)
    reminders: Optional[dict] = None    # этап B: day/hour/due/overdue, popups, sound, email, quiet_from/quiet_to
    wechat: Optional[dict] = None       # этап C: on, delay (0/5/15/30/60 мин)


@router.get("/settings")
def get_settings_(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-217, D-253: утренняя сводка на почту в 9:15 МСК — по умолчанию включена, сотрудник может отключить."""
    from ..models import User
    u = db.get(User, user.id)
    n = ((u.prefs if u else None) or {}).get("notify", {})
    return {"digest": bool(n.get("digest", True)), "digest_hour": DIGEST_HOUR, "digest_time": f"{DIGEST_HOUR}:{DIGEST_MINUTE:02d}",
            "task_email": bool(n.get("task_email", True)), "email": (u.email if u else ""), "reminders": rem.settings_of(u), "wechat": wechat.status_of(u)}


@router.put("/settings")
def put_settings(body: SettingsIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..models import User
    u = db.get(User, user.id)
    prefs = dict(u.prefs or {})
    n = dict(prefs.get("notify") or {})
    if body.digest is not None:
        n["digest"] = body.digest
    if body.task_email is not None:
        n["task_email"] = body.task_email
    prefs["notify"] = n
    u.prefs = prefs
    if body.reminders is not None:
        rem.save_settings(u, body.reminders)
    if body.wechat is not None:
        try:
            wechat.save_settings(u, body.wechat)
        except ValueError as e:
            raise HTTPException(422, str(e))
    db.commit()
    return get_settings_(db, user)


@router.post("/wechat/test")
def wechat_test(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Этап C: «Отправить тестовое сообщение» в WeChat — сразу, без очереди."""
    from ..models import User
    u = db.get(User, user.id)
    return wechat.send_test(u)


# ------------------------------------------------------------------ напоминания в карточке задачи и поручения (этап B)

def _rem_obj(db: Session, user: CurrentUser, kind: str, oid: str):
    o = rem.load(db, kind, oid)
    if o is None:
        raise HTTPException(404, "Задача не найдена")
    ok = user.id in rem.participants(kind, o)
    if not ok and kind == "assignment":
        from ..services.assignments import can_see
        ok = can_see(user, o)
    if not ok:
        raise HTTPException(403, "Напоминания ставят участники задачи")
    return o


@router.get("/reminders/{kind}/{oid}")
def reminders_card(kind: str, oid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return rem.card(db, user.id, kind, _rem_obj(db, user, kind, oid))


class ReminderIn(BaseModel):
    at: Optional[str] = None             # «ГГГГ-ММ-ДДTЧЧ:ММ» по Москве
    minutes: Optional[int] = None        # через N минут
    before_minutes: Optional[int] = None  # за N минут до срока
    note: str = ""


@router.post("/reminders/{kind}/{oid}", status_code=201)
def reminder_add(kind: str, oid: str, body: ReminderIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..core.clock import MSK
    from ..models import TaskReminder
    from ..services.deadlines import deadline, now_utc
    o = _rem_obj(db, user, kind, oid)
    now = now_utc()
    if body.at:
        try:
            at = datetime.fromisoformat(body.at[:16]).replace(tzinfo=MSK).astimezone(timezone.utc)
        except ValueError:
            raise HTTPException(422, "Время напоминания — ГГГГ-ММ-ДД ЧЧ:ММ")
    elif body.minutes:
        at = now + timedelta(minutes=max(1, min(body.minutes, 60 * 24 * 60)))
    elif body.before_minutes:
        dl = deadline(o.due_on, o.due_time)
        if dl is None:
            raise HTTPException(422, "У задачи нет срока")
        at = dl.astimezone(timezone.utc) - timedelta(minutes=max(1, body.before_minutes))
    else:
        raise HTTPException(422, "Укажите время напоминания")
    if at <= now:
        raise HTTPException(422, "Время напоминания уже прошло")
    if db.scalar(select(func.count()).select_from(TaskReminder).where(TaskReminder.obj_id == o.id, TaskReminder.user_id == user.id,
                                                                     TaskReminder.kind == "custom", TaskReminder.sent_at.is_(None))) >= 10:
        raise HTTPException(409, "Не больше 10 своих напоминаний по одной задаче")
    db.add(TaskReminder(obj_kind=kind, obj_id=o.id, user_id=user.id, kind="custom", remind_at=at, note=body.note.strip()[:200]))
    db.commit()
    return rem.card(db, user.id, kind, o)


@router.delete("/reminders/{kind}/{oid}/{rid}")
def reminder_del(kind: str, oid: str, rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..models import TaskReminder
    o = _rem_obj(db, user, kind, oid)
    r = db.get(TaskReminder, rid)
    if r is None or r.user_id != user.id or r.obj_id != o.id or r.kind != "custom":
        raise HTTPException(404, "Напоминание не найдено")
    db.delete(r)
    db.commit()
    return rem.card(db, user.id, kind, o)


class ReminderOffIn(BaseModel):
    off: bool


@router.put("/reminders/{kind}/{oid}/off")
def reminder_off(kind: str, oid: str, body: ReminderOffIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Не напоминать по этой задаче» — стандартные напоминания этому сотруднику не уходят; свои — остаются."""
    from ..models import TaskReminder
    o = _rem_obj(db, user, kind, oid)
    rows = db.scalars(select(TaskReminder).where(TaskReminder.obj_kind == kind, TaskReminder.obj_id == o.id,
                                                 TaskReminder.user_id == user.id, TaskReminder.kind == "off")).all()
    if body.off and not rows:
        db.add(TaskReminder(obj_kind=kind, obj_id=o.id, user_id=user.id, kind="off"))
    if not body.off:
        for r in rows:
            db.delete(r)
    db.commit()
    return rem.card(db, user.id, kind, o)


from ..services.notify_digest import DIGEST_HOUR, DIGEST_MINUTE  # noqa: E402
