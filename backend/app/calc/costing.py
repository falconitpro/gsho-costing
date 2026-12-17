"""Модель себестоимости и маржинальности (раздел 7 ТЗ).

Себестоимость позиции C = Σ_{i=1..14} c_i, c_i^RUB = c_i^FX · K_сценария.
Маржа от выручки M% = (P − C)/P·100, наценка N% = (P − C)/C·100.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from .calendar import WorkCalendar
from .cashflow import Flow, build_cashflow
from .fx_forecast import FxHistory, ForecastResult, forecast_rate
from .terms import client_delivery_term, production_end
from .types import (
    COMMISSION_KEYS,
    AllocationMethod, ApprovalNeed, BatchInput, COST_KEYS, DealCalcInput, DealCalcResult, FxComponent,
    Money, PaymentEvent, PaymentLine, PositionCost, PositionInput, ScenarioName, ScenarioParams, Sensitivity,
    VariantInput, VariantScenarioResult,
)


# ------------------------------------------------------------------ вспомогательное

class _FxCache:
    """Кэш прогнозов по (валюта, дата, фикс-курс) + список компонентов для листа «Курсы»."""

    def __init__(self, inp: DealCalcInput):
        self.inp = inp
        self.hist = {c: FxHistory(p) for c, p in inp.fx_history.items()}
        self._cache: dict[tuple, ForecastResult] = {}
        self.components: dict[tuple, FxComponent] = {}

    def get(self, currency: str, on: date, ref: str, fixed: Optional[float] = None) -> ForecastResult:
        key = (currency, on, fixed)
        if key not in self._cache:
            fr = forecast_rate(currency, on, self.inp.fx, self.inp.fx_settings,
                               self.hist.get(currency), self.inp.scenarios, fixed)
            self._cache[key] = fr
            if currency != "RUB" and not ref.startswith("_"):
                self.components[key] = FxComponent(
                    payment_ref=ref, currency=currency, on=on, t_days=fr.t_days, k_cbr=fr.k_cbr,
                    comp_a_forward=round(fr.a, 4), comp_b_trend=round(fr.b, 4), comp_c_season=round(fr.c, 4),
                    season_spread=(round(fr.c_spread[0], 4), round(fr.c_spread[1], 4)),
                    comp_g_expert=fr.g, weights=tuple(round(w, 3) for w in fr.weights),
                    forecast=round(fr.forecast, 4), dk_pct=fr.dk_pct,
                    rate_by_scenario={k: round(v, 4) for k, v in fr.rate_by_scenario.items()}, fixed=fr.fixed,
                )
        return self._cache[key]

    def rate(self, currency: str, on: date, scenario: ScenarioName, ref: str,
             fixed: Optional[float] = None, mult: float = 1.0) -> float:
        if currency == "RUB":
            return 1.0
        return self.get(currency, on, ref, fixed).rate_by_scenario[scenario.value] * mult


def _calendar(inp: DealCalcInput) -> WorkCalendar:
    return WorkCalendar(holidays=inp.rf_holidays)


def _advance_offset(lines: list[PaymentLine], events: tuple[PaymentEvent, ...], cal: WorkCalendar, base: date) -> date:
    """Дата первого платежа с указанным событием-основанием (аванс клиента / предоплата заводу)."""
    for l in lines:
        if l.event in events:
            return cal.add(base, l.offset_days, l.offset_kind)
    return base


def deal_events(inp: DealCalcInput, variant: Optional[VariantInput], cal: WorkCalendar) -> dict[PaymentEvent, date]:
    """События уровня сделки: контракт с клиентом, аванс клиента, аккредитив, контракт с заводом."""
    act = inp.deal_actual_events
    contract = act.get("contract") or inp.contract_date
    lines = variant.client_payments if variant else []
    client_prepayment = act.get("client_prepayment") or _advance_offset(lines, (PaymentEvent.CONTRACT, PaymentEvent.CLIENT_PREPAYMENT), cal, contract)
    lc_opened = act.get("lc_opened") or (contract + timedelta(days=inp.lc_opening_days))
    factory_contract = act.get("factory_contract") or inp.factory_contract_date or (contract + timedelta(days=inp.factory_contract_lag_days))
    return {PaymentEvent.CONTRACT: contract, PaymentEvent.CLIENT_PREPAYMENT: client_prepayment,
            PaymentEvent.LC_OPENED: lc_opened, PaymentEvent.FACTORY_CONTRACT: factory_contract}


def _events(pos: PositionInput, batch: Optional[BatchInput], inp: DealCalcInput, dt_days: int,
            base: dict[PaymentEvent, date], cal: WorkCalendar) -> dict[PaymentEvent, date]:
    """Плановые даты событий позиции в сценарии (Δt удлиняет производство); фактические даты имеют приоритет
    и сдвигают последующие события (задача 2)."""
    pa = {PaymentEvent(k): v for k, v in pos.actual_events.items() if k in PaymentEvent._value2member_map_}
    ba = {PaymentEvent(k): v for k, v in (batch.actual_events if batch else {}).items() if k in PaymentEvent._value2member_map_}
    ev: dict[PaymentEvent, date] = dict(base)
    ev[PaymentEvent.FACTORY_PREPAYMENT] = pa.get(PaymentEvent.FACTORY_PREPAYMENT) or _advance_offset(
        pos.factory_payments, (PaymentEvent.FACTORY_CONTRACT, PaymentEvent.CONTRACT, PaymentEvent.FACTORY_PREPAYMENT), cal, ev[PaymentEvent.FACTORY_CONTRACT])
    start_event = PaymentEvent.FACTORY_PREPAYMENT if (pos.production_term and pos.production_term.start_event == "factory_prepayment") else PaymentEvent.FACTORY_CONTRACT
    start = ev[start_event]
    ev[PaymentEvent.READINESS] = pa.get(PaymentEvent.READINESS) or production_end(pos.production_term, pos.production_days, start, cal, dt_days)
    transit = batch.transit_days if batch else 14
    customs = batch.customs_days if batch else 5
    rf_days = batch.rf_delivery_days if batch else 5
    ev[PaymentEvent.SHIPMENT] = pa.get(PaymentEvent.SHIPMENT) or ba.get(PaymentEvent.SHIPMENT) or (ev[PaymentEvent.READINESS] + timedelta(days=pos.delivery_days))
    ev[PaymentEvent.BORDER] = (pa.get(PaymentEvent.BORDER) or ba.get(PaymentEvent.BORDER)
                               or (batch.border_planned if batch and batch.border_planned and batch.border_planned >= ev[PaymentEvent.SHIPMENT] else None)
                               or (ev[PaymentEvent.SHIPMENT] + timedelta(days=transit)))
    ev[PaymentEvent.DECLARATION] = pa.get(PaymentEvent.DECLARATION) or ba.get(PaymentEvent.DECLARATION) or (ev[PaymentEvent.BORDER] + timedelta(days=customs))
    install_before = sum(o.install_days for o in pos.local_options if o.needs_install and o.install_stage == "before_handover")
    ev[PaymentEvent.DELIVERY] = pa.get(PaymentEvent.DELIVERY) or ba.get(PaymentEvent.DELIVERY) or (ev[PaymentEvent.DECLARATION] + timedelta(days=rf_days + install_before))
    ev[PaymentEvent.COMMISSIONING] = pa.get(PaymentEvent.COMMISSIONING) or (ev[PaymentEvent.DELIVERY] + timedelta(days=inp.commissioning_days))
    ev[PaymentEvent.RUNTIME] = ev[PaymentEvent.COMMISSIONING]
    return ev


def _payment_date(line: PaymentLine, events: dict[PaymentEvent, date], inp: DealCalcInput, cal: WorkCalendar) -> date:
    base = events[line.event]
    if line.event == PaymentEvent.RUNTIME and line.runtime_hours:
        months = line.runtime_hours / max(inp.runtime_hours_per_month, 1)
        base = base + timedelta(days=int(months * 30.44))
    return cal.add(base, line.offset_days, line.offset_kind)


ADVANCE_EVENTS = {PaymentEvent.CONTRACT, PaymentEvent.CLIENT_PREPAYMENT, PaymentEvent.LC_OPENED}


def _add_months(d: date, n: int) -> date:
    """Та же дата через n месяцев; для 29–31 числа — последний день месяца."""
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    import calendar as _cal
    return date(y, m, min(d.day, _cal.monthrange(y, m)[1]))


def _vat_quarter_payments(q_start: date, cal: Optional[WorkCalendar] = None) -> list[date]:
    """НДС за квартал платится равными долями не позднее 28-го числа каждого из трёх месяцев следующего квартала (п. 1 ст. 174 НК РФ);
    28-е число в выходной или праздник — следующий рабочий день (п. 7 ст. 6.1 НК РФ)."""
    cal = cal or WorkCalendar()
    out = []
    for k in (3, 4, 5):
        m = q_start.month - 1 + k
        d = date(q_start.year + m // 12, m % 12 + 1, 28)
        while not cal.is_workday(d):
            d += timedelta(days=1)
        out.append(d)
    return out


def _vat_settlement(flows: list[Flow], payment_dates: list[dict], price: float, inp: DealCalcInput, delivery: date) -> list[Flow]:
    """D-121: НДС в денежном потоке.
    - Клиент платит с НДС: к каждой оплате — приход НДС (ставка «НДС с продажи»).
    - НДС к уплате начисляется с каждой оплаты клиента (аванс) на дату оплаты; с остатка цены, не оплаченного до поставки, — на дату поставки
      (отгрузка, ст. 167 НК: на более раннюю из дат).
    - Ввозной НДС (уплачен на дату ДТ) принимается к вычету в квартале ввоза, если не включён в себестоимость;
      входящий НДС российских услуг логиста, введённых «с НДС» (D-122), — в квартале оплаты.
    - Итог квартала (начислено − вычеты) — платёж в бюджет тремя равными долями 28-го числа трёх следующих месяцев; отрицательный итог
      уменьшает платежи компании в те же даты (вычет зачитывается против НДС компании по другим сделкам)."""
    v = (inp.client_vat_pct or 0.0) / 100.0
    out: list[Flow] = []
    accr: dict[date, float] = {}

    def q(d: date) -> date:
        return date(d.year, (d.month - 1) // 3 * 3 + 1, 1)

    paid_before = 0.0
    for l in payment_dates:
        on, amt = l["on"], l["amount_rub"]
        if v and amt > 0:
            out.append(Flow(on=on, amount_rub=amt * v, kind="client_vat", ref=f"client/{l['no']}/vat"))
        if on < delivery:
            paid_before += amt
            accr[q(on)] = accr.get(q(on), 0.0) + amt * v
    rest = max(price - paid_before, 0.0)
    if rest > 0.005:
        accr[q(delivery)] = accr.get(q(delivery), 0.0) + rest * v
    for f in flows:
        if (f.kind == "customs" and f.ref.endswith("/vat") and not inp.finance.import_vat_in_cost) or f.kind == "input_vat":
            accr[q(f.on)] = accr.get(q(f.on), 0.0) + f.amount_rub        # отрицательная сумма — вычет (ввозной и входящий НДС, D-122)
    for qs, net in sorted(accr.items()):
        if abs(net) < 0.005:
            continue
        for d in _vat_quarter_payments(qs, _calendar(inp)):
            out.append(Flow(on=d, amount_rub=-net / 3.0, kind="vat", ref=f"vat/{qs.isoformat()}"))
    return out


def _line_amount(line: PaymentLine, total: float) -> float:
    if line.amount is not None:
        return line.amount
    return total * (line.share_pct or 0.0) / 100.0



OTHER_KINDS = ("service_zip", "service_labour", "service_trip", "rf_addon")


def _other_dates(flows: list[Flow], p: PositionInput) -> list[dict]:
    """D-314 (этап 4б): прочие платежи позиции для платёжного календаря. Входящий НДС (ref …/in_vat) — в той же строке:
    поставщику платим сумму с НДС. Пошлина и НДС на ввоз ЗИП идут вместе с таможней машины и сюда не входят."""
    pre = f"{p.id}/"
    vat = {f.ref[:-len("/in_vat")]: -f.amount_rub for f in flows if f.kind == "input_vat" and f.ref.startswith(pre) and f.ref.endswith("/in_vat")}
    opts = {o.id: o for o in p.local_options}
    out: list[dict] = []
    for f in flows:
        if f.kind not in OTHER_KINDS or not f.ref.startswith(pre):
            continue
        parts = f.ref[len(pre):].split("/")
        opt_id = parts[1] if parts[0] in ("local", "install", "install_trip") and len(parts) > 1 else None
        month = int(parts[1]) if parts[0] in ("labour", "trip", "per_diem") and len(parts) > 1 and parts[1].isdigit() else None
        v = vat.get(f.ref, 0.0)
        net = -f.amount_rub
        row = {"ref": f.ref[len(pre):], "kind": f.kind, "on": f.on, "amount_rub": round(net + v, 2), "vat_rub": round(v, 2),
               "amount": round(net + v, 2), "currency": "RUB", "option_id": opt_id, "month": month,
               "installer": opts[opt_id].installer if opt_id in opts else None}
        if f.currency and f.currency != "RUB" and f.fx_amount:   # валютная закупка (ЗИП заводу, опция у иностранного поставщика)
            k = net / f.fx_amount if f.fx_amount else 1.0
            row.update(amount=round(f.fx_amount + (v / k if k else 0.0), 2), currency=f.currency)
        out.append(row)
    return out


def _alloc_weights(positions: list[PositionInput], method: AllocationMethod, fx_rate: dict[str, float]) -> dict[str, float]:
    if method == AllocationMethod.WEIGHT:
        raw = {p.id: p.weight_kg for p in positions}
    elif method == AllocationMethod.VOLUME:
        raw = {p.id: p.volume_m3 for p in positions}
    else:
        raw = {p.id: (p.unit_price * p.qty + p.options_price) * fx_rate.get(p.currency, 1.0) for p in positions}
    total = sum(raw.values())
    if total <= 0:
        n = len(positions) or 1
        return {p.id: 1.0 / n for p in positions}
    return {k: v / total for k, v in raw.items()}


def customs_fee_by_scale(customs_value_rub: float, scale: list[dict]) -> float:
    """Таможенный сбор за ДТ по шкале [{up_to_rub, fee_rub}] (последняя строка — без предела)."""
    rows = [r for r in scale or [] if isinstance(r, dict) and r.get("fee_rub") not in (None, "")]
    if customs_value_rub <= 0 or not rows:
        return 0.0
    rows.sort(key=lambda r: float("inf") if r.get("up_to_rub") in (None, "") else float(r["up_to_rub"]))
    for r in rows:
        if r.get("up_to_rub") in (None, "") or customs_value_rub <= float(r["up_to_rub"]):
            return float(r["fee_rub"])
    return float(rows[-1]["fee_rub"])


def _overhead_pct(direct_rub: float, inp: DealCalcInput) -> float:
    for step in inp.overhead_scale:
        if step.up_to_rub is None or direct_rub <= step.up_to_rub:
            return step.pct
    return inp.overhead_scale[-1].pct if inp.overhead_scale else 0.0


# ------------------------------------------------------------------ расчёт варианта в сценарии

def _variant_scenario(inp: DealCalcInput, variant: VariantInput, scen: ScenarioParams, fx: _FxCache,
                      price_override: Optional[float] = None, fx_mult: float = 1.0) -> VariantScenarioResult:
    s = scen.name
    pos_by_id = {p.id: p for p in inp.positions}
    batches = {b.id: b for b in inp.batches}
    positions = [pos_by_id[pid] for pid in variant.position_ids]
    price = variant.price_rub if price_override is None else price_override

    # распределение общих статей партий
    batch_members: dict[str, list[PositionInput]] = {}
    for p in positions:
        if p.batch_id:
            batch_members.setdefault(p.batch_id, []).append(p)

    flows: list[Flow] = []
    pos_costs: list[PositionCost] = []
    items_fx_all: dict[str, dict[str, Money]] = {}
    delivery_dates: list[date] = []
    events_by_pos: dict[str, dict[PaymentEvent, date]] = {}
    cal = _calendar(inp)
    base_ev = deal_events(inp, variant, cal)

    for p in positions:
        batch = batches.get(p.batch_id) if p.batch_id else None
        ev = _events(p, batch, inp, scen.dt_days, base_ev, cal)
        events_by_pos[p.id] = ev
        delivery_dates.append(ev[PaymentEvent.DELIVERY])
        items: dict[str, float] = {k: 0.0 for k in COST_KEYS}
        items_fx: dict[str, Money] = {}

        # 1. Цена завода — по графику платежей заводу, курс прогнозный на дату каждого платежа
        total_fx = p.unit_price * p.qty + p.options_price
        items_fx["factory_price"] = Money(amount=total_fx, currency=p.currency)
        factory_dates: list[dict] = []
        for line in p.factory_payments:
            on = _payment_date(line, ev, inp, cal)
            amt = _line_amount(line, total_fx)
            k = fx.rate(p.currency, on, s, f"{p.id}/завод №{line.no}", line.fixed_rate, fx_mult)
            rub = amt * k
            items["factory_price"] += rub
            flows.append(Flow(on=on, amount_rub=-rub, kind="factory", ref=f"{p.id}/{line.no}", fx_amount=amt, currency=p.currency))
            factory_dates.append({"no": line.no, "event": line.event.value, "on": on, "amount": round(amt, 2), "currency": p.currency,
                                  "amount_rub": round(rub, 2), "default": p.factory_payments_default})

        ship = ev[PaymentEvent.SHIPMENT]
        # 2–3. Логистика позиции (оплата при отгрузке)
        in_d2d = bool(batch and batch.door_to_door and batch.door_to_door.amount)   # единая стоимость партии уже включает путь завод → граница
        for key, m in (("domestic_logistics", p.domestic_logistics), ("export_formalities", p.export_formalities)):
            if key == "domestic_logistics" and in_d2d:
                m = Money(amount=0.0, currency=m.currency)
            items_fx[key] = m
            k = fx.rate(m.currency, ship, s, f"{p.id}/{key}", None, fx_mult)
            items[key] = m.amount * k
            if m.amount:
                flows.append(Flow(on=ship, amount_rub=-items[key], kind="logistics", ref=key, fx_amount=m.amount, currency=m.currency))

        # 4–5, 8, 10. Статьи партии → доля позиции
        share = 1.0
        if batch:
            # курсы только тех валют, что есть в загруженных курсах (на прошлую дату отчёта может не быть USD / EUR)
            k0 = {c: fx.rate(c, ship, s, "_alloc", None, fx_mult) for c in ("CNY", "USD", "EUR", "RUB") if c == "RUB" or c in inp.fx.rates}
            share = _alloc_weights(batch_members[batch.id], batch.allocation, k0)[p.id]
            fr = batch.intl_freight
            d2d = batch.door_to_door if batch.door_to_door and batch.door_to_door.amount else None
            if d2d:   # единая стоимость завод → клиент: доля до границы — как перевозка до границы (в таможенной стоимости)
                fr = Money(amount=d2d.amount * batch.door_to_door_border_pct / 100.0, currency=d2d.currency)
            items_fx["intl_freight"] = Money(amount=fr.amount * share, currency=fr.currency)
            k = fx.rate(fr.currency, ship, s, f"{batch.id}/freight", None, fx_mult)
            items["intl_freight"] = fr.amount * share * k
            if batch.insurance_pct is not None:
                ins_fx = total_fx * batch.insurance_pct / 100.0
                items_fx["insurance"] = Money(amount=ins_fx, currency=p.currency)
                items["insurance"] = ins_fx * fx.rate(p.currency, ship, s, f"{batch.id}/ins", None, fx_mult)
            else:
                ia = batch.insurance_amount
                items_fx["insurance"] = Money(amount=ia.amount * share, currency=ia.currency)
                items["insurance"] = ia.amount * share * fx.rate(ia.currency, ship, s, f"{batch.id}/ins", None, fx_mult)
            items["broker_util"] = batch.broker_rub * share
            items["rf_delivery"] = batch.rf_delivery_rub * share
            in_vat_broker, in_vat_rf = batch.broker_vat_rub * share, batch.rf_delivery_vat_rub * share   # D-122: входящий НДС
            if d2d:   # остальное — от границы РФ до клиента, в рублях по курсу на дату поставки
                rf_part = d2d.amount * (100.0 - batch.door_to_door_border_pct) / 100.0 * share
                items["rf_delivery"] = rf_part * fx.rate(d2d.currency, ev[PaymentEvent.DELIVERY], s, f"{batch.id}/door_to_door", None, fx_mult)
            ft = batch.freight_terms
            for key in ("intl_freight", "insurance"):
                m = items_fx[key]
                if m.amount and not (ft and key == "intl_freight"):
                    flows.append(Flow(on=ship, amount_rub=-items[key], kind="logistics", ref=key, fx_amount=m.amount, currency=m.currency))
            if ft:   # D-124: перевозка (при едином поле — вся сумма завод → клиент) по условиям оплаты перевозчику
                fr_rub = items["intl_freight"] + (items["rf_delivery"] if d2d else 0.0)
                fr_fx = items_fx["intl_freight"].amount + (rf_part if d2d else 0.0)
                pre = max(0.0, min(100.0, ft.prepay_pct)) / 100.0
                post_on = ev.get(ft.post_event, ev[PaymentEvent.DELIVERY]) + timedelta(days=max(ft.post_days, 0))
                for part, on, ref in ((pre, ship - timedelta(days=max(ft.prepay_days_before, 0)), "freight/prepay"), (1 - pre, post_on, "freight/post")):
                    if part > 0 and fr_rub:
                        flows.append(Flow(on=max(on, ev[PaymentEvent.CONTRACT]), amount_rub=-fr_rub * part, kind="logistics", ref=ref,
                                          fx_amount=fr_fx * part, currency=items_fx["intl_freight"].currency))
        else:
            ft = None
            in_vat_broker = in_vat_rf = 0.0
        items["util_fee"] = p.util_fee_rub

        # 6–7. Таможня от таможенной стоимости (п.1–5 в RUB на дату оформления)
        decl = ev[PaymentEvent.DECLARATION]
        customs_value = 0.0
        for key in ("factory_price", "domestic_logistics", "export_formalities", "intl_freight", "insurance"):
            m = items_fx.get(key)
            if m and m.amount:
                customs_value += m.amount * fx.rate(m.currency, decl, s, f"{p.id}/таможенная стоимость", None, fx_mult)
        duty = customs_value * p.duty_pct / 100.0
        vat = (customs_value + duty) * p.vat_pct / 100.0
        items["customs_duty"] = duty
        items["import_vat"] = vat if inp.finance.import_vat_in_cost else 0.0
        flows.append(Flow(on=decl, amount_rub=-(duty + items["broker_util"] + items["util_fee"]), kind="customs", ref=f"{p.id}/duty+broker"))
        if in_vat_broker:
            flows.append(Flow(on=decl, amount_rub=-in_vat_broker, kind="input_vat", ref=f"{p.id}/broker/in_vat"))
        if vat:   # уплата на дату ДТ; вычет — в квартале ввоза, в расчётах с бюджетом (_vat_settlement, D-121)
            flows.append(Flow(on=decl, amount_rub=-vat, kind="customs", ref=f"{p.id}/vat"))

        # 9. Сертификация (до ввоза), 10. Доставка по РФ (при поставке)
        cert_rub, cert_fx = p.certification_rub, None
        if p.certification_fx and p.certification_fx.amount:   # сертификация в валюте — по курсу на дату готовности
            cert_fx = p.certification_fx
            cert_rub += cert_fx.amount * fx.rate(cert_fx.currency, ev[PaymentEvent.READINESS], s, f"{p.id}/cert", None, fx_mult)
            items_fx["certification"] = cert_fx
        items["certification"] = cert_rub
        if cert_rub:
            flows.append(Flow(on=ev[PaymentEvent.READINESS], amount_rub=-cert_rub, kind="other", ref="cert",
                              fx_amount=cert_fx.amount if cert_fx and not p.certification_rub else 0.0,
                              currency=cert_fx.currency if cert_fx and not p.certification_rub else "RUB"))
        if items["rf_delivery"] and not (ft and batch and batch.door_to_door and batch.door_to_door.amount):
            flows.append(Flow(on=ev[PaymentEvent.DELIVERY], amount_rub=-items["rf_delivery"], kind="logistics", ref="rf"))
        if p.certification_vat_rub:
            flows.append(Flow(on=ev[PaymentEvent.READINESS], amount_rub=-p.certification_vat_rub, kind="input_vat", ref=f"{p.id}/cert/in_vat"))
        if in_vat_rf:
            flows.append(Flow(on=ev[PaymentEvent.DELIVERY], amount_rub=-in_vat_rf, kind="input_vat", ref=f"{p.id}/rf/in_vat"))

        # 12. Сервис до наработки
        if p.service:
            sv = p.service
            k = fx.rate(sv.cost_fx.currency, ev[PaymentEvent.DELIVERY], s, f"{p.id}/service", None, fx_mult)
            items_fx["service"] = sv.cost_fx
            fx_rub = sv.cost_fx.amount * k
            items["service"] = fx_rub + sv.cost_rub
            if sv.months:
                # D-312 (этап 4): ЗИП к ТО ввозится вместе с машиной — оплата заводу к готовности, пошлина и ввозной НДС на дату ДТ;
                # работы и выезды — по месяцам графика ТО от даты ПНР; ПНР и обучение — на дату ПНР.
                if fx_rub:
                    flows.append(Flow(on=ev[PaymentEvent.READINESS], amount_rub=-fx_rub, kind="service_zip", ref=f"{p.id}/zip",
                                      fx_amount=sv.cost_fx.amount, currency=sv.cost_fx.currency))
                    zip_duty = fx_rub * p.duty_pct / 100.0
                    zip_vat = (fx_rub + zip_duty) * p.vat_pct / 100.0
                    items["service"] += zip_duty + (zip_vat if inp.finance.import_vat_in_cost else 0.0)
                    if zip_duty:
                        flows.append(Flow(on=decl, amount_rub=-zip_duty, kind="customs", ref=f"{p.id}/zip/duty"))
                    if zip_vat:
                        flows.append(Flow(on=decl, amount_rub=-zip_vat, kind="customs", ref=f"{p.id}/zip/vat"))
                comm = ev[PaymentEvent.COMMISSIONING]
                if sv.commissioning_rub:
                    flows.append(Flow(on=comm, amount_rub=-sv.commissioning_rub, kind="service_labour", ref=f"{p.id}/commissioning"))
                tv = inp.finance.trip_vat_pct / 100.0
                trip_vat = 0.0
                for m in sv.months:
                    start, end = _add_months(comm, m.month - 1), _add_months(comm, m.month)
                    if m.labour_rub:   # работы оплачиваются после закрытия месяца
                        flows.append(Flow(on=end, amount_rub=-m.labour_rub, kind="service_labour", ref=f"{p.id}/labour/{m.month}"))
                    if m.travel_rub:   # проезд и проживание — до выезда; входящий НДС к вычету в квартале оплаты
                        vat = m.travel_rub * tv / (1 + tv)
                        trip_vat += vat
                        flows.append(Flow(on=start, amount_rub=-(m.travel_rub - vat), kind="service_trip", ref=f"{p.id}/trip/{m.month}"))
                        if vat:
                            flows.append(Flow(on=start, amount_rub=-vat, kind="input_vat", ref=f"{p.id}/trip/{m.month}/in_vat"))
                    if m.per_diem_rub:
                        flows.append(Flow(on=start, amount_rub=-m.per_diem_rub, kind="service_trip", ref=f"{p.id}/per_diem/{m.month}"))
                items["service"] -= trip_vat
            else:
                # прежний порядок (расчёт сервиса без помесячных данных): валютная часть (ЗИП, резерв) и рублёвая часть одной суммой на ПНР
                if fx_rub:
                    flows.append(Flow(on=ev[PaymentEvent.COMMISSIONING], amount_rub=-fx_rub, kind="service", ref=f"{p.id}/fx",
                                      fx_amount=sv.cost_fx.amount, currency=sv.cost_fx.currency))
                if sv.cost_rub:
                    flows.append(Flow(on=ev[PaymentEvent.COMMISSIONING], amount_rub=-sv.cost_rub, kind="service", ref=f"{p.id}/rub"))

        # 13. Гарантийный резерв — % от п.1
        items["warranty_reserve"] = items["factory_price"] * p.warranty_reserve_pct / 100.0

        # 15. Доукомплектование в РФ (задача 6): закупка + монтаж; отток на плановую дату заказа.
        # D-312 (этап 4): суммы — без НДС; НДС по ставке опции — отдельным платежом и к вычету в квартале оплаты.
        # Монтаж своей службой: выезд по нормативам региона; во время ПНР — тот же выезд, только дополнительные сутки.
        for o in p.local_options:
            needed_by = ev[PaymentEvent.DECLARATION] if o.install_stage == "before_handover" else ev[PaymentEvent.COMMISSIONING]
            order_on = needed_by - timedelta(days=o.supplier_lead_days + inp.finance.local_options_order_reserve_days)
            order_on = max(order_on, ev[PaymentEvent.CONTRACT])
            k = fx.rate(o.currency, order_on, s, f"{p.id}/опция РФ {o.name}", None, fx_mult)
            purchase = o.cost * o.qty * k
            ov = (o.vat_pct or 0.0) / 100.0
            tv = inp.finance.trip_vat_pct / 100.0
            trip_vat = o.trip_travel_rub * tv / (1 + tv)
            items["local_completion"] += purchase + o.install_cost_rub + (o.trip_travel_rub - trip_vat) + o.trip_other_rub
            if purchase:
                flows.append(Flow(on=order_on, amount_rub=-purchase, kind="rf_addon", ref=f"{p.id}/local/{o.id}",
                                  fx_amount=o.cost * o.qty if o.currency != "RUB" else 0.0, currency=o.currency))
                if ov:
                    flows.append(Flow(on=order_on, amount_rub=-purchase * ov, kind="input_vat", ref=f"{p.id}/local/{o.id}/in_vat"))
            if o.install_cost_rub:
                own = o.installer == "service"
                flows.append(Flow(on=needed_by, amount_rub=-o.install_cost_rub, kind="service_labour" if own else "rf_addon", ref=f"{p.id}/install/{o.id}"))
                if ov and not own:   # подрядчик — с НДС по ставке опции; работы своей службы — без НДС
                    flows.append(Flow(on=needed_by, amount_rub=-o.install_cost_rub * ov, kind="input_vat", ref=f"{p.id}/install/{o.id}/in_vat"))
            if o.trip_travel_rub:
                flows.append(Flow(on=needed_by, amount_rub=-(o.trip_travel_rub - trip_vat), kind="service_trip", ref=f"{p.id}/install_trip/{o.id}"))
                if trip_vat:
                    flows.append(Flow(on=needed_by, amount_rub=-trip_vat, kind="input_vat", ref=f"{p.id}/install_trip/{o.id}/in_vat"))
            if o.trip_other_rub:
                flows.append(Flow(on=needed_by, amount_rub=-o.trip_other_rub, kind="service_trip", ref=f"{p.id}/install_trip/{o.id}/other"))

        # срок поставки клиенту (задача 3): от точки отсчёта клиента до поставки, с резервом и округлением
        start_map = {"client_contract": PaymentEvent.CONTRACT, "client_prepayment": PaymentEvent.CLIENT_PREPAYMENT, "lc_opened": PaymentEvent.LC_OPENED}
        install_before = sum(o.install_days for o in p.local_options if o.needs_install and o.install_stage == "before_handover")
        dterm = client_delivery_term(p.delivery_term, ev[start_map[p.delivery_term.start_event]], ev[PaymentEvent.DELIVERY],
                                     inp.delivery_reserve_pct, cal, install_before, base_scenario=s == ScenarioName.BASE)

        pos_costs.append(PositionCost(position_id=p.id, scenario=s, items_rub=items, items_fx=items_fx,
                                      customs_value_rub=round(customs_value, 2), total_rub=0.0,
                                      events={e.value: d for e, d in ev.items()}, delivery_term=dterm,
                                      factory_payment_dates=factory_dates, other_payment_dates=_other_dates(flows, p),
                                      engineer_pay_mode=p.service.engineer_pay_mode if p.service else "salary",
                                      engineer_hour_rate_rub=p.service.engineer_hour_rate_rub if p.service else 0.0))
        items_fx_all[p.id] = items_fx

    # 9. Таможенный сбор за ДТ (этап 4 логистики): один на декларацию. Пока декларация = партия (без партии — своя ДТ у позиции):
    # по шкале от таможенной стоимости партии или суммой, введённой логистом; делится между позициями по таможенной стоимости.
    if inp.customs_fee_scale or any(b.customs_fee_rub for b in inp.batches):
        groups: dict[str, list[PositionCost]] = {}
        for pc in pos_costs:
            bid = pos_by_id[pc.position_id].batch_id
            groups.setdefault(bid or f"pos:{pc.position_id}", []).append(pc)
        for gid, pcs in groups.items():
            b = batches.get(gid)
            total_cv = sum(pc.customs_value_rub for pc in pcs)
            fee = b.customs_fee_rub if b is not None and b.customs_fee_rub is not None else customs_fee_by_scale(total_cv, inp.customs_fee_scale)
            if not fee:
                continue
            for pc in pcs:
                part = fee * (pc.customs_value_rub / total_cv if total_cv > 0 else 1.0 / len(pcs))
                pc.items_rub["customs_fee"] = part
                if part:
                    flows.append(Flow(on=events_by_pos[pc.position_id][PaymentEvent.DECLARATION], amount_rub=-part, kind="customs",
                                      ref=f"{pc.position_id}/customs_fee"))

    # --- уровень варианта: притоки клиента, стоимость денег, накладные
    direct = {k: sum(pc.items_rub[k] for pc in pos_costs) for k in COST_KEYS}
    var_events = {
        e: max(ev[e] for ev in events_by_pos.values()) for e in PaymentEvent
    } if events_by_pos else {}
    guarantee_cost = 0.0
    client_fx_diff = 0.0
    payment_dates: list[dict] = []
    if price is not None and var_events:
        ag = inp.finance.advance_guarantee
        c_ccy = (variant.client_currency or "RUB").upper()
        c_fx = c_ccy != "RUB" and bool(variant.client_fx_rate)
        for line in variant.client_payments:
            on = _payment_date(line, var_events, inp, cal)
            amt = _line_amount(line, price)
            line_info: dict = {}
            if c_fx:   # D-123: сумма в валюте договора по курсу цены → рубли по прогнозу курса на дату оплаты
                amt_ccy = amt / variant.client_fx_rate
                k = fx.rate(c_ccy, on, s, f"client/{line.no}", None, fx_mult)
                client_fx_diff += amt_ccy * k - amt
                line_info = {"amount_ccy": round(amt_ccy, 2), "currency": c_ccy, "rate": round(k, 4), "price_rate": variant.client_fx_rate,
                             "amount_rub_at_price_rate": round(amt, 2)}
                amt = amt_ccy * k
            flows.append(Flow(on=on, amount_rub=amt, kind="client", ref=f"client/{line.no}"))
            if inp.external_commission_pct and amt > 0:   # внешняя комиссия выплачивается вместе с оплатами клиента
                flows.append(Flow(on=on, amount_rub=-amt * inp.external_commission_pct / 100.0, kind="other", ref=f"commission/{line.no}"))
            payment_dates.append({"no": line.no, "event": line.event.value, "on": on, "amount_rub": round(amt, 2), "via": line.via,
                                  "default": variant.client_payments_default, **line_info})
            is_advance = line.event in ADVANCE_EVENTS or on < var_events[PaymentEvent.SHIPMENT]
            if line.guarantee.value != "none" and line.guarantee_pct:
                # явная гарантия в строке графика (раздел 9): % годовых × срок гарантии
                guarantee_cost += amt * line.guarantee_pct / 100.0 * inp.finance.guarantee_rate_pct / 100.0 * max(line.guarantee_months, 1) / 12.0
            elif ag.enabled and is_advance and amt > 0:
                # БГ на аванс (задача 1): разовый %, годовой % × срок до поставки клиенту, либо фиксированная сумма
                if ag.mode == "one_time_pct":
                    guarantee_cost += amt * ag.value / 100.0
                elif ag.mode == "annual_pct":
                    days = max((var_events[PaymentEvent.DELIVERY] - on).days, 0)
                    guarantee_cost += amt * ag.value / 100.0 * days / 365.0
                else:
                    guarantee_cost += ag.value
    if guarantee_cost and var_events:
        flows.append(Flow(on=var_events[PaymentEvent.CONTRACT], amount_rub=-guarantee_cost, kind="other", ref="guarantee"))
    vat_info: dict = {}
    if price is not None and var_events:
        vat_flows = _vat_settlement(flows, payment_dates, price + client_fx_diff, inp, var_events[PaymentEvent.DELIVERY])
        imp = [f for f in flows if f.kind == "customs" and f.ref.endswith("/vat")]
        flows.extend(vat_flows)
        quarters: dict[str, dict] = {}
        for f in vat_flows:
            if f.kind == "vat":
                qd = quarters.setdefault(f.ref.split("/", 1)[1], {"quarter": f.ref.split("/", 1)[1], "amount_rub": 0.0, "dates": []})
                qd["amount_rub"] += -f.amount_rub
                qd["dates"].append(f.on)
        vat_info = {"pct": inp.client_vat_pct, "from_client_rub": round(sum(f.amount_rub for f in vat_flows if f.kind == "client_vat"), 2),
                    "import": [{"on": f.on, "amount_rub": round(-f.amount_rub, 2)} for f in imp],
                    "import_deducted": not inp.finance.import_vat_in_cost,
                    "input_rub": round(-sum(f.amount_rub for f in flows if f.kind == "input_vat"), 2),
                    "budget": [{**q, "amount_rub": round(q["amount_rub"], 2)} for q in sorted(quarters.values(), key=lambda x: x["quarter"])]}

    cf = build_cashflow(flows, inp.finance, guarantee_cost)
    direct["finance"] = cf.total_finance_rub
    direct_sum_1_13 = sum(direct[k] for k in COST_KEYS if k != "overhead")
    oh_pct = variant.overhead_pct_override if variant.overhead_pct_override is not None else _overhead_pct(direct_sum_1_13, inp)
    direct["overhead"] = direct_sum_1_13 * oh_pct / 100.0
    # 18–20. Комиссии: внешняя — от цены клиента; менеджера и КД — от себестоимости (статьи 1–17)
    cost_1_15 = sum(v for k, v in direct.items() if k not in COMMISSION_KEYS)
    direct["external_commission"] = (price or 0.0) * inp.external_commission_pct / 100.0
    direct["manager_commission"] = cost_1_15 * inp.manager_commission_pct / 100.0
    direct["cd_commission"] = cost_1_15 * inp.cd_commission_pct / 100.0
    cost_total = sum(direct.values())

    # распределение статей 11 и 14 и цены по позициям пропорционально прямой себестоимости
    pos_direct = {pc.position_id: sum(v for k, v in pc.items_rub.items() if k not in ("finance", "overhead", *COMMISSION_KEYS)) for pc in pos_costs}
    pd_total = sum(pos_direct.values()) or 1.0
    agreed = {}
    for row in variant.model_prices.get("rows", []):
        key = row["position_id"]
        agreed[key] = agreed.get(key, 0) + row["amount"]
    agreed_total = sum(agreed.values())
    for pc in pos_costs:
        w = pos_direct[pc.position_id] / pd_total
        pc.items_rub["finance"] = direct["finance"] * w
        pc.items_rub["overhead"] = direct["overhead"] * w
        for k in COMMISSION_KEYS:
            pc.items_rub[k] = direct[k] * (agreed.get(pc.position_id, 0) / agreed_total if k == "external_commission" and agreed_total else w)
        pc.items_rub = {k: round(v, 2) for k, v in pc.items_rub.items()}
        pc.total_rub = round(sum(pc.items_rub.values()), 2)
        share = agreed.get(pc.position_id, 0) / agreed_total if agreed_total else w
        pc.price_rub = round(price * share, 2) if price is not None else None

    margin = markup = profit = profit_bf = None
    if price:
        profit = price + client_fx_diff - cost_total     # D-123: выручка в рублях — по прогнозу курса на даты оплат клиента
        profit_bf = profit + direct["finance"]
        margin = profit / price * 100.0
        markup = profit / cost_total * 100.0 if cost_total else None

    base_k = fx.rate(inp.base_currency, inp.fx.as_of, s, "_base", None, fx_mult) if inp.base_currency != "RUB" else 1.0
    return VariantScenarioResult(
        variant_id=variant.id, scenario=s,
        items_rub={k: round(v, 2) for k, v in direct.items()},
        cost_total_rub=round(cost_total, 2),
        cost_total_base_ccy=round(cost_total / base_k, 2),
        price_rub=price, margin_pct=None if margin is None else round(margin, 3),
        markup_pct=None if markup is None else round(markup, 3),
        profit_rub=None if profit is None else round(profit, 2),
        profit_before_finance_rub=None if profit_bf is None else round(profit_bf, 2),
        cash_gap=cf.gap, cashflow=cf.points, finance_breakdown=cf.breakdown(), vat=vat_info, client_fx_diff_rub=round(client_fx_diff, 2),
        delivery_days=(max(delivery_dates) - inp.contract_date).days if delivery_dates else 0,
        positions=pos_costs, payment_dates=payment_dates, guarantee_cost_rub=round(guarantee_cost, 2),
        defaults_used={"client_payments": variant.client_payments_default,
                       "factory_payments": any(p.factory_payments_default for p in positions)},
    )


def _sensitivity(inp: DealCalcInput, variant: VariantInput, scen: ScenarioParams, fx: _FxCache,
                 base: VariantScenarioResult) -> Optional[Sensitivity]:
    if not base.price_rub:
        return None
    up = _variant_scenario(inp, variant, scen, fx, fx_mult=1.01)
    d_margin = (up.margin_pct or 0) - (base.margin_pct or 0)
    d_rub = (up.profit_rub or 0) - (base.profit_rub or 0)
    # линейная экстраполяция: при каком множителе курса маржа = порог
    thr = inp.thresholds.margin_for(base.price_rub)
    factor = None
    if abs(d_margin) > 1e-9:
        factor = 1.0 + ((thr - (base.margin_pct or 0)) / d_margin) * 0.01
    k_base = inp.fx.rate(inp.base_currency) if inp.base_currency != "RUB" else 1.0
    return Sensitivity(
        margin_delta_pct_per_1pct_fx=round(d_margin, 4),
        margin_delta_rub_per_1pct_fx=round(d_rub, 2),
        breakeven_fx_factor=None if factor is None else round(factor, 4),
        breakeven_rate_base_ccy=None if factor is None else round(k_base * factor, 4),
    )


# ------------------------------------------------------------------ публичный API ядра

def allocation_gaps(inp: DealCalcInput) -> list[str]:
    """D-151 (аудит п. 4.2): партия распределяется по массе или объёму, а у позиции этого значения нет (пусто, текст, 0) —
    её доля логистики стала бы нулевой, а расходы молча легли бы на остальные позиции. Расчёт не падает, но сообщает,
    а отправить на утверждение нельзя."""
    out = []
    for b in inp.batches:
        if b.allocation not in (AllocationMethod.WEIGHT, AllocationMethod.VOLUME):
            continue
        by_weight = b.allocation == AllocationMethod.WEIGHT
        miss = [p.model for p in inp.positions if p.batch_id == b.id and (p.weight_kg if by_weight else p.volume_m3) <= 0]
        if miss:
            what = "массе" if by_weight else "объёму"
            out.append(f"Партия «{b.name or b.route}»: логистика распределяется по {what}, а у позиции {', '.join('«' + m + '»' for m in miss)} "
                       f"{'масса' if by_weight else 'объём'} не указан{'а' if by_weight else ''} — доля этой позиции была бы нулевой. "
                       f"Укажите {'массу (характеристика 1.15)' if by_weight else 'объём'} или выберите распределение «по стоимости».")
    return out


def calc_deal(inp: DealCalcInput) -> DealCalcResult:
    fx = _FxCache(inp)
    results: dict[str, dict[str, VariantScenarioResult]] = {}
    warnings: list[str] = []
    approval = ApprovalNeed()
    thr = inp.thresholds
    if inp.fx.source == "cbr_stale":
        warnings.append(f"Курс ЦБ недоступен: использован последний загруженный курс ({inp.fx.note}).")
    if inp.fx.source == "manual":
        warnings.append("Используется курс, введённый вручную администратором.")
    warnings.extend(allocation_gaps(inp))

    for v in inp.variants:
        results[v.id] = {}
        for scen in inp.scenarios:
            r = _variant_scenario(inp, v, scen, fx)
            if scen.name == ScenarioName.BASE:
                r.sensitivity = _sensitivity(inp, v, scen, fx, r)
            results[v.id][scen.name.value] = r
        base = results[v.id][ScenarioName.BASE.value]
        pess = results[v.id].get(ScenarioName.PESSIMISTIC.value)
        m_thr = thr.margin_for(base.price_rub)
        for r_ in results[v.id].values():
            r_.margin_threshold_pct = thr.margin_for(r_.price_rub)
        if base.margin_pct is not None and base.margin_pct < m_thr:
            approval.financial = True
            approval.reasons.append(f"Вариант «{v.name}»: маржа базового сценария {base.margin_pct:.2f} % ниже порога {m_thr:g} %"
                                    + (" (для сделки этой стоимости)." if thr.margin_scale else "."))
        if pess and pess.margin_pct is not None and pess.margin_pct < 0:
            warnings.append(f"Вариант «{v.name}»: маржа пессимистичного сценария отрицательна ({pess.margin_pct:.2f} %).")
        if thr.cash_gap_limit_rub is not None and -base.cash_gap.amount_rub > thr.cash_gap_limit_rub:
            approval.financial = True
            approval.reasons.append(f"Вариант «{v.name}»: кассовый разрыв {-base.cash_gap.amount_rub:,.0f} RUB выше лимита ФД.")
        if thr.gd_deal_limit_rub is not None and base.price_rub and base.price_rub > thr.gd_deal_limit_rub:
            approval.general = True
            approval.reasons.append(f"Вариант «{v.name}»: сумма сделки выше лимита ЗГД.")
        if v.overhead_pct_override is not None:
            approval.general = True
            approval.reasons.append(f"Вариант «{v.name}»: КД переопределил процент накладных ({v.overhead_pct_override} %).")

    return DealCalcResult(
        deal_no=inp.deal_no, calc_date=inp.calc_date, base_currency=inp.base_currency, fx=inp.fx,
        fx_components=sorted(fx.components.values(), key=lambda c: (c.currency, c.on)),
        scenarios=inp.scenarios, variants=results, approval=approval, warnings=warnings,
    )


def solve_price(inp: DealCalcInput, variant_id: str, target_margin_pct: Optional[float] = None,
                target_markup_pct: Optional[float] = None, iterations: int = 8) -> float:
    """Цена по целевой марже или наценке (базовый сценарий).

    Стоимость денег зависит от графика притоков, поэтому решается итерационно (сходится за 3–5 шагов).
    """
    v = next(x for x in inp.variants if x.id == variant_id)
    scen = next(s for s in inp.scenarios if s.name == ScenarioName.BASE)
    fx = _FxCache(inp)
    cost = _variant_scenario(inp, v, scen, fx, price_override=0.0).cost_total_rub
    price, r = cost, 0.0          # r — курсовая разница по оплатам клиента в долях цены (D-123)
    for _ in range(iterations):
        if target_margin_pct is not None:
            price = cost / (1 - target_margin_pct / 100.0 + r)
        elif target_markup_pct is not None:
            price = cost * (1 + target_markup_pct / 100.0) / (1 + r)
        res = _variant_scenario(inp, v, scen, fx, price_override=price)
        cost = res.cost_total_rub
        r = res.client_fx_diff_rub / price if price else 0.0
    return round(price, 2)
