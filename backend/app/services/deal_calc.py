"""Сборка входа расчётного ядра из карточки сделки и настроек; запуск расчёта; метаданные для Excel."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calc import calc_deal
from ..calc.types import (FreightTerms, 
    AdvanceGuarantee, AllocationMethod, BatchInput, DealCalcInput, DeliveryTerm, ExpertPoint, FinanceSettings, FxForecastSettings,
    FxRates, LocalOptionInput, Money, OverheadStep, PaymentLine, PositionInput, ProductionTerm, ScenarioName, ScenarioParams,
    ServiceSummary, Thresholds, VariantInput,
)
from ..models import Deal, ExecutionStage, FxRate, LocalOption
from . import offer_prices as _offer_prices  # noqa: F401  (D-109: запись цен предложения при сохранении)
from . import settings_service
from ..core.clock import today as msk_today


_FX_HISTORY_CACHE: dict[tuple, dict[str, list[tuple[date, float]]]] = {}


def load_fx(db: Session, on: date) -> tuple[FxRates, dict[str, list[tuple[date, float]]]]:
    """Курс на дату (ручной имеет приоритет) и история по валютам за 5 лет.

    Аудит 19.11.2026 (кэш расчёта): раньше здесь читались ВСЕ курсы с 2014 г. объектами ORM на каждый расчёт — это и была
    основная задержка (медиана 332 мс на рабочей системе). Теперь: последний курс по каждой валюте — одним запросом,
    история — кортежами, а не объектами, и кэшируется в процессе до появления новых курсов. Результат расчёта не меняется.
    """
    from sqlalchemy import func
    latest = select(FxRate.currency, func.max(FxRate.on).label("mx")).where(FxRate.on <= on).group_by(FxRate.currency).subquery()
    rows = db.execute(select(FxRate.currency, FxRate.on, FxRate.rate, FxRate.source)
                      .join(latest, (FxRate.currency == latest.c.currency) & (FxRate.on == latest.c.mx))).all()
    rates: dict[str, float] = {"RUB": 1.0}
    source = "cbr"
    note = ""
    latest_on: date | None = None
    # в один день может быть и курс ЦБ, и ручной — ручной главнее (как и прежде для ручного курса на дату расчёта)
    for cur, r_on, rate, src in sorted(rows, key=lambda x: (x[0], x[3] != "manual")):
        if cur in rates:
            continue
        rates[cur] = rate
        if src == "manual" and r_on == on:
            source = "manual"
        else:
            latest_on = max(latest_on or r_on, r_on)
    if latest_on and latest_on < on and source != "manual":
        source, note = "cbr_stale", f"курс от {latest_on:%d.%m.%Y}"
    since = on - timedelta(days=365 * 5)
    # ключ кэша — тот же набор строк, что читает запрос истории: любой новый или исправленный курс ЦБ меняет ключ
    stamp = db.execute(select(func.count(), func.max(FxRate.on), func.sum(FxRate.rate)).where(FxRate.source == "cbr", FxRate.on >= since)).one()
    key = (on, int(stamp[0] or 0), stamp[1], round(float(stamp[2] or 0), 6))
    history = _FX_HISTORY_CACHE.get(key)
    if history is None:
        history = {}
        for cur, r_on, rate in db.execute(select(FxRate.currency, FxRate.on, FxRate.rate).where(FxRate.on >= since, FxRate.source == "cbr")).all():
            history.setdefault(cur, []).append((r_on, rate))
        if len(_FX_HISTORY_CACHE) > 16:
            _FX_HISTORY_CACHE.clear()
        _FX_HISTORY_CACHE[key] = history
    return FxRates(as_of=on, rates=rates, source=source, note=note), {c: list(v) for c, v in history.items()}


def _num(v, default: float = 0.0) -> float:
    """JSON-поля могут содержать null или текст («указать», «12 500 кг», «12,5») — в ядро передаём число:
    число из текста, а если его нет — значение по умолчанию (расчёт не должен падать из-за подписи в поле)."""
    if v is None or v == "":
        return default
    if isinstance(v, (int, float)):
        return float(v)
    import re
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(v).replace("\u00a0", "").replace(" ", ""))
    return float(m.group(0).replace(",", ".")) if m else default


def _lines(raw: list[dict]) -> list[PaymentLine]:
    return [PaymentLine(**{k: v for k, v in l.items() if k in PaymentLine.model_fields}) for l in raw] if raw else []


def _date(v) -> date | None:
    if not v:
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def _dates(d: dict | None) -> dict[str, date]:
    return {k: _date(v) for k, v in (d or {}).items() if _date(v)}


def _production_term(raw: dict | None) -> ProductionTerm | None:
    if not raw:
        return None
    data = {k: v for k, v in raw.items() if k in ProductionTerm.model_fields}
    if data.get("fixed_date"):
        data["fixed_date"] = _date(data["fixed_date"])
    if data.get("unit") != "date" and not data.get("value"):
        return None
    return ProductionTerm(**data)


def option_vat_pct(o, contract=None) -> float | None:
    """D-312: ставка НДС опции РФ — своя или из договора поставщика; None — «НДС не указан» (нужно подтверждение)."""
    rate = getattr(o, "vat_rate", None)
    if rate is not None:
        return float(rate)
    if contract is not None:
        if (getattr(contract, "vat_mode", "") or "") == "none":
            return 0.0
        if contract.vat_rate is not None:
            return float(contract.vat_rate)
    return None


def install_trip(o, units: int, norms: dict, crew: int, rate: float) -> tuple[float, float]:
    """D-312: выезд своей службы на монтаж опции РФ. До передачи клиенту — отдельный выезд (проезд, проживание, суточные, время в пути);
    во время ПНР — тот же выезд, что на ПНР: добавляются только сутки монтажа (проживание и суточные). → (с НДС, без НДС)."""
    if not o.needs_install or (getattr(o, "installer", None) or "service") != "service" or not (o.install_days or 0):
        return 0.0, 0.0
    days = (o.install_days or 0) * (max(1, units) if getattr(o, "per_unit", False) else 1)
    lodging, per_diem = _num(norms.get("lodging_rub_per_day")), _num(norms.get("per_diem_rub"))
    travel = days * lodging * crew
    other = days * per_diem * crew
    if (o.install_stage or "during_commissioning") == "before_handover":
        travel += _num(norms.get("travel_rub")) * crew
        other += _num(norms.get("travel_hours")) * rate * crew
    return round(travel, 2), round(other, 2)


def _local_options(rows: list[LocalOption], units: int = 1, contracts: dict | None = None, norms: dict | None = None,
                   crew: int = 2, rate: float = 0.0) -> list[LocalOptionInput]:
    """Доукомплектование в РФ (D-089): количество и монтаж опции — на 1 машину, в расчёт × количество позиции;
    прежние опции (без признака) — как вводились, на всю позицию. D-312: суммы без НДС, ставка НДС, выезд своей службы."""
    out = []
    for o in rows:
        m = max(1, units) if getattr(o, "per_unit", False) else 1
        trip = install_trip(o, units, norms or {}, crew, rate)
        out.append(LocalOptionInput(id=o.id, name=o.name, qty=(o.qty or 1) * m, cost=_num(o.cost), currency=o.currency or "RUB",
                                    supplier_lead_days=o.supplier_lead_days or 0, needs_install=bool(o.needs_install),
                                    install_stage=o.install_stage or "during_commissioning", install_days=o.install_days or 0,
                                    install_cost_rub=_num(o.install_cost_rub) * m,
                                    vat_pct=option_vat_pct(o, (contracts or {}).get(getattr(o, "contract_id", None))),
                                    installer="contractor" if getattr(o, "installer", None) == "contractor" else "service",
                                    trip_travel_rub=trip[0], trip_other_rub=trip[1]))
    return out


def service_summary(sc: dict) -> ServiceSummary | None:
    """Итог сервиса позиции; D-312: помесячные платежи — из исходных данных расчёта сервиса (пересчёт детерминирован).
    Если пересчёт не совпал с сохранённым итогом (исходные данные менялись вне расчёта) — прежний порядок, одной суммой на ПНР."""
    res = sc.get("result")
    if not res:
        return None
    summary = ServiceSummary(cost_fx=Money(**res["total_fx_part"]), cost_rub=res["total_rub_part"], show_in_kp=sc.get("show_in_kp", False))
    if not sc.get("input"):
        return summary
    from ..calc.service import ServiceInput, calc_service
    from ..calc.types import ServiceMonth
    try:
        r = calc_service(ServiceInput(**sc["input"]))
    except Exception:   # noqa: BLE001 — старый формат исходных данных: прежний порядок
        return summary
    if abs(r.total_rub_part - summary.cost_rub) > 1 or abs(r.total_fx_part.amount - summary.cost_fx.amount) > 1:
        return summary
    summary.months = [ServiceMonth(month=x.month, labour_rub=x.labour_rub + x.visit_hours_rub, travel_rub=x.visit_travel_rub,
                                   per_diem_rub=x.visit_per_diem_rub) for x in r.rows if x.labour_rub or x.visit_rub]
    summary.commissioning_rub = r.commissioning_rub + r.training_rub
    summary.engineer_pay_mode = r.engineer_pay_mode
    if r.engineer_pay_mode == "hourly":
        summary.engineer_hour_rate_rub = float(sc["input"].get("engineer_hour_rate_rub") or 0)
    return summary


def negotiated(db: Session, deal: Deal) -> dict[str, dict]:
    """Актуальная цена после торгов (D-093): последняя редакция КП утверждённой версии — цена оборудования без услуг,
    добавленных в КП, и условия оплаты последнего шага торгов. Пока торгов не было — пусто (цена версии)."""
    from ..models import NegotiationStep
    from .contract_price import revisions_apply
    if not deal.approved_version_id or deal.status.value not in ("approved", "kp_sent", "won", "contract", "execution", "closed") \
            or not revisions_apply(deal):     # D-104: после изменения условий контракта цена уже в предложении
        return {}
    from . import offer_prices
    step = db.scalar(select(NegotiationStep).where(NegotiationStep.deal_id == deal.id, NegotiationStep.version_id == deal.approved_version_id)
                     .order_by(NegotiationStep.no.desc()).limit(1))
    out: dict[str, dict] = {}
    from .accepted_kp import active
    if a := active(deal):
        o=a["offer"]
        return {a["variant_id"]: {"price_rub":round(o["net"]*o["rate"],2), "model_prices":o["schedule"],
                                  "client_payments":o["payments"], "revision_no":a["revision"]}}
    for v in deal.variants:          # D-109: цена — из «Цен предложения»: редакция КП без услуг, добавленных в КП
        if not v.in_kp or v.price_rub is None:
            continue
        cur = offer_prices.current(db, deal, v)
        r, first = cur["revision"], cur["kd_rub"]
        if r is not None and first is not None:
            eq = round(float(r.total_rub) - float(r.extras_rub or 0), 2)
            from ..models import KpRevision
            revision = db.get(KpRevision, r.source_id) if r.source_id else None
            model_prices = ((revision.changes or {}).get(v.id) or {}).get("model_prices") if revision else None
            if abs(eq - first) > 0.005 or model_prices:
                out[v.id] = {"price_rub": eq, "first_rub": first, "revision_no": r.revision_no}
                if model_prices:
                    out[v.id]["model_prices"] = model_prices
    for vid, t in ((step.terms or {}) if step is not None else {}).items():
        if (t or {}).get("client_payments"):
            out.setdefault(vid, {})["client_payments"] = t["client_payments"]
            out[vid]["step_no"] = step.no
    return out


def actual_offer(deal: Deal, v, db: Session | None = None) -> dict:
    """Актуальная цена предложения для клиента (D-093): итог последней редакции КП утверждённой версии (после торгов и
    правок КП), в валюте КП; условия оплаты — последнего шага торгов. Пока редакций нет — цена утверждённой версии."""
    from sqlalchemy.orm import object_session
    from ..models import NegotiationStep
    out = {"price_rub": v.price_rub, "price_amount": v.price_amount, "currency": (v.price_currency or "RUB").upper(),
           "client_payments": v.client_payments or deal.client_payments, "negotiated": False}
    from .accepted_kp import active
    if (a := active(deal)) and a["variant_id"] == v.id:
        o=a["offer"]
        return dict(price_rub=round(o["net"]*o["rate"],2),price_amount=o["net"],currency=o["currency"],client_payments=o["payments"],negotiated=True,revision_no=a["revision"])
    db = db or object_session(deal)
    from .contract_price import revisions_apply
    if db is None or v is None or v.price_rub is None or not deal.approved_version_id or not revisions_apply(deal):
        return out
    from . import offer_prices
    cur = offer_prices.current(db, deal, v)          # D-109: «Цены предложения»
    if cur["kd_rub"] is not None:
        out["price_rub"] = cur["kd_rub"]
    r = cur["revision"]
    if r is not None:
        rub = float(r.total_rub)
        rate = float(v.price_fx_rate or 0) if out["currency"] != "RUB" else 1.0
        out.update(price_rub=round(rub, 2), price_amount=round(rub / rate, 2) if rate else v.price_amount, negotiated=abs(rub - float(cur["kd_rub"])) > 0.005,
                   revision_no=r.revision_no)
    step = db.scalar(select(NegotiationStep).where(NegotiationStep.deal_id == deal.id, NegotiationStep.version_id == deal.approved_version_id)
                     .order_by(NegotiationStep.no.desc()).limit(1))
    if step is not None and ((step.terms or {}).get(v.id) or {}).get("client_payments"):
        out["client_payments"] = step.terms[v.id]["client_payments"]
        out["negotiated"] = True
    return out


def build_calc_input(db: Session, deal: Deal, calc_date: date | None = None, *, trial_factories: dict[str,str] | None = None) -> DealCalcInput:
    s = settings_service.get_all(db)
    from . import logistics_vat as lv
    vat_in_pct = float(s.get("sales_vat_pct") or 22.0)   # D-122: входящий НДС российских услуг — по общей ставке
    calc_date = calc_date or deal.report_date or msk_today()   # дата отчёта — задают КД / ЗГД
    fx, history = load_fx(db, calc_date)
    ov = deal.scenario_override or {}
    dk, dt = dict(s["scenario_dk"]), dict(s["scenario_dt"])
    dk.update(ov.get("dk", {}))
    dt.update(ov.get("dt", {}))
    scenarios = [
        ScenarioParams(name=ScenarioName.PESSIMISTIC, dk_pct=dk["pessimistic"], dt_days=dt["pessimistic"]),
        ScenarioParams(name=ScenarioName.BASE, dk_pct=0.0, dt_days=0),
        ScenarioParams(name=ScenarioName.OPTIMISTIC, dk_pct=dk["optimistic"], dt_days=dt["optimistic"]),
    ]
    fx_settings = FxForecastSettings(
        key_rate_pct=s["key_rate_pct"], pboc_rate_pct=s["pboc_rate_pct"], foreign_rate_pct=s["foreign_rates_pct"],
        history_years=s["fx_history_years"], weight_forward=s["fx_weights"]["forward"], weight_trend=s["fx_weights"]["trend"],
        weight_expert=s["fx_weights"]["expert"],
        expert_points={c: [ExpertPoint(on=date.fromisoformat(p["on"]), rate=p["rate"]) for p in pts]
                       for c, pts in settings_service.expert_points(s["fx_expert_points"]).items()},
        use_historical_volatility=ov.get("use_historical_volatility", s["use_historical_volatility"]),
        vol_multiplier_pessimistic=s["vol_multipliers"]["pessimistic"], vol_multiplier_optimistic=s["vol_multipliers"]["optimistic"],
    )
    ag = {**(s.get("advance_guarantee_cost") or {}), **{k: v for k, v in (deal.bank_guarantee or {}).items() if k in ("enabled", "mode", "value")}}
    tf = dict(s.get("transfer_fee") or {})
    if tf == settings_service.DEFAULTS["transfer_fee"] and s.get("transfer_fee_rub") is not None:   # задана только прежняя фиксированная комиссия
        tf["fixed_rub"] = s["transfer_fee_rub"]
    finance = FinanceSettings(
        financing_rate_pct=s["financing_rate_pct"], deposit_rate_pct=s["deposit_rate_pct"], conversion_fee_pct=s["conversion_fee_pct"],
        transfer_fee_rub=float(tf.get("fixed_rub") or 0), transfer_fee_pct=float(tf.get("pct") or 0), transfer_fee_mode=tf.get("mode") or "fixed",
        guarantee_rate_pct=s["guarantee_rate_pct"],
        import_vat_in_cost=s["import_vat_in_cost"], advance_guarantee=AdvanceGuarantee(**{k: v for k, v in ag.items() if k in AdvanceGuarantee.model_fields}),
        local_options_order_reserve_days=int(s.get("local_options_order_reserve_days") or 14),
        trip_vat_pct=float(s.get("service_trip_vat_pct") if s.get("service_trip_vat_pct") is not None else 22.0),
    )
    # D-312: договоры поставщиков опций РФ (ставка НДС по умолчанию) и нормативы выезда своей службы на монтаж
    from ..models import Contract
    ids = {o.contract_id for p in deal.positions for o in (p.local_option_rows or []) if o.contract_id}
    contracts = {c.id: c for c in db.scalars(select(Contract).where(Contract.id.in_(ids))).all()} if ids else {}
    norms = (s.get("region_norms") or {}).get(deal.region or "", (s.get("region_norms") or {}).get("default", {}))
    crew = int(s.get("install_crew_size") or 2)
    rates = s.get("labour_rates_rub_per_hour") or {}
    trip_rate = float(s.get("engineer_hour_rate_rub") or 0) if s.get("engineer_pay_mode") == "hourly" and s.get("engineer_hour_rate_rub") \
        else float(max(rates.values()) if rates else 0)
    default_factory = _lines(s.get("default_factory_payment_scheme") or [])
    default_client = _lines(s.get("default_client_payment_scheme") or [])
    thresholds = Thresholds(margin_threshold_pct=s["margin_threshold_pct"], cash_gap_limit_rub=s["cash_gap_limit_rub"],
                            margin_scale=[OverheadStep(**o) for o in (s.get("margin_threshold_scale") or []) if o.get("pct") is not None],
                            gd_deal_limit_rub=s["gd_deal_limit_rub"], factory_price_deviation_pct=s["price_deviation_pct"],
                            logistics_deviation_pct=s["logistics_deviation_pct"], plan_fact_deviation_pct=s["plan_fact_deviation_pct"])
    wr = s["warranty_reserve_pct_by_type"]

    positions = []
    from .logistics_kit import kit_parent
    for p in deal.positions:
        lg = p.logistics or {}
        kit = kit_parent(p, deal.positions)   # ЗИП в комплекте с машиной: код и ставки машины, без утильсбора и сертификации
        # D-087: заполненные расходы позиции — на 1 машину (× количество). Прежние записи без флага — на всю позицию,
        # кроме утилизационного сбора по ставке × коэффициенту: он по закону за каждую единицу техники
        n = max(1, int(p.qty or 1))
        mult = n if lg.get("per_unit") else 1
        util_mult = n if (lg.get("per_unit") or lg.get("util_coefficient") is not None) else 1
        dl = dict(lg.get("domestic_logistics") or {"amount": 0, "currency": "CNY"})
        ef = dict(lg.get("export_formalities") or {"amount": 0, "currency": "CNY"})
        dl["amount"], ef["amount"] = _num(dl.get("amount")) * mult, _num(ef.get("amount")) * mult
        sc = p.service_calc or {}
        service = None
        if deal.service_flag and p.service_hours != 0 and sc.get("result"):
            service = service_summary(sc)
        fp = _lines(p.factory_payments)
        dterm = {k: v for k, v in (p.delivery_term or {}).items() if k in DeliveryTerm.model_fields}
        # Исходные сроки могут прийти из старой формы/импорта: неверный необязательный план не ломает расчёт.
        n_days = dterm.get("base_plan_days")
        if type(n_days) is not int or not 1 <= n_days <= 3650:
            dterm.pop("base_plan_days", None)
        cert_ccy = (lg.get("certification_currency") or "RUB").upper()
        _cert = lv.split(_num(lg.get("certification_rub")), lv.included(lg, "certification_rub"), vat_in_pct) if cert_ccy == "RUB" else (0.0, 0.0)
        cert_fx = Money(amount=_num(lg.get("certification_rub")) * mult, currency=cert_ccy) if cert_ccy != "RUB" and _num(lg.get("certification_rub")) else None
        klg = (kit.logistics or {}) if kit is not None else None
        if klg is not None:
            _cert, cert_fx = (0.0, 0.0), None
        positions.append(PositionInput(
            id=p.id, factory=p.factory_id or (trial_factories.get(p.id) if trial_factories else None), model=p.designation, machine_type=p.machine_type or "", qty=p.qty, unit_price=p.unit_price,
            options_price=_num(p.options_price), currency=p.currency, production_days=p.production_days or 90, delivery_days=p.delivery_days,
            production_term=_production_term(p.production_term), delivery_term=DeliveryTerm(**dterm),
            factory_payments=fp or default_factory or PositionInput.model_fields["factory_payments"].default_factory(),
            factory_payments_default=not fp, local_options=_local_options(p.local_option_rows or [], p.qty or 1, contracts, norms, crew, trip_rate),
            actual_events=_dates(p.actual_events),
            domestic_logistics=Money(**dl), export_formalities=Money(**ef),
            hs_code=(klg if klg is not None else lg).get("hs_code") or "", duty_pct=_num((klg if klg is not None else lg).get("duty_pct")),
            vat_pct=_num((klg if klg is not None else lg).get("vat_pct"), 22.0),
            util_fee_rub=0.0 if klg is not None else _num(lg.get("util_fee_rub")) * util_mult,
            certification_rub=_cert[0] * mult, certification_vat_rub=_cert[1] * mult, certification_fx=cert_fx,
            weight_kg=_num(((p.logistics_params or {}).get("1.15") or (p.logistics_params or {}).get("1.14") or {}).get("value")) * p.qty,
            volume_m3=_num(lg.get("volume_m3")),
            warranty_reserve_pct=p.warranty_reserve_pct if p.warranty_reserve_pct is not None else wr.get(p.machine_type, wr.get("default", 1.5)),
            service=service, batch_id=p.batch_id,
        ))
    batches = []
    for b in deal.batches:
        it = dict(b.items or {})
        if it.get("per_unit"):   # D-087: суммы партии — на 1 машину → × количество машин в партии
            bn = sum(max(1, int(p.qty or 1)) for p in deal.positions if p.batch_id == b.id) or 1
            for key in ("intl_freight", "insurance_amount", "door_to_door"):
                if isinstance(it.get(key), dict) and it[key].get("amount"):
                    it[key] = {**it[key], "amount": _num(it[key]["amount"]) * bn}
            for key in ("broker_rub", "rf_delivery_rub"):
                it[key] = _num(it.get(key)) * bn
        _br = lv.split(_num(it.get("broker_rub")), lv.included(it, "broker_rub"), vat_in_pct)
        _rf = lv.split(_num(it.get("rf_delivery_rub")), lv.included(it, "rf_delivery_rub"), vat_in_pct)
        batches.append(BatchInput(
            id=b.id, name=b.name or "", route=b.route, transport_units=b.transport_units,
            intl_freight=Money(**it.get("intl_freight", {"amount": 0, "currency": "CNY"})),
            insurance_pct=it.get("insurance_pct"), insurance_amount=Money(**it.get("insurance_amount", {"amount": 0, "currency": "CNY"})),
            broker_rub=_br[0], rf_delivery_rub=_rf[0], broker_vat_rub=_br[1], rf_delivery_vat_rub=_rf[1],
            customs_fee_rub=_num(it["customs_fee_rub"]) if it.get("customs_fee_rub") not in (None, "") else None,
            freight_terms=FreightTerms(**it["freight_terms"]) if it.get("freight_terms") else None,
            door_to_door=Money(**it["door_to_door"]) if (it.get("door_to_door") or {}).get("amount") else None,
            door_to_door_border_pct=float(s.get("door_to_door_border_pct") or 10.0),
            allocation=AllocationMethod(b.allocation), transit_days=b.transit_days, customs_days=b.customs_days,
            rf_delivery_days=b.rf_delivery_days if b.rf_delivery_days is not None else int(s.get("rf_delivery_days_default") or 5),
            border_planned=b.border_actual or b.border_planned,
            actual_events={**_dates(b.actual_events), **({"border": b.border_actual} if b.border_actual else {})},
        ))
    variants = []
    neg = negotiated(db, deal)
    from ..api.competitors import contract_currency
    c_ccy = (contract_currency(db, deal)[0] or "RUB").upper()

    def _client_fx(v) -> dict:
        """D-123: договор в валюте цены — оплаты клиента пересчитываются в рубли по прогнозу курса на даты оплат."""
        from .accepted_kp import active
        if (a := active(deal)) and a["variant_id"]==v.id and a["offer"]["currency"]==c_ccy and c_ccy!="RUB":
            return {"client_currency":c_ccy,"client_fx_rate":a["offer"]["rate"]}
        pc = (v.price_currency or "RUB").upper()
        if c_ccy != "RUB" and pc == c_ccy and v.price_fx_rate:
            return {"client_currency": c_ccy, "client_fx_rate": float(v.price_fx_rate)}
        return {}

    for v in deal.variants:
        nv = neg.get(v.id) or {}
        cp = _lines(nv.get("client_payments") or v.client_payments or deal.client_payments)
        variants.append(VariantInput(
            id=v.id, name=v.name, position_ids=v.position_ids, price_rub=nv.get("price_rub", v.price_rub), service_in_kp=v.service_in_kp,
            model_prices=nv.get("model_prices", v.model_prices) or {},
            client_payments=cp or default_client or VariantInput.model_fields["client_payments"].default_factory(),
            client_payments_default=not cp,
            overhead_pct_override=v.overhead_pct_override, overhead_override_comment=v.overhead_override_comment or "",
            **_client_fx(v),
        ))

    deal_actual = {}
    if deal.contract_signed_at:
        deal_actual["contract"] = deal.contract_signed_at
    if deal.factory_contract_signed_at:
        deal_actual["factory_contract"] = deal.factory_contract_signed_at
    # фактические даты аванса клиента и открытия аккредитива — из этапов исполнения (вносит ФД, задача 2)
    for st in db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id, ExecutionStage.actual_on.is_not(None),
                                                      ExecutionStage.code.in_(["client_advance", "lc_opened"]))).all():
        deal_actual["client_prepayment" if st.code == "client_advance" else "lc_opened"] = st.actual_on
    inp = DealCalcInput(
        deal_no=deal.number, calc_date=calc_date, contract_date=deal.contract_signed_at or deal.kp_due or (calc_date + timedelta(days=14)),
        factory_contract_date=deal.factory_contract_signed_at, factory_contract_lag_days=int(s.get("factory_contract_lag_days") or 10),
        lc_opening_days=int(s.get("lc_opening_days") or 14), delivery_reserve_pct=float(s.get("delivery_reserve_pct") or 10.0),
        deal_actual_events=deal_actual, rf_holidays=[d for d in (_date(x) for x in (s.get("rf_holidays") or [])) if d],
        base_currency=deal.base_currency, client_vat_pct=float(s.get("sales_vat_pct") or 22.0), fx=fx, fx_history=history, fx_settings=fx_settings, finance=finance,
        overhead_scale=[OverheadStep(**o) for o in s["overhead_scale"]], thresholds=thresholds, scenarios=scenarios,
        positions=positions, batches=batches, variants=variants, commissioning_days=s["commissioning_days"],
        runtime_hours_per_month=s["hours_per_month_by_type"].get("default", 400),
        external_commission_pct=float(s.get("external_commission_pct") or 0), manager_commission_pct=float(s.get("manager_commission_pct") or 0),
        cd_commission_pct=float(s.get("cd_commission_pct") or 0),
        customs_fee_scale=list(s.get("customs_fee_scale") or []),
    )
    if deal.execution_started:
        apply_expected_events(db, deal, inp)
    return inp


def apply_expected_events(db: Session, deal: Deal, inp: DealCalcInput) -> None:
    """Исполнение: уточнённые даты этапов (в т. ч. по данным завода) — ожидаемые события расчёта, поэтому от них пересчитываются
    все даты: следующие этапы, платежи клиента и заводу, денежный поток и разрыв, прогноз курса. Окончательная приёмка позже
    готовности сдвигает готовность к отгрузке."""
    from ..calc.types import PaymentEvent
    from .execution_service import STAGE_DEFS
    stages = db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id)).all()
    for st in stages:
        if not st.refined_on or st.actual_on:
            continue
        ev = STAGE_DEFS.get(st.code, {}).get("event")
        if not ev or ev == "production_start":
            continue
        try:
            pe = PaymentEvent(ev)
        except ValueError:
            continue
        if st.position_id:
            for pi in inp.positions:
                if pi.id == st.position_id and pe.value not in pi.actual_events:
                    pi.actual_events[pe.value] = st.refined_on
        elif st.batch_id:
            for bi in inp.batches:
                if bi.id == st.batch_id and pe.value not in bi.actual_events:
                    bi.actual_events[pe.value] = st.refined_on
        elif ev not in inp.deal_actual_events:
            inp.deal_actual_events[ev] = st.refined_on
    for st in stages:
        acc = st.actual_on or st.refined_on if st.code == "factory_acceptance" else None
        if not acc or not st.position_id:
            continue
        for pi in inp.positions:
            if pi.id == st.position_id:
                cur = pi.actual_events.get("readiness")
                if cur is None or _date(cur) < acc:
                    pi.actual_events["readiness"] = acc


def run_calc(db: Session, deal: Deal, calc_date: date | None = None):
    inp = build_calc_input(db, deal, calc_date)
    return inp, calc_deal(inp)


def approval_flags(result) -> dict[str, bool]:
    ap = result.approval
    return {
        "margin_below_threshold": any("ниже порога" in r for r in ap.reasons),
        "cash_gap_above_limit": any("разрыв" in r for r in ap.reasons),
        "deal_above_gd_limit": any("лимита ЗГД" in r for r in ap.reasons),
        "overhead_override": any("накладных" in r for r in ap.reasons),
    }


def excel_meta(deal: Deal, version_no: int, approvals: list[dict]) -> dict[str, Any]:
    meta: dict[str, Any] = {"version_no": version_no, "approvals": approvals, "target_hours": deal.target_hours or 10000}
    # человекочитаемые названия вместо служебных идентификаторов (позиции, партии, заводы)
    from sqlalchemy.orm import object_session
    from ..models import Factory
    db = object_session(deal)
    fac = {f.id: f.name for f in db.query(Factory).filter(Factory.id.in_({p.factory_id for p in deal.positions})).all()} if db else {}
    meta["names"] = {**{p.id: p.designation for p in deal.positions}, **{b.id: b.name for b in deal.batches}, **fac}
    meta["rfq_sources"] = {p.id: (p.tech_params or {}).get("_source_file", "") for p in deal.positions}
    meta["rfq_fields"] = {p.id: {**(p.tech_params or {}), **(p.logistics_params or {})} for p in deal.positions}
    meta["rfq_fields"] = {pid: {k: v for k, v in f.items() if not k.startswith("_")} for pid, f in meta["rfq_fields"].items()}
    meta["spare_parts"] = {p.id: (p.service_calc or {}).get("spare_parts", []) for p in deal.positions}
    meta["price_references"] = [{"position_id": p.id, "factory": p.factory_id, "model": p.designation, "unit_price": p.unit_price,
                                 **(p.price_reference or {})} for p in deal.positions]
    comments = []
    for p in deal.positions:
        for item, chk in ((p.logistics or {}).get("checks") or {}).items():
            comments.append({"item": item, "ref": p.designation, **chk})
    for b in deal.batches:
        for item, chk in ((b.items or {}).get("checks") or {}).items():
            comments.append({"item": item, "ref": b.name, **chk})
    meta["logistics_comments"] = comments
    for p in deal.positions:
        sc = p.service_calc or {}
        if sc.get("result"):
            meta["service_rows"] = sc["result"]["rows"]
            meta["service_totals"] = {k: sc["result"][k] if not isinstance(sc["result"][k], dict) else sc["result"][k]["amount"]
                                      for k in ("commissioning_rub", "training_rub", "reserve_fx", "total_fx_part", "total_rub_part")}
            break
    return meta
