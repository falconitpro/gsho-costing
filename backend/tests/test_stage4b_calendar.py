"""Этап 4б (D-314): сервис и опции РФ из утверждённого расчёта — в платёжном календаре."""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import date, datetime, timezone

import pytest

from app.calc.types import LocalOptionInput, Money, ServiceMonth, ServiceSummary
from tests.fixtures import sample_deal


def _base_pc(inp, pid="P2"):
    from app.calc import calc_deal
    res = calc_deal(inp)
    return next(x for x in res.variants["V1"]["base"].positions if x.position_id == pid)


def _inp(mode="hourly"):
    inp = sample_deal(price_a=125_000_000)
    p = inp.positions[1]
    p.service = ServiceSummary(cost_fx=Money(amount=100_000, currency="CNY"), cost_rub=1_000_000, engineer_pay_mode=mode, engineer_hour_rate_rub=2_000,
                               months=[ServiceMonth(month=1, labour_rub=300_000, travel_rub=122_000, per_diem_rub=28_000)], commissioning_rub=100_000)
    p.local_options = [LocalOptionInput(id="o1", name="Кондиционер", qty=1, cost=1_200_000, currency="RUB", supplier_lead_days=30, vat_pct=22.0,
                                        installer="contractor", install_cost_rub=100_000)]
    return inp


def test_position_other_payment_dates():
    pc = _base_pc(_inp())
    rows = {r["ref"]: r for r in pc.other_payment_dates}
    assert pc.engineer_pay_mode == "hourly" and pc.engineer_hour_rate_rub == 2_000
    assert rows["zip"]["kind"] == "service_zip" and rows["zip"]["currency"] == "CNY" and rows["zip"]["amount"] == pytest.approx(100_000)
    assert rows["local/o1"]["amount_rub"] == pytest.approx(1_464_000) and rows["local/o1"]["vat_rub"] == pytest.approx(264_000)   # поставщику — с НДС
    assert rows["local/o1"]["option_id"] == "o1" and rows["install/o1"]["kind"] == "rf_addon" and rows["install/o1"]["amount_rub"] == pytest.approx(122_000)
    assert rows["trip/1"]["amount_rub"] == pytest.approx(122_000) and rows["trip/1"]["month"] == 1 and rows["per_diem/1"]["amount_rub"] == pytest.approx(28_000)
    assert rows["labour/1"]["kind"] == "service_labour" and rows["commissioning"]["amount_rub"] == pytest.approx(100_000)
    assert not any("/zip/" in r or r.endswith("in_vat") for r in rows)   # таможня ЗИП и НДС — не отдельными строками


if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.workflow import DealStatus, TransitionResult  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ClientMachine, Deal, DealVersion, Factory, LocalOption, Position, Variant, WorkOrder, WorkOrderWork  # noqa: E402
from scripts.seed import run as seed  # noqa: E402
from tests.test_finance_calculation import FD, H, MGR, _contract, _forecast  # noqa: E402

RUN = uuid.uuid4().hex[:8]


def _calc(vid, pid, oid, mode):
    other = [
        {"ref": "zip", "kind": "service_zip", "on": "2027-04-01", "amount_rub": 1_300_000, "vat_rub": 0, "amount": 100_000, "currency": "CNY", "option_id": None, "month": None},
        {"ref": f"local/{oid}", "kind": "rf_addon", "on": "2027-03-01", "amount_rub": 1_464_000, "vat_rub": 264_000, "amount": 1_464_000, "currency": "RUB", "option_id": oid, "month": None},
        {"ref": "commissioning", "kind": "service_labour", "on": "2027-06-01", "amount_rub": 100_000, "vat_rub": 0, "amount": 100_000, "currency": "RUB", "option_id": None, "month": None},
        {"ref": "labour/1", "kind": "service_labour", "on": "2027-07-01", "amount_rub": 300_000, "vat_rub": 0, "amount": 300_000, "currency": "RUB", "option_id": None, "month": 1},
        {"ref": "trip/1", "kind": "service_trip", "on": "2027-06-01", "amount_rub": 122_000, "vat_rub": 22_000, "amount": 122_000, "currency": "RUB", "option_id": None, "month": 1},
    ]
    return {"variants": {vid: {"base": {"payment_dates": [], "positions": [{
        "position_id": pid, "factory_payment_dates": [], "other_payment_dates": other, "engineer_pay_mode": mode, "engineer_hour_rate_rub": 2_000,
        "events": {"commissioning": "2027-06-01"}}]}}}}


