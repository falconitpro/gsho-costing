"""Этап 4 (D-312): сервис по месяцам графика ТО, оплата инженеров за закрытые часы, НДС выездов и опций РФ, ЗИП с машиной."""
import pytest

from app.calc import calc_deal, calc_service
from app.calc.costing import _add_months
from app.calc.service import MaintenanceRegulation, ServiceInput, ServiceOperation, SparePartRow
from app.calc.types import LocalOptionInput, Money, ServiceMonth, ServiceSummary
from app.services.deal_calc import install_trip, option_vat_pct, service_summary
from tests.fixtures import sample_deal


def _flows(inp):
    from app.calc import costing
    cap, orig = [], costing.build_cashflow
    costing.build_cashflow = lambda f, fin, g=0.0: (cap.append(list(f)), orig(f, fin, g))[1]
    try:
        res = calc_deal(inp)
    finally:
        costing.build_cashflow = orig
    return res, cap


def _svc_input(**kw):
    return ServiceInput(
        machine_type="Шахтный самосвал", model="XDR80T", qty=2, target_hours=3_000, hours_per_month=500,
        regulations=[MaintenanceRegulation(name="ТО-1", interval_hours=500, operations=[
            ServiceOperation(name="Замена масла", hours=4, qualification="engineer_2", spare_part_rows=[1])])],
        spare_parts=[SparePartRow(row=1, system="Двигатель", name="Масло", unit_price=1200, qty_per_service=1)], **kw)


def test_hourly_mode_uses_one_rate_for_labour_and_travel_time():
    salary = calc_service(_svc_input())
    hourly = calc_service(_svc_input(engineer_pay_mode="hourly", engineer_hour_rate_rub=1500))
    assert salary.engineer_pay_mode == "salary" and hourly.engineer_pay_mode == "hourly"
    assert salary.labour_rub == 6 * 4 * 2 * 2800
    assert hourly.labour_rub == 6 * 4 * 2 * 1500
    row = hourly.rows[0]
    assert row.visit_hours_rub == 2 * 16 * 1500                       # время в пути — по той же ставке
    assert row.visit_rub == pytest.approx(row.visit_travel_rub + row.visit_per_diem_rub + row.visit_hours_rub)
    assert salary.spare_parts_fx.amount == hourly.spare_parts_fx.amount


def test_service_summary_months_and_fallback():
    r = calc_service(_svc_input(commissioning_rub=100_000, training_rub=50_000))
    sc = {"input": _svc_input(commissioning_rub=100_000, training_rub=50_000).model_dump(mode="json"), "result": r.model_dump(mode="json")}
    s = service_summary(sc)
    assert len(s.months) == 6 and s.commissioning_rub == 150_000
    assert sum(m.labour_rub + m.travel_rub + m.per_diem_rub for m in s.months) + s.commissioning_rub == pytest.approx(s.cost_rub)
    sc["result"]["total_rub_part"] += 10_000            # итог правили вне расчёта — прежний порядок одной суммой
    assert service_summary(sc).months == []


def _deal_with_service(months=True, trip_vat=22.0):
    inp = sample_deal(price_a=125_000_000)
    inp.finance.trip_vat_pct = trip_vat
    p = inp.positions[1]
    p.duty_pct = 5.0
    p.service = ServiceSummary(cost_fx=Money(amount=100_000, currency="CNY"), cost_rub=1_000_000,
                               months=[ServiceMonth(month=1, labour_rub=300_000, travel_rub=122_000, per_diem_rub=28_000),
                                       ServiceMonth(month=2, labour_rub=300_000, travel_rub=122_000, per_diem_rub=28_000)] if months else [],
                               commissioning_rub=100_000 if months else 0.0)
    return inp


def test_service_spread_by_months_trip_vat_and_zip_with_machine():
    inp = _deal_with_service()
    res, cap = _flows(inp)
    pc = next(x for x in res.variants["V1"]["base"].positions if x.position_id == "P2")
    comm = pc.events["commissioning"]
    flows = next(fl for fl in cap if any(f.ref == "P2/commissioning" and f.on == comm for f in fl))   # базовый сценарий
    labour = {f.ref: f.on for f in flows if f.ref.startswith("P2/labour/")}
    assert labour["P2/labour/1"] == _add_months(comm, 1) and labour["P2/labour/2"] == _add_months(comm, 2)   # после закрытия месяца
    assert {f.on for f in flows if f.ref.startswith("P2/trip/1")} == {comm}                                  # выезд — в начале месяца
    trip_vat = [f for f in flows if f.kind == "input_vat" and "/trip/" in f.ref]
    assert trip_vat and trip_vat[0].amount_rub == pytest.approx(-22_000)
    assert any(f.kind == "service_zip" and f.on == pc.events["readiness"] for f in flows)
    assert any(f.ref == "P2/zip/duty" and f.on == pc.events["declaration"] for f in flows)
    assert any(f.ref == "P2/zip/vat" and f.kind == "customs" for f in flows)
    # себестоимость: валюта + рубли − входящий НДС выездов + пошлина ЗИП
    fx_rub = next(f for f in flows if f.kind == "service_zip").amount_rub * -1
    assert pc.items_rub["service"] == pytest.approx(fx_rub + 1_000_000 - 2 * 22_000 + fx_rub * 0.05, rel=1e-6)


