"""D-303. Правила завершения шагов сделки для всех представлений и команды done."""
DECISION_BLOCKS = frozenset({"tech_reply", "tech_register", "visa", "pricing", "negotiation_review", "catalog_approve"})


def requires_decision(block: str) -> bool:
    return block.partition(":")[0] in DECISION_BLOCKS


def visible_open_tasks(db, user, *, until=None, personal=False, with_positions=False):
    """Отобрать исполнителей в SQL. Проверить права на сделку до выдачи названия и до лимита."""
    from sqlalchemy import and_, or_, select
    from sqlalchemy.orm import selectinload
    from ..api.common import can_see_deal
    from ..models import Deal, Task

    assigned = Task.assignee_id.in_([user.id, *user.acting_for])
    if not personal:
        assigned = or_(assigned, and_(Task.assignee_id.is_(None), Task.role.in_([r.value for r in user.roles])))
    q = (select(Task, Deal).join(Deal, Deal.id == Task.deal_id)
         .where(Task.done_at.is_(None), assigned, Deal.deleted_at.is_(None)).order_by(Task.due, Task.created_at, Task.id))
    if until:
        q = q.where(Task.due <= until)
    if with_positions:
        q = q.options(selectinload(Deal.positions))
    for task, deal in db.execute(q.options(selectinload(Deal.client))):
        if not can_see_deal(user, deal):
            continue
        if task.block.partition(":")[0] in ("tech_register", "tech_reply"):
            if task.assignee_id != user.id or not user.can("tech_params"):
                continue
        yield task, deal


def notice_actor(db, user):
    """Фоновые рассылки учитывают текущие назначения, замещения и доступ к сделке."""
    from .auth import CurrentUser
    from .roles import Role
    from ..services.access_service import acting_for, deal_grants
    return CurrentUser(id=user.id, email=user.email, display_name=user.display_name,
                       roles={Role(r) for r in user.roles if r in Role._value2member_map_},
                       observer_scope=user.observer_scope or {}, acting_for=acting_for(db, user),
                       deal_grants=deal_grants(db, user))


def may_send_deal_notice(db, user, deal):
    from ..api.common import can_see_deal
    return bool(user and user.is_active and deal and can_see_deal(notice_actor(db, user), deal))


def visible_notices(db, user, query):
    """Применять до LIMIT, подсчёта непрочитанных и выдачи текста уведомления."""
    from sqlalchemy import func, select
    from sqlalchemy.orm import selectinload
    from ..api.common import can_see_deal
    from ..models import Deal, NotificationLog as N, WorkTask
    # Старые уведомления задачника не содержали deal_id, но хранят ссылку на задачу.
    # Учитываем её и для ранее созданных уведомлений, без изменения истории.
    task_deal = select(WorkTask.deal_id).where(WorkTask.id == func.substr(N.link, 10), N.link.startswith("/tasks?t=")).correlate(N).scalar_subquery()
    effective_deal = func.coalesce(N.deal_id, task_deal)
    linked = effective_deal.is_not(None)
    ids = query.where(linked).with_only_columns(effective_deal).order_by(None)
    deals = db.scalars(select(Deal).where(Deal.id.in_(ids)).options(selectinload(Deal.positions)))
    allowed = [d.id for d in deals if can_see_deal(user, d)]
    return query.where(~linked | effective_deal.in_(allowed))
