"""D-284: финансовое планирование, этап 1 — план продаж, выручки и поступлений по месяцам и «Выручка план/факт».

Решение владельца 05.12.2026 («Обязательно делаем “Выручка план/факт”… начинай делать финансовый блок»); предложение —
проект «Финансовое планирование и “Выручка план/факт” — предложение (2026-12-05)». Пока владелец не ответил на вопросы
предложения, действуют рекомендованные там значения: выручка — по отгрузке, без НДС; направления — ГШО, запчасти, сервис.

Определения (одни для плитки пульта, таблицы и расшифровки):
- **Контрактация** — действующая цена сделки ГШО без НДС (как в «Выиграно за квартал») по дате подписания контракта;
  заявки на запчасти — сумма заявки по дате выигрыша. Сервис контрактацию не планирует.
- **Выручка (отгрузка)**:
  * ГШО — если по сделке внесено признание выручки по документу (УПД, акт), берутся документы (сумма в рублях из события);
    иначе оперативно: цена сделки без НДС делится поровну на этапы «Доставка клиенту» и признаётся по фактической дате
    каждого этапа. Отметка качества «оперативно, без документа».
  * Запчасти — отгрузки клиенту (дата отгрузки × цена строки заявки в рублях).
  * Сервис — закрытые наряды за счёт клиента: утверждённая смета без НДС на дату закрытия (валюта — по курсу ЦБ на дату).
- **Поступления** — оплаты клиентов: разнесения (подтверждённые и временные) на входящие обязательства клиентов по дате операции,
  в рублях (валюта — по курсу разнесения, иначе ЦБ на дату операции). С НДС — как пришли деньги.
- **План** — утверждённая версия года; если утверждённой нет — последний черновик с отметкой «план не утверждён».
- Пустое не равно нулю: нет плана — «план не задан», нет цены у сделки — сделка в списке «без цены», сумма частичная.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import String, select
from sqlalchemy.orm import Session

from ...models import FinPlanLine, FinPlanVersion
from ...core.clock import msk_date
from ..deal_service import audit
from .money import ZERO, dec, rate as to_rate, s

METRICS = {"contracting": "Контрактация", "revenue": "Выручка (отгрузка)", "receipts": "Поступления"}
LINES = {"gsho": "ГШО", "parts": "Запчасти", "service": "Сервис"}
METRIC_LINES = {"contracting": ("gsho", "parts"), "revenue": ("gsho", "parts", "service"), "receipts": ("gsho", "parts", "service")}
MONTHS = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]


# ---------------------------------------------------------------- курс
def _rate(db: Session, currency: str, on: date) -> Optional[Decimal]:
    from ...models import FxRate
    c = (currency or "RUB").upper()
    if c in ("RUB", "RUR"):
        return Decimal(1)
    memo = db.info.setdefault("fin_plan_fx", {})
    k = (c, on)
    if k not in memo:
        r = db.scalar(select(FxRate.rate).where(FxRate.currency == c, FxRate.on <= on).order_by(FxRate.on.desc(), FxRate.source).limit(1))
        memo[k] = Decimal(str(r)) if r else None
    return memo[k]


def _rub(db: Session, amount, currency: str, on: date) -> Optional[Decimal]:
    a, r = dec(amount), _rate(db, currency, on)
    return (a * r).quantize(Decimal("0.01")) if a is not None and r is not None else None


# ---------------------------------------------------------------- факт
def _row(metric, line, on: date, amount: Optional[Decimal], title: str, url: str, manager: Optional[str] = None, quality: str = "confirmed", note: str = "") -> dict:
    return {"metric": metric, "line": line, "on": on, "amount": amount, "title": title, "url": url, "manager_id": manager, "quality": quality, "note": note}


def fact_rows(db: Session, user, year: int) -> list[dict]:
    """Все фактические строки года (с суммой или с пометкой «нет суммы»). Видимость — по праву «Финансовое планирование»."""
    from ...models import Deal, ExecutionStage, FinanceRecognitionEvent, PartRequest, PartRequestLine, PartShipment, PartShipmentLine, WorkOrder
    from ..service_stock import approved_estimate
    from ...core.workflow import POST_WIN_STATUSES
    from ...api.workplace import _price
    y0, y1 = date(year, 1, 1), date(year, 12, 31)
    out: list[dict] = []
    deals = db.scalars(select(Deal).where(Deal.archived_at.is_(None), Deal.deleted_at.is_(None))).all()
    won = [d for d in deals if d.status in POST_WIN_STATUSES]
    # --- контрактация ГШО
    for d in won:
        if d.contract_signed_at and y0 <= d.contract_signed_at <= y1:
            p = _price(d)
            out.append(_row("contracting", "gsho", d.contract_signed_at, dec(p) if p is not None else None, f"{d.number} · {d.client.name if d.client else ''}",
                            f"/deals/{d.id}", d.manager_id, note="" if p is not None else "нет цены (нет утверждённого расчёта)"))
    # --- выручка ГШО: документы, иначе оперативно по «Доставке клиенту»
    by_deal_events: dict[str, list] = defaultdict(list)
    for ev in db.scalars(select(FinanceRecognitionEvent).where(FinanceRecognitionEvent.kind == "revenue", FinanceRecognitionEvent.status == "posted",
                                                                FinanceRecognitionEvent.deal_id.is_not(None))).all():
        by_deal_events[ev.deal_id].append(ev)
    stages = defaultdict(list)
    for st in db.scalars(select(ExecutionStage).where(ExecutionStage.code == "delivery")).all():
        stages[st.deal_id].append(st)
    for d in won:
        name = f"{d.number} · {d.client.name if d.client else ''}"
        if by_deal_events.get(d.id):
            for ev in by_deal_events[d.id]:
                if y0 <= ev.recognized_on <= y1:
                    out.append(_row("revenue", "gsho", ev.recognized_on, dec(ev.amount_rub), f"{name} · {ev.document_type} {ev.document_number}".strip(),
                                    f"/deals/{d.id}?tab=execution", d.manager_id, note="по документу"))
            continue
        sts = stages.get(d.id) or []
        done = [x for x in sts if x.actual_on and y0 <= x.actual_on <= y1]
        if not done:
            continue
        p = _price(d)
        share = (dec(p) / len(sts)).quantize(Decimal("0.01")) if p is not None else None
        for x in done:
            out.append(_row("revenue", "gsho", x.actual_on, share, f"{name} · {x.title}", f"/deals/{d.id}?tab=execution", d.manager_id, "operational",
                            ("оперативно: доставка клиенту, без УПД" + (f" · 1/{len(sts)} цены сделки" if len(sts) > 1 else "")) if p is not None
                            else "нет цены (нет утверждённого расчёта)"))
    # --- запчасти: контрактация (выигранные заявки) и выручка (отгрузки)
    from .. import parts_deals
    for r in parts_deals.rows(db, user):
        if r.get("block") == "won":
            on = parts_deals.as_of(r)
            if y0 <= on <= y1:
                pr = r.get("price_rub")
                out.append(_row("contracting", "parts", on, dec(pr) if pr else None, f"{r.get('number', '')} · {r.get('client_name', '')}".strip(" ·"),
                                r.get("url") or f"/deals/parts/{r.get('id')}", r.get("manager_id"), note="" if pr else "нет цены в строках заявки"))
    q = (select(PartShipment, PartShipmentLine, PartRequestLine, PartRequest)
         .join(PartShipmentLine, PartShipmentLine.shipment_id == PartShipment.id)
         .join(PartRequestLine, PartRequestLine.id == PartShipmentLine.request_line_id)
         .join(PartRequest, PartRequest.id == PartShipment.request_id)
         .where(PartShipment.shipped_on >= y0, PartShipment.shipped_on <= y1))
    for sh, sl, rl, req in db.execute(q).all():
        pr = (rl.calc or {}).get("price_rub")
        amt = (dec(pr) * dec(sl.qty)).quantize(Decimal("0.01")) if pr is not None and sl.qty else None
        out.append(_row("revenue", "parts", sh.shipped_on, amt, f"{sh.number} · заявка {req.number}", f"/deals/parts/{req.id}", req.manager_id,
                        note="" if amt is not None else "нет цены строки заявки"))
    # --- сервис: закрытые наряды за счёт клиента
    for wo in db.scalars(select(WorkOrder).where(WorkOrder.status == "closed", WorkOrder.billing == "client", WorkOrder.closed_at.is_not(None))).all():
        on = msk_date(wo.closed_at)
        if not (y0 <= on <= y1):
            continue
        est = approved_estimate(db, wo)
        amt = _rub(db, est.total_net, est.currency, on) if est is not None and est.total_net is not None else None
        out.append(_row("revenue", "service", on, amt, f"Наряд {wo.number}", f"/service?order={wo.id}", None,
                        note="" if amt is not None else ("нет утверждённой сметы" if est is None else "нет курса валюты сметы")))
    out.extend(_receipts(db, year))
    _assign_entities(db, out)
    return out


# ---------------------------------------------------------------- D-291: разрез по компаниям группы
def default_entity_id(db: Session) -> Optional[str]:
    from ..group_seller import default_seller
    e = default_seller(db)
    return e.id if e else None


def entities(db: Session) -> list[dict]:
    from ...models import LegalEntity
    return [{"id": e.id, "code": e.code, "name": e.name} for e in db.scalars(select(LegalEntity).order_by(LegalEntity.code)).all()]


def _assign_entities(db: Session, rows: list[dict]) -> None:
    """Компания группы строки факта: продавец по договору с клиентом (юр. блок), иначе — компания, продающая клиентам (РФ).
    Поступления — компания обязательства."""
    from ...models import Contract, Deal
    default = default_entity_id(db)
    by_deal = {d.id: d.seller_entity_id for d in db.scalars(select(Deal).where(Deal.seller_entity_id.is_not(None))).all()}   # продавец сделки
    for c in db.scalars(select(Contract).where(Contract.deal_id.is_not(None), Contract.cp_kind == "client", Contract.own_entity_id.is_not(None))).all():
        by_deal[c.deal_id] = c.own_entity_id   # договор с клиентом важнее
    for r in rows:
        if r.get("entity_id"):
            continue
        did = r["url"].split("/")[2].split("?")[0] if r["url"].startswith("/deals/") and not r["url"].startswith("/deals/parts") else None
        r["entity_id"] = by_deal.get(did) or default


def _receipts(db: Session, year: int) -> list[dict]:
    from ...models import FinanceAllocation, FinanceObligation, FinanceTransaction
    from .planfact import tx_date
    y0, y1 = date(year, 1, 1), date(year, 12, 31)
    q = (select(FinanceAllocation, FinanceObligation, FinanceTransaction)
         .join(FinanceObligation, FinanceObligation.id == FinanceAllocation.obligation_id)
         .join(FinanceTransaction, FinanceTransaction.id == FinanceAllocation.transaction_id)
         .where(FinanceAllocation.status == "confirmed", FinanceObligation.direction == "in",
                FinanceObligation.counterparty_kind == "client", FinanceTransaction.status == "posted", FinanceTransaction.reversed_by_id.is_(None)))
    out = []
    for al, ob, tx in db.execute(q).all():
        if tx.withdrawn_at is not None:
            continue
        on = tx_date(tx)
        if not (y0 <= on <= y1):
            continue
        cur = (ob.currency or "RUB").upper()
        amt = dec(al.amount_obligation) * dec(al.fx_rate) if al.fx_rate and cur != "RUB" else _rub(db, al.amount_obligation, cur, on)
        line = "parts" if ob.source_type == "part_request" else "service" if ob.source_type == "service_order" else "gsho"
        out.append({**_row("receipts", line, on, amt.quantize(Decimal("0.01")) if amt is not None else None,
                        f"{ob.counterparty_name_snapshot} · {ob.title}".strip(" ·"), f"/finance?tab=liquidity&tx={tx.id}", None,
                        "confirmed" if al.status == "confirmed" else "provisional",
                        ("" if al.status == "confirmed" else "временное разнесение") if amt is not None else "нет курса"), "entity_id": ob.legal_entity_id})
    return out


# ---------------------------------------------------------------- план
def current_version(db: Session, year: int) -> Optional[FinPlanVersion]:
    v = db.scalar(select(FinPlanVersion).where(FinPlanVersion.year == year, FinPlanVersion.status == "approved").order_by(FinPlanVersion.approved_at.desc()).limit(1))
    return v or db.scalar(select(FinPlanVersion).where(FinPlanVersion.year == year, FinPlanVersion.status == "draft").order_by(FinPlanVersion.created_at.desc()).limit(1))


def plan_grid(db: Session, v: Optional[FinPlanVersion], entity_key: str = "") -> dict:
    """{metric: {line: [12 сумм | None]}} — план группы целиком (entity_key="") или компании группы (D-291), без менеджеров."""
    grid = {m: {ln: [None] * 12 for ln in METRIC_LINES[m]} for m in METRICS}
    if v is None:
        return grid
    for pl in db.scalars(select(FinPlanLine).where(FinPlanLine.version_id == v.id, FinPlanLine.entity_key == entity_key, FinPlanLine.manager_key == "")).all():
        if pl.metric in grid and pl.line in grid[pl.metric]:
            grid[pl.metric][pl.line][pl.month - 1] = dec(pl.amount)
    return grid


def version_dto(db: Session, v: FinPlanVersion) -> dict:
    from ...models import User
    nm = lambda uid: (db.get(User, uid).display_name if uid and db.get(User, uid) else "")   # noqa: E731
    return {"id": v.id, "year": v.year, "title": v.title or f"План {v.year}", "kind": v.kind, "status": v.status,
            "status_title": {"draft": "черновик", "approved": "утверждён", "archived": "в архиве"}[v.status], "fx_rates": v.fx_rates or {},
            "reason": v.reason, "comment": v.comment, "created_by": nm(v.created_by), "approved_by": nm(v.approved_by),
            "approved_at": v.approved_at.isoformat() if v.approved_at else None, "created_at": v.created_at.isoformat() if v.created_at else None,
            "based_on_id": v.based_on_id}


def create_version(db: Session, user, year: int, title: str, based_on_id: Optional[str], reason: str, fx_rates: dict) -> FinPlanVersion:
    if not (2020 <= year <= 2100):
        raise HTTPException(422, "Год плана указан неверно")
    base = db.get(FinPlanVersion, based_on_id) if based_on_id else None
    if based_on_id and (base is None or base.year != year):
        raise HTTPException(422, "Версия-основа не найдена или другого года")
    from ...core.roles import Role
    if _clean_fx(fx_rates or {}) and not user.has(Role.FD, Role.GD):
        raise HTTPException(403, "Бюджетный курс утверждают ФД и ЗГД")
    if base is not None and base.status == "approved" and not reason.strip():
        raise HTTPException(422, "Укажите причину новой версии утверждённого плана")
    v = FinPlanVersion(year=year, title=title.strip()[:255] or f"План {year}", kind="reforecast" if base is not None and base.status == "approved" else "budget",
                       fx_rates=_clean_fx(fx_rates or (base.fx_rates if base is not None else {})), based_on_id=base.id if base is not None else None,
                       reason=reason.strip(), created_by=user.id)
    db.add(v)
    db.flush()
    if base is not None:
        for pl in db.scalars(select(FinPlanLine).where(FinPlanLine.version_id == base.id)).all():
            db.add(FinPlanLine(version_id=v.id, metric=pl.metric, line=pl.line, entity_key=pl.entity_key, manager_key=pl.manager_key, month=pl.month, amount=pl.amount))
    audit(db, user.id, None, "fin_plan", v.id, "create", after={"year": year, "based_on": v.based_on_id, "reason": v.reason})
    return v


def _clean_fx(fx: dict) -> dict:
    out = {}
    for k, val in (fx or {}).items():
        c = str(k).upper().strip()[:3]
        try:
            r = to_rate(val)
        except ValueError:
            continue
        if len(c) == 3 and c != "RUB" and r is not None and r > 0:
            out[c] = format(r.normalize(), "f")
    return out


def save_lines(db: Session, user, v: FinPlanVersion, cells: list[dict], fx_rates: Optional[dict], comment: Optional[str], entity_key: str = "") -> int:
    """Правка черновика: ячейки {metric, line, month, amount|null}. Пустая сумма — строка удаляется (план не задан)."""
    if v.status != "draft":
        raise HTTPException(409, "Утверждённый план не меняется — создайте новую версию с причиной")
    n = 0
    for c in cells or []:
        m, ln, mo = str(c.get("metric") or ""), str(c.get("line") or ""), int(c.get("month") or 0)
        if not _valid_cell(db, m, ln) or not 1 <= mo <= 12:
            raise HTTPException(422, f"Неверная ячейка плана: {m} / {ln} / {mo}")
        raw = c.get("amount")
        amt = dec(raw) if raw not in (None, "") else None
        if amt is not None and amt < 0:
            raise HTTPException(422, "План не может быть отрицательным")
        row = db.scalar(select(FinPlanLine).where(FinPlanLine.version_id == v.id, FinPlanLine.metric == m, FinPlanLine.line == ln,
                                                  FinPlanLine.entity_key == entity_key, FinPlanLine.manager_key == "", FinPlanLine.month == mo))
        if amt is None:
            if row is not None:
                db.delete(row)
                n += 1
        elif row is None:
            db.add(FinPlanLine(version_id=v.id, metric=m, line=ln, entity_key=entity_key, month=mo, amount=amt.quantize(Decimal("0.01"))))
            db.flush()
            n += 1
        elif dec(row.amount) != amt:
            row.amount = amt.quantize(Decimal("0.01"))
            n += 1
    if fx_rates is not None and _clean_fx(fx_rates) != (v.fx_rates or {}):
        from ...core.roles import Role
        if not user.has(Role.FD, Role.GD):   # D-291 (решение владельца 05.12, вопрос 8): курс утверждают ФД и ЗГД
            raise HTTPException(403, "Бюджетный курс утверждают ФД и ЗГД")
        v.fx_rates = _clean_fx(fx_rates)
    if comment is not None:
        v.comment = comment.strip()
    v.updated_at = datetime.now(timezone.utc)
    audit(db, user.id, None, "fin_plan", v.id, "lines", after={"changed": n})
    return n


# D-287: в плане также себестоимость по направлениям (cogs) и постоянные расходы по статьям бюджета (opex)
PLAN_EXTRA = {"cogs": "Себестоимость проданного", "opex": "Расходы по статьям", "cash": "Движение денег (БДДС)"}


def _valid_cell(db: Session, m: str, ln: str) -> bool:
    if m in METRICS:
        return ln in METRIC_LINES[m]
    if m == "cogs":
        return ln in METRIC_LINES["revenue"]
    if m == "cash":
        from .plan_cash import ITEMS
        return ln in ITEMS
    if m == "opex":
        from ...models import FinBudgetItem
        it = db.get(FinBudgetItem, ln)
        return it is not None and it.is_active
    return False


def extra_grid(db: Session, v: Optional[FinPlanVersion]) -> dict:
    """План себестоимости и статей расходов: {"cogs": {line: [12]}, "opex": {code: [12]}}."""
    from .plan_cash import ITEMS as CASH
    from .plan_pnl import items
    out = {"cogs": {ln: [None] * 12 for ln in METRIC_LINES["revenue"]}, "opex": {i.code: [None] * 12 for i in items(db)}, "cash": {k: [None] * 12 for k in CASH}}
    if v is None:
        return out
    for pl in db.scalars(select(FinPlanLine).where(FinPlanLine.version_id == v.id, FinPlanLine.metric.in_(("cogs", "opex", "cash")),
                                                   FinPlanLine.entity_key == "", FinPlanLine.manager_key == "")).all():
        if pl.line in out[pl.metric]:
            out[pl.metric][pl.line][pl.month - 1] = dec(pl.amount)
    return out


def approve(db: Session, user, v: FinPlanVersion) -> FinPlanVersion:
    if v.status != "draft":
        raise HTTPException(409, "Утвердить можно только черновик")
    if not db.scalar(select(FinPlanLine.id).where(FinPlanLine.version_id == v.id).limit(1)):
        raise HTTPException(422, "В плане нет ни одной суммы")
    for old in db.scalars(select(FinPlanVersion).where(FinPlanVersion.year == v.year, FinPlanVersion.status == "approved")).all():
        old.status = "archived"
    v.status, v.approved_by, v.approved_at = "approved", user.id, datetime.now(timezone.utc)
    audit(db, user.id, None, "fin_plan", v.id, "approve", after={"year": v.year})
    return v


# ---------------------------------------------------------------- отчёт план/факт
def report(db: Session, user, year: int, today: date, manager_id: Optional[str] = None, entity_id: Optional[str] = None) -> dict:
    v = current_version(db, year)
    grid = plan_grid(db, v, entity_id or "")
    rows = fact_rows(db, user, year)
    if manager_id:
        rows = [r for r in rows if r["manager_id"] == manager_id]
    if entity_id:
        rows = [r for r in rows if r.get("entity_id") == entity_id]
    fact = {m: {ln: [ZERO] * 12 for ln in METRIC_LINES[m]} for m in METRICS}
    missing = {m: 0 for m in METRICS}
    operational = {m: 0 for m in METRICS}
    for r in rows:
        if r["amount"] is None:
            missing[r["metric"]] += 1
            continue
        if r["line"] in fact[r["metric"]]:
            fact[r["metric"]][r["line"]][r["on"].month - 1] += r["amount"]
        if r["quality"] in ("operational", "provisional"):
            operational[r["metric"]] += 1
    cur_m = today.month if today.year == year else (12 if today.year > year else 0)
    out_metrics = {}
    for m, title in METRICS.items():
        lines = []
        for ln in METRIC_LINES[m]:
            plan_m, fact_m = grid[m][ln], fact[m][ln]
            lines.append({"line": ln, "title": LINES[ln], "plan": [s(x) for x in plan_m], "fact": [s(x) if i < cur_m else None for i, x in enumerate(fact_m)],
                          **_totals(plan_m, fact_m, cur_m, today)})
        tot_plan = [_sum([grid[m][ln][i] for ln in METRIC_LINES[m]]) for i in range(12)]
        tot_fact = [sum((fact[m][ln][i] for ln in METRIC_LINES[m]), ZERO) for i in range(12)]
        out_metrics[m] = {"title": title, "lines": lines, "total": {"plan": [s(x) for x in tot_plan], "fact": [s(x) if i < cur_m else None for i, x in enumerate(tot_fact)],
                                                                    **_totals(tot_plan, tot_fact, cur_m, today)},
                          "missing_amount": missing[m], "operational": operational[m]}
    return {"year": year, "months": MONTHS, "current_month": cur_m, "version": version_dto(db, v) if v else None, "entity_id": entity_id,
            "payments": contract_payments(db, today, entity_id) if today.year == year else None,
            "plan_state": "approved" if v is not None and v.status == "approved" else ("draft" if v is not None else "none"),
            "metrics": out_metrics, "definitions": DEFINITIONS}


def _sum(vals: list) -> Optional[Decimal]:
    have = [x for x in vals if x is not None]
    return sum(have, ZERO) if have else None


def _totals(plan: list, fact: list, cur_m: int, today: date) -> dict:
    """Итоги: месяц, квартал и год к дате; % выполнения — только если план задан и больше нуля."""
    q = (today.month - 1) // 3 if cur_m else 0
    spans = {"month": (cur_m - 1, cur_m) if cur_m else (0, 0), "quarter": (q * 3, q * 3 + 3), "ytd": (0, cur_m), "year": (0, 12)}
    out = {}
    for k, (a, b) in spans.items():
        p = _sum(plan[a:b])
        f = sum(fact[a:min(b, cur_m)], ZERO) if cur_m else ZERO
        out[k] = {"plan": s(p), "fact": s(f), "pct": float(round(f / p * 100, 1)) if p else None, "deviation": s(f - p) if p is not None else None}
    return out


DEFINITIONS = {
    "contracting": "Цена подписанных договоров без НДС: сделки ГШО — по дате контракта (действующая цена, как в «Выиграно за квартал»); заявки на запчасти — по дате выигрыша.",
    "revenue": "Отгрузка клиенту без НДС: ГШО — по УПД или акту, если внесены, иначе оперативно по факту «Доставка клиенту» (цена сделки поровну на доставки); "
               "запчасти — отгрузки по цене строк заявки; сервис — закрытые наряды за счёт клиента по утверждённой смете.",
    "receipts": "Оплаты клиентов по дате операции, с НДС: только подтверждённые разнесения проведённых операций.",
    "plan": "Утверждённая версия плана года; если её нет — последний черновик с отметкой «план не утверждён». Пустая ячейка — «план не задан», не ноль.",
}


# ---------------------------------------------------------------- этап 3: портфель и прогноз выполнения
# Вероятности этапов воронки — решения владельца 05.12 (вопрос 5 и уточнение вечером 05.12). Только для прогноза контрактации.
# Этап определяется по статусу сделки и отправкам КП, а не по документам: типовой договор, пришедший вместе с тендерной
# документацией, вероятность не повышает. «Уточнённое КП» — клиенту отправлена вторая и следующая редакция КП (журнал отправок КП);
# «договор прислан» — сделка выиграна и в статусе «Контракт» (договор на подписание), ещё не подписан.
# Итог владельца 05.12, 21:10: четыре ступени, все — события у клиента. «Утверждено, КП не отправлено» в сумму прогноза не входит
# (вероятность 0), но остаётся в списке «что дожать» с пометкой.
PIPELINE_WEIGHTS = {"kp_sent": Decimal("0.10"), "negotiation": Decimal("0.25"), "kp_refined": Decimal("0.50"), "contract": Decimal("0.80")}
PIPELINE_TITLES = {"approved": "утверждено, КП не отправлено — в прогноз не входит", "kp_sent": "КП отправлено", "negotiation": "торги и переговоры",
                   "kp_refined": "отправлено уточнённое (новое) КП", "contract": "договор прислан на согласование"}


def portfolio_rows(db: Session, user, today: date) -> list[dict]:
    """Подписано (выиграно), но ещё не отгружено. ГШО — доли цены по неисполненным «Доставкам клиенту» с плановой
    (уточнённой) датой; запчасти — заказано клиентом, не отгружено (без даты); сервис — открытые наряды за счёт клиента со сметой (без даты)."""
    from ...core.workflow import POST_WIN_STATUSES
    from ...models import Deal, ExecutionStage, FinanceRecognitionEvent, WorkOrder
    from ...api.workplace import _price
    from ..service_stock import approved_estimate
    from .. import parts_deals
    out = []
    with_docs = set(db.scalars(select(FinanceRecognitionEvent.deal_id).where(FinanceRecognitionEvent.kind == "revenue", FinanceRecognitionEvent.status == "posted")).all())
    stages = defaultdict(list)
    for st in db.scalars(select(ExecutionStage).where(ExecutionStage.code == "delivery")).all():
        stages[st.deal_id].append(st)
    for d in db.scalars(select(Deal).where(Deal.archived_at.is_(None), Deal.deleted_at.is_(None))).all():
        if d.status not in POST_WIN_STATUSES or d.id in with_docs or not d.contract_signed_at:
            continue
        sts = stages.get(d.id) or []
        rest = [x for x in sts if not x.actual_on]
        if not rest:
            continue
        p = _price(d)
        share = (dec(p) / len(sts)).quantize(Decimal("0.01")) if p is not None else None
        for x in rest:
            on = x.refined_on or x.planned_on
            out.append({"line": "gsho", "on": on, "amount": share, "overdue": bool(on and on < today), "title": f"{d.number} · {d.client.name if d.client else ''} · {x.title}",
                        "url": f"/deals/{d.id}?tab=execution", "manager_id": d.manager_id,
                        "note": ("доставка просрочена — дата прошла, факта нет" if on and on < today else ("уточнённая дата" if x.refined_on else "плановая дата")) if on else "даты доставки нет"})
    for r in parts_deals.rows(db, user, include_closed=False):
        if r.get("ordered_rub"):
            out.append({"line": "parts", "on": None, "amount": dec(r["ordered_rub"]), "overdue": False, "title": f"{r['number']} · {r.get('client_name', '')}",
                        "url": r.get("url"), "manager_id": r.get("manager_id"), "note": "заказано клиентом, не отгружено"})
    for wo in db.scalars(select(WorkOrder).where(WorkOrder.billing == "client", WorkOrder.status.notin_(("closed", "cancelled", "draft")))).all():
        est = approved_estimate(db, wo)
        if est is not None and est.total_net:
            out.append({"line": "service", "on": None, "amount": _rub(db, est.total_net, est.currency, today), "overdue": False, "title": f"Наряд {wo.number}",
                        "url": f"/service?order={wo.id}", "manager_id": None, "note": "открытый наряд, смета утверждена"})
    return out


def pipeline_rows(db: Session, user) -> list[dict]:
    """Воронка до подписания: сделки ГШО (утверждено, КП, торги, заключение контракта) с действующей ценой и черновой вероятностью."""
    from sqlalchemy import func as sa_func
    from ...core.workflow import DealStatus
    from ...models import Deal, KpDispatch
    from ...api.workplace import _price
    out = []
    revisions = dict(db.execute(select(KpDispatch.deal_id, sa_func.count(sa_func.distinct(sa_func.coalesce(KpDispatch.version_id, sa_func.cast(KpDispatch.revision_no, String)))))
                                .group_by(KpDispatch.deal_id)).all())
    for d in db.scalars(select(Deal).where(Deal.archived_at.is_(None), Deal.deleted_at.is_(None))).all():
        if d.status == DealStatus.CONTRACT and not d.contract_signed_at:
            stage = "contract"
        elif d.status == DealStatus.KP_SENT:
            stage = "kp_refined" if (revisions.get(d.id) or 0) >= 2 else ("negotiation" if d.negotiation_info else "kp_sent")
        elif d.status == DealStatus.APPROVED:
            stage = "approved"
        else:
            continue
        p = _price(d)
        w = PIPELINE_WEIGHTS.get(stage, Decimal(0))
        out.append({"line": "gsho", "stage": stage, "stage_title": PIPELINE_TITLES[stage], "weight": float(w), "amount": dec(p) if p is not None else None,
                    "weighted": (dec(p) * w).quantize(Decimal("0.01")) if p is not None else None,
                    "title": f"{d.number} · {d.client.name if d.client else ''}", "url": f"/deals/{d.id}", "manager_id": d.manager_id})
    return out


def forecast(db: Session, user, year: int, today: date, rep: Optional[dict] = None) -> dict:
    """Прогноз на конец квартала и года по выручке и контрактации — три сценария, одна методика:
    - осторожный: факт + портфель с датой в оставшейся части периода (ГШО);
    - базовый: осторожный + просроченные доставки (дата прошла, факта нет — ожидаются сейчас) + запчасти и сервис «заказано, не отгружено»;
    - оптимистичный: базовый + доставки без даты.
    Контрактация: осторожный — факт; базовый — + взвешенная воронка; оптимистичный — + воронка целиком (без взвешивания)."""
    rep = rep or report(db, user, year, today)
    if today.year != year:
        return {"available": False, "reason": "прогноз строится только для текущего года"}
    q = (today.month - 1) // 3
    q_end = date(year, q * 3 + 3, [31, 30, 30, 31][q])
    y_end = date(year, 12, 31)
    port = portfolio_rows(db, user, today)
    pipe = pipeline_rows(db, user)
    res: dict = {"available": True, "weights": {k: float(v) for k, v in PIPELINE_WEIGHTS.items()}, "weights_state": "утверждены владельцем 05.12: КП 10 %, торги 25 %, уточнённое КП 50 %, договор на согласовании 80 %; неотправленное КП и типовой договор из тендера вероятность не дают",
                 "weight_titles": PIPELINE_TITLES}
    for span, end in (("quarter", q_end), ("year", y_end)):
        rv = rep["metrics"]["revenue"]["total"][span]
        fact = dec(rv["fact"]) or ZERO
        dated = sum((x["amount"] for x in port if x["amount"] is not None and x["on"] and today <= x["on"] <= end), ZERO)
        overdue = sum((x["amount"] for x in port if x["amount"] is not None and x["overdue"]), ZERO)
        undated_other = sum((x["amount"] for x in port if x["amount"] is not None and x["on"] is None and x["line"] != "gsho"), ZERO)
        undated_gsho = sum((x["amount"] for x in port if x["amount"] is not None and x["on"] is None and x["line"] == "gsho"), ZERO)
        plan = dec(rv["plan"])
        sc = {"cautious": fact + dated, "base": fact + dated + overdue + undated_other, "optimistic": fact + dated + overdue + undated_other + undated_gsho}
        cv = rep["metrics"]["contracting"]["total"][span]
        cfact = dec(cv["fact"]) or ZERO
        w = sum((x["weighted"] for x in pipe if x["weighted"] is not None), ZERO)
        full = sum((x["amount"] for x in pipe if x["amount"] is not None), ZERO)
        cplan = dec(cv["plan"])
        csc = {"cautious": cfact, "base": cfact + w, "optimistic": cfact + full}
        res[span] = {"end": end.isoformat(),
                     "revenue": {"plan": s(plan), "fact": s(fact), **{k: {"amount": s(v), "pct": float(round(v / plan * 100, 1)) if plan else None,
                                                                         "gap": s(v - plan) if plan is not None else None} for k, v in sc.items()},
                                 "parts": {"dated": s(dated), "overdue": s(overdue), "undated_other": s(undated_other), "undated_gsho": s(undated_gsho)}},
                     "contracting": {"plan": s(cplan), "fact": s(cfact), **{k: {"amount": s(v), "pct": float(round(v / cplan * 100, 1)) if cplan else None,
                                                                              "gap": s(v - cplan) if cplan is not None else None} for k, v in csc.items()}}}
    # что влияет на выполнение квартала: просроченные доставки и крупнейшие сделки воронки
    res["overdue"] = sorted(({**x, "on": x["on"].isoformat() if x["on"] else None, "amount": s(x["amount"])} for x in port if x["overdue"]),
                            key=lambda x: -(float(x["amount"] or 0)))[:20]
    res["dated"] = sorted(({**x, "on": x["on"].isoformat(), "amount": s(x["amount"])} for x in port if x["on"] and today <= x["on"] <= q_end),
                          key=lambda x: x["on"])[:30]
    res["pipeline"] = sorted(({**x, "amount": s(x["amount"]), "weighted": s(x["weighted"])} for x in pipe if x["amount"] is not None),
                             key=lambda x: -float(x["weighted"] or 0))[:20]
    res["portfolio_by_month"] = _by_month(port, year)
    res["no_price"] = sum(1 for x in port + pipe if x["amount"] is None)
    res["method"] = FORECAST_METHOD
    return res


def _by_month(port: list[dict], year: int) -> dict:
    m = [ZERO] * 12
    later = undated = ZERO
    for x in port:
        if x["amount"] is None:
            continue
        if x["on"] is None:
            undated += x["amount"]
        elif x["on"].year == year:
            m[x["on"].month - 1] += x["amount"]
        elif x["on"].year > year:
            later += x["amount"]
    return {"months": [s(v) for v in m], "later": s(later), "undated": s(undated)}


FORECAST_METHOD = ("Выручка: осторожный прогноз — факт плюс доставки ГШО с плановой датой до конца периода; базовый — плюс просроченные доставки "
                   "(дата прошла, факта нет) и заказанные, но не отгруженные запчасти и сервис; оптимистичный — плюс доставки без даты. "
                   "Контрактация: осторожный — факт; базовый — плюс воронка, взвешенная по вероятностям этапов (по статусу сделки; типовой договор из тендерной документации не повышает); "
                   "оптимистичный — плюс вся воронка. Суммы без НДС; сделки без цены в прогноз не входят.")


# ---------------------------------------------------------------- D-289: Excel — выгрузка и загрузка плана
XLSX_SHEET = "План"


def _rows_for_excel(db: Session, user, v: FinPlanVersion) -> list[tuple[str, str, str, str]]:
    """(код показателя, код строки, показатель, строка) — в том же составе, что видит пользователь на «Вводе плана»."""
    from .plan_cash import ITEMS as CASH
    from .plan_pnl import items as budget_items
    out = [(m, ln, METRICS[m], LINES[ln]) for m in METRICS for ln in METRIC_LINES[m]]
    if user.can("cost", 1):
        out += [("cogs", ln, PLAN_EXTRA["cogs"], LINES[ln]) for ln in METRIC_LINES["revenue"]]
    out += [("opex", i.code, PLAN_EXTRA["opex"], i.title) for i in budget_items(db)]
    if user.can("finance_section", 1):
        out += [("cash", k, PLAN_EXTRA["cash"], t) for k, t in CASH.items()]
    return out


def to_xlsx(db: Session, user, v: FinPlanVersion) -> bytes:
    """Шаблон и выгрузка: суммы в млн ₽; служебные столбцы A–B (коды) не менять — по ним строка находится при загрузке."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font
    grid = {**plan_grid(db, v), **extra_grid(db, v)}
    wb = Workbook()
    ws = wb.active
    ws.title = XLSX_SHEET
    ws.append(["код", "строка", "Показатель", "Строка", *[m.capitalize() for m in MONTHS], "Год"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for m, ln, mt, lt in _rows_for_excel(db, user, v):
        vals = (grid.get(m) or {}).get(ln) or [None] * 12
        r = ws.max_row + 1
        ws.append([m, ln, mt, lt, *[float(x) / 1e6 if x is not None else None for x in vals], f"=SUM(E{r}:P{r})"])
        for c in ws[r][4:16]:
            c.number_format = "0.000"
    ws.column_dimensions["A"].hidden = True
    ws.column_dimensions["B"].hidden = True
    ws.column_dimensions["C"].width = 26
    ws.column_dimensions["D"].width = 40
    ws.freeze_panes = "E2"
    note = wb.create_sheet("Как заполнять")
    for line in (f"План {v.year}: «{v.title}» ({version_dto(db, v)['status_title']}).",
                 "Суммы — в миллионах рублей (1,5 = 1 500 000 ₽). Выручка, контрактация и себестоимость — без НДС; поступления и движение денег — с НДС.",
                 "Пустая ячейка — «план не задан» (не ноль). Чтобы задать ноль, впишите 0.",
                 "Скрытые столбцы A–B — коды строк; не удаляйте и не меняйте их. Строки можно не трогать — загрузятся только изменённые суммы.",
                 "Загрузить можно только в черновик: «План и бюджет» → «Ввод плана» → «Загрузить из Excel»."):
        note.append([line])
    note.column_dimensions["A"].width = 120
    ws.sheet_properties.tabColor = "101B2D"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def from_xlsx(db: Session, user, v: FinPlanVersion, data: bytes) -> dict:
    """Разбор загруженного файла в ячейки плана (без записи): {"cells": [...], "changed": n, "errors": [...]}. Пишет save_lines."""
    import io
    from openpyxl import load_workbook
    if v.status != "draft":
        raise HTTPException(409, "Загрузить можно только в черновик плана")
    try:
        wb = load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    except Exception:  # noqa: BLE001
        raise HTTPException(422, "Файл не читается как Excel (.xlsx)")
    if XLSX_SHEET not in wb.sheetnames:
        raise HTTPException(422, f"В файле нет листа «{XLSX_SHEET}» — возьмите шаблон кнопкой «Скачать в Excel»")
    allowed = {(m, ln) for m, ln, _, _ in _rows_for_excel(db, user, v)}
    grid = {**plan_grid(db, v), **extra_grid(db, v)}
    cells, errors = [], []
    for i, row in enumerate(wb[XLSX_SHEET].iter_rows(min_row=2, values_only=True), start=2):
        if not row or not row[0]:
            continue
        m, ln = str(row[0]).strip(), str(row[1] or "").strip()
        if (m, ln) not in allowed:
            errors.append(f"строка {i}: неизвестная или недоступная строка плана ({m} / {ln})")
            continue
        for k in range(12):
            raw = row[4 + k] if len(row) > 4 + k else None
            if isinstance(raw, str):
                raw = raw.replace(" ", "").replace(" ", "").replace(",", ".") or None
            try:
                val = None if raw is None else (Decimal(str(raw)) * Decimal(1_000_000)).quantize(Decimal("0.01"))
            except Exception:  # noqa: BLE001
                errors.append(f"строка {i}, {MONTHS[k]}: «{raw}» — не число")
                continue
            if val is not None and val < 0:
                errors.append(f"строка {i}, {MONTHS[k]}: план не может быть отрицательным")
                continue
            old = (grid.get(m) or {}).get(ln, [None] * 12)[k]
            if (old is None) != (val is None) or (old is not None and val is not None and dec(old) != val):
                cells.append({"metric": m, "line": ln, "month": k + 1, "amount": str(val) if val is not None else None})
    return {"cells": cells, "changed": len(cells), "errors": errors[:50]}



# ---------------------------------------------------------------- D-291: оплата по условиям договора (решение владельца 05.12, вопрос 1)
def contract_payments(db: Session, today: date, entity_id: Optional[str] = None) -> dict:
    """Клиентские обязательства (строятся из условий оплаты договора/сделки) со сроком в текущем квартале: к оплате, получено, просрочено.
    Источник — существующий реестр обязательств; суммы в рублях по курсу ЦБ на сегодня, с НДС."""
    from ...models import FinanceAllocation, FinanceObligation
    q = (today.month - 1) // 3
    q0, q1 = date(today.year, q * 3 + 1, 1), date(today.year, q * 3 + 3, [31, 30, 30, 31][q])
    paid = defaultdict(lambda: ZERO)
    from ...models import FinanceTransaction
    for al in db.scalars(select(FinanceAllocation).join(FinanceTransaction, FinanceTransaction.id == FinanceAllocation.transaction_id)
                         .where(FinanceAllocation.status == "confirmed", FinanceTransaction.status == "posted",
                                FinanceTransaction.withdrawn_at.is_(None), FinanceTransaction.reversed_by_id.is_(None))).all():
        paid[al.obligation_id] += dec(al.amount_obligation) or ZERO
    default = default_entity_id(db)
    due = got = overdue = ZERO
    rows = []
    for o in db.scalars(select(FinanceObligation).where(FinanceObligation.direction == "in", FinanceObligation.counterparty_kind == "client",
                                                        FinanceObligation.is_active.is_(True), FinanceObligation.superseded_by_id.is_(None))).all():
        on = o.legal_due_on
        if on is None or not (q0 <= on <= q1):
            continue
        if entity_id and (o.legal_entity_id or default) != entity_id:
            continue
        amt, p = _rub(db, o.amount, o.currency, today), _rub(db, min(paid[o.id], dec(o.amount) or ZERO), o.currency, today)
        if amt is None or p is None:
            continue
        due += amt
        got += p
        rest = amt - p
        if rest > 0 and on < today:
            overdue += rest
        if rest > 0:
            rows.append({"title": f"{o.counterparty_name_snapshot} · {o.title}".strip(" ·"), "on": on.isoformat(), "amount": s(rest), "overdue": on < today,
                         "url": f"/deals/{o.deal_id}?tab=payments" if o.deal_id else "/finance?tab=calendar"})
    rows.sort(key=lambda x: (not x["overdue"], x["on"]))
    return {"quarter_from": q0.isoformat(), "quarter_to": q1.isoformat(), "due": s(due), "paid": s(got), "rest": s(due - got), "overdue": s(overdue),
            "pct": float(round(got / due * 100, 1)) if due else None, "rows": rows[:30],
            "method": "Оплаты клиентов со сроком в текущем квартале по условиям договора (график платежей сделки и договора), с НДС; получено — только подтверждённые разнесения проведённых операций."}


def fx_hint(db: Session, today: date) -> dict:
    """Подсказка для бюджетного курса: курс ЦБ сегодня и средний за 90 дней. Утверждают ФД и ЗГД (вопрос 8)."""
    from datetime import timedelta
    from ...models import FxRate
    out = {}
    for c in ("USD", "EUR", "CNY"):
        rows = db.scalars(select(FxRate).where(FxRate.currency == c, FxRate.on >= today - timedelta(days=90), FxRate.on <= today, FxRate.source == "cbr")).all()
        if not rows:
            continue
        cur = max(rows, key=lambda r: r.on)
        out[c] = {"cbr": str(round(Decimal(str(cur.rate)), 4)), "on": cur.on.isoformat(), "avg90": str(round(sum(Decimal(str(r.rate)) for r in rows) / len(rows), 4))}
    return out



# ---------------------------------------------------------------- D-295: предложение бюджетного курса от ИИ (решение владельца 05.12, вопрос 8)
def fx_ai_suggest(db: Session, user, year: int, today: date) -> dict:
    """ИИ предлагает бюджетный курс на год по **открытым** данным: среднемесячные курсы ЦБ за 24 месяца. Никаких данных компании
    (сделок, сумм, контрагентов) в запрос не уходит. Ответ проверяется: курс не дальше ±40 % от текущего курса ЦБ, иначе отбрасывается.
    Утверждают ФД и ЗГД — предложение только подставляется в поле, сохраняется вручную."""
    import json as _json
    from datetime import timedelta
    from ...models import FxRate
    from .. import ai_gateway as gw
    series: dict[str, list] = {}
    current: dict[str, Decimal] = {}
    for c in ("USD", "EUR", "CNY"):
        rows = db.scalars(select(FxRate).where(FxRate.currency == c, FxRate.source == "cbr", FxRate.on >= today - timedelta(days=730), FxRate.on <= today)
                          .order_by(FxRate.on)).all()
        if not rows:
            continue
        by = defaultdict(list)
        for r in rows:
            by[r.on.strftime("%Y-%m")].append(Decimal(str(r.rate)))
        series[c] = [{"month": k, "avg": float(round(sum(v) / len(v), 4))} for k, v in sorted(by.items())]
        current[c] = Decimal(str(rows[-1].rate))
    if not series:
        raise HTTPException(409, "Нет курсов ЦБ за последние два года — загрузите курсы и повторите")
    system = ("Ты финансовый аналитик. По среднемесячным официальным курсам ЦБ РФ предложи консервативный бюджетный курс рубля на указанный год "
              "для планирования (курс, который компания закладывает в бюджет, с умеренным запасом на ослабление рубля). "
              "Ответь строго JSON: {\"USD\": {\"rate\": число, \"comment\": \"коротко, почему\"}, ...} только по валютам из данных. Без текста вне JSON.")
    user_msg = _json.dumps({"budget_year": year, "today": today.isoformat(), "cbr_monthly_avg": series,
                            "current_cbr": {k: float(v) for k, v in current.items()}}, ensure_ascii=False)
    llm = gw.llm_for(db, user.id, "fin_fx_hint")
    try:
        raw = llm.complete_json(system, user_msg)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"ИИ не ответил: {str(e)[:200]}")
    out, dropped = {}, []
    for c, v in (raw or {}).items() if isinstance(raw, dict) else []:
        c = str(c).upper()[:3]
        if c not in current or not isinstance(v, dict):
            continue
        try:
            r = Decimal(str(v.get("rate"))).quantize(Decimal("0.0001"))
        except Exception:  # noqa: BLE001
            dropped.append(c)
            continue
        if not (current[c] * Decimal("0.6") <= r <= current[c] * Decimal("1.4")):
            dropped.append(c)
            continue
        out[c] = {"rate": str(r), "comment": str(v.get("comment") or "")[:300], "cbr_now": str(round(current[c], 4))}
    return {"year": year, "suggest": out, "dropped": dropped, "source": "среднемесячные курсы ЦБ РФ за 24 месяца; данные компании в ИИ не передавались",
            "note": "Это предложение. Бюджетный курс утверждают ФД и ЗГД — подставьте и сохраните план."}
