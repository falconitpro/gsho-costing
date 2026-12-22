"""D-269 (решение владельца 04.12):
1) модель каталога подтягивается только при совпадении завода, модели И наименования (назначения) машины —
   у одного завода под одной маркой и моделью бывают совсем разные машины;
   D-270: история цен завода и цен клиентам — тоже по модели и наименованию машины;
2) документы, загруженные в позиции сделки (инструкция, каталог запчастей, схемы), — только этой позиции и её машин
   с указанными заводскими номерами; на другие сделки и машины той же марки и модели не распространяются."""
from __future__ import annotations

import os
import tempfile
import uuid

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import TEST_LOGIN as GD, run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:800])
    return r.json() if r.content else None


def test_find_model_requires_same_name(client):
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import EquipmentModel, Factory
    from app.services.catalog_service import find_model, resolve_trademark
    t = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        f = db.scalars(select(Factory)).first()
        dump = EquipmentModel(factory_id=f.id, machine_type="Самосвал карьерный", model=f"X{t}", trademark="TM-DUMP")
        load = EquipmentModel(factory_id=f.id, machine_type="Погрузчик подземный", model=f"X{t}", trademark="TM-LOAD")   # та же модель — другая машина
        db.add_all([dump, load])
        db.commit()
        assert find_model(db, f.id, f"X{t}", "  самосвал   КАРЬЕРНЫЙ ").id == dump.id
        assert find_model(db, f.id, f"X{t}", "Погрузчик подземный").id == load.id
        assert find_model(db, f.id, f"X{t}", "Буровая установка") is None          # другое назначение — из каталога ничего
        assert find_model(db, f.id, f"X{t}", "") is None                           # наименование не указано — тоже ничего
        assert resolve_trademark(db, f.id, f"X{t}", machine_type="Погрузчик подземный") == "TM-LOAD"
        assert resolve_trademark(db, f.id, f"X{t}", machine_type="Буровая установка") != "TM-DUMP"


def test_position_documents_stay_with_position(client):
    from app.db import SessionLocal
    from app.models import ClientMachine, EquipmentModel, Position
    from sqlalchemy import select
    M = "manager@example.com"
    cl = _ok(client.get("/api/refs/clients", headers=H(M)))[0]["id"]
    fid = _ok(client.get("/api/refs/factories", headers=H(M)))[0]["id"]
    model = f"D269-{uuid.uuid4().hex[:5]}"
    ids = []
    for _ in range(2):   # две сделки с одной и той же маркой и моделью
        did = _ok(client.post("/api/deals", headers=H(M), json={"client_id": cl, "site": "D-269"}), 201)["id"]
        pos = _ok(client.post(f"/api/deals/{did}/positions", headers=H(M), json={"machine_type": "Самосвал карьерный", "qty": 2,
                                                                               "factory_id": fid, "model": model}), 201)
        ids.append((did, pos["id"]))
    (d1, pid1), (d2, pid2) = ids
    client_id = cl
    GD = M
    up = _ok(client.post(f"/api/deals/{d1}/positions/{pid1}/documents", headers=H(GD),
                         data={"kind": "parts_catalog", "serial_from": "K-100", "serial_to": "K-199"},
                         files={"file": ("parts.pdf", b"%PDF-1 parts", "application/pdf")}), 201)
    assert up["position_id"] == pid1 and up["model_id"] is None
    assert [d["id"] for d in _ok(client.get(f"/api/deals/{d1}/positions/{pid1}/documents", headers=H(GD)))["documents"]] == [up["id"]]
    assert up["id"] not in [d["id"] for d in _ok(client.get(f"/api/deals/{d2}/positions/{pid2}/documents", headers=H(GD)))["documents"]]
    with SessionLocal() as db:
        for em in db.scalars(select(EquipmentModel).where(EquipmentModel.model == db.get(Position, pid1).model)).all():
            assert up["id"] not in [d["id"] for d in _ok(client.get(f"/api/catalog/models/{em.id}/documents", headers=H(GD)))]   # не в каталоге
        ins = ClientMachine(client_id=client_id, deal_id=d1, position_id=pid1, serial="K-150")
        out = ClientMachine(client_id=client_id, deal_id=d1, position_id=pid1, unit_no=2, serial="K-250")
        other = ClientMachine(client_id=client_id, deal_id=d2, position_id=pid2, serial="K-150")   # тот же номер, другая сделка
        db.add_all([ins, out, other])
        db.commit()
        ids = ins.id, out.id, other.id
    got = [[d["name"] for d in _ok(client.get(f"/api/parts/fleet/machines/{i}/documents", headers=H(GD)))["model_documents"]] for i in ids]
    assert got == [["parts.pdf"], [], []]


def test_price_history_by_model_and_name_d270(client):
    from datetime import date
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import Factory, FactoryPriceHistory
    t = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        fid = db.scalars(select(Factory)).first().id
        db.add_all([FactoryPriceHistory(factory_id=fid, model=f"P{t}", machine_type="Самосвал карьерный", unit_price=100, currency="CNY", on=date(2026, 12, 1)),
                    FactoryPriceHistory(factory_id=fid, model=f"P{t}", machine_type="Погрузчик подземный", unit_price=999, currency="CNY", on=date(2026, 12, 2))])
        db.commit()
    url = f"/api/catalog/price-reference?factory_id={fid}&model=P{t}"
    r = _ok(client.get(url + "&machine_type=самосвал  карьерный", headers=H(GD)))
    assert [x["unit_price"] for x in r["factory_prices"]] == [100]                  # погрузчик с той же моделью не подмешивается
    assert _ok(client.get(url + "&machine_type=Буровая установка", headers=H(GD)))["factory_prices"] == []
    assert [x["unit_price"] for x in _ok(client.get(f"/api/refs/factories/{fid}/prices?model=P{t}&machine_type=Погрузчик подземный", headers=H(GD)))] == [999]
