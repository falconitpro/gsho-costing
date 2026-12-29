"""D-318 (этап 5в): замечания юриста с ответственными и сводка «кто что ждёт» по сделке.

Замечание юриста — отдельная строка: пункт, суть, наша редакция, критичность, ответственный (роль и при необходимости
сотрудник), срок. Ответственный получает задачу и отвечает; юрист (или КД / ЗГД) закрывает замечание с итогом.
Замечания переносятся из протокола разногласий клиентского юридического пакета (без дублей) или вносятся вручную.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.clock import today as msk_today
from ..core.roles import Role
from ..core.workflow import add_business_days, role_title
from ..models import Attachment, ClientRequest, Deal, FactoryOffer, FeedEntry, LegalPackage, LegalRemark, Task, User

SEVERITY = {"critical": "критично", "major": "существенно", "minor": "технически"}
SEVERITY_DAYS = {"critical": 1, "major": 2, "minor": 5}          # срок ответа по умолчанию, рабочих дней
STATUSES = {"open": "ждёт ответа", "answered": "есть ответ", "closed": "закрыто"}
# кто может отвечать за замечание: роли сделки
OWNERS = {Role.LAWYER.value: "юрист", Role.MANAGER.value: "менеджер", Role.CD.value: "КД", Role.LOGISTICIAN.value: "логист",
          Role.SERVICE_HEAD.value: "сервис", Role.FD.value: "финансы", Role.GD.value: "ЗГД"}
# раздел протокола разногласий (legal_rules.GROUPS) → ответственный по умолчанию
GROUP_OWNER = {"subject": "manager", "nonconformity": "manager", "appendix": "manager",
               "price": "fd", "payment": "fd", "advance": "fd", "bank": "fd",
               "delivery": "logistician", "risk": "logistician",
               "acceptance": "service_head", "warranty": "service_head",
               "penalty": "cd"}
SEV_FROM_RULES = {"critical": "critical", "major": "major", "minor": "minor"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _names(db: Session, ids) -> dict[str, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u.display_name for u in db.scalars(select(User).where(User.id.in_(ids))).all()}


def remarks(db: Session, deal: Deal) -> list[LegalRemark]:
    return list(db.scalars(select(LegalRemark).where(LegalRemark.deal_id == deal.id).order_by(LegalRemark.no)).all())


def payload(db: Session, rows: list[LegalRemark]) -> list[dict]:
    names = _names(db, [x for r in rows for x in (r.owner_id, r.answered_by, r.closed_by, r.created_by)])
    today = msk_today()
    out = []
    for r in rows:
        out.append({
            "id": r.id, "no": r.no, "clause": r.clause, "text": r.text, "proposal": r.proposal, "rule": r.rule, "from_package": bool(r.package_id),
            "severity": r.severity, "severity_title": SEVERITY.get(r.severity, r.severity),
            "owner_role": r.owner_role, "owner_role_title": OWNERS.get(r.owner_role, role_title(r.owner_role)),
            "owner_id": r.owner_id, "owner_name": names.get(r.owner_id or "", ""),
            "due": r.due.isoformat() if r.due else None,
            "overdue_days": max((today - r.due).days, 0) if (r.due and r.status == "open") else 0,
            "status": r.status, "status_title": STATUSES.get(r.status, r.status),
            "answer": r.answer, "answered_by_name": names.get(r.answered_by or "", ""), "answered_at": r.answered_at.isoformat() if r.answered_at else None,
            "resolution": r.resolution, "closed_by_name": names.get(r.closed_by or "", ""), "closed_at": r.closed_at.isoformat() if r.closed_at else None,
            "created_by_name": names.get(r.created_by or "", ""),
        })
    return out


def counts(rows: list[LegalRemark]) -> dict[str, int]:
    return {"open": sum(1 for r in rows if r.status == "open"), "answered": sum(1 for r in rows if r.status == "answered"),
            "closed": sum(1 for r in rows if r.status == "closed"),
            "critical_open": sum(1 for r in rows if r.status != "closed" and r.severity == "critical")}


def _close_tasks(db: Session, deal: Deal, block: str) -> None:
    for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.block == block, Task.done_at.is_(None))).all():
        t.done_at = _now()


def _owner_task(db: Session, deal: Deal, r: LegalRemark) -> None:
    """Задача ответственному (одна открытая на замечание): при смене ответственного прежняя закрывается."""
    _close_tasks(db, deal, f"legal_remark:{r.id}")
    assignee = r.owner_id or (deal.manager_id if r.owner_role == Role.MANAGER.value else None)
    sev = "критичное " if r.severity == "critical" else ""
    db.add(Task(deal_id=deal.id, role=r.owner_role, assignee_id=assignee, block=f"legal_remark:{r.id}",
                title=f"Ответить на {sev}замечание юриста №{r.no}" + (f" (п. {r.clause})" if r.clause else "") + f": {r.text}",
                due=r.due or add_business_days(msk_today(), SEVERITY_DAYS.get(r.severity, 2))))


def _next_no(db: Session, deal: Deal) -> int:
    return (db.scalar(select(func.max(LegalRemark.no)).where(LegalRemark.deal_id == deal.id)) or 0) + 1


def _check(severity: str, owner_role: str) -> None:
    from fastapi import HTTPException
    if severity not in SEVERITY:
        raise HTTPException(422, "Критичность: критично, существенно или технически")
    if owner_role not in OWNERS:
        raise HTTPException(422, "Ответственный: юрист, менеджер, КД, логист, сервис, финансы или ЗГД")


def create(db: Session, deal: Deal, user_id: str, *, text: str, clause: str = "", proposal: str = "", severity: str = "major",
           owner_role: str = "lawyer", owner_id: Optional[str] = None, due: Optional[date] = None,
           package_id: Optional[str] = None, rule: str = "") -> LegalRemark:
    from fastapi import HTTPException
    _check(severity, owner_role)
    if not (text or "").strip():
        raise HTTPException(422, "Опишите замечание")
    r = LegalRemark(deal_id=deal.id, no=_next_no(db, deal), clause=(clause or "").strip()[:255], text=text.strip(), proposal=(proposal or "").strip(),
                    severity=severity, owner_role=owner_role, owner_id=owner_id or None,
                    due=due or add_business_days(msk_today(), SEVERITY_DAYS[severity]), package_id=package_id, rule=rule or "", created_by=user_id)
    db.add(r)
    db.flush()
    if owner_role != Role.LAWYER.value or owner_id:
        _owner_task(db, deal, r)
    _sync_review(db, deal, user_id)
    return r


def update(db: Session, deal: Deal, r: LegalRemark, user_id: str, data: dict[str, Any]) -> None:
    """Юрист (КД, ЗГД) меняет текст, критичность, ответственного, срок. Смена ответственного или срока — новая задача."""
    sev = data.get("severity", r.severity)
    role = data.get("owner_role", r.owner_role)
    _check(sev, role)
    moved = role != r.owner_role or ("owner_id" in data and (data["owner_id"] or None) != r.owner_id) or ("due" in data and data["due"] != r.due)
    for k in ("text", "clause", "proposal"):
        if k in data and data[k] is not None:
            setattr(r, k, str(data[k]).strip()[:255] if k == "clause" else str(data[k]).strip())
    r.severity, r.owner_role = sev, role
    if "owner_id" in data:
        r.owner_id = data["owner_id"] or None
    if "due" in data and data["due"]:
        r.due = data["due"]
    if moved and r.status == "open":
        _owner_task(db, deal, r)


def answer(db: Session, deal: Deal, r: LegalRemark, user_id: str, text: str) -> None:
    from fastapi import HTTPException
    if r.status == "closed":
        raise HTTPException(409, "Замечание закрыто")
    if len((text or "").strip()) < 3:
        raise HTTPException(422, "Напишите ответ: что сделано или что предлагаем клиенту")
    r.answer, r.answered_by, r.answered_at, r.status = text.strip(), user_id, _now(), "answered"
    _close_tasks(db, deal, f"legal_remark:{r.id}")
    if not db.scalar(select(Task.id).where(Task.deal_id == deal.id, Task.block == f"legal_remark_check:{r.id}", Task.done_at.is_(None))):
        db.add(Task(deal_id=deal.id, role=Role.LAWYER.value, assignee_id=r.created_by if _is_lawyer(db, r.created_by) else None,
                    block=f"legal_remark_check:{r.id}", title=f"Проверить ответ на замечание №{r.no} и закрыть: {r.text}",
                    due=add_business_days(msk_today(), 1)))


def _is_lawyer(db: Session, uid: Optional[str]) -> bool:
    u = db.get(User, uid) if uid else None
    return bool(u and "lawyer" in (u.roles or []))


def close(db: Session, deal: Deal, r: LegalRemark, user_id: str, resolution: str) -> None:
    from fastapi import HTTPException
    if len((resolution or "").strip()) < 3:
        raise HTTPException(422, "Укажите итог: принято клиентом, снято, риск принят и т. п.")
    r.status, r.resolution, r.closed_by, r.closed_at = "closed", resolution.strip(), user_id, _now()
    _close_tasks(db, deal, f"legal_remark:{r.id}")
    _close_tasks(db, deal, f"legal_remark_check:{r.id}")
    _sync_review(db, deal, user_id)


def reopen(db: Session, deal: Deal, r: LegalRemark, user_id: str) -> None:
    r.status, r.closed_by, r.closed_at = "open", None, None
    r.due = add_business_days(msk_today(), SEVERITY_DAYS.get(r.severity, 2))
    _close_tasks(db, deal, f"legal_remark_check:{r.id}")
    if r.owner_role != Role.LAWYER.value or r.owner_id:
        _owner_task(db, deal, r)
    _sync_review(db, deal, user_id)


def latest_package(db: Session, deal: Deal) -> Optional[LegalPackage]:
    return db.scalar(select(LegalPackage).where(LegalPackage.deal_id == deal.id, LegalPackage.kind == "sale",
                                                LegalPackage.status.notin_(("superseded", "archived"))).order_by(LegalPackage.version_no.desc()).limit(1))


def import_package(db: Session, deal: Deal, pkg: LegalPackage, user_id: str) -> dict:
    """Перенос замечаний протокола разногласий в список с ответственными. Уже перенесённые (то же правило и пункт) не дублируются."""
    findings = list((pkg.snapshot or {}).get("findings") or [])
    have = {(r.rule, r.clause) for r in remarks(db, deal) if r.rule}
    added = skipped = 0
    for f in findings:
        rule, clause = str(f.get("rule") or "")[:64], str(f.get("clause") or "")[:255]
        if rule and (rule, clause) in have:
            skipped += 1
            continue
        text = f.get("comment") or f.get("risk") or f.get("client_text") or ""
        if not text.strip():
            skipped += 1
            continue
        create(db, deal, user_id, text=text, clause=clause, proposal=f.get("our_text") or "",
               severity=SEV_FROM_RULES.get(f.get("severity") or "", "major"), owner_role=GROUP_OWNER.get(f.get("group") or "", "lawyer"),
               package_id=pkg.id, rule=rule)
        have.add((rule, clause))
        added += 1
    return {"added": added, "skipped": skipped, "total": len(findings)}


def _sync_review(db: Session, deal: Deal, user_id: Optional[str]) -> None:
    """Общая отметка юриста в шапке сделки следует списку: есть незакрытые замечания — «есть замечания».
    Когда все закрыты, отметку «замечаний нет» ставит юрист сам (кнопкой итога) — автоматически не снимается."""
    db.flush()
    rows = remarks(db, deal)
    c = counts(rows)
    if c["open"] + c["answered"]:
        rv = dict(deal.legal_review or {})
        text = f"незакрытых замечаний: {c['open'] + c['answered']}" + (f", критичных: {c['critical_open']}" if c["critical_open"] else "")
        if rv.get("status") != "remarks" or rv.get("comment") != text:
            deal.legal_review = {"status": "remarks", "comment": text, "by": rv.get("by") or user_id, "at": _now().isoformat()}


def kp_warnings(db: Session, deal: Deal) -> list[str]:
    crit = [r for r in remarks(db, deal) if r.status != "closed" and r.severity == "critical"]
    if not crit:
        return []
    return [f"Критичные замечания юриста не закрыты: {len(crit)} (" + "; ".join(f"№{r.no} {r.text[:60]}" for r in crit[:3])
            + "). КП можно отправить, но условия договора могут измениться."]


# ------------------------------------------------------------------ параллельный старт после подтверждения позиций из ТЗ

def start_parallel(db: Session, deal: Deal, req: ClientRequest, user_id: Optional[str]) -> list[str]:
    """После подтверждения списка позиций из ТЗ работа начинается одновременно: логист, сервис, юрист (если есть документы
    клиента) и менеджер (опросники заводам). Задача не ставится, если у роли уже есть открытая задача того же вида."""
    from ..api.documents import NEEDS_LAWYER
    due = add_business_days(msk_today(), 3)
    ver = f"ТЗ v{req.version}"
    plan = [
        (Role.MANAGER.value, deal.manager_id, "questionnaire", f"Отправить опросники заводам по позициям из {ver} (вкладка «Заводы и ответы»)"),
        (Role.LOGISTICIAN.value, None, "parallel:logistics", f"Предварительный расчёт логистики по позициям из {ver}"),
        (Role.SERVICE_HEAD.value, None, "parallel:service", f"Сервис и ЗИП по позициям из {ver}: оценка и требования к заводу"),
    ]
    has_docs = db.scalar(select(Attachment.id).where(Attachment.deal_id == deal.id, Attachment.entity == "deal_doc", Attachment.category.in_(NEEDS_LAWYER)).limit(1))
    if has_docs and (deal.legal_review or {}).get("status") not in ("ok", "remarks"):
        plan.append((Role.LAWYER.value, None, "legal", "Проверить документы клиента: тендерная документация, форма договора"))
    started = []
    for role, assignee, block, title in plan:
        if db.scalar(select(Task.id).where(Task.deal_id == deal.id, Task.block == block, Task.done_at.is_(None))):
            continue
        db.add(Task(deal_id=deal.id, role=role, assignee_id=assignee, block=block, title=title, due=due))
        started.append(OWNERS.get(role, role_title(role)))
    if started:
        db.add(FeedEntry(deal_id=deal.id, kind="system", subject="Параллельный старт работ",
                         body=f"Список позиций из {ver} подтверждён — задачи поставлены одновременно: " + ", ".join(started), user_id=user_id))
    return started


# ------------------------------------------------------------------ сводка «кто что ждёт»

TASK_TAB = (("legal_remark", "documents"), ("legal", "documents"), ("deviation", "offers"), ("questionnaire", "offers"), ("client_request", "request"), ("machine_type", "positions"),
            ("parallel:logistics", "logistics"), ("parallel:service", "service"), ("logistics", "logistics"), ("service", "service"), ("kp", "pricing"))


def _tab(block: str) -> str:
    for prefix, tab in TASK_TAB:
        if block == prefix or block.startswith(prefix + ":") or block.startswith(prefix + "_"):
            return tab
    return ""


def waiting(db: Session, deal: Deal) -> dict:
    """Кто что ждёт по сделке: открытые задачи, замечания юриста, отклонения от ТЗ без решения, ответы заводов.
    Группировка по тому, от кого ждут (сотрудник или роль; завод — отдельной строкой), самые просроченные — сверху."""
    from . import deviations as dv
    today = msk_today()
    tasks = db.scalars(select(Task).where(Task.deal_id == deal.id, Task.done_at.is_(None)).order_by(Task.due)).all()
    names = _names(db, [t.assignee_id for t in tasks] + [deal.manager_id])
    groups: dict[str, dict] = {}

    def put(key: str, who: str, role: str, item: dict) -> None:
        g = groups.setdefault(key, {"key": key, "who": who, "role": role, "items": []})
        g["items"].append(item)

    for t in tasks:
        who = names.get(t.assignee_id or "", "") or role_title(t.role)
        key = f"user:{t.assignee_id}" if t.assignee_id else f"role:{t.role}"
        put(key, who, OWNERS.get(t.role, role_title(t.role)), {
            "kind": "task", "title": t.title, "since": t.created_at.date().isoformat() if t.created_at else None, "due": t.due.isoformat() if t.due else None,
            "overdue_days": max((today - t.due).days, 0) if t.due else 0, "tab": _tab(t.block or "")})
    pend = dv.pending(deal)
    if pend:
        mk = f"user:{deal.manager_id}" if deal.manager_id else "role:manager"
        put(mk, names.get(deal.manager_id or "", "") or "менеджер", "менеджер", {
            "kind": "deviation", "title": f"Решение по отклонениям от ТЗ: {len(pend)} (" + "; ".join(f"{x['position']} — {x['name']}" for x in pend[:3]) + ")",
            "since": None, "due": None, "overdue_days": 0, "tab": "offers"})
    offers = db.scalars(select(FactoryOffer).where(FactoryOffer.deal_id == deal.id, FactoryOffer.status == "requested", FactoryOffer.mirror_of_id.is_(None))).all()
    if offers:
        from ..models import Factory
        for o in offers:
            f = db.get(Factory, o.factory_id)
            sent = o.request_sent_at.date() if o.request_sent_at else None
            put(f"factory:{o.factory_id}", f.name if f else "завод", "завод", {
                "kind": "factory", "title": f"Ответ на запрос{(' — ' + o.model) if o.model else ''}", "since": sent.isoformat() if sent else None,
                "due": None, "overdue_days": 0, "waiting_days": (today - sent).days if sent else None, "tab": "offers"})
    out = sorted(groups.values(), key=lambda g: (-max(i["overdue_days"] for i in g["items"]), g["role"] == "завод", g["who"]))
    for g in out:
        g["items"].sort(key=lambda i: (-i["overdue_days"], i["due"] or "9999"))
        g["overdue"] = sum(1 for i in g["items"] if i["overdue_days"] > 0)
    return {"groups": out, "total": sum(len(g["items"]) for g in out), "overdue": sum(g["overdue"] for g in out)}