def _setup(c, mode):
    cl = c.get("/api/refs/clients", headers=H(MGR)).json()[0]
    d = c.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": f"4б-{mode}-{RUN}"}).json()
    with SessionLocal() as db:
        deal = db.get(Deal, d["id"])
        fac = db.scalars(select(Factory)).first()
        pos = Position(deal_id=deal.id, factory_id=fac.id, model=f"XDR-{RUN}", machine_type="Самосвал", qty=1, unit_price=500000, currency="CNY")
        db.add(pos)
        db.flush()
        opt = LocalOption(deal_id=deal.id, position_id=pos.id, name="Кондиционер", supplier=f"Климат {RUN}", cost=1_200_000, vat_rate=22.0)
        var = Variant(deal_id=deal.id, name="Основной", position_ids=[pos.id], is_default=True)
        db.add_all([opt, var])
        db.flush()
        v = DealVersion(deal_id=deal.id, version_no=1, reason="approval", calc_input={}, calc_result=_calc(var.id, pos.id, opt.id, mode))
        db.add(v)
        db.flush()
        deal.approved_version_id, deal.won_variant_id = v.id, var.id
        from app.services.deal_service import apply_transition
        apply_transition(db, deal, TransitionResult(status=DealStatus.CONTRACT, audit="тест: выиграна"), None)
        db.commit()
        return deal.id, pos.id, opt.id, fac.id, deal.client_id


def test_salary_mode_labour_not_in_calendar():
    seed()
    with TestClient(app) as c:
        deal_id, pos_id, opt_id, *_ = _setup(c, "salary")
        f = _forecast(c, deal_id)
        assert set(f) == {f"other:{pos_id}:zip", f"other:{pos_id}:local/{opt_id}", f"other:{pos_id}:trip/1"}
        z = f[f"other:{pos_id}:zip"]
        assert z["currency"] == "CNY" and z["amount"] == "100000.00" and z["counterparty"]["kind"] == "factory" and z["direction"] == "out"
        o = f[f"other:{pos_id}:local/{opt_id}"]
        assert o["amount"] == "1464000.00" and "Кондиционер" in o["title"] and o["forecast_on"] == "2027-03-01" and o["is_active"] is True


def test_hourly_labour_closed_orders_and_option_contract():
    seed()
    with TestClient(app) as c:
        deal_id, pos_id, opt_id, fac_id, client_id = _setup(c, "hourly")
        f = _forecast(c, deal_id)
        assert f"other:{pos_id}:labour/1" in f and f[f"other:{pos_id}:commissioning"]["amount"] == "100000.00"
        assert f[f"other:{pos_id}:labour/1"]["amount"] == "300000.00"
        # закрытый наряд по машине сделки в первом месяце ТО — факт: часы × ставка
        with SessionLocal() as db:
            m = ClientMachine(client_id=client_id, deal_id=deal_id, position_id=pos_id, model="XDR")
            db.add(m)
            db.flush()
            wo = WorkOrder(number=f"ЗН-{RUN}", client_id=client_id, machine_id=m.id, status="closed", closed_at=datetime(2027, 6, 20, 9, tzinfo=timezone.utc))
            db.add(wo)
            db.flush()
            db.add_all([WorkOrderWork(work_order_id=wo.id, title="ТО-1", norm_hours=10, actual_hours=12),
                        WorkOrderWork(work_order_id=wo.id, title="Диагностика", norm_hours=3)])
            from app.services.service_stock import _sync_deal_labour
            _sync_deal_labour(db, wo, None)
            db.commit()
        f = _forecast(c, deal_id)
        lab = f[f"other:{pos_id}:labour/1"]
        assert lab["amount"] == "30000.00" and f"ЗН-{RUN}" in lab["title"]      # (12 + 3) ч × 2 000
        # договор поставщика опции привязан — прогноз закупки замещён (одна строка графика — построчно)
        k = _contract(c, deal_id, "supplier", 1_464_000, [{"share_pct": 100, "event": "contract", "offset_days": 5, "offset_kind": "calendar"}])
        r = c.patch(f"/api/deals/{deal_id}/execution/rf-addons/{opt_id}", headers=H("cd@example.com"), json={"contract_id": k["id"]})
        if r.status_code == 409:   # привязка к договору — после принятия КП; проверяем механизм напрямую
            with SessionLocal() as db:
                db.get(LocalOption, opt_id).contract_id = k["id"]
                from app.services.finance.sources import sync_calculation
                sync_calculation(db, db.get(Deal, deal_id), None)
                db.commit()
        else:
            assert r.status_code == 200, r.text
        f = _forecast(c, deal_id)
        o = f[f"other:{pos_id}:local/{opt_id}"]
        assert o["is_active"] is False and k["number"] in o["excluded_reason"]
        assert f[f"other:{pos_id}:zip"]["is_active"] is True    # договора с заводом нет — ЗИП в прогнозе
        _contract(c, deal_id, "supplier", 500_000, [{"share_pct": 100, "event": "contract", "offset_days": 5, "offset_kind": "calendar"}], cp_id=fac_id, cp_kind="factory")
        f = _forecast(c, deal_id)
        assert f[f"other:{pos_id}:zip"]["is_active"] is False and f[f"other:{pos_id}:trip/1"]["is_active"] is True
