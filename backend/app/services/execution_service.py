"""Стадия «Заключение и исполнение контракта» (задача 2) и задачи по опциям РФ на этой стадии (задача 6).

Этапы исполнения строятся из плановых дат событий расчёта (базовый сценарий, выбранное клиентом предложение):
подписание контракта с клиентом и заводом, аванс клиента, открытие аккредитива, предоплата заводу, производство,
готовность, окончательный расчёт с заводом, отгрузка, пересечение границы (CMR), выпуск ДТ, доставка, окончательный
расчёт клиента, ПНР, закрытие; параллельно — закупка и установка опций РФ. Этапы по позициям/партиям ведутся отдельно.

Фактическая дата этапа записывается в actual_events позиции/партии (или в поля сделки) и пересчитывает плановые
даты последующих этапов и платежей через расчётное ядро. Фактические платежи вносит ФД — они попадают и в план/факт.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.roles import Role
from ..core.workflow import DealStatus, add_business_days
from ..models import Batch, Deal, ExecutionStage, LocalOption, PlanFactEntry, Position, Task
from . import settings_service
from .deal_calc import build_calc_input
from .deal_service import audit, notify
from ..core.clock import today as msk_today

# code → (название, уровень: deal|position|batch|option, событие расчёта, ответственные роли, вид: date|payment_in|payment_out, порядок)
STAGE_DEFS: dict[str, dict[str, Any]] = {
    "contract_signed":   {"title": "Подписание контракта с клиентом", "level": "deal", "event": "contract", "roles": ["manager"], "kind": "date", "sort": 10},
    "factory_contract":  {"title": "Подписание контракта с заводом", "level": "deal", "event": "factory_contract", "roles": ["manager"], "kind": "date", "sort": 20},
    "client_advance":    {"title": "Аванс от клиента", "level": "deal", "event": "client_prepayment", "roles": ["fd"], "kind": "payment_in", "sort": 30},
    "lc_opened":         {"title": "Открытие аккредитива клиентом", "level": "deal", "event": "lc_opened", "roles": ["fd"], "kind": "date", "sort": 40},
    "factory_advance":   {"title": "Оплата заводу (аванс)", "level": "position", "event": "factory_prepayment", "roles": ["fd"], "kind": "payment_out", "sort": 50},
    "production":        {"title": "Производство", "level": "position", "event": "production_start", "roles": ["manager", "logistician"], "kind": "date", "sort": 60},
    "readiness":         {"title": "Готовность на заводе", "level": "position", "event": "readiness", "roles": ["logistician", "manager"], "kind": "date", "sort": 70},
    "factory_preacceptance": {"title": "Предварительная (онлайн) приёмка", "level": "position", "event": "", "roles": ["manager", "service_head", "cd", "gd"], "kind": "date", "sort": 72},
    "factory_acceptance": {"title": "Окончательная приёмка на заводе", "level": "position", "event": "", "roles": ["manager", "service_head", "cd", "gd"], "kind": "date", "sort": 75},
    "factory_final":     {"title": "Окончательный расчёт с заводом", "level": "position", "event": "", "roles": ["fd"], "kind": "payment_out", "sort": 80},
    "shipment":          {"title": "Отгрузка", "level": "batch", "event": "shipment", "roles": ["logistician"], "kind": "date", "sort": 90},
    "border":            {"title": "Пересечение границы (CMR с отметкой таможни)", "level": "batch", "event": "border", "roles": ["logistician"], "kind": "date", "sort": 100},
    "declaration":       {"title": "Выпуск ДТ", "level": "batch", "event": "declaration", "roles": ["logistician"], "kind": "date", "sort": 110},
    "delivery":          {"title": "Доставка клиенту", "level": "batch", "event": "delivery", "roles": ["logistician"], "kind": "date", "sort": 120},
    "client_final":      {"title": "Окончательный расчёт клиента", "level": "deal", "event": "", "roles": ["fd"], "kind": "payment_in", "sort": 130},
    "local_option_order":   {"title": "Заказать опцию РФ", "level": "option", "event": "", "roles": ["manager", "cd", "purchasing"], "kind": "date", "sort": 55},
    "local_option_install": {"title": "Установить опцию РФ", "level": "option", "event": "", "roles": ["service_head"], "kind": "date", "sort": 135},
    "commissioning":     {"title": "ПНР", "level": "position", "event": "commissioning", "roles": ["service_head"], "kind": "date", "sort": 140},
    "closing":           {"title": "Закрытие", "level": "deal", "event": "", "roles": ["cd"], "kind": "date", "sort": 150},
}
# Подэтапы стадии «Заключение контракта» (по порядку): код → (название, кто отмечает, подсказка)
CONTRACT_STEPS: list[dict[str, Any]] = [
    {"code": "draft", "title": "Подготовка проекта контракта", "roles": ["manager", "cd", "gd"], "task_role": "manager",
     "hint": "проект на основе утверждённого КП: предмет, цена, условия оплаты, сроки, гарантия"},
    {"code": "legal_review", "title": "Юридическая проверка контракта", "roles": ["lawyer", "cd", "gd"], "task_role": "lawyer",
     "hint": "юрист проверяет проект или типовую форму клиента; при необходимости — протокол разногласий (файлы — во вкладке «Документы»)"},
    {"code": "client_review", "title": "Согласование проекта с клиентом", "roles": ["manager", "cd", "gd"], "task_role": "manager",
     "hint": "проект направлен клиенту, замечания учтены"},
    {"code": "internal_approval", "title": "Согласование условий внутри компании", "roles": ["cd", "fd", "gd"], "task_role": "cd",
     "hint": "КД (и при необходимости ФД) подтверждает: условия контракта совпадают с КП; иначе — «Условия контракта отличаются от КП»"},
    {"code": "client_signed", "title": "Контракт подписан клиентом", "roles": ["manager", "cd", "gd"], "task_role": "manager",
     "hint": "номер контракта и дата подписания обязательны, приложите скан"},
    {"code": "factory_signed", "title": "Контракт с заводом подписан", "roles": ["manager", "cd", "gd"], "task_role": "manager",
     "hint": "номер и дата подписания с заводом обязательны, приложите скан; от даты считаются аванс заводу и срок производства"},
]
CONTRACT_STEP_TITLES = {c["code"]: c["title"] for c in CONTRACT_STEPS}


def client_signed(deal: Deal) -> bool:
    """Договор с клиентом подписан: отмечен подэтап или внесены номер и дата подписания."""
    return bool((deal.contract_steps or {}).get("client_signed", {}).get("done") or (deal.contract_number and deal.contract_signed_at))


def factory_signed(deal: Deal) -> bool:
    """Договор с заводом подписан: отмечен подэтап или внесена дата подписания."""
    return bool((deal.contract_steps or {}).get("factory_signed", {}).get("done") or deal.factory_contract_signed_at)


# после подписания номер и дата договора не меняются; исправить может только ЗГД или КД отдельным действием с причиной
LOCKED_FIELDS = {"client": ("contract_number", "contract_signed_at"), "factory": ("factory_contract_number", "factory_contract_signed_at")}


def contract_steps(db: Session, deal: Deal) -> list[dict[str, Any]]:
    """Подэтапы заключения контракта с состоянием: выполнен / текущий / ожидает."""
    from ..models import User
    done = dict(deal.contract_steps or {})
    if deal.contract_number and deal.contract_signed_at and "client_signed" not in done:
        done["client_signed"] = {"done": True, "on": str(deal.contract_signed_at), "by": None, "comment": ""}
    if deal.factory_contract_signed_at and "factory_signed" not in done:
        done["factory_signed"] = {"done": True, "on": str(deal.factory_contract_signed_at), "by": None, "comment": ""}
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    out, current_found = [], False
    for c in CONTRACT_STEPS:
        d = done.get(c["code"]) or {}
        state = "done" if d.get("done") else ("pending" if current_found else "current")
        if state == "current":
            current_found = True
        out.append({**c, "state": state, "on": d.get("on"), "by": names.get(d.get("by"), "") if d.get("by") else "", "comment": d.get("comment", "")})
    return out


def status_detail(deal: Deal) -> str:
    """Подробный статус: на стадии контракта — текущий подэтап («Заключение контракта · Согласование с клиентом»)."""
    from ..core.workflow import STATUS_TITLES
    title = STATUS_TITLES.get(deal.status, str(deal.status))
    if deal.status == DealStatus.CONTRACT:
        done = dict(deal.contract_steps or {})
        if deal.contract_number and deal.contract_signed_at:
            done.setdefault("client_signed", {"done": True})
        if deal.factory_contract_signed_at:
            done.setdefault("factory_signed", {"done": True})
        nxt = next((c for c in CONTRACT_STEPS if not (done.get(c["code"]) or {}).get("done")), None)
        return f"{title} · {nxt['title'].lower() if nxt else 'всё подписано — можно начинать исполнение'}"
    if deal.status == DealStatus.KP_SENT:
        exp = deal.decision_expected_on
        return f"{title} · ожидание результата" + (f", решение клиента ждём до {exp.strftime('%d.%m')}" if exp else "")
    return title


ADVANCE_EVENTS = {"contract", "client_prepayment", "lc_opened"}
TITLES = {k: v["title"] for k, v in STAGE_DEFS.items()}


CLIENT_PAY = ("client_advance", "client_final")


def won_variant(deal: Deal):
    if deal.won_variant_id:
        return next((v for v in deal.variants if v.id == deal.won_variant_id and v.in_kp), None)
    if deal.has_alternatives and deal.status in (DealStatus.WON, DealStatus.CONTRACT, DealStatus.EXECUTION, DealStatus.CLOSED):
        return None  # не угадываем победителя среди альтернатив
    return next((v for v in deal.variants if v.in_kp and v.price_rub is not None), deal.variants[0] if deal.variants else None)


def supply_positions(deal: Deal) -> list[Position]:
    """Единый состав поставки: только выигранное предложение. Пустой список ID в варианте означает все позиции."""
    v = won_variant(deal)
    if not v and (deal.has_alternatives or deal.won_variant_id):
        return []
    return [p for p in deal.positions if v is None or not v.position_ids or p.id in v.position_ids]


def stage_in_scope(deal: Deal, stage: ExecutionStage) -> bool:
    positions = supply_positions(deal)
    if stage.position_id and stage.position_id not in {p.id for p in positions}:
        return False
    if stage.batch_id and stage.batch_id not in {p.batch_id for p in positions}:
        return False
    return True


def _d(v) -> Optional[date]:
    if not v:
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


HISTORY_KINDS = {"factory": "по данным завода", "refine": "уточнение", "actual": "факт", "acceptance": "по результатам приёмки"}
FACTORY_DATE_CODES = ("readiness", "factory_preacceptance", "factory_acceptance")   # даты, которые вносятся по данным завода


def push_history(st: ExecutionStage, kind: str, on: Optional[date], note: str = "", user_id: Optional[str] = None) -> None:
    """История изменений даты этапа (каждое изменение по данным завода, уточнение, факт)."""
    st.date_history = [*(st.date_history or []), {"kind": kind, "on": on.isoformat() if on else None, "note": note, "by": user_id,
                                                  "at": datetime.now(timezone.utc).isoformat()}]


def rebuild_stages(db: Session, deal: Deal) -> list[ExecutionStage]:
    """Пересобирает плановые (прогнозные) даты этапов из расчёта, сохраняя фактические даты и суммы.
    Уточнённые внутренние даты этапов без факта участвуют в прогнозе как ожидаемые события — сдвигают следующие этапы."""
    from ..calc import calc_deal

    inp = build_calc_input(db, deal)
    if not deal.execution_started:   # до начала исполнения уточнённые даты тоже участвуют в прогнозе этапов
        from .deal_calc import apply_expected_events
        apply_expected_events(db, deal, inp)
    res = calc_deal(inp)
    v = won_variant(deal)
    if v is None:
        return []
    base = res.variants[v.id]["base"]
    existing = db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id)).all()
    by_key = {(s.code, s.position_id, s.batch_id, s.local_option_id): s for s in existing}
    keep: set[str] = set()
    positions = {p.id: p for p in supply_positions(deal)}
    batches = {b.id: b for b in deal.batches}
    lead = int(settings_service.get(db, "local_options_order_reserve_days") or 14)

    def upsert(code: str, planned: Optional[date], position_id=None, batch_id=None, option_id=None, amount=None, currency="RUB", title=None):
        key = (code, position_id, batch_id, option_id)
        st = by_key.get(key)
        if st is None:
            st = ExecutionStage(deal_id=deal.id, code=code, position_id=position_id, batch_id=batch_id, local_option_id=option_id)
            db.add(st)
            by_key[key] = st
        st.title = title or TITLES[code]
        st.sort = STAGE_DEFS[code]["sort"]
        st.planned_on = planned
        if st.baseline_on is None and deal.execution_started:   # базовый план фиксируется при начале исполнения
            st.baseline_on = planned
        st.responsible_roles = list(STAGE_DEFS[code]["roles"])
        st.event = STAGE_DEFS[code]["event"]
        if amount is not None:
            st.amount, st.currency = amount, currency
        keep.add(id(st))
        return st

    # уровень сделки
    ev_deal: dict[str, date] = {}
    for pc in base.positions:
        for k, dv in pc.events.items():
            ev_deal[k] = max(ev_deal.get(k, dv), dv)
    # даты подписания, введённые в реквизитах контракта, — это факт этапа (этап закрывается, задача менеджера снимается)
    st_c = upsert("contract_signed", deal.contract_signed_at or ev_deal.get("contract"))
    if st_c.actual_on != deal.contract_signed_at:
        st_c.actual_on = deal.contract_signed_at
        if not st_c.actual_on:
            st_c.done_by = None
    st_f = upsert("factory_contract", deal.factory_contract_signed_at or ev_deal.get("factory_contract"))
    if st_f.actual_on != deal.factory_contract_signed_at:
        st_f.actual_on = deal.factory_contract_signed_at
        if not st_f.actual_on:
            st_f.done_by = None
    client_lines = base.payment_dates
    # D-120: клиент платит с НДС в валюте договора; график расчёта — в рублях без НДС. Курс — курс цены, если договор в валюте цены,
    # иначе курс ЦБ на дату расчёта. Этап с введённым фактом не пересчитывается (факт записан в его валюте).
    from ..api.competitors import contract_currency
    c_ccy = contract_currency(db, deal)[0]
    vat_k = 1 + float(settings_service.get(db, "sales_vat_pct") or 22.0) / 100.0
    from .accepted_kp import active
    if a := active(deal):
        vat_k = 1 + a["offer"]["vat_rate"]/100
    if c_ccy == "RUB":
        c_rate = 1.0
    elif (v.price_currency or "").upper() == c_ccy and v.price_fx_rate:
        c_rate = float(v.price_fx_rate)
    else:
        c_rate = float((inp.fx.rates or {}).get(c_ccy) or 0) or None

    from ..calc.costing import _FxCache
    from ..calc.types import ScenarioName
    fxc = _FxCache(inp)

    def client_stage(code: str, planned: Optional[date], lines: list[dict]):
        net = round(sum(l["amount_rub"] for l in lines), 2)
        key = (code, None, None, None)
        st0 = by_key.get(key)
        fixed = st0 is not None and st0.actual_amount is not None
        if c_rate and not fixed:
            if all(l.get("currency") == c_ccy and l.get("amount_ccy") is not None for l in lines):
                # D-123: расчёт уже ведёт оплату в валюте договора и рубли по прогнозу курса на дату оплаты
                gross = round(sum(l["amount_ccy"] for l in lines) * vat_k, 2)
                st = upsert(code, planned, amount=gross, currency=c_ccy)
                st.amount_rub_net = net
            else:
                gross = round(net * vat_k / c_rate, 2)
                st = upsert(code, planned, amount=gross, currency=c_ccy)
                # справочно: ₽ без НДС по прогнозу курса ЦБ на плановую дату оплаты (базовый сценарий)
                k = fxc.rate(c_ccy, planned, ScenarioName.BASE, "_stage") if c_ccy != "RUB" and planned else 1.0
                st.amount_rub_net = round(gross / vat_k * k, 2)
        else:
            st = upsert(code, planned, amount=None if fixed else net)
            st.amount_rub_net = net
        return st

    adv = [l for l in client_lines if l["event"] in ADVANCE_EVENTS]
    if adv:
        client_stage("client_advance", min(_d(l["on"]) for l in adv), adv)
    if any(l.get("via") == "lc" for l in client_lines):
        upsert("lc_opened", ev_deal.get("lc_opened"))
    final = [l for l in client_lines if l["event"] not in ADVANCE_EVENTS]
    if final:
        client_stage("client_final", max(_d(l["on"]) for l in final), final)
    # уровень позиции
    for pc in base.positions:
        p = positions.get(pc.position_id)
        if p is None:
            continue
        pay = pc.factory_payment_dates
        if pay:
            first, rest = pay[0], pay[1:]
            upsert("factory_advance", _d(first["on"]), position_id=p.id, amount=first["amount"], currency=first["currency"],
                   title=f"Оплата заводу (аванс) — {p.designation}")
            if rest:
                upsert("factory_final", max(_d(l["on"]) for l in rest), position_id=p.id, amount=round(sum(l["amount"] for l in rest), 2),
                       currency=rest[0]["currency"], title=f"Окончательный расчёт с заводом — {p.designation}")
        start_ev = "factory_prepayment" if (p.production_term or {}).get("start_event") == "factory_prepayment" else "factory_contract"
        upsert("production", pc.events.get(start_ev), position_id=p.id, title=f"Производство — {p.designation}")
        upsert("readiness", pc.events.get("readiness"), position_id=p.id, title=f"Готовность на заводе — {p.designation}")
        upsert("factory_preacceptance", pc.events.get("readiness"), position_id=p.id, title=f"Предварительная (онлайн) приёмка — {p.designation}")
        upsert("factory_acceptance", pc.events.get("readiness"), position_id=p.id, title=f"Окончательная приёмка на заводе — {p.designation}")
        upsert("commissioning", pc.events.get("commissioning"), position_id=p.id, title=f"ПНР — {p.designation}")
        if p.batch_id is None:
            for code in ("shipment", "border", "declaration", "delivery"):
                upsert(code, pc.events.get(code), position_id=p.id, title=f"{TITLES[code]} — {p.designation}")
        # опции РФ (задача 6): заказать к дате − срок поставщика − запас; установить до передачи или в ПНР
        for o in p.local_option_rows or []:
            needed = pc.events.get("declaration") if o.install_stage == "before_handover" else pc.events.get("commissioning")
            if needed:
                order_on = max(needed - timedelta(days=(o.supplier_lead_days or 0) + lead), pc.events.get("contract") or needed)
                upsert("local_option_order", order_on, position_id=p.id, option_id=o.id, amount=round((o.cost or 0) * (o.qty or 1), 2),
                       currency=o.currency or "RUB", title=f"Заказать опцию РФ «{o.name}» ({p.designation})")
                if o.needs_install:
                    upsert("local_option_install", needed, position_id=p.id, option_id=o.id, title=f"Установить опцию РФ «{o.name}» ({p.designation})")
    # уровень партии: даты по самой поздней позиции партии
    for b in batches.values():
        members = [pc for pc in base.positions if positions.get(pc.position_id) and positions[pc.position_id].batch_id == b.id]
        if not members:
            continue
        for code in ("shipment", "border", "declaration", "delivery"):
            planned = max((pc.events.get(code) for pc in members if pc.events.get(code)), default=None)
            upsert(code, planned, batch_id=b.id, title=f"{TITLES[code]} — {b.name}")
    # закрытие — после последнего события исполнения: ПНР и окончательного расчёта клиента (раньше — только по ПНР, и закрытие
    # в плане стояло раньше окончательной оплаты клиента)
    last = [d for d in (ev_deal.get("commissioning"), *(st.planned_on for k, st in by_key.items() if k[0] in ("client_final", "commissioning") and id(st) in keep)) if d]
    upsert("closing", max(last) if last else None)
    # устаревшие этапы (позиция удалена и т. п.) без факта — убираем
    removed_blocks = set()
    for st in existing:
        if id(st) not in keep:
            removed_blocks.add(f"stage:{st.id}")
            if st.actual_on is None and st.actual_amount is None:
                db.delete(st)
    if removed_blocks:
        for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.done_at.is_(None), Task.block.in_(removed_blocks))).all():
            t.done_at = datetime.now(timezone.utc)
    db.flush()
    # открытые задачи по этапам — срок по новому прогнозу (уточнённые даты, факты, приёмка)
    open_tasks = {t.block: t for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.done_at.is_(None), Task.block.like("stage:%"))).all()}
    for s_ in by_key.values():
        t = open_tasks.get(f"stage:{s_.id}")
        if t is not None and id(s_) in keep and not s_.actual_on and s_.planned_on:
            t.due = s_.planned_on if s_.code.startswith("local_option") else add_business_days(s_.planned_on, 1)
    # задачи по этапам, у которых уже есть факт (например, дата подписания из реквизитов), закрываются
    done_blocks = {f"stage:{s.id}" for s in by_key.values() if id(s) in keep and s.actual_on}
    if done_blocks:
        for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.done_at.is_(None), Task.block.in_(done_blocks))).all():
            t.done_at = datetime.now(timezone.utc)
    return sorted((s for s in by_key.values() if id(s) in keep), key=lambda s: ((s.actual_on or s.planned_on or date.max), s.sort))


def stage_rows(db: Session, deal: Deal) -> list[dict]:
    rows = db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id)).all()
    pos = {p.id: p for p in deal.positions}
    bat = {b.id: b for b in deal.batches}
    from ..models import User
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    vat_k = 1 + float(settings_service.get(db, "sales_vat_pct") or 22.0) / 100.0
    from .accepted_kp import active
    if a := active(deal):
        vat_k = 1 + a["offer"]["vat_rate"]/100
    out = []
    for s in sorted(rows, key=lambda s: ((s.actual_on or s.planned_on or date.max), s.sort)):
        out.append({"id": s.id, "code": s.code, "title": s.title, "planned_on": s.planned_on, "actual_on": s.actual_on, "amount": s.amount,
                    "currency": s.currency, "actual_amount": s.actual_amount, "amount_rub_net": s.amount_rub_net,
                    # D-120: сумма платежа клиента — с НДС в валюте договора (этапы с фактом до D-120 — в ₽ без НДС)
                    "with_vat": s.code in CLIENT_PAY and s.amount_rub_net is not None and s.amount is not None
                    and (s.currency != "RUB" or abs(float(s.amount) - float(s.amount_rub_net)) > 0.01),
                    "ref_rate": round(float(s.amount_rub_net) * vat_k / float(s.amount), 4) if s.code in CLIENT_PAY and s.currency != "RUB"
                    and s.amount and s.amount_rub_net is not None else None,
                    "responsible_roles": s.responsible_roles, "kind": STAGE_DEFS[s.code]["kind"],
                    "position_id": s.position_id, "position": pos[s.position_id].designation if s.position_id in pos else None,
                    "batch_id": s.batch_id, "batch": bat[s.batch_id].name if s.batch_id in bat else None, "local_option_id": s.local_option_id,
                    "note": s.note, "done": s.actual_on is not None, "overdue": s.actual_on is None and s.planned_on is not None and s.planned_on < msk_today(),
                    # контроль сроков: базовый план, уточнённая дата, прогноз, факт, отклонение от базового плана (дни, + — позже)
                    "baseline_on": s.baseline_on, "refined_on": s.refined_on, "refined_note": s.refined_note,
                    "factory_date": s.code in FACTORY_DATE_CODES,
                    "history": [{**h, "kind_title": HISTORY_KINDS.get(h.get("kind"), h.get("kind")), "by_name": names.get(h.get("by"), "")}
                                for h in reversed(s.date_history or [])],
                    "deviation_days": ((s.actual_on or s.refined_on or s.planned_on) - s.baseline_on).days
                    if s.baseline_on and (s.actual_on or s.refined_on or s.planned_on) else None})
    return out


# Порядок событий: факт этапа — только после факта предыдущего (того же объекта) и не раньше его даты
CHAINS = {"readiness": ("production", "position"), "border": ("shipment", "batch"), "declaration": ("border", "batch"),
          "delivery": ("declaration", "batch")}


def _advance_via_lc(deal: Deal) -> bool:
    from .legal_contracts import _client_terms_net
    lines = _client_terms_net(deal)[0]
    adv = [x for x in lines if x.get("event") in ADVANCE_EVENTS]
    return bool(adv) and all(x.get("via") == "lc" for x in adv)


def previous_open(db: Session, deal: Deal, stage: ExecutionStage, on: date) -> Optional[str]:
    """Почему факт этапа нельзя поставить (предыдущий этап не отмечен или отмечен позже), иначе None."""
    rule = CHAINS.get(stage.code)
    if stage.code == "client_advance" and _advance_via_lc(deal):
        rule = ("lc_opened", "deal")     # D-147: аванс по аккредитиву — после его открытия
    if not rule:
        return None
    prev_code, level = rule
    q = select(ExecutionStage).where(ExecutionStage.deal_id == deal.id, ExecutionStage.code == prev_code)
    if level == "position":
        q = q.where(ExecutionStage.position_id == stage.position_id)
    elif level == "batch":
        q = q.where(ExecutionStage.batch_id == stage.batch_id)
        if stage.batch_id is None:
            q = q.where(ExecutionStage.position_id == stage.position_id)
    prev = db.scalars(q).first()
    if prev is None:
        return None
    if prev.actual_on is None:
        return f"Сначала отметьте «{prev.title}» — этапы отмечаются по порядку"
    if on < prev.actual_on:
        return f"Дата раньше, чем «{prev.title}» ({prev.actual_on:%d.%m.%Y})"
    return None


def following_actual_conflict(db: Session, deal: Deal, stage: ExecutionStage, on: Optional[date]) -> Optional[str]:
    """Не откатываем/переносим факт раньше уже выполненного зависимого этапа."""
    for code, (prev_code, level) in CHAINS.items():
        if prev_code != stage.code:
            continue
        q = select(ExecutionStage).where(ExecutionStage.deal_id == deal.id, ExecutionStage.code == code,
                                         ExecutionStage.actual_on.is_not(None))
        if level == "position":
            q = q.where(ExecutionStage.position_id == stage.position_id)
        elif level == "batch":
            q = q.where(ExecutionStage.batch_id == stage.batch_id)
            if stage.batch_id is None:
                q = q.where(ExecutionStage.position_id == stage.position_id)
        successor = next((x for x in db.scalars(q).all() if on is None or x.actual_on < on), None)
        if successor:
            return f"Зависимый этап «{successor.title}» уже выполнен ({successor.actual_on:%d.%m.%Y}); сначала исправьте его факт"
    return None


def can_set(user, stage: ExecutionStage) -> bool:
    if user.has(Role.GD):
        return True
    kind = STAGE_DEFS[stage.code]["kind"]
    if kind in ("payment_in", "payment_out") or stage.code == "lc_opened":
        from .china_scope import china_only
        if china_only(user) and (kind == "payment_in" or stage.code == "lc_opened"):
            return False   # D-246: поступления от клиента и аккредитив отмечает ФД; китайское направление — оплаты заводам
        return user.can("execution_payments", 2)
    if stage.code == "closing":
        return user.can("execution_close", 2)
    return user.can("execution", 2) and (user.has(Role.CD) or any(Role(r) in user.roles for r in stage.responsible_roles))


def sync_stage_planfact(db: Session, deal: Deal, stage: ExecutionStage, kind: str, user_id: str) -> None:
    """Совместимость со старым план/фактом: одна текущая отметка на этап, не банковский факт."""
    rows = db.scalars(select(PlanFactEntry).where(PlanFactEntry.deal_id == deal.id, PlanFactEntry.ref == f"stage:{stage.id}",
                                                 PlanFactEntry.kind == kind).order_by(PlanFactEntry.entered_at, PlanFactEntry.id)).all()
    current = rows[-1] if rows and stage.actual_on and stage.actual_amount else None
    for extra in rows:
        if extra is current:
            continue
        audit(db, user_id, deal.id, "fact", extra.id, "stage_projection_remove",
              before={"amount": float(extra.amount), "currency": extra.currency, "on": str(extra.on), "ref": extra.ref})
        db.delete(extra)
    if not stage.actual_on or not stage.actual_amount:
        return
    if current is None:
        current = PlanFactEntry(deal_id=deal.id, kind=kind, ref=f"stage:{stage.id}")
        db.add(current)
    elif current.amount != stage.actual_amount or current.on != stage.actual_on or current.currency != (stage.currency or "RUB"):
        audit(db, user_id, deal.id, "fact", current.id, "stage_projection_update",
              before={"amount": float(current.amount), "currency": current.currency, "on": str(current.on), "ref": current.ref})
    current.position_id, current.amount, current.currency, current.on = stage.position_id, stage.actual_amount, stage.currency or "RUB", stage.actual_on
    current.comment, current.entered_by = stage.note or stage.title, user_id


def set_actual(db: Session, deal: Deal, stage: ExecutionStage, actual_on: Optional[date], actual_amount: Optional[float], note: str, user) -> None:
    """Фактическая дата/сумма этапа: пишется в источник (позиция/партия/сделка), платежи — в план/факт; пересчёт плана."""
    stage.actual_on, stage.actual_amount, stage.note, stage.done_by = actual_on, actual_amount, note, user.id
    code, ev = stage.code, STAGE_DEFS[stage.code]["event"]
    if code == "contract_signed":
        deal.contract_signed_at = actual_on
    elif code == "factory_contract":
        deal.factory_contract_signed_at = actual_on
    elif stage.position_id and ev and ev not in ("production_start",):
        p = db.get(Position, stage.position_id)
        if p:
            events = dict(p.actual_events or {})
            if actual_on:
                events[ev] = actual_on.isoformat()
            else:
                events.pop(ev, None)
            p.actual_events = events
    elif stage.batch_id and ev:
        b = db.get(Batch, stage.batch_id)
        if b:
            events = dict(b.actual_events or {})
            if actual_on:
                events[ev] = actual_on.isoformat()
            else:
                events.pop(ev, None)
            b.actual_events = events
            if ev == "border":
                b.border_actual = actual_on
    elif stage.local_option_id:
        o = db.get(LocalOption, stage.local_option_id)
        if o:
            if code == "local_option_order":
                o.ordered_at, o.status = actual_on, ("ordered" if actual_on else o.status)
            else:
                o.installed_at, o.status = actual_on, ("installed" if actual_on else o.status)
    kind = STAGE_DEFS[code]["kind"]
    if kind in ("payment_in", "payment_out"):
        sync_stage_planfact(db, deal, stage, kind, user.id)
    # задачи по этапу закрываем
    for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.done_at.is_(None), Task.block == f"stage:{stage.id}")).all():
        t.done_at = datetime.now(timezone.utc)
    audit(db, user.id, deal.id, "execution_stage", stage.id, "actual", after={"actual_on": str(actual_on), "amount": actual_amount, "note": note})
    db.flush()
    rebuild_stages(db, deal)


def create_stage_tasks(db: Session, deal: Deal, user_id: Optional[str]) -> int:
    """Задачи на этапы исполнения с ответственными: опции РФ (заказать/установить), ввод дат по ролям. Без дублей."""
    n = 0
    existing = {t.block for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.done_at.is_(None))).all()}
    from ..services.deal_service import _assignee
    from ..core.workflow import TaskSpec
    for s in db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id, ExecutionStage.actual_on.is_(None))).all():
        block = f"stage:{s.id}"
        if block in existing or not s.planned_on or not stage_in_scope(deal, s):
            continue
        roles = [Role(r) for r in s.responsible_roles if r in Role._value2member_map_]
        if not roles:
            continue
        role = roles[0]
        due = s.planned_on if s.code.startswith("local_option") else add_business_days(s.planned_on, 1)
        spec = TaskSpec(role, s.title, due, block)
        assignee = _assignee(db, deal, spec)
        db.add(Task(deal_id=deal.id, role=role.value, assignee_id=assignee, title=s.title, block=block, due=due))
        if s.code.startswith("local_option"):
            notify(db, deal, assignee, "task_new", ["app", "outlook"], f"{deal.number}: {s.title} — срок {due:%d.%m.%Y}")
        n += 1
    return n
