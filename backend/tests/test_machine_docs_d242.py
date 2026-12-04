"""D-242: каталог запчастей (и другие документы) — у конкретной машины по заводскому номеру;
документ модели с диапазоном заводских номеров виден только подходящим машинам."""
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
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
MGR, CD, LOG, OBS = "manager@example.com", "cd@example.com", "logist@example.com", "observer@example.com"


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:800])
    return r.json() if r.content else None


def test_machine_parts_catalog(client):
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import EquipmentModel, Factory
    t = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        f = db.scalars(select(Factory)).first()
        em = EquipmentModel(factory_id=f.id, machine_type="Самосвал", model=f"D242-{t}", status="active")
        db.add(em)
        db.commit()
        mid_model = em.id
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    mk = lambda serial: _ok(client.post("/api/parts/fleet/machines", headers=H(MGR),  # noqa: E731
                                        json={"client_id": cl["id"], "equipment_model_id": mid_model, "serial": serial}), 201)
    a, b, nos = mk("SN-1500"), mk("SN-2500"), mk("")

    # документ модели: общий и каталог для номеров SN-2000…SN-2999
    _ok(client.post(f"/api/catalog/models/{mid_model}/documents", headers=H(CD), data={"kind": "manual"},
                    files={"file": ("manual.pdf", b"%PDF-1 manual", "application/pdf")}), 201)
    rng = _ok(client.post(f"/api/catalog/models/{mid_model}/documents", headers=H(CD),
                          data={"kind": "parts_catalog", "serial_from": "SN-2000", "serial_to": "SN-2999"},
                          files={"file": ("parts-2000.pdf", b"%PDF-1 parts", "application/pdf")}), 201)
    assert rng["serial_from"] == "SN-2000" and rng["serial_to"] == "SN-2999"

    da = _ok(client.get(f"/api/parts/fleet/machines/{a['id']}/documents", headers=H(MGR)))
    assert [d["kind"] for d in da["model_documents"]] == ["manual"] and not da["has_parts_catalog"]
    db_ = _ok(client.get(f"/api/parts/fleet/machines/{b['id']}/documents", headers=H(MGR)))
    assert sorted(d["kind"] for d in db_["model_documents"]) == ["manual", "parts_catalog"] and db_["has_parts_catalog"]
    dn = _ok(client.get(f"/api/parts/fleet/machines/{nos['id']}/documents", headers=H(MGR)))
    pc = next(d for d in dn["model_documents"] if d["kind"] == "parts_catalog")
    assert pc["check_serial"] is True                                   # номер машины не указан — «проверьте номер»

    # каталог конкретной машины
    assert client.post(f"/api/parts/fleet/machines/{a['id']}/own-documents", headers=H("fd@example.com"), data={"kind": "parts_catalog"},
                       files={"file": ("x.pdf", b"%PDF", "application/pdf")}).status_code == 403
    assert client.post(f"/api/parts/fleet/machines/{a['id']}/own-documents", headers=H(MGR), data={"kind": "zzz"},
                       files={"file": ("x.pdf", b"%PDF", "application/pdf")}).status_code == 422
    up = _ok(client.post(f"/api/parts/fleet/machines/{a['id']}/own-documents", headers=H(MGR),
                         data={"kind": "parts_catalog", "language": "zh", "version": "2024-03"},
                         files={"file": ("SN-1500 parts book.pdf", b"%PDF-1 sn1500", "application/pdf")}), 201)
    da = _ok(client.get(f"/api/parts/fleet/machines/{a['id']}/documents", headers=H(MGR)))
    own = da["machine_documents"]
    assert len(own) == 1 and own[0]["serial"] == "SN-1500" and own[0]["kind_title"] == "Каталог запасных частей" and da["has_parts_catalog"]
    r = client.get(own[0]["url"], headers=H(MGR))
    assert r.status_code == 200 and r.content == b"%PDF-1 sn1500"
    # у другой машины этого документа нет и по чужому адресу он не открывается
    assert not _ok(client.get(f"/api/parts/fleet/machines/{b['id']}/documents", headers=H(MGR)))["machine_documents"]
    assert client.get(f"/api/parts/fleet/machines/{b['id']}/own-documents/{up['id']}", headers=H(MGR)).status_code == 404
    # убрать — только с правом правки парка
    assert client.delete(f"/api/parts/fleet/machines/{a['id']}/own-documents/{up['id']}", headers=H("fd@example.com")).status_code == 403   # ФД — только просмотр парка
    _ok(client.delete(f"/api/parts/fleet/machines/{a['id']}/own-documents/{up['id']}", headers=H(MGR)))
    assert not _ok(client.get(f"/api/parts/fleet/machines/{a['id']}/documents", headers=H(MGR)))["machine_documents"]
