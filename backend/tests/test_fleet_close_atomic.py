"""Закрытие и перенос в парк составляют одну транзакцию."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

from sqlalchemy import select

from tests.test_api_flow import client, _ok, H, MGR, CD  # noqa: F401
from app.api import parts_fleet
from app.core.workflow import DealStatus
from app.db import SessionLocal
from app.models import ClientMachine, Deal


def test_fleet_close_rollback_and_concurrent_sync(client, monkeypatch):
    customer = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    factory = _ok(client.get("/api/refs/factories", headers=H(MGR)))[0]
    did = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": customer["id"], "site": "Парк"}), 201)["id"]
    url = f"/api/deals/{did}"
    _ok(client.post(url + "/positions", headers=H(MGR), json={"factory_id": factory["id"], "model": "BH-3",
                    "machine_type": "ПДМ", "qty": 3, "unit_price": 1500000, "currency": "CNY"}), 201)
    with SessionLocal() as db:
        db.get(Deal, did).status = DealStatus.EXECUTION
        db.commit()
    sync = parts_fleet.sync_from_deals

    def fail_after_flush(*args):
        assert sync(*args) == 3
        raise RuntimeError("сбой во время синхронизации")

    rows = select(ClientMachine).where(ClientMachine.deal_id == did).order_by(ClientMachine.unit_no)
    with monkeypatch.context() as mp:
        mp.setattr(parts_fleet, "sync_from_deals", fail_after_flush)
        assert client.post(url + "/execution/close", headers=H(CD), json={"reason": "тест"}).status_code == 503
    with SessionLocal() as db:
        deal = db.get(Deal, did)
        assert deal.status == DealStatus.EXECUTION and deal.execution_closed_at is None
        assert db.scalars(rows).all() == []
        deal.execution_closed_at = date.today()
        db.commit()

    ready = Barrier(2)

    def transfer():
        with SessionLocal() as db:
            ready.wait(timeout=10)
            count = sync(db, did)
            db.commit()
            return count

    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(transfer) for _ in range(2)]
        assert sorted(job.result(timeout=30) for job in jobs) == [0, 3]
    with SessionLocal() as db:
        units = db.scalars(rows).all()
        assert [x.unit_no for x in units] == [1, 2, 3]
        assert all(x.commissioned_on is None for x in units)
        units[0].commissioned_on = date(2025, 1, 1)
        db.commit()
    assert _ok(client.post(url + "/execution/close", headers=H(CD), json={"reason": "тест"}))["status"] == "closed"
    with SessionLocal() as db:
        assert [x.commissioned_on for x in db.scalars(rows)] == [date(2025, 1, 1), None, None]
