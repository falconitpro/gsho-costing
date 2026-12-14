"""Список сделок: сводные данные для таблицы «Сделки» одним проходом по базе (без запросов на каждую строку).

- сколько дней сделка на текущем этапе (по журналу смены статусов);
- у кого сделка сейчас («ждём»): открытые задачи по ролям и исполнителям, после отправки КП — клиент;
- ответы заводов: сколько запросили и сколько ответили;
- для выигранных: срок поставки по договору и прогноз, оплаты клиента (план / получено / просрочка);
- маржа выигранного (основного) предложения — только при праве «себестоимость».
"""
from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser
from ..core.workflow import DealStatus, role_title
from ..models import AuditLog, Deal, DealVersion, ExecutionStage, FactoryOffer, Task, User

POST_WIN = (DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION, DealStatus.CLOSED)
CLIENT_PAY = ("client_advance", "client_final")


def enrich(db: Session, deals: list[Deal], user: CurrentUser, today: date, stages: dict[str, list[ExecutionStage]] | None = None) -> dict[str, dict[str, Any]]:
    ids = [d.id for d in deals]
    if not ids:
        return {}
    names = {u.id: u.display_name or u.email for u in db.scalars(select(User)).all()}
    # дата перехода в текущий статус — последняя запись журнала «status»; если её нет — дата заявки
    since: dict[str, date] = {}
    for deal_id, at in db.execute(select(AuditLog.deal_id, func.max(AuditLog.at)).where(
            AuditLog.deal_id.in_(ids), AuditLog.entity == "deal", AuditLog.action == "status").group_by(AuditLog.deal_id)).all():
        if at is not None:
            since[deal_id] = at.date()
    tasks: dict[str, list[Task]] = {}
    for t in db.scalars(select(Task).where(Task.deal_id.in_(ids), Task.done_at.is_(None))).all():
        tasks.setdefault(t.deal_id, []).append(t)
    offers: dict[str, list[FactoryOffer]] = {}
    for o in db.scalars(select(FactoryOffer).where(FactoryOffer.deal_id.in_(ids), FactoryOffer.mirror_of_id.is_(None))).all():
        offers.setdefault(o.deal_id, []).append(o)
    if stages is None:
        stages = {}
        post = [d.id for d in deals if d.status in POST_WIN]
        if post:
            for st in db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id.in_(post))).all():
                stages.setdefault(st.deal_id, []).append(st)
    fin = user.can("finance_analytics")
    cost = user.can("cost")
    versions: dict[str, dict] = {}
    vids = [d.approved_version_id for d in deals if d.approved_version_id]
    if cost and vids:
        versions = {vid: res for vid, res in db.execute(select(DealVersion.id, DealVersion.calc_result).where(DealVersion.id.in_(vids))).all()}
    out: dict[str, dict[str, Any]] = {}
    for d in deals:
        row: dict[str, Any] = {}
        start = since.get(d.id) or d.requested_at or (d.created_at.date() if getattr(d, "created_at", None) else today)
        row["stage_since"] = start.isoformat()
        row["stage_days"] = max(0, (today - start).days)
        # «ждём»: по ролям открытых задач — ближайший срок; одна запись на роль
        by_role: dict[str, dict[str, Any]] = {}
        for t in sorted(tasks.get(d.id, []), key=lambda t: (t.due or date.max)):
            key = t.role or ""
            if key in by_role:
                by_role[key]["count"] += 1
                continue
            by_role[key] = {"role": key, "role_title": role_title(key) if key else "", "name": names.get(t.assignee_id, "") if t.assignee_id else "",
                            "due": t.due.isoformat() if t.due else None, "overdue": bool(t.due and t.due < today), "title": t.display_title, "count": 1}
        waiting = sorted(by_role.values(), key=lambda w: (w["due"] or "9999"))
        if d.status == DealStatus.KP_SENT:
            waiting.insert(0, {"role": "client", "role_title": "клиент", "name": d.client.name if d.client else "", "due": d.decision_expected_on.isoformat() if d.decision_expected_on else None,
                               "overdue": bool(d.decision_expected_on and d.decision_expected_on < today), "title": "решение по КП", "count": 1})
        row["waiting"] = waiting[:3]
        row["waiting_more"] = max(0, len(waiting) - 3)
        offs = offers.get(d.id, [])
        if offs:
            answered = [o for o in offs if o.answer_received_at or o.status in ("answered", "selected", "rejected")]
            sent = [o.request_sent_at for o in offs if o.request_sent_at]
            row["factories"] = {"requested": len(offs), "answered": len(answered), "selected": sum(1 for o in offs if o.status == "selected"),
                                "first_sent": min(sent).date().isoformat() if sent else None}
        if cost and d.variants and d.approved_version_id in versions:   # D-154: маржа — из утверждённой версии расчёта
            from .execution_service import won_variant
            v = won_variant(d)
            m = (((versions[d.approved_version_id] or {}).get("variants") or {}).get(v.id, {}) if v else {}).get("base", {}) or {}
            if m.get("margin_pct") is not None:
                row["margin_pct"] = round(float(m["margin_pct"]), 1)
        sts = stages.get(d.id) or []
        if sts:
            dl = [s for s in sts if s.code == "delivery"]
            if dl:
                base = [s.baseline_on for s in dl if s.baseline_on]
                plan = [s.refined_on or s.planned_on for s in dl if (s.refined_on or s.planned_on)]
                done = all(s.actual_on for s in dl)
                row["delivery"] = {"contract_on": max(base).isoformat() if base else None, "forecast_on": max(plan).isoformat() if plan else None,
                                   "done_on": max(s.actual_on for s in dl).isoformat() if done else None, "batches": len(dl)}
            if fin:
                pays = [s for s in sts if s.code in CLIENT_PAY and s.amount]
                if pays:
                    total = sum(float(s.amount or 0) for s in pays)
                    got = sum(float(s.actual_amount if s.actual_amount is not None else s.amount or 0) for s in pays if s.actual_on)
                    late = [s for s in pays if not s.actual_on and (s.refined_on or s.planned_on) and (s.refined_on or s.planned_on) < today]
                    row["payments"] = {"total": round(total, 2), "received": round(got, 2), "pct": round(got / total * 100) if total else 0,
                                       "currency": pays[0].currency or "RUB", "overdue": len(late), "count": len(pays), "paid": sum(1 for s in pays if s.actual_on)}
        out[d.id] = row
    return out
