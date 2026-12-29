"""D-175 (пакет A2, согласовано владельцем 26.11): «Последняя активность» на рабочем месте — только чтение.

Источник — журнал действий (audit_log), только записи по сделкам, которые сотрудник и так видит (can_see_deal),
и только понятные человеку события из белого списка. Суммы, цены и содержимое обсуждений не выводятся;
события, которые раскрывают закрытые разделы, требуют того же уровня доступа, что и сам раздел.
Задачи и поручения сюда не попадают (у них свои блоки).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Callable, Optional

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser
from ..core.workflow import STATUS_TITLES, DealStatus
from ..models import AuditLog, Deal, ExecutionStage, User
from .acceptance_service import DECISIONS

MAX_LIMIT = 50


def _d(v: Any) -> str:
    try:
        return date.fromisoformat(str(v)[:10]).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return ""


def _status(v: Any) -> str:
    try:
        return STATUS_TITLES.get(DealStatus(v), str(v))
    except ValueError:
        return str(v or "")


# (сущность, действие) → (группа доступа или None, текст события по записи журнала, хвост адреса карточки сделки)
Rule = tuple[Optional[str], Callable[[AuditLog, dict], str], str]
RULES: dict[tuple[str, str], Rule] = {
    ("deal", "create"): (None, lambda e, x: "Создана сделка", ""),
    ("deal", "status"): (None, lambda e, x: f"Статус: {_status((e.after or {}).get('status'))}", ""),
    ("deal", "rework_reason"): (None, lambda e, x: f"Возврат на доработку: {(e.after or {}).get('title', '')}".rstrip(": "), ""),
    ("deal", "contract_step"): ("legal_docs", lambda e, x: f"Договор: {(e.after or {}).get('step', 'шаг')}{' — выполнено' if (e.after or {}).get('done') else ''}", "?tab=legal"),
    ("deal", "payment_terms"): ("payment_terms", lambda e, x: "Изменены условия оплаты", ""),
    ("version", "create"): (None, lambda e, x: "Сформирован расчёт" + (f", версия {(e.after or {})['version_no']}" if (e.after or {}).get('version_no') else ""), "?tab=pricing"),
    ("position", "create"): (None, lambda e, x: f"Добавлена позиция {(e.after or {}).get('model', '')}".rstrip(), ""),
    ("negotiation", "negotiation_step"): ("price", lambda e, x: f"Переговоры: шаг {(e.after or {}).get('no', '')}".rstrip(), "/negotiation"),
    ("execution_stage", "actual"): (None, lambda e, x: f"Выполнен этап «{x.get('stage', 'этап')}»", "?tab=execution"),
    ("execution_stage", "refine"): (None, lambda e, x: f"Новый срок этапа «{x.get('stage', 'этап')}» — {_d((e.after or {}).get('refined_on'))}", "?tab=execution"),
    ("acceptance_unit", "decision"): (None, lambda e, x: f"Приёмка {(e.after or {}).get('serial', '')}: {DECISIONS.get((e.after or {}).get('decision', ''), '')}".replace("  ", " "), "?tab=acceptance"),
}


def build(db: Session, user: CurrentUser, can_see: Callable[[CurrentUser, Deal], bool], limit: int = 15,
          before: Optional[datetime] = None) -> dict:
    limit = max(1, min(int(limit or 15), MAX_LIMIT))
    allowed = [k for k, (grp, _, _) in RULES.items() if grp is None or user.can(grp)]
    items: list[dict] = []
    cursor = before
    deals: dict[str, Optional[Deal]] = {}
    # читаем журнал порциями, пока не наберём нужное число видимых событий (сделки вне доступа пропускаются)
    for _ in range(8):
        q = select(AuditLog).where(AuditLog.deal_id.is_not(None), tuple_(AuditLog.entity, AuditLog.action).in_(allowed))
        if cursor is not None:
            q = q.where(AuditLog.at < cursor)
        rows = db.scalars(q.order_by(AuditLog.at.desc(), AuditLog.id.desc()).limit(limit * 6)).all()
        if not rows:
            break
        need = {r.deal_id for r in rows} - deals.keys()
        if need:
            for d in db.scalars(select(Deal).where(Deal.id.in_(need))).all():
                deals[d.id] = d if can_see(user, d) else None
            for k in need:
                deals.setdefault(k, None)
        stage_ids = {r.entity_id for r in rows if r.entity == "execution_stage"}
        stages = {s.id: s.title for s in db.scalars(select(ExecutionStage).where(ExecutionStage.id.in_(stage_ids))).all()} if stage_ids else {}
        for r in rows:
            d = deals.get(r.deal_id)
            if d is None:
                continue
            grp, text, tab = RULES[(r.entity, r.action)]
            items.append({"id": r.id, "at": r.at.isoformat() if r.at else None, "user_id": r.user_id, "kind": f"{r.entity}.{r.action}",
                          "title": text(r, {"stage": stages.get(r.entity_id, "")}),
                          "deal_id": d.id, "deal_number": d.number, "client": d.client.name if d.client else "",
                          "url": f"/deals/{d.id}{tab}"})
            if len(items) >= limit:
                break
        if len(items) >= limit:
            break
        cursor = rows[-1].at
    names = {u.id: u.display_name for u in db.scalars(select(User).where(User.id.in_({i["user_id"] for i in items if i["user_id"]}))).all()} if items else {}
    for i in items:
        uid = i.pop("user_id")
        i["author"] = names.get(uid, "") if uid else "система"
    more = len(items) >= limit
    return {"items": items, "next_before": items[-1]["at"] if more and items else None}


# ------------------------------------------------------------------ D-297: лента для ролей без реестра сделок
# Инженер — события своих нарядов; гарантия — гарантийные дела, наряды, обращения, парк; делопроизводитель — история
# документов Канцелярии; бухгалтер по зарплате — кадровые события без сумм и просмотров; бухгалтер — загрузки выписок.
# Только чтение; суммы, оплата труда и личные данные не выводятся.
OFFICE_ACTIONS = {"created": "создан", "registered": "зарегистрирован", "assigned": "назначен исполнитель", "take": "взят в работу",
                  "to_review": "передан на рассмотрение", "resolution": "резолюция", "approval_started": "отправлен на согласование",
                  "approval_approved": "согласован участником", "approved": "согласован", "numbered": "присвоен номер", "signed": "подписан",
                  "sent": "отправлен", "in_force": "вступил в силу", "acks_assigned": "назначено ознакомление", "acked": "ознакомлен",
                  "file_added": "добавлен файл", "edited": "изменён", "closed": "закрыт"}
HR_ACTIONS = {("hr_employee", "create"): "Создана карточка сотрудника", ("hr_employee", "update"): "Изменена карточка сотрудника",
              ("hr_employee", "document_upload"): "Добавлен кадровый документ", ("hr_employment", "hire"): "Приём на работу",
              ("hr_employment", "dismiss"): "Увольнение", ("hr_employment", "transfer"): "Перевод",
              ("hr_department", "create"): "Создано подразделение", ("hr_position", "create"): "Создана должность",
              ("hr_staff_slot", "create"): "Добавлена штатная единица"}
WARRANTY_ENT = {("warranty_case", None): "Гарантийное дело", ("service_request", None): "Обращение", ("client_machine", None): "Парк"}
ROLE_FEED = {"engineer": "по вашим нарядам", "warranty": "по гарантии, сервису и парку", "clerk": "по документам Канцелярии",
             "payroll": "по кадровым событиям", "accountant": "по загрузкам выписок"}


def feed_role(user: CurrentUser) -> Optional[str]:
    codes = {r.value for r in user.roles}
    if not codes or not codes <= set(ROLE_FEED):
        return None
    for k in ROLE_FEED:
        if k in codes:
            return k
    return None


def _names(db: Session, ids: set) -> dict[str, str]:
    ids = {i for i in ids if i}
    return {u.id: u.display_name for u in db.scalars(select(User).where(User.id.in_(ids))).all()} if ids else {}


def build_role(db: Session, user: CurrentUser, role: str, limit: int = 15, before: Optional[datetime] = None) -> dict:
    from ..models import Client, OfficeDoc, WarrantyCase, WorkOrder, WorkOrderEvent
    from . import work_orders as wo
    limit = max(1, min(int(limit or 15), MAX_LIMIT))
    rows: list[dict] = []
    if role == "engineer":
        q = (select(WorkOrderEvent, WorkOrder).join(WorkOrder, WorkOrder.id == WorkOrderEvent.work_order_id)
             .where(WorkOrder.engineer_id == user.id, WorkOrderEvent.result.in_(("applied", "merged"))))
        if before is not None:
            q = q.where(WorkOrderEvent.received_at < before)
        res = db.execute(q.order_by(WorkOrderEvent.received_at.desc()).limit(limit)).all()
        cl = {c.id: c.name for c in db.scalars(select(Client).where(Client.id.in_({w.client_id for _, w in res}))).all()} if res else {}
        rows = [{"id": e.id, "at": e.received_at, "user_id": e.actor_id, "kind": f"work_order.{e.kind}",
                 "title": f"Наряд: {wo.KIND_TITLES.get(e.kind, e.kind).lower()}", "deal_number": w.number, "client": cl.get(w.client_id, ""),
                 "url": f"/service?o={w.id}"} for e, w in res]
    elif role == "clerk":
        q = select(OfficeDoc)
        if not user.can("hr_payroll", 2):   # D-209: приказы с оплатой труда — только у кого доступ к оплате труда
            q = q.where(OfficeDoc.pay_restricted.is_(False))
        docs = db.scalars(q.order_by(OfficeDoc.updated_at.desc()).limit(limit * 4)).all()
        from .office import can_see as visible_document
        for d in docs:
            if d.doc_type_id and not visible_document(user, d):
                continue
            for i, h in enumerate(d.history or []):
                try:
                    at = datetime.fromisoformat(h["at"])
                except (KeyError, TypeError, ValueError):
                    continue
                if before is not None and at >= before:
                    continue
                rows.append({"id": f"{d.id}:{i}", "at": at, "user_id": h.get("by"), "kind": f"office.{h.get('action')}",
                             "title": f"Документ: {OFFICE_ACTIONS.get(h.get('action', ''), h.get('action', ''))}",
                             "deal_number": d.number or "без номера", "client": (d.subject or "")[:80], "url": f"/office?doc={d.id}"})
        rows = sorted(rows, key=lambda r: r["at"], reverse=True)[:limit]
    else:
        if role == "payroll":
            pairs = list(HR_ACTIONS)
        elif role == "accountant":
            pairs = [("finance_import", "preview"), ("finance_import", "confirm")]
        else:   # warranty
            pairs = [("warranty_case", a) for a in ("create", "stage", "update", "cost_add", "claim")] + \
                    [("service_request", a) for a in ("create", "accept", "reject")] + [("client_machine", a) for a in ("create", "update")] + \
                    [("work_order", a) for a in ("create", "assign", "close", "billing", "diagnosis")]
        q = select(AuditLog).where(AuditLog.deal_id.is_(None), tuple_(AuditLog.entity, AuditLog.action).in_(pairs))
        if role == "accountant":
            q = q.where(AuditLog.user_id == user.id)   # свои загрузки
        if before is not None:
            q = q.where(AuditLog.at < before)
        res = db.scalars(q.order_by(AuditLog.at.desc(), AuditLog.id.desc()).limit(limit)).all()
        cases = {c.id: c for c in db.scalars(select(WarrantyCase).where(WarrantyCase.id.in_({r.entity_id for r in res if r.entity == "warranty_case"}))).all()} if role == "warranty" else {}
        emps = {}
        if role == "payroll":
            from ..models import HrEmployee
            emps = {e.id: f"{e.last_name} {e.first_name}".strip() for e in db.scalars(select(HrEmployee).where(HrEmployee.id.in_({r.entity_id for r in res if r.entity == "hr_employee"}))).all()}
        wos = {w.id: w for w in db.scalars(select(WorkOrder).where(WorkOrder.id.in_({r.entity_id for r in res if r.entity == "work_order"}))).all()} if role == "warranty" else {}
        for r in res:
            if role == "payroll":
                title, obj, url = HR_ACTIONS[(r.entity, r.action)], emps.get(r.entity_id, ""), "/hr" + (f"?e={r.entity_id}" if r.entity == "hr_employee" else "")
            elif role == "accountant":
                title, obj, url = ("Выписка загружена, проверка" if r.action == "preview" else "Выписка проведена"), "", "/finance?tab=liquidity"
            elif r.entity == "warranty_case":
                c = cases.get(r.entity_id)
                title, obj = "Гарантийное дело: " + {"create": "открыто", "stage": "новый этап", "cost_add": "добавлены затраты", "claim": "претензия заводу"}.get(r.action, "изменено"), (c.number if c else "")
                url = f"/fleet/{c.machine_id}/cases/{c.id}" if c else "/fleet"
            elif r.entity == "work_order":
                w = wos.get(r.entity_id)
                title, obj, url = f"Наряд: {wo.KIND_TITLES.get(r.action, r.action).lower()}", (w.number if w else ""), (f"/service?o={w.id}" if w else "/service")
            elif r.entity == "service_request":
                title, obj, url = "Обращение: " + {"create": "зарегистрировано", "accept": "принято", "reject": "отклонено"}.get(r.action, r.action), "", "/service?tab=requests"
            else:
                title, obj, url = "Парк: " + ("добавлена машина" if r.action == "create" else "изменена машина"), "", f"/fleet/{r.entity_id}"
            rows.append({"id": r.id, "at": r.at, "user_id": r.user_id, "kind": f"{r.entity}.{r.action}", "title": title,
                         "deal_number": obj, "client": "", "url": url})
    names = _names(db, {r["user_id"] for r in rows})
    items = []
    for r in rows:
        uid = r.pop("user_id")
        at = r["at"]
        items.append({**r, "at": at.isoformat() if at else None, "deal_id": "", "author": names.get(uid, "") if uid else "система"})
    more = len(items) >= limit
    return {"items": items, "next_before": items[-1]["at"] if more and items else None, "scope": ROLE_FEED[role]}
