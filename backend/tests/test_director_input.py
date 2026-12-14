import pytest
from sqlalchemy import select

from tests.test_api_flow import CD, GD, MGR, FD, H, client, _ok  # noqa: F401
from tests.test_logistics_workspace import _deal
from app.db import SessionLocal
from app.models import Deal, Task, LocalOption
from app.core.workflow import DealStatus
from app.services.deal_calc import _local_options


@pytest.mark.parametrize("actor", [CD, GD])
def test_director_input(client, actor):
    did, pos, _ = _deal(client)
    h = H(actor)
    base = f"/api/deals/{did}"
    pid = pos["id"]
    manager = _ok(client.get(base, headers=h))["manager_id"]
    _ok(client.patch(base, headers=h, json={"site": "Полигон"}))
    _ok(client.patch(f"{base}/positions/{pid}", headers=h, json={"model": "Демо-2"}))
    _ok(client.post(base + "/logistics/batches", headers=h, json={"name": "Тест", "position_ids": [pid]}), 201)
    ws = _ok(client.get(base + "/logistics/workspace", headers=h))
    assert ws["can_edit"] and ws["can_send"] == (actor == GD)
    opts = f"{base}/positions/{pid}/local-options"
    opt = _ok(client.post(opts, headers=h, json={"name": "ГСТ", "cost": 650000, "vat_rate": 22,
              "param_name_ru": "Система", "param_value_ru": "ГСТ"}), 201)
    oid = opt["id"]
    url = f"{opts}/{oid}"
    approved = _ok(client.patch(url, headers=h, json={"approve": True}))
    mount = url + "/installation"
    body = {"install_days": 2, "install_cost_rub": 12000, "installer": "contractor", "install_stage": "before_handover"}
    for other in (MGR, FD):
        assert client.put(mount, headers=H(other), json=body).status_code == 403
    for extra in ({"install_days": -1}, {"cost": 0}, {"install_cost_rub": -1}):
        assert client.put(mount, headers=h, json={**body, **extra}).status_code == 422
    with SessionLocal() as db:
        db.get(Deal, did).status = DealStatus.SERVICE_CALC
        db.get(LocalOption, oid).per_unit = False
        db.commit()
    saved = _ok(client.put(mount, headers=h, json=body))
    assert saved["status"] == "approved" and saved["cost"] == 650000 and not saved["installed_at"]
    assert saved["cost_approved_by"] == approved["cost_approved_by"]
    assert not saved["per_unit"] and saved["install_days"] == 2
    with SessionLocal() as db:
        assert db.scalar(select(Task).where(Task.block == f"local_option_install_est:{oid}")).done_at
        row = db.get(LocalOption, oid)
        assert _local_options([row], 2)[0].install_cost_rub == 12000
        assert db.get(Deal, did).manager_id == manager
        db.get(Deal, did).status = DealStatus.DRAFT
        db.commit()
    _ok(client.patch(base, headers=h, json={"service_flag": True, "target_hours": 1000}))
    calc = base + f"/service/positions/{pid}/calc"
    params = {"regulations": [{"name": "ТО", "interval_hours": 250, "operations": []}], "commissioning_rub": 300}
    _ok(client.post(calc, headers=h, json=params))
    assert client.post(base + "/service/complete", headers=h).status_code == 409
    assert client.post(base + "/logistics/complete", headers=h).status_code == 409
    with SessionLocal() as db:
        deal = db.get(Deal, did)
        assert deal.positions[0].service_calc["input"]["commissioning_rub"] == 300
        deal.status = DealStatus.CLOSED
        db.commit()
    try:
        assert client.put(mount, headers=h, json=body).status_code == 409
        assert client.post(calc, headers=h, json=params).status_code == 409
        assert client.post(base + "/logistics/batches", headers=h, json={}).status_code == 409
    finally:
        with SessionLocal() as db:
            db.get(Deal, did).status = DealStatus.DRAFT
            db.commit()


def test_service_scope_reopens_only_service(client):
    did, pos, _ = _deal(client)
    base = f"/api/deals/{did}"
    with SessionLocal() as db:
        deal = db.get(Deal, did)
        deal.logistics_done = True
        deal.status = DealStatus.CALC_READY
        db.commit()
    result = _ok(client.patch(base, headers=H(CD), json={"service_flag": True, "target_hours": 2000}))
    assert result["status"] == "service_calc" and result["logistics_done"]
    calc = base + f"/service/positions/{pos['id']}/calc"
    _ok(client.post(calc, headers=H(GD), json={"regulations": [{"name": "ТО", "interval_hours": 250, "operations": []}]}))
    _ok(client.patch(base, headers=H(CD), json={"target_hours": 3000}))
    assert client.post(base + "/service/complete", headers=H(CD)).status_code == 422
    result = _ok(client.patch(base, headers=H(GD), json={"service_flag": False}))
    assert result["status"] == "calc_ready"
