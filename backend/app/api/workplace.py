"""Рабочее место — главная страница под роль: показатели, «главное сейчас», календарь дня и недели, задачи, сделки с действием,
согласования, уведомления, сроки, деньги и команда. Набор и порядок блоков — по роли; сотрудник скрывает и переставляет блоки,
ЗГД закрепляет обязательные блоки для роли."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import ROLE_TITLES, Role
from ..core.workflow import OPEN_STATUSES, STATUS_TITLES, DealStatus
from ..db import get_db
from ..models import Contract, Deal, ExecutionStage, LegalPackage, NotificationLog, PowerOfAttorney, Task, User
from ..services import draft_watch, settings_service
from ..services.deal_service import audit
from .common import can_see_deal
from ..core.task_policy import requires_decision, visible_open_tasks
from ..core.clock import msk_date

router = APIRouter(prefix="/api/workplace", tags=["workplace"])

# ------------------------------------------------------------------ блоки и их набор по ролям
BLOCKS: dict[str, str] = {
    "kpis": "Показатели", "focus": "Главное сейчас", "today": "Сегодня и неделя", "tasks": "Задачи и поручения", "deals": "Сделки — требуют действия",
    "approvals": "Ждут моего решения", "attention": "Требует вмешательства", "money": "Денежный поток", "funnel": "Воронка квартала",
    "team": "Команда · нагрузка", "notifications": "Уведомления", "deadlines": "Ближайшие сроки", "legal": "Юридический блок", "quick": "Быстрые действия",
    "briefing": "Ваши приоритеты", "todo": "Что сделать",
}
ROLE_BLOCKS: dict[str, list[str]] = {
    "manager":      ["kpis", "todo", "focus", "briefing", "today", "tasks", "deals", "funnel", "notifications", "deadlines", "quick"],
    "cd":           ["kpis", "todo", "focus", "briefing", "approvals", "today", "tasks", "deals", "funnel", "team", "attention", "notifications", "deadlines", "quick"],
    "gd":           ["kpis", "todo", "focus", "briefing", "approvals", "attention", "money", "today", "tasks", "team", "legal", "notifications", "deadlines", "quick"],
    "fd":           ["kpis", "todo", "focus", "briefing", "money", "approvals", "attention", "today", "tasks", "notifications", "deadlines", "quick"],
    "lawyer":       ["kpis", "todo", "focus", "briefing", "legal", "today", "tasks", "approvals", "notifications", "deadlines", "quick"],
    "logistician":  ["kpis", "todo", "focus", "briefing", "today", "tasks", "deals", "deadlines", "notifications", "quick"],
    "service_head": ["kpis", "todo", "focus", "briefing", "today", "tasks", "deals", "deadlines", "notifications", "quick"],
    "purchasing":   ["kpis", "todo", "focus", "briefing", "today", "tasks", "deals", "deadlines", "notifications", "quick"],
    "admin":        ["kpis", "todo", "briefing", "approvals", "today", "tasks", "notifications", "quick"],
    "observer":     ["kpis", "briefing", "deals", "funnel", "notifications"],
    "engineer":     ["kpis", "todo", "today", "tasks", "notifications", "quick"],   # D-181: без сделок и денег
    "payroll":      ["kpis", "todo", "today", "tasks", "notifications", "quick"],   # D-205: бухгалтер по зарплате — без сделок
    "intl_cn":      ["kpis", "todo", "focus", "briefing", "money", "today", "tasks", "deals", "attention", "notifications", "deadlines", "quick"],   # D-246
    "warranty":     ["kpis", "todo", "today", "tasks", "notifications", "deadlines", "quick"],   # D-257: без денег
    "accountant":   ["kpis", "todo", "today", "tasks", "notifications", "quick"],   # D-263: бухгалтер — выписки и договоры из них
    "clerk":        ["kpis", "todo", "today", "tasks", "notifications", "deadlines", "quick"],   # D-296: делопроизводитель — Канцелярия, без сделок
}
# D-097: по умолчанию на рабочем месте — «Что сделать», показатели и 1–3 блока роли; остальные скрыты (включаются в «Главная страница — блоки»).
# Раскладка версии 2: прежние личные раскладки (до D-097) один раз сбрасываются на новую.
LAYOUT_VERSION = 2
DEFAULT_SHOWN: dict[str, list[str]] = {
    "manager": ["kpis", "todo", "deals", "funnel"], "cd": ["kpis", "todo", "deals", "attention", "team"],
    "gd": ["kpis", "todo", "attention", "money", "team", "legal"], "fd": ["kpis", "todo", "money", "attention"],
    "lawyer": ["kpis", "todo", "legal"], "logistician": ["kpis", "todo", "deals"], "service_head": ["kpis", "todo", "deals"],
    "purchasing": ["kpis", "todo", "deals"], "admin": ["kpis", "todo", "approvals"], "observer": ["kpis", "deals", "funnel"],
    "engineer": ["kpis", "todo", "tasks"],
    "payroll": ["kpis", "todo", "tasks"],
    "intl_cn": ["kpis", "todo", "deals", "money"],
    "warranty": ["kpis", "todo", "tasks"],
    "accountant": ["kpis", "todo", "tasks"],
    "clerk": ["kpis", "todo", "tasks"],
}
DRAFT_STALE_DAYS = 3          # черновик без движения — напомнить менеджеру
DRAFT_STALE_LEAD_DAYS = 7     # руководителю — сводно по черновикам старше недели
APPROVAL_STATUS_ROLE = {DealStatus.CD_APPROVAL: Role.CD, DealStatus.FD_VISA: Role.FD, DealStatus.GD_VISA: Role.GD}
WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]


def _primary_role(user: CurrentUser) -> str:
    for r in (Role.GD, Role.CD, Role.FD, Role.LAWYER, Role.MANAGER, Role.LOGISTICIAN, Role.SERVICE_HEAD, Role.PURCHASING, Role.ADMIN, Role.OBSERVER, Role.ENGINEER, Role.PAYROLL, Role.INTL_CN, Role.WARRANTY, Role.ACCOUNTANT, Role.CLERK):
        if r in user.roles:
            return r.value
    return "observer"


def _fmt_money(v: Optional[float]) -> str:
    if v is None:
        return ""
    if abs(v) >= 1e6:
        return f"{v / 1e6:,.1f} млн ₽".replace(",", " ").replace(".", ",")
    return f"{v:,.0f} ₽".replace(",", " ")


def _price(d: Deal) -> Optional[float]:
    """Действующая цена сделки (D-103): после торгов и редакций КП — итог последней редакции, иначе цена КД.
    D-248: на время запроса запоминается (рабочее место ЗГД спрашивало цену одной сделки до пяти раз — 2 300 расчётов)."""
    from sqlalchemy.orm import object_session
    sess = object_session(d)
    memo = sess.info.setdefault("deal_price_memo", {}) if sess is not None else {}
    key = (d.id, d.updated_at, d.approved_version_id)
    if key in memo:
        return memo[key]
    from ..services.deal_calc import actual_offer
    from ..services.execution_service import won_variant
    v = won_variant(d) if d.variants else None
    if v is None or v.price_rub is None:
        memo[key] = None
        return None
    p = actual_offer(d, v)
    memo[key] = float(p["price_rub"]) if p.get("price_rub") is not None else None
    return memo[key]


def _deals(db: Session, user: CurrentUser) -> list[Deal]:
    rows = db.scalars(select(Deal).where(Deal.archived_at.is_(None), Deal.deleted_at.is_(None)).order_by(Deal.updated_at.desc())).all()
    return [d for d in rows if can_see_deal(user, d)]


def _equipment(d: Deal) -> str:
    poss = list(d.positions or [])
    return "; ".join(f"{int(p.qty or 1)} × {' '.join(x for x in (p.trademark or '', p.model or '') if x).strip() or p.machine_type or 'позиция'}" for p in poss[:2]) + (f" … +{len(poss) - 2}" if len(poss) > 2 else "")


def _my_tasks(db: Session, user: CurrentUser, today: date) -> list[dict]:
    out = []
    for t, d in visible_open_tasks(db, user):
        url = f"/deals/{t.deal_id}"
        if t.block == "tech_register" or t.block.startswith("tech_reply:"):
            from ..services.tech_tasks import link
            url = link(t.deal_id) if t.block == "tech_register" else f"/deals/{t.deal_id}?tab=technique&machine={t.block.split(':')[1]}"
        days = (t.due - today).days
        if t.block.startswith("local_option_install_est:"):
            url += "?tab=service&option=" + t.block.split(":",1)[1]
        out.append({"id": t.id, "can_close": not requires_decision(t.block), "url": url, "title": t.display_title, "due": t.due.isoformat(), "days_left": days, "overdue": days < 0, "deal_id": t.deal_id,
                    "deal_number": d.number if d else "", "client_name": d.client.name if d and d.client else "", "block": t.block.split(":")[0],
                    "priority": "urgent" if days < 0 else "high" if days <= 1 else "normal", "as_deputy": bool(t.assignee_id and t.assignee_id in user.acting_for)})
    return out


def _office_action_rows(db: Session, user: CurrentUser) -> list[dict]:
    from ..models import OfficeDoc
    from ..services import office as office_svc
    orows = db.scalars(select(OfficeDoc).where(OfficeDoc.kind != "out", OfficeDoc.status.in_(("registered", "assigned", "in_work"))).order_by(OfficeDoc.due_on)).all()
    office_items = [{"id": d.id, "number": d.number, "subject": d.subject, "counterparty": d.counterparty, "due_on": d.due_on,
                     "verb": "Ответить на письмо" if d.kind == "in" else "Исполнить"}
                    for d in orows if (d.executor_id == user.id or user.id in (d.co_executor_ids or [])) and office_svc.can_see(user, d)][:50]
    for d in db.scalars(select(OfficeDoc).where(OfficeDoc.status == "review", OfficeDoc.reviewer_id == user.id)).all():   # D-130
        if not office_svc.can_see(user, d):
            continue
        office_items.append({"id": d.id, "number": d.number, "subject": d.subject, "counterparty": d.counterparty, "due_on": d.due_on,
                             "verb": "Рассмотреть, наложить резолюцию"})
    for d in db.scalars(select(OfficeDoc).where(OfficeDoc.status.in_(("signed", "in_force")), cast(OfficeDoc.acks, String).like(f'%"{user.id}"%'))).all():   # D-140
        a = office_svc.acked_by(d, user.id)
        if a is not None and not a.get("acked_at") and office_svc.can_see(user, d):
            office_items.append({"id": d.id, "number": d.number, "subject": d.subject, "counterparty": office_svc.KINDS.get(d.kind, ""), "due_on": None,
                                 "verb": "Ознакомиться"})
    for d in db.scalars(select(OfficeDoc).where(OfficeDoc.status == "approval")).all():
        if office_svc.is_approver(db, d, user) and office_svc.can_see(user, d):
            office_items.append({"id": d.id, "number": "", "subject": d.subject, "counterparty": office_svc.KINDS.get(d.kind, ""), "due_on": None,
                                 "verb": "Согласовать"})
    return office_items


def _todo(user: CurrentUser, today: date, tasks: list[dict], approvals: list[dict], open_deals: list[Deal], events: list[dict], idle: dict[str, int] | None = None,
          questions: list[dict] | None = None, office: list[dict] | None = None, work: list | None = None) -> list[dict]:
    """Лента «Что сделать»: решения, задачи, сроки и черновики без движения — без повторов, по срочности.
    Задача по сделке, которая уже ждёт решения (виза / утверждение), не дублируется; срок КП — только если по сделке нет задачи."""
    items: list[dict] = []
    appr_deals = {a.get("deal_id") for a in approvals if a.get("deal_id")}
    for a in approvals:
        waited = None
        try:
            waited = (today - datetime.fromisoformat(a["waiting_since"]).date()).days if a.get("waiting_since") else None
        except ValueError:
            pass
        items.append({"kind": "decision", "title": a["title"], "sub": a["sub"], "url": a["url"], "action": "Рассмотреть", "tone": a.get("tone") or "warn",
                      "due": None, "days_left": None, "overdue": False, "when": "ждёт решения" + (f" {waited} дн." if waited else ""), "task_id": None, "rank": 1})
    task_deals = set()
    for t in tasks:
        task_deals.add(t["deal_id"])
        if t["deal_id"] in appr_deals and t.get("block") in ("visa", "pricing", "gd"):
            continue
        dl = t["days_left"]
        when = f"просрочено {-dl} дн." if dl < 0 else "сегодня" if dl == 0 else "завтра" if dl == 1 else f"до {t['due'][8:10]}.{t['due'][5:7]}"
        items.append({"kind": "task", "title": t["title"], "sub": f"{t['deal_number']} {t['client_name']}".strip() + (" · замещение" if t.get("as_deputy") else ""),
                      "url": t.get("url") or f"/deals/{t['deal_id']}", "action": "Открыть", "tone": "bad" if dl < 0 else "warn" if dl <= 1 else "info",
                      "due": t["due"], "days_left": dl, "overdue": dl < 0, "when": when, "task_id": t["id"], "can_close": t["can_close"], "rank": 0 if dl < 0 else 2})
    for e in events:
        if e["kind"] == "task" or (e["kind"] == "kp" and any(e["url"].endswith(x) for x in task_deals)):
            continue
        dl = (date.fromisoformat(e["on"]) - today).days
        if dl > 7:
            continue
        items.append({"kind": e["kind"], "title": e["title"], "sub": e["sub"], "url": e["url"], "action": "Открыть", "tone": e["tone"] if dl > 0 else "warn",
                      "due": e["on"], "days_left": dl, "overdue": False, "when": "сегодня" if dl == 0 else "завтра" if dl == 1 else f"{e['on'][8:10]}.{e['on'][5:7]}", "task_id": None, "rank": 2})
    for d in open_deals:
        if d.status != DealStatus.DRAFT or not d.updated_at or not (d.manager_id == user.id or d.manager_id in user.acting_for):
            continue
        # движение — по сделке, позициям, предложениям, файлам и ленте (то же правило, что у напоминаний и автоархива)
        age = (idle or {}).get(d.id, (today - msk_date(d.updated_at)).days)
        if age >= DRAFT_STALE_DAYS:
            left = draft_watch.WARN_DAYS + 1 - age
            hint = "отправьте на расчёт или в архив" if left > 7 else f"через {left} дн. уйдёт в архив" if left > 1 else "завтра уйдёт в архив" if left == 1 else "уходит в архив"
            items.append({"kind": "draft", "title": f"Черновик {d.number} · {d.client.name if d.client else ''}", "sub": " · ".join(x for x in (_equipment(d), hint) if x),
                          "url": f"/deals/{d.id}", "action": "Открыть", "tone": "warn" if age < 14 else "bad", "due": None, "days_left": None, "overdue": False,
                          "when": f"{age} дн. без движения", "task_id": None, "rank": 3})
    for q in questions or []:   # D-127: мои вопросы в обсуждениях сделок, ответа на которые ещё нет
        dl = (q["due_on"] - today).days if q["due_on"] else None
        when = "" if dl is None else f"просрочено {-dl} дн." if dl < 0 else "сегодня" if dl == 0 else "завтра" if dl == 1 else f"до {q['due_on']:%d.%m}"
        items.append({"kind": "question", "title": f"Ждём ответа: {q['body'][:80]}", "sub": f"{q['deal_number']} · {q['section_title']}",
                      "url": f"/deals/{q['deal_id']}?tab=feed", "action": "Открыть", "tone": "bad" if dl is not None and dl < 0 else "info",
                      "due": q["due_on"].isoformat() if q["due_on"] else None, "days_left": dl, "overdue": bool(dl is not None and dl < 0), "when": when,
                      "task_id": None, "rank": 0 if dl is not None and dl < 0 else 2})
    for o in office or []:   # D-128: документы Канцелярии, где я исполнитель
        dl = (o["due_on"] - today).days if o["due_on"] else None
        when = "" if dl is None else f"просрочено {-dl} дн." if dl < 0 else "сегодня" if dl == 0 else "завтра" if dl == 1 else f"до {o['due_on']:%d.%m}"
        items.append({"kind": "office", "title": f"{o['verb']}: {o['subject'][:80]}", "sub": " · ".join(x for x in (o["number"], o["counterparty"]) if x),
                      "url": f"/office?doc={o['id']}", "action": "Открыть", "tone": "bad" if dl is not None and dl < 0 else "warn" if dl is not None and dl <= 1 else "info",
                      "due": o["due_on"].isoformat() if o["due_on"] else None, "days_left": dl, "overdue": bool(dl is not None and dl < 0), "when": when,
                      "task_id": None, "rank": 0 if dl is not None and dl < 0 else 2})
    for w in work or []:   # D-298: задачи раздела «Задачи» — мне и свои, со сроком на неделю
        dl = (w.due_on - today).days
        when = f"просрочено {-dl} дн." if dl < 0 else "сегодня" if dl == 0 else "завтра" if dl == 1 else f"до {w.due_on:%d.%m}"
        items.append({"kind": "work_task", "title": w.title[:120], "sub": f"задача №{w.seq}" + (f" · {w.project}" if w.project else ""),
                      "url": f"/tasks?t={w.id}", "action": "Открыть", "tone": "bad" if dl < 0 else "warn" if dl <= 1 else "info",
                      "due": w.due_on.isoformat(), "days_left": dl, "overdue": dl < 0, "when": when, "task_id": None, "rank": 0 if dl < 0 else 2})
    items.sort(key=lambda x: (x["rank"], x["days_left"] if x["days_left"] is not None else 99, x["title"]))
    for x in items:
        x.pop("rank")
    return items


def _action_for(d: Deal, user: CurrentUser, today: date, tasks_by_deal: dict[str, list[dict]]) -> tuple[str, str]:
    """Что сделать по сделке и тон (bad / warn / info / ok)."""
    ts = tasks_by_deal.get(d.id) or []
    over = [t for t in ts if t["overdue"]]
    if over:
        return f"{over[0]['title']} — просрочено {-over[0]['days_left']} дн.", "bad"
    if d.status in OPEN_STATUSES and d.kp_due:
        left = (d.kp_due - today).days
        if left < 0:
            return f"срок КП прошёл {-left} дн. назад", "bad"
        if left <= 3:
            return f"КП до {d.kp_due:%d.%m}" + (" — сегодня" if left == 0 else f" — через {left} дн."), "warn"
    if ts:
        return ts[0]["title"] + (f" — до {ts[0]['due'][8:10]}.{ts[0]['due'][5:7]}" if ts[0]["due"] else ""), "info"
    if d.status == DealStatus.KP_SENT:
        exp = d.decision_expected_on
        return "ждём решение клиента" + (f" до {exp:%d.%m}" if exp else ""), "info"
    if d.status == DealStatus.REWORK:
        return "доработать расчёт и отправить повторно", "warn"
    return "", ""


def build(db: Session, user: CurrentUser, executive: bool = False) -> tuple[dict, dict]:
    """Рабочее место без сводки и данные для неё (те же, уже отфильтрованные по правам списки) — для /api/workplace и /api/briefing."""
    now = datetime.now(timezone.utc)
    local = now + timedelta(hours=3)          # московское время: дата и приветствие — по нему, а не по UTC сервера
    today = local.date()
    role = _primary_role(user)
    u = db.get(User, user.id)
    names = {x.id: x.display_name for x in db.scalars(select(User)).all()}
    fin = user.can("finance_analytics")
    lead = user.has(Role.CD, Role.GD, Role.FD)
    deals = _deals(db, user)
    open_deals = [d for d in deals if d.status in OPEN_STATUSES]
    _drafts = [d for d in open_deals if d.status == DealStatus.DRAFT]
    _acts = draft_watch.last_activity(db, [d.id for d in _drafts])
    idle = {d.id: draft_watch.idle_days(_acts[d.id], now) for d in _drafts if d.id in _acts}   # дни без движения черновика
    from ..services import parts_deals
    parts = parts_deals.rows(db, user)
    mine_parts = [p for p in parts if user.has(Role.CD, Role.GD, Role.FD, Role.OBSERVER) or p["manager_id"] == user.id or p["manager_id"] in user.acting_for]
    open_parts = [p for p in parts if p["block"] == "work"]
    my_open_parts = [p for p in open_parts if role != "manager" or p["manager_id"] == user.id or p["manager_id"] in user.acting_for]
    exec_deals = [d for d in deals if d.status in (DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION)]
    tasks = _my_tasks(db, user, today)
    tasks_by_deal: dict[str, list[dict]] = {}
    for t in tasks:
        tasks_by_deal.setdefault(t["deal_id"], []).append(t)
    overdue_tasks = [t for t in tasks if t["overdue"]]

    # этапы исполнения (сроки, отставания)
    stages: dict[str, list[ExecutionStage]] = {}
    if exec_deals:
        for s in db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id.in_([d.id for d in exec_deals]))).all():
            stages.setdefault(s.deal_id, []).append(s)
    exec_rows = []
    for d in exec_deals:
        sts = stages.get(d.id) or []
        open_ = sorted((s for s in sts if not s.actual_on and (s.refined_on or s.planned_on)), key=lambda s: (s.refined_on or s.planned_on))
        if not sts:
            continue
        nxt = open_[0] if open_ else None
        delay = max([((s.actual_on or s.refined_on or s.planned_on) - s.baseline_on).days for s in sts if s.baseline_on and (s.actual_on or s.refined_on or s.planned_on)], default=0)
        exec_rows.append({"deal": d, "next": nxt, "overdue": sum(1 for s in open_ if (s.refined_on or s.planned_on) < today), "delay": delay, "done": sum(1 for s in sts if s.actual_on), "total": len(sts), "stages": sts})

    # ---------------- календарь: сегодня + неделя + ближайшие 14 дней
    events: list[dict] = []
    for t in tasks:
        due = date.fromisoformat(t["due"])
        if today <= due <= today + timedelta(days=14):
            events.append({"on": due.isoformat(), "time": "", "title": t["title"], "sub": f"Задача · {t['deal_number']} {t['client_name']}".strip(), "tone": "warn" if due == today else "info", "url": f"/deals/{t['deal_id']}", "kind": "task"})
    for d in open_deals:
        if d.kp_due and today <= d.kp_due <= today + timedelta(days=14):
            events.append({"on": d.kp_due.isoformat(), "time": "", "title": f"Срок КП — {d.number}", "sub": f"{d.client.name if d.client else ''} · {STATUS_TITLES.get(d.status, '')}", "tone": "warn", "url": f"/deals/{d.id}", "kind": "kp"})
        if d.decision_expected_on and today <= d.decision_expected_on <= today + timedelta(days=14):
            events.append({"on": d.decision_expected_on.isoformat(), "time": "", "title": f"Решение клиента — {d.number}", "sub": d.client.name if d.client else "", "tone": "info", "url": f"/deals/{d.id}", "kind": "decision"})
    for r in exec_rows:
        for s in r["stages"]:
            on = s.refined_on or s.planned_on
            if on and not s.actual_on and today <= on <= today + timedelta(days=14):
                events.append({"on": on.isoformat(), "time": "", "title": f"{s.title} — {r['deal'].number}", "sub": (r["deal"].client.name if r["deal"].client else "") + (f" · {_fmt_money(float(s.amount))} {s.currency}" if s.amount and fin else ""), "tone": "ok", "url": f"/deals/{r['deal'].id}?tab=execution", "kind": "stage"})
    poas = []
    if user.can("legal_profiles") or user.can("legal_docs"):
        poas = db.scalars(select(PowerOfAttorney).where(PowerOfAttorney.status == "active")).all()
        for p in poas:
            if p.valid_to and today <= p.valid_to <= today + timedelta(days=30):
                events.append({"on": p.valid_to.isoformat(), "time": "", "title": f"Истекает доверенность {p.number}", "sub": (p.attorney or {}).get("full_name", ""), "tone": "warn", "url": "/legal?tab=poa", "kind": "poa"})
    from ..services.legal_contracts import inbox as contracts_inbox
    cin = contracts_inbox(db, user)
    for x in cin["expiring"]:
        if x["days"] >= 0:
            events.append({"on": x["valid_to"], "time": "", "title": f"Истекает договор {x['number']}", "sub": x["cp_name"] + (" · автопролонгация" if x["auto_renew"] else ""), "tone": "warn", "url": x["url"], "kind": "contract"})
    from ..models import ContractClaim
    from ..services import legal_claims as lclaims
    claims = db.scalars(select(ContractClaim).where(ContractClaim.status.in_(lclaims.OPEN))).all() if user.has(Role.LAWYER, Role.CD, Role.GD, Role.FD) else []
    for cl in claims:
        if cl.answer_due and cl.status in ("sent", "received") and today <= cl.answer_due <= today + timedelta(days=14):
            events.append({"on": cl.answer_due.isoformat(), "time": "", "title": f"Срок ответа на претензию {cl.number}", "sub": "исходящая" if cl.direction == "outgoing" else "входящая — ответить", "tone": "warn", "url": f"/legal?tab=claims&open={cl.id}", "kind": "claim"})
    events.sort(key=lambda e: (e["on"], e["time"], e["title"]))
    today_events = [e for e in events if e["on"] == today.isoformat()]
    monday = today - timedelta(days=today.weekday())
    week = []
    for i in range(7):
        dd = monday + timedelta(days=i)
        week.append({"date": dd.isoformat(), "wd": WEEKDAYS[i], "day": dd.day, "today": dd == today, "count": sum(1 for e in events if e["on"] == dd.isoformat()),
                     "tones": sorted({e["tone"] for e in events if e["on"] == dd.isoformat()})})
    upcoming = [e for e in events if e["on"] > today.isoformat()][:8]

    # ---------------- сделки с действием
    deal_rows = []
    for d in open_deals + [r["deal"] for r in exec_rows]:
        action, tone = _action_for(d, user, today, tasks_by_deal)
        r = next((x for x in exec_rows if x["deal"].id == d.id), None)
        if r is not None and not action:
            if r["overdue"]:
                action, tone = f"этап просрочен: {r['next'].title}" if r["next"] else "просроченные этапы", "bad"
            elif r["next"] and (r["next"].refined_on or r["next"].planned_on) <= today + timedelta(days=7):
                action, tone = f"{r['next'].title} — {(r['next'].refined_on or r['next'].planned_on):%d.%m}", "info"
        if not action and not lead:
            continue
        deal_rows.append({"id": d.id, "number": d.number, "client_name": d.client.name if d.client else "", "site": d.site, "equipment": _equipment(d), "status": d.status.value,
                          "status_title": STATUS_TITLES.get(d.status, d.status.value), "price_rub": _price(d) if fin else None, "manager_name": names.get(d.manager_id, ""),
                          "action": action, "tone": tone, "exec": {"done": r["done"], "total": r["total"], "delay": r["delay"]} if r else None, "priority": d.priority})
    for p in my_open_parts:
        age = (today - parts_deals.as_of(p)).days
        action, tone = ("машина стоит — срочно подобрать и отправить КП", "bad") if p["urgent"] and p["stage"] in ("request", "calc") else \
            (f"нет движения {age} дн.", "warn") if age >= 5 and p["stage"] in ("request", "calc") else ("", "")
        if not action and not lead:
            continue
        deal_rows.append({"id": p["id"], "number": p["number"], "client_name": p["client_name"], "site": "", "equipment": p["machine"] or f"{p['lines']} поз.", "status": f"parts:{p['stage']}",
                          "status_title": "ЗЧ · " + p["stage_title"], "price_rub": p["price_rub"] if fin else None, "manager_name": p["manager_name"],
                          "action": action, "tone": tone, "exec": None, "priority": "urgent" if p["urgent"] else "normal", "url": p["url"]})
    rank = {"bad": 0, "warn": 1, "info": 2, "ok": 3, "": 4}
    deal_rows.sort(key=lambda x: (rank.get(x["tone"], 5), x["number"]))
    deal_rows = deal_rows[:8]

    # ---------------- согласования
    approvals: list[dict] = []
    for d in open_deals:
        need = APPROVAL_STATUS_ROLE.get(d.status)
        if need and need in user.roles:
            v = None
            from ..services.execution_service import won_variant
            v = won_variant(d) if d.variants else None
            sub = f"{_equipment(d)} · менеджер {names.get(d.manager_id, '')}"
            if fin and v is not None and v.price_rub:
                sub += f" · {_fmt_money(float(v.price_rub))}" + (f" · маржа {v.margin_pct:.1f} %" if getattr(v, 'margin_pct', None) is not None else "")
            approvals.append({"kind": "deal", "deal_id": d.id, "title": f"{'КП' if d.status == DealStatus.CD_APPROVAL else 'Виза'} {d.number} · {d.client.name if d.client else ''}", "sub": sub,
                              "url": f"/deals/{d.id}?tab=pricing", "waiting_since": d.updated_at.isoformat() if d.updated_at else None, "tone": "warn"})
    if user.has(Role.LAWYER, Role.CD, Role.GD):
        want = {"lawyer_review"} if user.has(Role.LAWYER) else set()
        if user.has(Role.CD, Role.GD):
            want.add("commercial_review")
        for p in db.scalars(select(LegalPackage).where(LegalPackage.status.in_(sorted(want))).order_by(LegalPackage.updated_at.desc())).all():
            d = db.get(Deal, p.deal_id)
            if d is None or not can_see_deal(user, d):
                continue
            from ..services.mirror_offers import can_see_mirror_docs
            if (p.snapshot or {}).get("mirror") and not can_see_mirror_docs(user):
                continue
            approvals.append({"kind": "package", "title": f"{'Закупочный' if p.kind == 'purchase' else 'Клиентский'} пакет · {d.number} · {d.client.name if d.client else ''}",
                              "sub": "на проверке юриста" if p.status == "lawyer_review" else "коммерческое согласование", "url": f"/deals/{d.id}?tab=legal", "waiting_since": p.updated_at.isoformat() if p.updated_at else None, "tone": "info"})
    for x in cin["visas"]:
        approvals.append({"kind": "contract", "title": f"Договор {x['number']} · {x['cp_name']}", "sub": "ваша виза: " + ", ".join(x["steps"]) + (f" · {_fmt_money(float(x['amount']))} {x['currency']}" if fin and x["amount"] else ""),
                          "url": x["url"], "waiting_since": x["waiting_since"], "tone": "info"})
    for cl in claims:
        t = lclaims.totals(cl)
        amt = f" · {_fmt_money(t['total'])} {cl.currency}" if fin and t["total"] else ""
        if cl.status == "signing" and user.has(Role.CD, Role.GD):
            approvals.append({"kind": "claim", "title": f"Подписать претензию {cl.number}", "sub": lclaims.subject(cl) + amt, "url": f"/legal?tab=claims&open={cl.id}", "waiting_since": cl.updated_at.isoformat() if cl.updated_at else None, "tone": "warn"})
        elif cl.status == "draft" and user.has(Role.LAWYER):
            approvals.append({"kind": "claim", "title": f"Черновик претензии {cl.number}" + (" (автоматически)" if cl.source == "auto" else ""), "sub": lclaims.subject(cl) + amt + " · проверить и передать на подпись", "url": f"/legal?tab=claims&open={cl.id}", "waiting_since": cl.created_at.isoformat() if cl.created_at else None, "tone": "info"})
    for x in cin["drafts"]:
        approvals.append({"kind": "contract", "title": f"Договор {x['number']} возвращён на доработку", "sub": x["comment"][:140], "url": x["url"], "waiting_since": x["updated_at"], "tone": "bad"})
    if user.has(Role.ADMIN, Role.GD):
        for x in db.scalars(select(User).where(User.is_active.is_(True))).all():
            pc = x.pending_changes or {}
            if pc.get("fields"):
                approvals.append({"kind": "user", "title": f"Изменение данных сотрудника · {x.display_name}", "sub": ", ".join(pc["fields"].keys()) if isinstance(pc["fields"], dict) else ", ".join(pc["fields"]), "url": "/settings?s=team", "waiting_since": pc.get("requested_at"), "tone": "info"})

    # ---------------- требует вмешательства (руководители)
    attention: list[dict] = []
    receivables: list[dict] = []
    if lead:
        for r in exec_rows:
            for s in r["stages"]:
                if s.code in ("client_advance", "client_final") and not s.actual_on:
                    on = s.refined_on or s.planned_on
                    if on and on < today:
                        receivables.append({"deal": r["deal"], "days": (today - on).days, "amount": float(s.amount or 0), "currency": s.currency, "title": s.title})
        for rc in sorted(receivables, key=lambda x: -x["days"])[:3]:
            attention.append({"title": f"{rc['title']} · {rc['deal'].client.name if rc['deal'].client else ''}" + (f" · {_fmt_money(rc['amount'])}" if fin and rc["amount"] else "") + f" — просрочен {rc['days']} дн.",
                              "sub": f"{rc['deal'].number} · менеджер {names.get(rc['deal'].manager_id, '')}", "url": f"/deals/{rc['deal'].id}?tab=execution", "tone": "bad"})
        for r in sorted((x for x in exec_rows if x["delay"] and x["delay"] > 3), key=lambda x: -x["delay"])[:3]:
            attention.append({"title": f"{r['deal'].number} · отставание от плана {r['delay']} дн.", "sub": (r["next"].title if r["next"] else "") + f" · {names.get(r['deal'].manager_id, '')}", "url": f"/deals/{r['deal'].id}?tab=execution", "tone": "warn"})
        all_over = db.scalars(select(Task).where(Task.done_at.is_(None), Task.due < today)).all()
        per: dict[str, int] = {}
        for t in all_over:
            if t.assignee_id:
                per[t.assignee_id] = per.get(t.assignee_id, 0) + 1
        if per:
            attention.append({"title": f"{len(all_over)} задач просрочено у {len(per)} сотрудников", "sub": ", ".join(f"{names.get(k, '?')} — {v}" for k, v in sorted(per.items(), key=lambda x: -x[1])[:4]), "url": "/tasks", "tone": "warn"})
        stale = [d for d in open_deals if d.status == DealStatus.DRAFT and d.updated_at and idle.get(d.id, (today - msk_date(d.updated_at)).days) >= DRAFT_STALE_LEAD_DAYS]
        if stale:
            per_m: dict[str, int] = {}
            for d in stale:
                per_m[d.manager_id] = per_m.get(d.manager_id, 0) + 1
            attention.append({"title": f"Черновиков без движения больше недели: {len(stale)}", "sub": ", ".join(f"{names.get(k, '?')} — {v}" for k, v in sorted(per_m.items(), key=lambda x: -x[1])[:4]) + " · отправить на расчёт или в архив",
                              "url": "/deals?block=work", "tone": "warn"})
        exp = [x for x in cin["expiring"]]
        if exp:
            attention.append({"title": f"Договоров истекает в 30 дней: {len(exp)}", "sub": ", ".join(f"{x['number']} ({x['cp_name']}) — {x['days']} дн." for x in exp[:3]), "url": "/legal?tab=contracts", "tone": "warn"})
        if cin["no_scan"]:
            attention.append({"title": f"Действующих договоров без подписанного скана: {len(cin['no_scan'])}", "sub": ", ".join(x["number"] for x in cin["no_scan"][:4]), "url": "/legal?tab=contracts", "tone": "warn"})
        for p in poas:
            if p.valid_to and (p.valid_to - today).days <= 30:
                attention.append({"title": f"Доверенность {p.number} истекает через {(p.valid_to - today).days} дн.", "sub": (p.attorney or {}).get("full_name", "") + " · продлить или отозвать", "url": "/legal?tab=poa", "tone": "warn"})

    # ---------------- деньги (8 недель, RUB) — у кого finance_analytics; расчёт — общий сервис «Финансов» (D-033, D-130)
    money = None
    if fin:
        from ..services.finance.cashview import workplace_money
        money = workplace_money(db, user, today, monday)

    # ---------------- воронка и команда (ГШО + заявки на запчасти — единый раздел «Сделки»)
    mine = [d for d in deals if user.has(Role.CD, Role.GD, Role.FD, Role.OBSERVER) or user.manages(d)]
    q_start = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
    from ..services.summary_overview import _status_dates, won_on
    dates = _status_dates(db, [d.id for d in mine if d.status in (DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION, DealStatus.CLOSED)], {"won", "contract"})
    won_q = [d for d in mine if (day := won_on(d, dates)) and q_start <= day <= today]
    won_q_parts = [p for p in mine_parts if p["block"] == "won" and q_start <= parts_deals.as_of(p) <= today]
    pst = lambda *st: sum(1 for p in mine_parts if p["block"] == "work" and p["stage"] in st)   # noqa: E731
    funnel = [{"code": "request", "title": "запросы", "count": sum(1 for d in mine if d.status in (DealStatus.DRAFT, DealStatus.LOGISTICS_CALC, DealStatus.SERVICE_CALC)), "parts": pst("request")},
              {"code": "calc", "title": "расчёт", "count": sum(1 for d in mine if d.status in (DealStatus.CALC_READY, DealStatus.REWORK)), "parts": pst("calc")},
              {"code": "approval", "title": "согласование", "count": sum(1 for d in mine if d.status in (DealStatus.CD_APPROVAL, DealStatus.FD_VISA, DealStatus.GD_VISA)), "parts": 0},
              {"code": "kp", "title": "КП", "count": sum(1 for d in mine if d.status in (DealStatus.APPROVED, DealStatus.KP_SENT)), "parts": pst("kp")},
              {"code": "won", "title": "выиграно", "count": len(won_q), "parts": len(won_q_parts)}]
    for f_ in funnel:
        f_["count"] += f_["parts"]
    team = []
    if user.has(Role.CD, Role.GD):
        load: dict[str, dict[str, int]] = {}
        for d in deals:
            if d.status in OPEN_STATUSES or d.status in (DealStatus.CONTRACT, DealStatus.EXECUTION):
                m = load.setdefault(d.manager_id, {"open": 0, "overdue": 0, "exec": 0})
                m["open" if d.status in OPEN_STATUSES else "exec"] += 1
        for p in parts:
            if p["block"] in ("work", "won") and p["stage"] != "closed":
                m = load.setdefault(p["manager_id"], {"open": 0, "overdue": 0, "exec": 0})
                m["open" if p["block"] == "work" else "exec"] += 1
        for t in db.scalars(select(Task).where(Task.done_at.is_(None), Task.due < today)).all():
            if t.assignee_id in load:
                load[t.assignee_id]["overdue"] += 1
        mx = max((v["open"] + v["exec"] for v in load.values()), default=1) or 1
        team = sorted([{"name": names.get(k, "?"), **v, "share": round((v["open"] + v["exec"]) / mx, 2)} for k, v in load.items() if k], key=lambda x: -(x["open"] + x["exec"]))[:8]

    # ---------------- юридическая сводка (те же доступные данные для блока и KPI)
    legal = None
    if user.has(Role.LAWYER, Role.GD):
        pk = db.scalars(select(LegalPackage.status)).all()
        legal = {"lawyer_review": sum(1 for s in pk if s == "lawyer_review"), "commercial_review": sum(1 for s in pk if s == "commercial_review"),
                 "poa_active": len(poas), "poa_expiring": sum(1 for p in poas if p.valid_to and (p.valid_to - today).days <= 30),
                 "poa_no_scan": sum(1 for p in poas if not any(f.get("kind") == "signed_scan" for f in (p.files or []))),
                 "contracts_review": db.scalar(select(func.count()).select_from(Contract).where(Contract.status.in_(("legal_review", "approval")))) or 0,
                 "contracts_signing": cin["counts"]["signing"], "contracts_expiring": cin["counts"]["expiring"], "contracts_no_scan": cin["counts"]["no_scan"], "contracts_visas": cin["counts"]["visas"],
                 "claims_open": sum(1 for cl in claims), "claims_signing": sum(1 for cl in claims if cl.status == "signing"),
                 "claims_answer_overdue": sum(1 for cl in claims if cl.answer_due and cl.answer_due < today and cl.status in ("sent", "received"))}


    # ---------------- показатели по роли
    kpis: list[dict] = []
    in_work_sum = sum(_price(d) or 0 for d in open_deals) + sum(p["price_rub"] for p in open_parts)
    won_sum = sum(_price(d) or 0 for d in won_q) + sum(p["price_rub"] for p in won_q_parts)
    urgent_parts = [p for p in my_open_parts if p["urgent"]]
    if role == "accountant":   # D-263: бухгалтер — свои задачи (договоры из выписок) и вход в «Финансы»
        kpis = [{"title": "Задачи на мне", "value": str(len(tasks)), "sub": "", "tone": "", "url": "/tasks"},
                {"title": "Просрочено задач", "value": str(len(overdue_tasks)), "sub": "", "tone": "bad" if overdue_tasks else "ok", "url": "/tasks"},
                {"title": "Финансы", "value": "→", "sub": "выписки и операции", "tone": "", "url": "/finance?tab=operations"}]
    elif role == "payroll":   # D-205: персонал и свои задачи
        from ..models import HrEmployment
        on = today   # дата по Москве, посчитана выше
        working = db.scalar(select(func.count(func.distinct(HrEmployment.employee_id))).where(
            HrEmployment.start_date <= on, (HrEmployment.end_date.is_(None)) | (HrEmployment.end_date >= on))) or 0
        kpis = [{"title": "Работают", "value": str(working), "sub": "сотрудников", "tone": "", "url": "/hr"},
                {"title": "Задачи на мне", "value": str(len(tasks)), "sub": "", "tone": "", "url": "/tasks"},
                {"title": "Просрочено задач", "value": str(len(overdue_tasks)), "sub": "", "tone": "bad" if overdue_tasks else "ok", "url": "/tasks"}]
    elif role == "engineer":   # D-181: только свои задачи; D-192: и свои наряды
        from ..models import WorkOrder
        mine = dict(db.execute(select(WorkOrder.status, func.count()).where(WorkOrder.engineer_id == user.id,
                                                                            WorkOrder.status.in_(("assigned", "in_progress", "on_hold", "ready_to_close")))
                               .group_by(WorkOrder.status)).all())
        kpis = [{"title": "Наряды в работе", "value": str(mine.get("in_progress", 0) + mine.get("on_hold", 0)),
                 "sub": f"готовы к закрытию: {mine['ready_to_close']}" if mine.get("ready_to_close") else "", "tone": "", "url": "/service"},
                {"title": "Ждут начала", "value": str(mine.get("assigned", 0)), "sub": "назначенные наряды", "tone": "warn" if mine.get("assigned") else "", "url": "/service?tab=orders"},
                {"title": "Задачи на мне", "value": str(len(tasks)), "sub": "", "tone": "", "url": "/tasks"},
                {"title": "Просрочено задач", "value": str(len(overdue_tasks)), "sub": "", "tone": "bad" if overdue_tasks else "ok", "url": "/tasks"}]
    elif role == "lawyer" and legal is not None:
        # Юристу — юридические показатели вместо общей коммерческой воронки.
        # Источники и доступ совпадают с существующим блоком «Юридический блок».
        kpis = [{"title": "Договоры на согласовании", "value": str(legal["contracts_review"]), "sub": "юридическая проверка и согласование", "tone": "warn" if legal["contracts_review"] else "ok", "url": "/legal?tab=contracts"},
                {"title": "Договоры на подписи", "value": str(legal["contracts_signing"]), "sub": "ожидают подписания", "tone": "warn" if legal["contracts_signing"] else "ok", "url": "/legal?tab=contracts"},
                {"title": "Договоры без скана", "value": str(legal["contracts_no_scan"]), "sub": "подписанные договоры", "tone": "bad" if legal["contracts_no_scan"] else "ok", "url": "/legal?tab=contracts"},
                {"title": "Претензии в работе", "value": str(legal["claims_open"]), "sub": f"просрочен ответ: {legal['claims_answer_overdue']}", "tone": "bad" if legal["claims_answer_overdue"] else "", "url": "/legal?tab=claims"},
                {"title": "Просрочено задач", "value": str(len(overdue_tasks)), "sub": "мои задачи", "tone": "bad" if overdue_tasks else "ok", "url": "/tasks"}]
    elif role == "clerk":   # D-296: делопроизводитель — документы Канцелярии в работе, просрочка, незавершённое ознакомление
        from ..models import OfficeDoc
        work = db.scalars(select(OfficeDoc).where(OfficeDoc.kind != "out", OfficeDoc.status.in_(("registered", "assigned", "in_work", "review")))).all()
        late = [d for d in work if d.due_on and d.due_on < today]
        acks = db.scalars(select(OfficeDoc).where(OfficeDoc.status.in_(("signed", "in_force")), cast(OfficeDoc.acks, String).like('%"acked_at": null%'))).all()
        kpis = [{"title": "Документы в работе", "value": str(len(work)), "sub": "зарегистрированы, на рассмотрении и исполнении", "tone": "", "url": "/office?t=control"},
                {"title": "Срок исполнения истёк", "value": str(len(late)), "sub": f"старейший — с {min(d.due_on for d in late):%d.%m}" if late else "", "tone": "bad" if late else "ok", "url": "/office?t=control"},
                {"title": "Ознакомление не завершено", "value": str(len(acks)), "sub": "приказы и распоряжения", "tone": "warn" if acks else "ok", "url": "/office?t=orders"},
                {"title": "Задачи на мне", "value": str(len(tasks)), "sub": f"просрочено {len(overdue_tasks)}" if overdue_tasks else "", "tone": "bad" if overdue_tasks else "", "url": "/tasks"}]
    elif role == "warranty":   # D-296: специалист по гарантии — гарантийные дела по этапам, без сделок и денег
        from ..models import WarrantyCase
        from ..services import warranty_cases as wc
        cases = db.scalars(select(WarrantyCase).where(WarrantyCase.stage.in_(wc.OPEN))).all()
        at_factory = [c for c in cases if c.stage in ("claim", "factory")]
        kpis = [{"title": "Гарантийные дела", "value": str(len(cases)), "sub": f"мои: {sum(1 for c in cases if c.responsible_id == user.id)}", "tone": "", "url": "/fleet"},
                {"title": "У завода", "value": str(len(at_factory)), "sub": "претензия и рассмотрение", "tone": "warn" if at_factory else "", "url": "/fleet"},
                {"title": "Задачи на мне", "value": str(len(tasks)), "sub": "", "tone": "", "url": "/tasks"},
                {"title": "Просрочено задач", "value": str(len(overdue_tasks)), "sub": "", "tone": "bad" if overdue_tasks else "ok", "url": "/tasks"}]
    elif role in ("manager", "observer", "logistician", "service_head", "purchasing"):
        kp_week = [d for d in open_deals if d.kp_due and today <= d.kp_due <= today + timedelta(days=7) and (user.manages(d) or role != "manager")]
        my_open = [d for d in open_deals if role != "manager" or user.manages(d)]
        kpis = [{"title": "Сделок в работе", "value": str(len(my_open) + len(my_open_parts)), "sub": ((_fmt_money(in_work_sum) + " · ") if fin else "") + f"ГШО {len(my_open)} · ЗЧ {len(my_open_parts)}" + (f" · машина стоит: {len(urgent_parts)}" if urgent_parts else ""), "tone": "bad" if urgent_parts else "", "url": "/deals?block=work"},
                {"title": "КП со сроком на неделе", "value": str(len(kp_week)), "sub": f"ближайшее — {min(d.kp_due for d in kp_week):%d.%m}" if kp_week else "сроков нет", "tone": "warn" if kp_week else "", "url": "/deals?block=work&sort=kp_due"},
                {"title": "Просрочено задач", "value": str(len(overdue_tasks)), "sub": f"и {sum(1 for r in exec_rows if r['overdue'])} этапов исполнения" if exec_rows else "", "tone": "bad" if overdue_tasks else "ok", "url": "/tasks"},
                {"title": "Выиграно в квартале", "value": str(len(won_q) + len(won_q_parts)), "sub": (_fmt_money(won_sum) + " · " if fin else "") + f"ГШО {len(won_q)} · ЗЧ {len(won_q_parts)}", "tone": "ok" if won_q or won_q_parts else "", "url": "/deals?block=won"}]
    else:
        board = user.has(Role.CD, Role.FD, Role.GD, Role.OBSERVER)
        kpis = [{"title": "Воронка · в работе", "value": str(len(open_deals) + len(open_parts)), "sub": (_fmt_money(in_work_sum) + " · " if fin else "") + f"ГШО {len(open_deals)} · ЗЧ {len(open_parts)}" + (f" · машина стоит: {len(urgent_parts)}" if urgent_parts else ""), "tone": "bad" if urgent_parts else "", "url": "/board" if board else "/deals?block=work"},
                {"title": "Выиграно в квартале", "value": str(len(won_q) + len(won_q_parts)), "sub": (_fmt_money(won_sum) + " · " if fin else "") + f"ГШО {len(won_q)} · ЗЧ {len(won_q_parts)}", "tone": "ok" if won_q or won_q_parts else "", "url": "/deals?block=won"},
                {"title": "Ждут решения", "value": str(len(approvals)), "sub": "согласований", "tone": "warn" if approvals else "ok", "url": "#todo"},
                ({"title": "Дебиторка просрочена", "value": str(money["receivable_count"]), "sub": (money.get("receivable_text") or _fmt_money(money["receivable_sum"])) if money["receivable_count"] else "платежей", "tone": "bad" if money["receivable_count"] else "ok", "url": money["url"]} if money else
                 {"title": "Дебиторка просрочена", "value": str(len(receivables)), "sub": "платежей", "tone": "bad" if receivables else "ok", "url": "/summary?kind=money"}) if lead else
                {"title": "Просрочено задач", "value": str(len(overdue_tasks)), "sub": "", "tone": "bad" if overdue_tasks else "ok", "url": "/tasks"},
                {"title": "Исполнение", "value": str(len(exec_rows)), "sub": f"{sum(1 for r in exec_rows if r['delay'] > 0)} с отставанием", "tone": "warn" if any(r["delay"] > 0 for r in exec_rows) else "", "url": "/summary?kind=shipments" if user.can("finance_analytics") or user.has(Role.LOGISTICIAN) else "/deals?block=won"}]

    # ---------------- главное сейчас
    focus = None
    cands = []
    for t in overdue_tasks[:1]:
        cands.append((0, {"title": t["title"], "text": f"Просрочено {-t['days_left']} дн. · {t['deal_number']} {t['client_name']}", "action": "Открыть сделку", "url": f"/deals/{t['deal_id']}", "tone": "bad"}))
    for a in approvals[:1]:
        cands.append((1, {"title": a["title"], "text": a["sub"] + " · ждёт вашего решения", "action": "Рассмотреть", "url": a["url"], "tone": "warn"}))
    for e in today_events[:1]:
        cands.append((2, {"title": e["title"], "text": e["sub"] + " · сегодня", "action": "Открыть", "url": e["url"], "tone": "warn"}))
    for a in attention[:1]:
        cands.append((3, {"title": a["title"], "text": a["sub"], "action": "Разобраться", "url": a["url"], "tone": a["tone"]}))
    for r in deal_rows[:1]:
        if r["action"]:
            cands.append((4, {"title": f"{r['number']} · {r['client_name']}", "text": r["action"], "action": "Открыть сделку", "url": f"/deals/{r['id']}", "tone": r["tone"] or "info"}))
    if cands:
        focus = sorted(cands, key=lambda x: x[0])[0][1]

    # ---------------- уведомления, юр. блок (курсы ЦБ — в шапке, /api/refs/fx-today)
    from ..core.task_policy import visible_notices
    q = select(NotificationLog).where(NotificationLog.user_id == user.id, NotificationLog.channel == "app")
    notes = db.scalars(visible_notices(db, user, q).order_by(NotificationLog.at.desc()).limit(8)).all()
    notifications = [{"id": n.id, "text": n.text, "at": n.at.isoformat() if n.at else None, "read": n.read_at is not None, "deal_id": n.deal_id, "event": n.event} for n in notes]

    # ---------------- что сделать (D-097): одна лента вместо «Главное сейчас», задач, согласований и сроков; первая строка — главное
    from ..models import FeedEntry
    from ..services.deal_feed import SECTIONS
    qrows = db.execute(select(FeedEntry, Deal.number).join(Deal, Deal.id == FeedEntry.deal_id).where(
        FeedEntry.user_id == user.id, FeedEntry.awaiting.is_(True), FeedEntry.resolved_at.is_(None), FeedEntry.deleted_at.is_(None),
        Deal.id.in_([d.id for d in deals])).order_by(FeedEntry.due_on).limit(50)).all()
    questions = [{"deal_id": e.deal_id, "deal_number": num, "body": e.body, "due_on": e.due_on, "section_title": SECTIONS.get(e.section, "")} for e, num in qrows]
    office_items = _office_action_rows(db, user)
    from ..models import WorkTask
    from ..services import work_tasks as wt_svc
    work = [w for w in wt_svc.visible_rows(db, user, wt_svc.visible_query(user.id).where(WorkTask.status.in_(wt_svc.OPEN), WorkTask.due_on.is_not(None),
                                                                      WorkTask.due_on <= today + timedelta(days=7)))
            if user.id in (w.assignee_ids or []) or (w.author_id == user.id and not w.assignee_ids)]
    todo = _todo(user, today, tasks, approvals, open_deals, events, idle, questions, office_items, work)

    # ---------------- раскладка
    default_order = ROLE_BLOCKS.get(role, ROLE_BLOCKS["observer"])
    all_required = settings_service.get(db, "workplace_blocks") or {}
    required = all_required.get(role, [])
    prefs = ((u.prefs if u else None) or {}).get("workplace", {})
    if prefs.get("v") != LAYOUT_VERSION:   # раскладка до D-097 — по умолчанию роли
        shown = DEFAULT_SHOWN.get(role, default_order)
        prefs = {"order": [], "hidden": [b for b in default_order if b not in shown]}
    saved = [b for b in (prefs.get("order") or []) if b in default_order]
    if saved and "briefing" in default_order and "briefing" not in saved:
        # новая сводка в сохранённой раскладке: один раз после «Главное сейчас», остальной порядок не трогаем (07 §2)
        at = saved.index("focus") + 1 if "focus" in saved else (saved.index("kpis") + 1 if "kpis" in saved else 0)
        saved = saved[:at] + ["briefing"] + saved[at:]
    order = saved + [b for b in default_order if b not in saved]
    hidden = [b for b in (prefs.get("hidden") or []) if b in default_order and b not in required]
    greeting = "Доброе утро" if 5 <= local.hour < 12 else "Добрый день" if 12 <= local.hour < 18 else "Добрый вечер"
    first = (user.display_name or "").split()
    out = {"user": {"name": user.display_name, "first_name": first[1] if len(first) > 1 and role != "observer" else (first[0] if first else ""), "role": role, "role_title": ROLE_TITLES.get(Role(role), role), "greeting": greeting},
            "date": {"iso": today.isoformat(), "text": f"{WEEKDAYS[today.weekday()]}, {today.day} {MONTHS[today.month - 1]}", "weekday": today.weekday()},
            "layout": {"order": order, "hidden": hidden, "required": required, "available": [{"code": b, "title": BLOCKS[b]} for b in default_order], "can_lock": user.has(Role.GD), "role_required": all_required if user.has(Role.GD) else {}, "roles": {k: ROLE_TITLES.get(Role(k), k) for k in ROLE_BLOCKS}, "role_blocks": ROLE_BLOCKS, "all_blocks": BLOCKS},
            "kpis": kpis, "focus": focus, "today": {"events": today_events, "week": week}, "upcoming": upcoming, "tasks": tasks[:10], "tasks_total": len(tasks), "tasks_overdue": len(overdue_tasks),
            "deals": deal_rows, "approvals": approvals, "todo": todo, "attention": attention, "money": money, "funnel": funnel, "team": team, "notifications": notifications, "legal": legal,
            "fin": fin, "quick": _quick(user)}
    if executive:   # D-153: новый вид рабочего места ЗГД — из тех же списков
        from ..services import executive as exec_svc
        out["executive"] = exec_svc.build(db, user, today=today, names=names, fin=fin, open_deals=open_deals, open_parts=open_parts, exec_rows=exec_rows,
                                          won_q=won_q, won_q_parts=won_q_parts, approvals=approvals, money=money, legal=legal, cin=cin, claims=claims,
                                          poas=poas, price=_price, events=events)
        out["executive"]["decisions"] = _decisions(db, user, today, names, approvals, office_items, questions)
    ctx ={"today": today, "local": local, "tasks": tasks, "approvals": approvals, "poas": poas, "cin": cin, "claims": claims, "money": money}
    return out, ctx


def _decisions(db: Session, user, today: date, names: dict, approvals: list, office_items: list, questions: list) -> list[dict]:
    """D-296: «Мои решения» на пульте — что ждёт именно моего решения, из тех же списков, что «Что сделать».
    Визы сделок, документы Канцелярии (рассмотреть, согласовать, ознакомиться), поручения на проверке и заблокированные
    (исполнитель просит помощи), вопросы в обсуждениях сделок. Новых правил нет — только группировка."""
    from ..models import Assignment as _A
    from ..services import assignments as asg
    groups: list[dict] = []

    def add(key: str, title: str, url: str, items: list[dict]) -> None:
        groups.append({"key": key, "title": title, "count": len(items), "url": url, "items": items[:4]})
    add("visas", "Визы и согласования", approvals[0]["url"] if approvals else "/board",
        [{"title": a["title"], "sub": a.get("sub", ""), "url": a["url"]} for a in approvals])
    docs = [o for o in office_items if o["verb"] in ("Рассмотреть, наложить резолюцию", "Согласовать", "Ознакомиться")]
    add("docs", "Документы: рассмотреть, согласовать, ознакомиться", "/office",
        [{"title": f"{o['number'] + ' · ' if o['number'] else ''}{o['subject']}", "sub": o["verb"], "url": f"/office?doc={o['id']}"} for o in docs])
    rows = db.scalars(asg.visible_query(user).where(_A.status.in_(("review", "blocked"))).order_by(_A.due_on)).all()
    mine = [a for a in rows if asg.role_of(user, a) & {"author", "gd"}]
    add("asg_review", "Поручения: принять результат", "/assignments?scope=all&status=review",
        [{"title": f"{a.number}: {a.title}", "sub": f"сдал {names.get(a.executor_id or a.assignee_id, '')}", "url": f"/assignments?open={a.id}"} for a in mine if a.status == "review"])
    add("asg_blocked", "Поручения: исполнитель просит помощи", "/assignments?scope=all&status=blocked",
        [{"title": f"{a.number}: {a.title}", "sub": f"заблокировано · {names.get(a.executor_id or a.assignee_id, '')}", "url": f"/assignments?open={a.id}"} for a in mine if a.status == "blocked"])
    add("questions", "Вопросы в обсуждениях сделок", "/deals",
        [{"title": f"{q['deal_number']}: {q['body'][:90]}", "sub": q["section_title"], "url": f"/deals/{q['deal_id']}?tab=feed"} for q in questions])
    return groups


# D-248: рабочее место собирается 2–4 с (пульт ЗГД — дольше): готовый ответ хранится до 60 с для сотрудника и его ролей.
# Любая успешная запись в API (POST/PUT/PATCH/DELETE, middleware в main.py) сбрасывает кэш целиком — данные не отстают
# от изменений, сделанных через систему; кэш выручает при повторных заходах и обновлениях страницы без изменений. «Обновить» — fresh=1.
import os as _os
import sys as _sys
CACHE_TTL = float(_os.environ.get("WORKPLACE_CACHE_SECONDS") or (0 if "pytest" in _sys.modules else 60))   # в тестах — без кэша
_cache: dict[tuple, tuple[float, dict]] = {}
_gen = [0]   # поколение данных: запись, случившаяся во время сборки ответа, не даст сохранить устаревший ответ


def _cached(kind: str, user: CurrentUser, fresh: bool, make):
    import copy
    import time
    import json
    from ..core.clock import today
    # Право может истечь по времени без записей в этом процессе.
    scope = json.dumps([user.observer_scope, user.perms, user.deal_grants, user.grant_levels], sort_keys=True)
    key = (kind, user.id, tuple(sorted(r.value for r in user.roles)), tuple(sorted(user.acting_for)), scope, today())
    now = time.monotonic()
    if CACHE_TTL <= 0:
        return {**make(), "cached": False}
    hit = _cache.get(key)
    if hit and not fresh and hit[0] > now:
        return {**copy.deepcopy(hit[1]), "cached": True}
    gen = _gen[0]
    out = make()
    if gen != _gen[0]:
        return {**out, "cached": False}
    if len(_cache) > 500:   # сотрудников десятки; защита от разрастания
        _cache.clear()
    _cache[key] = (now + CACHE_TTL, copy.deepcopy(out))
    return {**out, "cached": False}


def drop_cache(user_id: Optional[str] = None) -> None:
    _gen[0] += 1  # не кэшировать ответ, строящийся одновременно с точечной инвалидацией
    for k in [k for k in _cache if user_id is None or k[1] == user_id]:
        _cache.pop(k, None)


@router.get("/actions")
def workplace_actions(kind: str = "all", offset: int = 0, limit: int = 30,
                      db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Доступная очередь из исходных доменных объектов, без копирования статусов."""
    from ..services.action_items import collect
    from ..core.clock import today
    if kind not in ("all", "task", "work_task", "assignment", "office"):
        raise HTTPException(422, "Неизвестный вид действия")
    if offset < 0 or not 1 <= limit <= 100:
        raise HTTPException(422, "Недопустимый диапазон")
    rows = collect(db, user, today(), _office_action_rows(db, user))
    counts = {"all": len(rows)}
    for row in rows:
        counts[row["source_type"]] = counts.get(row["source_type"], 0) + 1
    selected = rows if kind == "all" else [r for r in rows if r["source_type"] == kind]
    return {"items": selected[offset:offset + limit], "total": len(selected), "counts": counts,
            "offset": offset, "limit": limit, "generated_at": datetime.now(timezone.utc).isoformat()}


