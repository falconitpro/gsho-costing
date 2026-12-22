"""D-322 (этап 6в): план/факт по позициям и группам поставки относительно снимка плана на подписании (D-321).

Сроки: план — снимок; прогноз — уточнённая или плановая дата этапа; факт — фактическая. Отклонение = (факт или прогноз) − план, дней.
Затраты: факт — события признания расхода (D-133) и старые записи план/факта; по позиции — прямые (с позицией) плюс
доля общих по плановой доле статьи. Прогноз статьи = факт + остаток плана (как в экономике сделки).
Маржа прогноза = плановая прибыль − (прогноз себестоимости − план) к плановой цене.
Сверх порога (срок позже плана > N дней, маржа отличается > M п.п.) — запись отклонения и задача ответственному указать причину.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.clock import today as msk_today
from ..core.roles import Role
from ..models import Deal, DealLostLine, DealPlanBaseline, ExecutionStage, PlanDeviationNote, PlanFactEntry, Task
from . import plan_baseline, settings_service

KEY_DATES = ("production", "readiness", "factory_acceptance", "shipment", "border", "declaration", "delivery", "commissioning")
BATCH_CODES = ("shipment", "border", "declaration", "delivery")


def _d(v) -> Optional[date]:
    if not v:
        return None
    try:
        return v.date() if isinstance(v, datetime) else v if isinstance(v, date) else date.fromisoformat(str(v)[:10])
    except (ValueError, TypeError):
        return None


def _f(v) -> Optional[float]:
    return None if v is None else round(float(v), 2)


def thresholds(db: Session) -> dict:
    return {"date_days": int(settings_service.get(db, "plan_fact_date_days") or 5),
            "margin_pp": float(settings_service.get(db, "plan_fact_margin_pp") or 2.0)}


def _weights(positions: list[dict]) -> list[Decimal]:
    """Доли позиций: по цене, нет цены — по себестоимости, нет и её — поровну."""
    for key in ("price_rub", "cost_rub"):
        vals = [Decimal(str(p.get(key) or 0)) for p in positions]
        tot = sum(vals)
        if tot:
            return [v / tot for v in vals]
    return [Decimal(1) / len(positions)] * len(positions) if positions else []


def _facts_by_position(db: Session, deal_id: str, positions: list[dict]) -> tuple[dict, dict, dict]:
    """Факт расхода по позициям и статьям (₽), факт выручки по позициям; общие суммы распределяются по плановой доле."""
    from ..models.finance import FinanceRecognitionEvent
    pids = {p["position_id"] for p in positions}
    direct: dict[str, dict[str, Decimal]] = {pid: defaultdict(Decimal) for pid in pids}
    pool: dict[str, Decimal] = defaultdict(Decimal)
    rev_direct: dict[str, Decimal] = defaultdict(Decimal)
    rev_pool, n_rev = Decimal(0), 0
    evs = db.scalars(select(FinanceRecognitionEvent).where(FinanceRecognitionEvent.deal_id == deal_id)).all()
    linked = {e.source_id for e in evs if e.source_type == "planfact"}
    for e in evs:
        if e.status != "posted":
            continue
        amt = Decimal(str(e.amount_rub or 0))
        if e.kind == "revenue":
            n_rev += 1
            if e.position_id in pids:
                rev_direct[e.position_id] += amt
            else:
                rev_pool += amt
        elif e.cost_item_code:
            if e.position_id in pids:
                direct[e.position_id][e.cost_item_code] += amt
            else:
                pool[e.cost_item_code] += amt
    for p in db.scalars(select(PlanFactEntry).where(PlanFactEntry.deal_id == deal_id, PlanFactEntry.kind == "cost_item")).all():
        if p.id in linked or not p.cost_item_code or not p.amount:
            continue
        rub = Decimal(str(p.amount)) * (Decimal(1) if (p.currency or "RUB") == "RUB" else Decimal(str(p.fx_rate or 1)))
        if p.position_id in pids:
            direct[p.position_id][p.cost_item_code] += rub
        else:
            pool[p.cost_item_code] += rub
    # общие суммы — по плановой доле статьи (нет плана по статье — по доле плановой себестоимости)
    base_w = _weights(positions)
    fact: dict[str, dict[str, Decimal]] = {pid: dict(direct[pid]) for pid in pids}
    has_fact_codes = set(pool)
    for pid in pids:
        has_fact_codes |= set(direct[pid])
    for code, amt in pool.items():
        plan_by = {p["position_id"]: Decimal(str((p.get("items_rub") or {}).get(code) or 0)) for p in positions}
        tot = sum(plan_by.values())
        for p, bw in zip(positions, base_w):
            w = (plan_by[p["position_id"]] / tot) if tot else bw
            fact[p["position_id"]][code] = fact[p["position_id"]].get(code, Decimal(0)) + amt * w
    rev = {p["position_id"]: rev_direct[p["position_id"]] + rev_pool * w for p, w in zip(positions, _weights(positions))} if n_rev else {}
    return fact, rev, {"codes": has_fact_codes, "revenue_events": n_rev}


def _money(db: Session, deal: Deal, b: DealPlanBaseline) -> dict:
    data = b.data or {}
    positions = data.get("positions") or []
    fact, rev, meta = _facts_by_position(db, deal.id, positions)
    rows = []
    d_cost = Decimal(0)
    fact_cost_tot, fact_rev_tot = Decimal(0), Decimal(0)
    for p in positions:
        pid = p["position_id"]
        plan_items = {k: Decimal(str(v or 0)) for k, v in (p.get("items_rub") or {}).items()}
        fa = fact.get(pid, {})
        # No fact = immutable plan, even if a historic item breakdown is
        # incomplete/rounded. Add only known overruns to the frozen total.
        plan_cost = Decimal(str(p.get("cost_rub") or 0))
        fc = plan_cost + sum((max(v - plan_items.get(code, Decimal(0)), Decimal(0)) for code, v in fa.items()), Decimal(0))
        price = Decimal(str(p.get("price_rub") or 0))
        plan_profit = Decimal(str(p.get("profit_rub") or 0))
        fc_profit = plan_profit - (fc - plan_cost)
        d_cost += fc - plan_cost
        f_cost = sum(fa.values(), Decimal(0))
        fact_cost_tot += f_cost
        fact_rev_tot += rev.get(pid, Decimal(0))
        m_plan = p.get("margin_pct")
        m_fc = None if not price else round(float(fc_profit / price * 100), 2)
        rows.append({"position_id": pid, "name": p.get("name"), "qty": p.get("qty"), "batch_id": p.get("batch_id"),
                     "price_rub": _f(price), "plan_cost_rub": _f(plan_cost), "fact_cost_rub": _f(f_cost) if fa else None,
                     "forecast_cost_rub": _f(fc), "plan_margin_pct": m_plan, "forecast_margin_pct": m_fc,
                     "margin_dev_pp": None if m_plan is None or m_fc is None else round(m_fc - m_plan, 2),
                     "fact_revenue_rub": _f(rev.get(pid)) if rev else None})
    t = data.get("totals") or {}
    rev_plan = Decimal(str(t.get("revenue_rub") or 0))
    plan_profit = Decimal(str(t.get("profit_rub") or 0))
    from ..models.finance import FinanceObligation
    from .finance.economy import _revenue_forecast
    obs = list(db.scalars(select(FinanceObligation).where(FinanceObligation.deal_id == deal.id)))
    current_revenue, revenue_gaps = _revenue_forecast(db, obs, msk_today())
    fc_revenue = current_revenue if current_revenue is not None else rev_plan
    fc_profit = plan_profit + (fc_revenue - rev_plan) - d_cost
    m_plan = t.get("margin_pct")
    m_fc = None if not fc_revenue else round(float(fc_profit / fc_revenue * 100), 2)
    fact_m = None
    if meta["revenue_events"] and fact_rev_tot and meta["codes"]:
        fact_m = round(float((fact_rev_tot - fact_cost_tot) / fact_rev_tot * 100), 2)
    totals = {"revenue_rub": _f(rev_plan), "forecast_revenue_rub": _f(fc_revenue), "forecast_revenue_source": "obligations" if current_revenue is not None else "baseline", "forecast_revenue_gaps": revenue_gaps, "plan_cost_rub": t.get("cost_rub"), "forecast_cost_rub": _f(Decimal(str(t.get("cost_rub") or 0)) + d_cost),
              "plan_profit_rub": t.get("profit_rub"), "forecast_profit_rub": _f(fc_profit), "plan_margin_pct": m_plan, "forecast_margin_pct": m_fc,
              "margin_dev_pp": None if m_plan is None or m_fc is None else round(m_fc - m_plan, 2),
              "fact_revenue_rub": _f(fact_rev_tot) if meta["revenue_events"] else None, "fact_cost_rub": _f(fact_cost_tot) if meta["codes"] else None,
              "fact_margin_pct": fact_m}
    return {"positions": rows, "totals": totals}


def _dates(db: Session, deal: Deal, b: DealPlanBaseline, thr: int, as_of: Optional[date] = None) -> list[dict]:
    as_of = as_of or msk_today()
    data = b.data or {}
    cur = {s.id: s for s in db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id)).all()}
    by_key = defaultdict(list)
    for s in cur.values():
        by_key[(s.code, s.position_id, s.batch_id)].append(s)
    out = []
    for row in (data.get("stages") or []) + (data.get("payments") or []):
        if row.get("kind") == "date" and row.get("code") not in KEY_DATES:
            continue
        matches = by_key[(row["code"], row.get("position_id"), row.get("batch_id"))]
        st = cur.get(row["stage_id"]) or (matches[0] if len(matches) == 1 else None)
        plan = _d(row.get("on"))
        fc = (st.refined_on or st.planned_on) if st else None
        act = st.actual_on if st else None
        # Do not let a stale plan/forecast pretend the outstanding stage was
        # completed on time. Today's date is the lower bound on future completion.
        ref = act or (max(fc, as_of) if fc else as_of if plan and plan < as_of else None)
        dev = (ref - plan).days if (ref and plan) else None
        if plan is None:
            state = "no_plan"
        elif st is None:
            state = "missing_stage"
        elif act:
            state = "completed_late" if dev > 0 else "completed_on_time"
        elif plan < as_of:
            state = "overdue"
        elif fc and fc > plan:
            state = "forecast_late"
        else:
            state = "pending"
        out.append({"key": f"date:{row['stage_id']}", "stage_id": st.id if st else row["stage_id"], "code": row["code"], "title": row["title"],
                    "kind": row.get("kind", "date"), "position_id": row.get("position_id"), "batch_id": row.get("batch_id"),
                    "plan_on": plan, "forecast_on": fc, "actual_on": act, "reference_on": ref, "deviation_days": dev,
                    "date_status": state, "overdue_days": (as_of - plan).days if plan and not act and plan < as_of else 0,
                    "forecast_stale": bool(fc and not act and fc < as_of),
                    "plan_amount": row.get("amount"), "actual_amount": _f(st.actual_amount) if st else None, "currency": row.get("currency", ""),
                    "roles": list((st.responsible_roles if st else row.get("responsible_roles")) or []),
                    "breach": dev is not None and dev > thr})
    return out


def report(db: Session, deal: Deal, *, money: bool = True) -> Optional[dict]:
    b = plan_baseline.latest(db, deal.id)
    if b is None:
        return None
    thr = thresholds(db)
    dates = _dates(db, deal, b, thr["date_days"])
    data = b.data or {}
    mon = _money(db, deal, b) if money else None
    pos_names = {p["position_id"]: p.get("name") for p in data.get("positions") or []}
    groups = []
    for bt in data.get("batches") or [{"batch_id": None, "name": "Без партии"}]:
        bid = bt["batch_id"]
        pids = [p["position_id"] for p in data.get("positions") or [] if p.get("batch_id") == bid]
        groups.append({"batch_id": bid, "name": bt["name"], "position_ids": pids,
                       "dates": [x for x in dates if x["kind"] == "date" and (x["batch_id"] == bid or (x["position_id"] in pids))]})
    loose = [x for x in dates if x["kind"] == "date" and not any(x in g["dates"] for g in groups)]
    if loose:
        groups.append({"batch_id": None, "name": "Сделка", "position_ids": [], "dates": loose})
    return {"baseline": {"id": b.id, "seq": b.seq, "created_at": b.created_at.isoformat() if b.created_at else None, "backfilled": b.backfilled},
            "thresholds": thr, "groups": groups, "payments": [x for x in dates if x["kind"] != "date"],
            "money": mon, "position_names": pos_names}


def _task(db: Session, deal: Deal, role: str, title: str, block: str) -> Optional[Task]:
    from ..core.workflow import TaskSpec
    from .deal_service import _assignee, notify
    r = Role(role) if role in Role._value2member_map_ else Role.MANAGER
    due = msk_today() + timedelta(days=2)
    assignee = _assignee(db, deal, TaskSpec(r, title, due, block))
    t = Task(deal_id=deal.id, role=r.value, assignee_id=assignee, title=title, block=block, due=due)
    db.add(t)
    db.flush()
    notify(db, deal, assignee, "task_new", ["app"], f"{deal.number}: {title}")
    return t


def check(db: Session, deal: Deal) -> int:
    """Отклонения сверх порога → запись и задача ответственному указать причину (без дублей). Возвращает число новых."""
    rep = report(db, deal)
    if rep is None or deal.plan_fact_closed:
        return 0
    notes = {n.key: n for n in db.scalars(select(PlanDeviationNote).where(PlanDeviationNote.deal_id == deal.id)).all()}
    thr = rep["thresholds"]
    found: list[dict] = []

    def chain(key: str, name: str, rows: list[dict], default_role: str, batch_id=None) -> None:
        """Одна запись на группу поставки (или направление платежей): опоздание тянет за собой следующие этапы — причина одна.
        В записи — первый опоздавший этап и наибольшее отклонение."""
        late = [x for x in rows if x["breach"]]
        if not late:
            return
        first = min(late, key=lambda x: (x["plan_on"] or date.max))
        found.append({"key": key, "kind": "date", "title": f"{name}: {first['title']}" + (" и далее" if len(late) > 1 else ""),
                      "position_id": first["position_id"] if len({x["position_id"] for x in late}) == 1 else None, "batch_id": batch_id,
                      "role": (first["roles"] or [default_role])[0], "plan": first["plan_on"].isoformat() if first["plan_on"] else "",
                      "fact": first["reference_on"].isoformat(), "dev": max(x["deviation_days"] for x in late)})

    for g in rep["groups"]:
        chain(f"date:group:{g['batch_id'] or 'deal'}", f"Сроки — {g['name']}", g["dates"], "logistician", g["batch_id"])
    chain("date:pay_in", "Платежи клиента", [x for x in rep["payments"] if x["kind"] == "payment_in"], "fd")
    chain("date:pay_out", "Платежи заводу", [x for x in rep["payments"] if x["kind"] == "payment_out"], "fd")
    m = rep["money"] or {}
    for p in m.get("positions") or []:
        if p["margin_dev_pp"] is not None and abs(p["margin_dev_pp"]) > thr["margin_pp"] and len(m["positions"]) > 1:
            found.append({"key": f"margin:{p['position_id']}", "kind": "margin", "title": f"Маржа — {p['name']}", "position_id": p["position_id"],
                          "batch_id": p["batch_id"], "role": "manager", "plan": f"{p['plan_margin_pct']}", "fact": f"{p['forecast_margin_pct']}",
                          "dev": p["margin_dev_pp"]})
    t = m.get("totals") or {}
    if t.get("margin_dev_pp") is not None and abs(t["margin_dev_pp"]) > thr["margin_pp"]:
        found.append({"key": "margin:deal", "kind": "margin", "title": "Маржа сделки", "position_id": None, "batch_id": None, "role": "manager",
                      "plan": f"{t['plan_margin_pct']}", "fact": f"{t['forecast_margin_pct']}", "dev": t["margin_dev_pp"]})
    n_new = 0
    for f in found:
        n = notes.get(f["key"])
        if n is not None:
            n.deviation_now, n.fact_value, n.plan_value = f["dev"], f["fact"], f["plan"]
            if n.status == "open":
                n.title = f["title"]
            continue
        unit = "дн." if f["kind"] == "date" else "п.п."
        sign = "+" if f["dev"] > 0 else ""
        title = f"Указать причину отклонения от плана: {f['title']} ({sign}{f['dev']:g} {unit})"
        n = PlanDeviationNote(deal_id=deal.id, baseline_id=rep["baseline"]["id"], key=f["key"], kind=f["kind"], title=f["title"],
                              position_id=f["position_id"], batch_id=f["batch_id"], role=f["role"], plan_value=f["plan"], fact_value=f["fact"],
                              deviation=f["dev"], deviation_now=f["dev"])
        db.add(n)
        db.flush()
        task = _task(db, deal, f["role"], title, f"pfdev:{n.id}")
        n.task_id = task.id if task else None
        n_new += 1
    return n_new


def check_all(db: Session) -> int:
    """Ежедневно: все сделки в исполнении со снимком плана."""
    ids = db.scalars(select(DealPlanBaseline.deal_id).distinct()).all()
    n = 0
    for did in ids:
        deal = db.get(Deal, did)
        if deal is not None and deal.execution_started and not deal.plan_fact_closed and deal.deleted_at is None and deal.archived_at is None:
            n += check(db, deal)
    return n


def explain(db: Session, note: PlanDeviationNote, user_id: str, reason: str) -> None:
    note.reason, note.status = reason.strip(), "explained"
    note.explained_by, note.explained_at = user_id, datetime.now(timezone.utc)
    if note.task_id:
        t = db.get(Task, note.task_id)
        if t is not None and t.done_at is None:
            t.done_at = datetime.now(timezone.utc)


def serialize_note(n: PlanDeviationNote, names: Optional[dict] = None, money: bool = True) -> dict[str, Any]:
    hide = n.kind == "margin" and not money
    return {"id": n.id, "key": n.key, "kind": n.kind, "title": n.title, "position_id": n.position_id, "batch_id": n.batch_id, "role": n.role,
            "plan_value": "" if hide else n.plan_value, "fact_value": "" if hide else n.fact_value,
            "deviation": None if hide else _f(n.deviation), "deviation_now": None if hide else _f(n.deviation_now),
            "reason": n.reason, "status": n.status, "task_id": n.task_id,
            "explained_by": (names or {}).get(n.explained_by, "") if n.explained_by else "",
            "explained_at": n.explained_at.isoformat() if n.explained_at else None,
            "created_at": n.created_at.isoformat() if n.created_at else None}


def closing_summary(db: Session, deal: Deal) -> Optional[dict]:
    """Итог сделки при закрытии план/факта: деньги план/прогноз/факт, сроки, отклонения с причинами, невыигранное (6а)."""
    rep = report(db, deal)
    if rep is None:
        return None
    dl = list({x["key"]: x for g in rep["groups"] for x in g["dates"]}.values())
    delivery = [x for x in dl if x["code"] == "delivery" and x["deviation_days"] is not None]
    final = max(delivery, key=lambda x: x["deviation_days"]) if delivery else None
    delays = [x["deviation_days"] for x in dl if x["deviation_days"] is not None]
    notes = db.scalars(select(PlanDeviationNote).where(PlanDeviationNote.deal_id == deal.id).order_by(PlanDeviationNote.created_at)).all()
    lost = db.scalars(select(DealLostLine).where(DealLostLine.deal_id == deal.id)).all()
    return {"at": datetime.now(timezone.utc).isoformat(), "baseline_seq": rep["baseline"]["seq"], "money": (rep["money"] or {}).get("totals"),
            "positions": [{k: p[k] for k in ("name", "plan_margin_pct", "forecast_margin_pct", "margin_dev_pp")} for p in (rep["money"] or {}).get("positions") or []],
            "dates": {"delivery_dev_days": final["deviation_days"] if final else None, "max_delay_days": max(delays) if delays else None,
                      "late_stages": sum(1 for x in dl if x["deviation_days"] is not None and x["deviation_days"] > 0)},
            "deviations": [{"title": n.title, "kind": n.kind, "deviation": _f(n.deviation_now if n.deviation_now is not None else n.deviation),
                            "reason": n.reason, "status": n.status} for n in notes],
            "outcome": {"partial": bool(deal.outcome_partial), "lost_lines": [{"name": x.name, "qty": x.qty, "reason": x.reason or x.reason_code} for x in lost]},
            "thresholds": rep["thresholds"]}