def test_old_service_without_months_keeps_single_payment_at_commissioning():
    res, cap = _flows(_deal_with_service(months=False))
    pc = next(x for x in res.variants["V1"]["base"].positions if x.position_id == "P2")
    assert any(f.ref == "P2/fx" and f.on == pc.events["commissioning"] for fl in cap for f in fl)
    for fl in cap:
        svc = [f for f in fl if f.ref.startswith("P2/") and f.kind.startswith("service")]
        assert {f.ref for f in svc} == {"P2/fx", "P2/rub"} and len({f.on for f in svc}) == 1


def test_option_vat_is_paid_and_deducted_not_in_cost():
    inp = sample_deal(price_a=125_000_000)
    p = inp.positions[1]
    p.local_options = [LocalOptionInput(id="o1", name="Кондиционер", qty=1, cost=1_200_000, currency="RUB", supplier_lead_days=30,
                                        vat_pct=22.0)]
    res, cap = _flows(inp)
    flows = cap[0]
    pc = next(x for x in res.variants["V1"]["base"].positions if x.position_id == "P2")
    assert pc.items_rub["local_completion"] == pytest.approx(1_200_000)
    vat = [f for f in flows if f.ref == "P2/local/o1/in_vat"]
    assert vat and vat[0].amount_rub == pytest.approx(-264_000) and vat[0].kind == "input_vat"
    paid = -sum(f.amount_rub for f in flows if f.ref.startswith("P2/local/o1"))
    assert paid == pytest.approx(1_464_000)
    p.local_options[0].vat_pct = 0.0
    _res, cap0 = _flows(inp)
    assert not [f for fl in cap0 for f in fl if f.ref == "P2/local/o1/in_vat"]


class _Opt:
    def __init__(self, **kw):
        self.vat_rate, self.needs_install, self.installer, self.install_days, self.install_stage, self.per_unit = None, True, "service", 3, "before_handover", True
        self.__dict__.update(kw)


class _Contract:
    def __init__(self, vat_mode="vat", vat_rate=20.0):
        self.vat_mode, self.vat_rate = vat_mode, vat_rate


def test_option_vat_from_contract_and_unknown():
    assert option_vat_pct(_Opt(vat_rate=10.0), _Contract()) == 10.0
    assert option_vat_pct(_Opt(), _Contract(vat_rate=20.0)) == 20.0
    assert option_vat_pct(_Opt(), _Contract(vat_mode="none", vat_rate=None)) == 0.0
    assert option_vat_pct(_Opt(), None) is None


def test_install_trip_before_handover_and_during_commissioning():
    norms = {"travel_rub": 30_000, "lodging_rub_per_day": 4_000, "per_diem_rub": 1_500, "travel_hours": 16}
    before = install_trip(_Opt(), 2, norms, 2, 3_500)
    assert before == (2 * (30_000 + 6 * 4_000), 2 * (6 * 1_500 + 16 * 3_500))   # 3 дня × 2 машины, бригада 2
    during = install_trip(_Opt(install_stage="during_commissioning"), 2, norms, 2, 3_500)
    assert during == (2 * 6 * 4_000, 2 * 6 * 1_500)                             # без второго проезда и времени в пути
    assert install_trip(_Opt(installer="contractor"), 2, norms, 2, 3_500) == (0.0, 0.0)


def test_cd_check_requires_option_vat_confirmation():
    from app.core.workflow import cd_checks
    deal = {"payment_terms_set": True, "positions": [{"model": "X", "factory_payments": [1], "local_options": [
        {"name": "Камера", "cost": 1, "supplier_lead_days": 1, "vat_pct": None},
        {"name": "Кондиционер", "cost": 1, "supplier_lead_days": 1, "vat_pct": 0.0}]}]}
    assert cd_checks(deal) == ["Опция РФ «Камера»: подтвердите НДС (ставка не указана)."]