@router.get("/executive")
def workplace_executive(fresh: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Новый вид «Пульт» рабочего места ЗГД (D-153): прежние данные + блок executive. Только ЗГД."""
    if not user.has(Role.GD):
        raise HTTPException(403, "Пульт — рабочее место заместителя генерального директора")

    def make():
        out, ctx = build(db, user, executive=True)
        out["briefing"] = briefing_block(db, user, ctx)
        out["tails"] = tails(db, user)
        db.commit()          # D-155: журнал сигналов (signal_log) обновлён при сборке очереди
        return out
    return _cached("executive", user, fresh, make)


@router.get("")
def workplace(fresh: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    def make():
        out, ctx = build(db, user)
        out["briefing"] = briefing_block(db, user, ctx)
        out["tails"] = tails(db, user)
        db.commit()          # D-155: журнал сигналов (signal_log) обновлён при сборке очереди
        return out
    return _cached("workplace", user, fresh, make)


def tails(db: Session, user: CurrentUser) -> Optional[list[dict]]:
    """«Хвосты» одной строкой (D-149 — ЗГД; D-252 — юрист, ФД, логист): что осталось доделать, со ссылками на уже
    существующие списки, без нового экрана. Каждая проверка независима: сбой одной — строки нет, остальные остаются."""
    if not user.has(Role.GD, Role.LAWYER, Role.FD, Role.LOGISTICIAN):
        return None
    import logging
    from ..models import Contract, Deal, ExecutionStage
    from ..services.finance.cashview import moscow_today
    from ..services.legal_contracts import LOCKED
    today = moscow_today()   # D-153: дата — московская, как в шапке рабочего места
    out: list[dict] = []
    seen: set[str] = set()

    def add(key: str, fn):
        if key in seen:
            return
        seen.add(key)
        try:
            out.extend(fn())
        except Exception:  # noqa: BLE001
            db.rollback()
            logging.getLogger("gsho.workplace").exception("tails %s", key)

    def stages(role: Optional[str] = None):
        q = select(ExecutionStage).join(Deal, Deal.id == ExecutionStage.deal_id).where(
            Deal.status.in_((DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION)), Deal.archived_at.is_(None), ExecutionStage.actual_on.is_(None),
            func.coalesce(ExecutionStage.refined_on, ExecutionStage.planned_on) < today)   # как «просрочено» в реестре сделок
        rows = db.scalars(q).all()
        n = sum(1 for s_ in rows if role is None or role in (s_.responsible_roles or []))
        return [{"key": "stages" if role is None else f"stages_{role}", "title": "этапов исполнения без факта после плановой даты" if role is None
                 else "моих этапов исполнения без факта после плановой даты", "value": n, "url": "/deals?block=won&flag=overdue"}]

    def no_scan():
        n = sum(1 for c in db.scalars(select(Contract).where(Contract.status.in_(LOCKED), Contract.doc_type != "amendment")).all()
                if not any(f.get("kind") == "signed_scan" for f in (c.files or [])))
        return [{"key": "no_scan", "title": "подписанных договоров без скана", "value": n, "url": "/legal?tab=contracts&flag=no_scan"}]

    def reconciliation():
        from ..models.finance import FinanceObligation, FinanceTransaction
        rec = (db.scalar(select(func.count(FinanceTransaction.id)).where(FinanceTransaction.status == "needs_reconciliation", FinanceTransaction.withdrawn_at.is_(None))) or 0) \
            + (db.scalar(select(func.count(FinanceObligation.id)).where(FinanceObligation.sync_status == "conflict")) or 0)
        return [{"key": "reconciliation", "title": "записей «требует сверки» в «Финансах»", "value": rec, "url": "/finance?tab=reconciliation"}]

    def legal():
        from ..models import ContractClaim, PowerOfAttorney
        from ..services import legal_claims as lclaims
        poas = db.scalars(select(PowerOfAttorney).where(PowerOfAttorney.status == "active")).all()
        claims = db.scalars(select(ContractClaim).where(ContractClaim.status.in_(lclaims.OPEN))).all()
        review = db.scalar(select(func.count()).select_from(Contract).where(Contract.status.in_(("legal_review", "approval")))) or 0
        return [{"key": "contracts_review", "title": "договоров на юридической проверке и согласовании", "value": review, "url": "/legal?tab=contracts"},
                {"key": "poa_no_scan", "title": "действующих доверенностей без скана", "value": sum(1 for p in poas if not any(f.get("kind") == "signed_scan" for f in (p.files or []))),
                 "url": "/legal?tab=poa"},
                {"key": "claims_overdue", "title": "претензий с истёкшим сроком ответа", "value": sum(1 for cl in claims if cl.answer_due and cl.answer_due < today and cl.status in ("sent", "received")),
                 "url": "/legal?tab=claims"}]

    def finance():
        from ..services.finance import access
        from ..services.finance import overview as fov
        o = fov.build(db, access.Visibility(db, user), today)
        return [{"key": "fin_overdue", "title": "просроченных платежей", "value": o["overdue"]["count"], "url": "/finance?tab=calendar&status=overdue"},
                {"key": "fin_no_date", "title": "платежей без даты", "value": o.get("no_date_count") or 0, "url": "/finance?tab=calendar&status=no_date"},
                {"key": "fin_stale", "title": "счетов без подтверждённого остатка", "value": len(o.get("stale_accounts") or []), "url": "/finance?tab=liquidity"}]

    def logistics():
        from ..models import Task
        n = db.scalar(select(func.count(Task.id)).where(Task.done_at.is_(None), Task.block == "logistics", Task.due < today)) or 0
        return [{"key": "logistics_late", "title": "просроченных расчётов логистики", "value": n, "url": "/tasks"}]

    def quality():
        from .data_quality import summary
        q = summary(db)
        extra = f" (мешают работе: {q['bad']})" if q["bad"] else ""
        return [{"key": "data_quality", "title": "замечаний по качеству данных" + extra,
                 "value": q["issues"], "url": "/data-quality"}]

    if user.has(Role.GD):
        add("data_quality", quality)   # D-256: за качество данных отвечает ЗГД (решение владельца 03.12)
        add("stages", stages)
        add("no_scan", no_scan)
        add("reconciliation", reconciliation)
    if user.has(Role.LAWYER):
        add("no_scan", no_scan)
        add("legal", legal)
    if user.has(Role.FD):
        from ..services.finance import access as _fa
        if _fa.can_read(user):
            add("reconciliation", reconciliation)
            add("finance", finance)
    if user.has(Role.LOGISTICIAN):
        add("logistics", logistics)
        add("stages_logistician", lambda: stages("logistician"))
    return out


def briefing_block(db: Session, user: CurrentUser, ctx: dict) -> dict:
    """Сводка «Ваши приоритеты» (07): её сбой не ломает рабочее место."""
    from ..services import briefing
    try:
        return briefing.build(db, user, ctx)
    except Exception:   # noqa: BLE001
        import logging
        logging.getLogger("gsho.briefing").exception("briefing failed")
        return {"error": True, "generated_at": datetime.now(timezone.utc).isoformat(), "items": [], "warnings": ["Сводка сейчас не рассчитана — попробуйте обновить"]}


def _quick(user: CurrentUser) -> list[dict]:
    q = []
    if user.has(Role.MANAGER, Role.CD, Role.GD):
        q += [{"title": "Новый расчёт", "url": "/deals?new=1"}, {"title": "Новый клиент", "url": "/counterparties?type=clients&new=1"}]
    if user.has(Role.MANAGER, Role.SERVICE_HEAD, Role.PURCHASING, Role.CD, Role.GD):
        q.append({"title": "Заявка на запчасти", "url": "/deals?new=1&new_type=parts"})
    if user.has(Role.LOGISTICIAN):
        q.append({"title": "Отгрузки", "url": "/summary?kind=shipments"})
    if user.has(Role.FD, Role.GD):
        q.append({"title": "Деньги", "url": "/summary?kind=money"})
    from ..services.finance.access import can_read as fin_section
    if fin_section(user):
        q.append({"title": "Финансы", "url": "/finance"})
    if user.has(Role.LAWYER, Role.GD, Role.FD):
        q.append({"title": "Доверенность", "url": "/legal?tab=poa"})
    if user.has(Role.CLERK):   # D-296: делопроизводитель — журналы Канцелярии
        q += [{"title": "Входящие", "url": "/office?t=in"}, {"title": "Исходящие", "url": "/office?t=out"}, {"title": "На контроле", "url": "/office?t=control"}]
    if user.has(Role.WARRANTY):
        q += [{"title": "Парк техники", "url": "/fleet"}, {"title": "Сервис", "url": "/service"}]
    if not all(r in (Role.ENGINEER, Role.PAYROLL, Role.CLERK, Role.WARRANTY) for r in user.roles):   # D-181, D-205: договоров инженер и бухгалтер по зарплате не видят; D-296: и делопроизводителю/гарантии не нужно
        q.append({"title": "Договор", "url": "/legal?tab=contracts&new=1"})
    q.append({"title": "Мои задачи", "url": "/tasks"})
    return q[:5] + q[-2:] if len(q) > 7 else q


class LayoutIn(BaseModel):
    order: list[str] = []
    hidden: list[str] = []


@router.put("/layout")
def save_layout(body: LayoutIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Личная раскладка: порядок и скрытые блоки (закреплённые ЗГД блоки скрыть нельзя)."""
    u = db.get(User, user.id)
    role = _primary_role(user)
    allowed = set(ROLE_BLOCKS.get(role, []))
    required = set((settings_service.get(db, "workplace_blocks") or {}).get(role, []))
    prefs = dict(u.prefs or {})
    prefs["workplace"] = {"order": [b for b in body.order if b in allowed], "hidden": [b for b in body.hidden if b in allowed and b not in required], "v": LAYOUT_VERSION}
    u.prefs = prefs
    db.commit()
    drop_cache(user.id)   # D-248: раскладка изменилась — без кэша
    return prefs["workplace"]


class RoleBlocksIn(BaseModel):
    role: str
    required: list[str]


@router.put("/role-blocks")
def save_role_blocks(body: RoleBlocksIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """ЗГД закрепляет обязательные блоки для роли."""
    if not user.has(Role.GD):
        raise HTTPException(403, "Обязательные блоки по ролям задаёт ЗГД")
    if body.role not in ROLE_BLOCKS:
        raise HTTPException(422, "Неизвестная роль")
    cur = dict(settings_service.get(db, "workplace_blocks") or {})
    cur[body.role] = [b for b in body.required if b in ROLE_BLOCKS[body.role]]
    settings_service.set_value(db, "workplace_blocks", cur, user.id, comment=f"роль {body.role}")
    audit(db, user.id, None, "settings", "workplace_blocks", "update", after=cur)
    db.commit()
    drop_cache()   # D-248: раскладка изменилась — без кэша
    return cur


CONV_STAGES = [("request", "Запрос"), ("calc", "Расчёт готов"), ("kp", "КП отправлено"), ("won", "Выиграна")]
_CONV_RANK = {DealStatus.DRAFT: 0, DealStatus.LOGISTICS_CALC: 0, DealStatus.SERVICE_CALC: 0, DealStatus.CALC_READY: 1, DealStatus.REWORK: 1,
              DealStatus.CD_APPROVAL: 1, DealStatus.FD_VISA: 1, DealStatus.GD_VISA: 1, DealStatus.APPROVED: 1, DealStatus.KP_SENT: 2,
              DealStatus.WON: 3, DealStatus.CONTRACT: 3, DealStatus.EXECUTION: 3, DealStatus.CLOSED: 3}


@router.get("/executive/analytics")
def executive_analytics(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-296: вкладка «Аналитика» пульта — конверсия по этапам (сделки ГШО за 12 месяцев) и нагрузка сервиса.
    Этап «достигнут», если сделка в нём была по журналу смен статуса или находится в нём/дальше сейчас.
    Проигранные и отменённые учитываются на том этапе, до которого дошли. Только чтение существующих данных."""
    from ..models import AuditLog, ServiceRequest, WarrantyClaim, WorkOrder
    from ..services.warranty_deadlines import answer_summary
    from ..services import work_orders as wo
    if not user.has(Role.GD):
        raise HTTPException(403, "Аналитика пульта — рабочее место ЗГД")
    today = msk_date(datetime.now(timezone.utc))
    since = today - timedelta(days=365)
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    deals = db.scalars(select(Deal).where(Deal.deleted_at.is_(None), Deal.requested_at >= since)).all()
    ids = [d.id for d in deals]
    reached: dict[str, int] = {d.id: _CONV_RANK.get(d.status, 0) for d in deals}
    if ids:
        for did, after in db.execute(select(AuditLog.deal_id, AuditLog.after).where(AuditLog.entity == "deal", AuditLog.action == "status",
                                                                                     AuditLog.deal_id.in_(ids))).all():
            st = (after or {}).get("status") if isinstance(after, dict) else None
            try:
                reached[did] = max(reached[did], _CONV_RANK.get(DealStatus(st), 0))
            except (ValueError, KeyError):
                continue
    counts = [sum(1 for r in reached.values() if r >= i) for i in range(len(CONV_STAGES))]
    conv = []
    for i, (code, title) in enumerate(CONV_STAGES):
        prev = counts[i - 1] if i else None
        conv.append({"code": code, "title": title, "count": counts[i],
                     "pct": (round(100 * counts[i] / prev) if prev else None) if i else None})
    lost = sum(1 for d in deals if d.status in (DealStatus.LOST, DealStatus.CANCELLED))
    # нагрузка сервиса: открытые наряды по инженерам, просрочка плана, обращения без наряда
    now = datetime.now(timezone.utc)
    open_wo = db.scalars(select(WorkOrder).where(WorkOrder.status.notin_(tuple(wo.FINAL)))).all()
    by: dict[str, dict] = {}
    for w in open_wo:
        k = w.engineer_id or ""
        r = by.setdefault(k, {"engineer": names.get(k, "") if k else "не назначен", "open": 0, "in_progress": 0, "overdue": 0})
        r["open"] += 1
        r["in_progress"] += 1 if w.status == "in_progress" else 0
        r["overdue"] += 1 if w.planned_end and w.planned_end < now else 0
    req_new = db.scalar(select(func.count(ServiceRequest.id)).where(ServiceRequest.status == "new")) or 0
    req_down = db.scalar(select(func.count(ServiceRequest.id)).where(ServiceRequest.status.in_(("new", "accepted")), ServiceRequest.machine_down.is_(True))) or 0
    waiting = db.execute(select(WarrantyClaim.status, WarrantyClaim.answer_due).where(WarrantyClaim.status == "sent"))
    warranty = answer_summary(waiting, today)
    # D-301: переносы сроков — поручения (все, ЗГД их видит) и задачи раздела «Задачи», которые видит ЗГД (личные задачи
    # сотрудников и задачи коллег друг другу сюда не попадают — как и в самом разделе)
    from ..models import Assignment, AssignmentEvent, WorkTask, WorkTaskComment
    from ..services import assignments as asg_svc
    from ..services import work_tasks as wt_svc
    month = datetime.now(timezone.utc) - timedelta(days=30)
    resch = dict(db.execute(select(AssignmentEvent.assignment_id, func.count()).where(AssignmentEvent.action == "reschedule")
                            .group_by(AssignmentEvent.assignment_id)).all())
    resch_m = dict(db.execute(select(AssignmentEvent.assignment_id, func.count()).where(AssignmentEvent.action == "reschedule", AssignmentEvent.at >= month)
                              .group_by(AssignmentEvent.assignment_id)).all())
    hot: list[dict] = []
    per: dict[str, dict] = {}

    def bump(uid: str, n_month: int, n_total: int) -> None:
        r = per.setdefault(uid or "", {"person": names.get(uid, "") if uid else "не назначен", "month": 0, "items": 0})
        r["month"] += n_month
        r["items"] += 1 if n_total >= 2 else 0
    for a in db.scalars(select(Assignment).where(Assignment.status.in_(asg_svc.OPEN))).all():
        n = resch.get(a.id, 0)
        who = a.executor_id or a.assignee_id
        if n:
            bump(who, resch_m.get(a.id, 0), n)
        if n >= 2:
            hot.append({"type": "Поручение", "title": f"{a.number}: {a.title}"[:140], "person": names.get(who, ""), "count": n,
                        "first_due": a.first_due_on.isoformat(), "due": a.due_on.isoformat(), "url": f"/assignments?open={a.id}"})
    wcm = {}
    for cid, _at in db.execute(select(WorkTaskComment.task_id, WorkTaskComment.at).where(WorkTaskComment.body.like("Срок перенесён:%"), WorkTaskComment.at >= month)).all():
        wcm[cid] = wcm.get(cid, 0) + 1
    for t in wt_svc.visible_rows(db, user, wt_svc.visible_query(user.id).where(WorkTask.status.in_(wt_svc.OPEN), WorkTask.postpone_count > 0)):
        who = (t.assignee_ids or [t.author_id])[0]
        bump(who, wcm.get(t.id, 0), t.postpone_count)
        if t.postpone_count >= 2:
            hot.append({"type": "Задача", "title": f"№{t.seq} {t.title}"[:140], "person": names.get(who, ""), "count": t.postpone_count,
                        "first_due": t.first_due_on.isoformat() if t.first_due_on else None, "due": t.due_on.isoformat() if t.due_on else None,
                        "url": f"/tasks?t={t.id}"})
    hot.sort(key=lambda x: -x["count"])
    postpones = {"hot": hot[:10], "hot_total": len(hot), "people": sorted((r for r in per.values() if r["month"] or r["items"]), key=lambda r: (-r["month"], -r["items"]))[:10],
                 "note": "Открытые поручения и задачи, которые вы видите; «часто» — 2 и более переносов. Личные задачи сотрудников не входят."}
    return {"period": f"{since:%d.%m.%Y} — {today:%d.%m.%Y}", "conversion": conv, "deals": len(deals), "lost": lost, "postpones": postpones, "warranty": warranty,
            "conversion_method": "Сделки ГШО с датой запроса за последние 12 месяцев. Этап достигнут, если сделка в нём была по журналу смен статуса "
                                 "или находится в нём или дальше сейчас; % — доля от предыдущего этапа. Запчасти не входят.",
            "service": {"rows": sorted(by.values(), key=lambda r: (-r["open"], r["engineer"])), "open": len(open_wo),
                        "overdue": sum(r["overdue"] for r in by.values()), "requests_new": req_new, "machine_down": req_down, "url": "/service"}}


@router.get("/executive/direction/{key}")
def executive_direction(key: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-155: карточка направления — руководитель и замещение, сотрудники с нагрузкой, объекты с отклонениями, поручения, история."""
    from ..models import Assignment, AssignmentEvent, AuditLog
    from ..services import assignments as asg
    from ..services.finance.cashview import moscow_today
    if not user.has(Role.GD):
        raise HTTPException(403, "Карточка направления — на пульте ЗГД")
    if key not in asg.DIRECTION_TITLES:
        raise HTTPException(404, "Направление не найдено")
    out, _ctx = build(db, user, executive=True)
    d = next(x for x in out["executive"]["directions"] if x["key"] == key)
    today = moscow_today()
    users = db.scalars(select(User).where(User.is_active.is_(True))).all()
    mem = asg.members(db)
    staff = [u for u in users if key in asg.directions_of(u, mem) or (d["head"] and u.id == d["head"]["id"])]
    ids = [u.id for u in staff]
    tasks = db.scalars(select(Task).where(Task.assignee_id.in_(ids or [""]), Task.done_at.is_(None))).all()
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    rows = db.scalars(select(Assignment).where((Assignment.direction_key == key) | (Assignment.assignee_id.in_(ids or [""])) | (Assignment.executor_id.in_(ids or [""])))
                      .order_by(Assignment.created_at.desc()).limit(50)).all()
    open_a = [a for a in rows if a.status in asg.OPEN]
    d["staff"] = [{"id": u.id, "name": u.display_name, "pinned": mem.get(u.id) == key, "position": (u.contacts or {}).get("position", "") if isinstance(u.contacts, dict) else "",
                   "is_head": bool(d["head"] and u.id == d["head"]["id"]),
                   "tasks_open": sum(1 for t in tasks if t.assignee_id == u.id), "tasks_overdue": sum(1 for t in tasks if t.assignee_id == u.id and t.due and t.due < today),
                   "assignments_open": sum(1 for a in open_a if u.id in (a.assignee_id, a.executor_id))} for u in sorted(staff, key=lambda u: u.display_name)]
    d["assignments"] = [asg.as_dict(a, names, today, user) for a in rows]
    ev = db.scalars(select(AssignmentEvent).where(AssignmentEvent.assignment_id.in_([a.id for a in rows] or [""])).order_by(AssignmentEvent.at.desc()).limit(40)).all()
    num = {a.id: a.number for a in rows}
    hist = [{"at": e.at.isoformat() if e.at else None, "who": names.get(e.by_id or "", ""), "text": f"{num.get(e.assignment_id, '')}: {asg.ACTION_TITLES.get(e.action, e.action)}"
             + (f" — {e.comment[:120]}" if e.comment else ""), "url": f"/assignments?open={e.assignment_id}"} for e in ev]
    for lg in db.scalars(select(AuditLog).where(AuditLog.entity == "org_direction").order_by(AuditLog.at.desc()).limit(20)).all():
        b, a = (lg.before or {}).get(key), (lg.after or {}).get(key)
        if b != a:
            hist.append({"at": lg.at.isoformat() if lg.at else None, "who": names.get(lg.user_id or "", ""),
                         "text": f"руководитель: {names.get(b, 'не назначен') if b else 'не назначен'} → {names.get(a, 'не назначен') if a else 'не назначен'}", "url": ""})
    d["history"] = sorted(hist, key=lambda h: h["at"] or "", reverse=True)[:50]
    d["meta"] = out["executive"]["meta"]
    return d


@router.get("/activity")
def workplace_activity(limit: int = 15, before: Optional[datetime] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-175: последняя активность по видимым сотруднику сделкам — только чтение (services/activity.py)."""
    from ..services import activity
    role = activity.feed_role(user)   # D-297: у ролей без реестра сделок — своя лента
    if role:
        return activity.build_role(db, user, role, limit=limit, before=before)
    return {**activity.build(db, user, can_see_deal, limit=limit, before=before), "scope": "по сделкам, которые вы видите"}
