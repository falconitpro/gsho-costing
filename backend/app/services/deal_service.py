"""Операции над сделкой: нумерация, журнал, задачи, уведомления, версии, папки хранилища."""
from __future__ import annotations

import os
import tempfile
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from .. import adapters
from ..core.config import get_settings
from ..core.roles import Role
from ..core.workflow import STATUS_TITLES, DealStatus, SlaDefaults, TaskSpec, TransitionResult
from ..models import Approval, AuditLog, Deal, DealVersion, NotificationLog, Task, User
from . import settings_service
from .deal_calc import excel_meta, run_calc
from .excel_export import export_excel


DEAL_NUMBER_LOCK = 315315


def lock_deal_numbers(db: Session) -> None:
    """D-315: выдача номера сделки последовательна — два менеджера, создающие сделки одновременно, получают разные номера.
    Транзакционная блокировка держится до фиксации, поэтому второй запрос видит номер первого и берёт следующий."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": DEAL_NUMBER_LOCK})


def next_number(db: Session, year: int) -> str:
    lock_deal_numbers(db)
    # следующий номер = максимальный основной номер года + 1; дубли (D-2026-0003-1, задача 9) не учитываются,
    # пропуски в нумерации (например, после старой логики) не приводят к повтору номера
    import re
    prefix = f"D-{year}-"
    pat = re.compile(rf"^D-{year}-(\d+)$")
    nums = [int(m.group(1)) for (num,) in db.execute(select(Deal.number).where(Deal.number.like(f"{prefix}%"))).all() if (m := pat.match(num or ""))]
    removed = select(AuditLog.before).where(AuditLog.entity == "deal", AuditLog.action == "purge")
    nums.extend(int(m.group(1)) for row in db.scalars(removed) if (m := pat.match((row or {}).get("number", ""))))
    return f"{prefix}{(max(nums) if nums else 0) + 1:04d}"


def audit(db: Session, user_id: str | None, deal_id: str | None, entity: str, entity_id: str, action: str,
          before: Any = None, after: Any = None, comment: str = "") -> None:
    from fastapi.encoders import jsonable_encoder   # даты и Decimal в JSONB (плановая дата CMR в партии и т. п.)
    db.add(AuditLog(user_id=user_id, deal_id=deal_id, entity=entity, entity_id=entity_id, action=action,
                    before=jsonable_encoder(before), after=jsonable_encoder(after), comment=comment))
    # D-181: каждое действие журнала — событие в реестре изменений (без значений полей)
    from .change_events import record
    record(db, entity, entity_id, action, actor_id=user_id, deal_id=deal_id)


def sla(db: Session) -> SlaDefaults:
    d = settings_service.get(db, "sla_days")
    return SlaDefaults(logistics_days=d["logistics"], service_days=d["service"], cd_days=d["cd"], fd_days=d["fd"],
                       gd_days=d["gd"], manager_rework_days=d["manager_rework"])


def _assignee(db: Session, deal: Deal, spec: TaskSpec) -> str | None:
    by_role = {Role.MANAGER: deal.manager_id, Role.LOGISTICIAN: deal.logistician_id, Role.SERVICE_HEAD: deal.service_head_id}
    if spec.assignee_hint:
        return spec.assignee_hint
    if spec.role in by_role and by_role[spec.role]:
        u = db.get(User, by_role[spec.role])
        # исполнитель сделки — только если он активен и у него эта роль (иначе задача уходила, например, ЗГД, заполнившему
        # логистику за логиста, или отключённому сотруднику, и логист её не видел)
        if u is not None and u.is_active and spec.role.value in (u.roles or []):
            return u.id
    # первый активный пользователь с ролью (в проде — правило назначения в настройках)
    for u in db.scalars(select(User).where(User.is_active.is_(True))).all():
        if spec.role.value in (u.roles or []):
            return u.id
    return None


from . import notification_kinds as _nk  # noqa: E402,F401 — регистрирует закрытие уведомлений при выполнении задачи (D-101)
from ..core.clock import today as msk_today


# D-248: этапные задачи «живут» только в своих статусах. Когда сделка ушла со статуса, где задача имела смысл
# (КП уже отправлено, сделка проиграна, визы сброшены), задача закрывается автоматически — иначе копятся «вечные» просрочки.
# Блоки исполнения (contract, catalog, stage:*, local_option_*, plan_fact и т. п.) не трогаем — у них свой жизненный цикл.
_S = DealStatus
STAGE_TASK_STATUSES: dict[str, set] = {
    "logistics": {_S.LOGISTICS_CALC, _S.SERVICE_CALC, _S.REWORK},
    "service": {_S.LOGISTICS_CALC, _S.SERVICE_CALC, _S.REWORK},
    "pricing": {_S.CALC_READY, _S.CD_APPROVAL, _S.REWORK},
    "visa": {_S.CD_APPROVAL, _S.FD_VISA, _S.GD_VISA},
    "gd": {_S.CD_APPROVAL, _S.FD_VISA, _S.GD_VISA, _S.REWORK},
    "kp": {_S.APPROVED},
    "manager": {_S.DRAFT, _S.REWORK},
}


def stale_stage_tasks(db: Session, deal: Deal, status=None) -> list[Task]:
    """Открытые этапные задачи сделки, которые при статусе ``status`` (по умолчанию — текущем) уже не нужны."""
    st = status or deal.status
    return [t for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.done_at.is_(None))).all()
            if t.block in STAGE_TASK_STATUSES and st not in STAGE_TASK_STATUSES[t.block]]


def close_stale_stage_tasks(db: Session, deal: Deal, user_id: str | None, status=None) -> int:
    tasks = stale_stage_tasks(db, deal, status)
    now = datetime.now(timezone.utc)
    for t in tasks:
        t.done_at = now
    if tasks:
        st = (status or deal.status)
        audit(db, user_id, deal.id, "deal", deal.id, "tasks_autoclosed", {"tasks": [t.title for t in tasks]}, {"status": getattr(st, "value", st)},
              f"Закрыты задачи прежнего этапа ({len(tasks)}) — сделка перешла в статус «{STATUS_TITLES.get(st, st)}»")
    return len(tasks)


def apply_transition(db: Session, deal: Deal, tr: TransitionResult, user_id: str | None, audit_extra: dict | None = None) -> None:
    """audit_extra — дополнительные поля записи о смене статуса (например, код причины возврата).
    Журнал действий только на вставку: дописать запись после создания нельзя, поэтому поля передаются сразу."""
    before = deal.status.value
    if tr.status != deal.status:   # D-101: этап сменился — уведомления прежнего этапа (виза, расчёт готов, доработка) больше не ждут действия
        from .notification_kinds import close_stage_notices
        close_stage_notices(db, deal.id)
    deal.status = tr.status
    if tr.status.value != before:
        close_stale_stage_tasks(db, deal, user_id, tr.status)
        from .tech_tasks import transition
        transition(db, deal, before)
    audit(db, user_id, deal.id, "deal", deal.id, "status", {"status": before}, {"status": tr.status.value, **(audit_extra or {})}, tr.audit)
    if deal.approved_version_id:   # «Финансы»: прогноз утверждённого расчёта — по статусу сделки, в той же транзакции (D-126)
        from .finance.sources import sync_calculation
        db.flush()
        sync_calculation(db, deal, user_id)
    # закрываем открытые задачи того же блока
    for spec in tr.tasks:
        assignee = _assignee(db, deal, spec)
        # Заголовок — короткая подпись, полная причина перехода уже сохранена в журнале.
        title = spec.title if len(spec.title) <= 255 else spec.title[:254] + "…"
        db.add(Task(deal_id=deal.id, role=spec.role.value, assignee_id=assignee, title=title, block=spec.block, due=spec.due))
        # уведомление о задаче отправляется автоматически при её создании (_task_notifications)
    for n in tr.notifications:
        if not any(n.roles and t.role in n.roles for t in tr.tasks):
            for role in n.roles:
                for u in db.scalars(select(User).where(User.is_active.is_(True))).all():
                    if role.value in (u.roles or []):
                        notify(db, deal, u.id, n.event, n.channels, f"{deal.number}: {n.text}")


def complete_tasks(db: Session, deal: Deal, block: str | None = None, role: str | None = None) -> None:
    for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.done_at.is_(None))).all():
        if (block is None or t.block == block) and (role is None or t.role == role):
            t.done_at = datetime.now(timezone.utc)


# каналы уведомлений исполнителя (выбирают КД, ЗГД или администратор в карточке сотрудника)
CHANNELS = {"app": "в системе", "email": "e-mail", "wecom": "WeCom", "wechat": "WeChat", "telegram": "Telegram", "whatsapp": "WhatsApp",
            "max": "MAX", "sms": "SMS"}


def _channels_of(user: User | None) -> list[str]:
    chs = [("email" if c == "outlook" else c) for c in ((user.notify_channels if user else None) or ["app"])]
    return list(dict.fromkeys(["app", *chs]))


def notify(db: Session, deal: Deal | None, user_id: str | None, event: str, channels: list[str] | None, text: str, link: str | None = None,
           *, popup: bool = False, email: bool = False, snooze_until=None) -> None:
    """Уведомление исполнителю — во все каналы, выбранные в его карточке (e-mail, мессенджеры, в системе).
    Канал без подключённой интеграции записывается в журнал со статусом «ожидает подключения».
    popup — всплывающее окно в CRM (задачи и поручения); email — продублировать на почту, даже если почта не выбрана
    в карточке (решение владельца 10.12.2026; сотрудник может отключить в настройках уведомлений)."""
    user = db.get(User, user_id) if user_id else None
    # заместитель на период получает уведомления замещаемого
    if user is not None and user.deputy_id and user.deputy_id != user_id:
        from datetime import date as _date
        today = msk_today()
        if (user.deputy_from is None or user.deputy_from <= today) and (user.deputy_to is None or user.deputy_to >= today):
            dep = db.get(User, user.deputy_id)
            if dep is not None and dep.is_active:
                notify(db, deal, dep.id, event, channels, f"{text} (за {user.display_name})", link, popup=popup, email=email, snooze_until=snooze_until)
    # D-248: то же самое непрочитанное уведомление уже лежит у человека — второе не шлём ни в один канал (шум без новой информации)
    did = deal.id if deal else None
    if user_id and any(isinstance(o, NotificationLog) and o.user_id == user_id and o.channel == "app" and o.event == event and o.text == text
                       and o.deal_id == did and o.read_at is None for o in db.new):
        return
    if user_id and db.scalar(select(NotificationLog.id).where(
            NotificationLog.user_id == user_id, NotificationLog.channel == "app", NotificationLog.read_at.is_(None),
            NotificationLog.status != "read", NotificationLog.event == event, NotificationLog.text == text,
            (NotificationLog.deal_id == deal.id) if deal else NotificationLog.deal_id.is_(None)).limit(1)) is not None:
        return
    contacts = (user.contacts or {}) if user else {}
    chs = _channels_of(user)
    if email and user is not None and "email" not in chs and ((user.prefs or {}).get("notify") or {}).get("task_email", True):
        chs.append("email")
    if deal and any(ch != "app" for ch in chs):
        from ..core.task_policy import may_send_deal_notice
        if not may_send_deal_notice(db, user, deal):
            chs = ["app"]
    app_row = None
    for ch in chs:
        if ch == "wecom":   # этап C: копия в WeChat — после «в системе», через очередь с задержкой (services/wechat.py)
            continue
        row = NotificationLog(deal_id=deal.id if deal else None, user_id=user_id, event=event, channel=ch, text=text, link=link)
        if ch == "app":
            app_row = row
        try:
            if ch == "app":
                row.status = "sent"
                row.popup = popup
                row.popup_snooze_until = snooze_until if popup else None   # тихие часы: окно покажется после них
            elif ch == "email" and user:
                from ..adapters.mail import OutgoingMail
                to = [a for a in (user.email, contacts.get("extra_email")) if a]
                base = (get_settings().cors_origins or [""])[0].rstrip("/")
                link_html = f'<p><a href="{base}/deals/{deal.id}">Открыть сделку {deal.number}</a></p>' if deal and base else ""
                if link and base and not deal:
                    link_html = f'<p><a href="{base}{link}">Открыть в CRM</a></p>'
                adapters.mail().send(OutgoingMail(to=to, subject=f"[ГШО] {text[:120]}", body_html=f"<p>{text}</p>{link_html}"))
                row.status = "sent" if get_settings().mail_provider != "console" else "queued"
                if row.status == "queued":
                    row.error = "почта не подключена"
            else:
                address = {"wechat": contacts.get("wechat"), "telegram": contacts.get("telegram"), "whatsapp": contacts.get("whatsapp") or contacts.get("mobile"),
                           "max": contacts.get("max") or contacts.get("mobile"), "sms": contacts.get("mobile"), "wecom": None}.get(ch)
                row.status, row.error = "queued", ("канал не подключён" if address else "в карточке нет контакта для канала")
        except Exception as e:   # интеграция недоступна — остаётся в очереди
            row.status, row.error = "failed", str(e)[:500]
        db.add(row)
    if user is not None and app_row is not None and "wecom" in chs:
        from . import wechat
        if wechat.wanted(event, popup, email):
            wechat.enqueue(db, user, app_row, event, text, link, did, snooze_until=snooze_until if popup else None)


def notify_new_task(db: Session, task: Task) -> None:
    """Постановка задачи: уведомление исполнителю (или всем активным с ролью задачи, если исполнитель не назначен)."""
    deal = db.get(Deal, task.deal_id) if task.deal_id else None
    text = f"Новая задача{f' по сделке {deal.number}' if deal else ''}: {task.title}" + (f" (срок {task.due:%d.%m.%Y})" if task.due else "")
    if task.assignee_id:
        notify(db, deal, task.assignee_id, "task", None, text, popup=True)
        return
    for u in db.scalars(select(User).where(User.is_active.is_(True))).all():
        if task.role in (u.roles or []):
            notify(db, deal, u.id, "task", None, text, popup=True)


@event.listens_for(Session, "before_flush")
def _task_notifications(session: Session, flush_context, instances) -> None:
    """Любая новая задача (из переходов статуса, исполнения, каталога, опций РФ) — сразу уведомление исполнителю."""
    for obj in list(session.new):
        if isinstance(obj, Task) and not getattr(obj, "_notified", False):
            obj._notified = True
            if obj.block != "tech_register" and not (obj.block or "").startswith("tech_reply:"):
                notify_new_task(session, obj)


def check_overdue_tasks(db: Session, today: date | None = None) -> int:
    """Просроченные задачи: уведомление исполнителю (или всем с ролью задачи), КД и ЗГД — один раз на задачу."""
    from ..core.workflow import overdue, role_title
    today = today or msk_today()
    n = 0
    users = db.scalars(select(User).where(User.is_active.is_(True))).all()
    for t in db.scalars(select(Task).where(Task.done_at.is_(None), Task.overdue_notified.is_(False))).all():
        if not t.due or not overdue(t.due, today):
            continue
        deal = db.get(Deal, t.deal_id) if t.deal_id else None
        prefix = f"{deal.number}: " if deal else ""
        text = f"{prefix}просрочена задача «{t.display_title}» (срок {t.due:%d.%m.%Y})"
        if t.block == "tech_register" or t.block.startswith("tech_reply:"):
            from .tech_tasks import notice
            from sqlalchemy import update
            claimed = db.scalar(update(Task).where(Task.id == t.id, Task.done_at.is_(None),
                Task.due == t.due, Task.overdue_notified.is_(False)).values(overdue_notified=True).returning(Task.id))
            if not claimed:
                continue
            notice(db, t, text, "tech_late")
            n += 1
            continue
        if t.assignee_id:
            notify(db, deal, t.assignee_id, "task_overdue", None, text)
        else:
            for u in users:
                if t.role in (u.roles or []):
                    notify(db, deal, u.id, "task_overdue", None, text)
        who = next((u.display_name for u in users if u.id == t.assignee_id), "") or role_title(t.role)
        for u in users:   # руководству — КД и ЗГД
            if ({"cd", "gd"} & set(u.roles or [])) and u.id != t.assignee_id:
                # копия руководству — «для сведения» (D-101): действие за исполнителем, руководство видит просрочки в «Требует вмешательства»
                notify(db, deal, u.id, "task_overdue_team", None, f"{text} — исполнитель: {who}")
        t.overdue_notified = True
        n += 1
    return n


def ensure_folders(db: Session, deal: Deal) -> None:
    if deal.storage_folder:
        return
    st = adapters.storage()
    folder = st.deal_folder(deal.client.name, deal.requested_at.year, deal.number, "")
    st.ensure_deal_folders(folder)
    st.set_permissions(folder, "04_cost", [])   # менеджера нет в списке доступа к 04
    deal.storage_folder = folder


STEP_TITLES = {"commercial": "Коммерческая", "financial": "Финансовая", "general": "ЗГД"}


def version_approvals(db: Session, deal: Deal, before=None) -> list[dict]:
    """Визы для листа «Визы»: ступень, роль и сотрудник по-русски, дата ДД.ММ.ГГГГ."""
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    q = select(Approval).where(Approval.deal_id == deal.id)
    q = q.where(Approval.at <= before) if before is not None else q.where(Approval.reset_at.is_(None))
    out = []
    for a in db.scalars(q.order_by(Approval.at)).all():
        if before is not None and a.reset_at is not None and a.reset_at <= before:
            continue
        out.append({"step": STEP_TITLES.get(a.step, a.step), "role": a.role, "user": names.get(a.user_id, a.user_id or ""),
                    "at": a.at.strftime("%d.%m.%Y %H:%M") if a.at else "", "decision": "согласовано" if a.approved else "отказ", "comment": a.comment})
    return out


def rebuild_version_excel(db: Session, ver: DealVersion, manager: bool) -> str | None:
    """Excel версии заново по сохранённому входу и результату расчёта (те же цифры) текущим форматом выгрузки —
    файлы прежних версий скачиваются уже с исправленными подписями. Возвращает путь к файлу или None."""
    from ..calc.types import DealCalcInput, DealCalcResult
    deal = db.get(Deal, ver.deal_id)
    if deal is None or not ver.calc_input or not ver.calc_result:
        return None
    inp, res = DealCalcInput.model_validate(ver.calc_input), DealCalcResult.model_validate(ver.calc_result)
    meta = excel_meta(deal, ver.version_no, version_approvals(db, deal, before=ver.created_at))
    tmp = tempfile.mkdtemp()
    name = f"{deal.number}_расчёт_v{ver.version_no}{'_менеджер' if manager else ''}.xlsx"
    return export_excel(inp, res, os.path.join(tmp, name), meta, manager_version=manager)


def create_version(db: Session, deal: Deal, reason: str, user_id: str | None, calc_date: date | None = None) -> DealVersion:
    """Фиксирует версию расчёта (вход + результат + курс) и формирует Excel в двух вариантах."""
    inp, res = run_calc(db, deal, calc_date)
    deal.current_version_no += 1
    approvals = version_approvals(db, deal)
    ver = DealVersion(deal_id=deal.id, version_no=deal.current_version_no, reason=reason,
                      calc_input=inp.model_dump(mode="json"), calc_result=res.model_dump(mode="json"), created_by=user_id)
    db.add(ver)
    db.flush()
    try:
        ensure_folders(db, deal)
        meta = excel_meta(deal, ver.version_no, approvals)
        st = adapters.storage()
        with tempfile.TemporaryDirectory() as tmp:
            full = export_excel(inp, res, os.path.join(tmp, f"{deal.number}_расчёт_v{ver.version_no}.xlsx"), meta)
            mgr = export_excel(inp, res, os.path.join(tmp, f"{deal.number}_расчёт_v{ver.version_no}_менеджер.xlsx"), meta, manager_version=True)
            ver.excel_path = st.upload(full, deal.storage_folder, "04_cost", os.path.basename(full)).path
            ver.excel_manager_path = st.upload(mgr, deal.storage_folder, "01_rfq", os.path.basename(mgr)).path
    except Exception as e:   # хранилище недоступно — версия всё равно сохраняется
        audit(db, user_id, deal.id, "version", ver.id, "excel_failed", comment=str(e)[:500])
    audit(db, user_id, deal.id, "version", ver.id, "create", after={"version_no": ver.version_no, "reason": reason})
    return ver


def repair_task_assignees(db: Session) -> int:
    """Разово после старта: открытые задачи логиста / сервиса / менеджера, назначенные сотруднику без этой роли или отключённому
    (например, ЗГД, заполнившему логистику за логиста), передаются сотруднику с ролью — с уведомлением. Повтор ничего не меняет."""
    from ..core.roles import Role
    users = {u.id: u for u in db.scalars(select(User)).all()}
    fixed = 0
    for deal in db.scalars(select(Deal).where(Deal.deleted_at.is_(None))).all():
        for attr, role in (("logistician_id", Role.LOGISTICIAN), ("service_head_id", Role.SERVICE_HEAD)):
            u = users.get(getattr(deal, attr))
            if u is not None and (not u.is_active or role.value not in (u.roles or [])):
                setattr(deal, attr, None)
    for t in db.scalars(select(Task).where(Task.done_at.is_(None), Task.role.in_(("logistician", "service_head", "manager")))).all():
        if t.block == "tech_register":
            continue
        u = users.get(t.assignee_id)
        if u is not None and u.is_active and t.role in (u.roles or []):
            continue
        deal = db.get(Deal, t.deal_id)
        if deal is None:
            continue
        new = _assignee(db, deal, TaskSpec(Role(t.role), t.title, t.due, t.block))
        if new and new != t.assignee_id:
            before = t.assignee_id
            t.assignee_id = new
            audit(db, None, deal.id, "task", t.id, "reassign", {"assignee_id": before}, {"assignee_id": new}, "Исполнитель без роли задачи — передано сотруднику с ролью")
            notify_new_task(db, t)
            fixed += 1
    db.commit()
    return fixed
