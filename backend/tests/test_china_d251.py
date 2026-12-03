"""D-251: экран «Китай» — сделки, заводы, сроки, договоры и деньги китайского направления; доступ по ролям."""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import TEST_LOGIN as GD, run as seed  # noqa: E402

H = lambda e: {"X-Dev-User": e}  # noqa: E731
MGR = "manager@example.com"
T = uuid.uuid4().hex[:6]


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:600])
    return r.json()


def test_china_overview(client):
    from app.core.workflow import DealStatus
    from app.db import SessionLocal
    from app.models import Deal, ExecutionStage, Factory, FactoryOffer, Position
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    d_cn = client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": f"CN-{T}"}).json()["id"]
    d_de = client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": f"DE-{T}"}).json()["id"]
    today = (datetime.now(timezone.utc) + timedelta(hours=3)).date()
    with SessionLocal() as db:
        fcn = Factory(name=f"Shandong {T}", country="CN", default_currency="CNY")
        fde = Factory(name=f"Bauer {T}", country="DE", default_currency="EUR")
        db.add_all([fcn, fde])
        db.flush()
        db.add(Position(deal_id=d_cn, factory_id=fcn.id, model="CN-1", machine_type="Самосвал", qty=1, unit_price=100, currency="CNY"))
        db.add(Position(deal_id=d_de, factory_id=fde.id, model="DE-1", machine_type="Самосвал", qty=1, unit_price=100, currency="EUR"))
        db.add(FactoryOffer(deal_id=d_cn, factory_id=fcn.id, model="CN-1", currency="CNY", status="requested",
                            request_sent_at=datetime.now(timezone.utc) - timedelta(days=4)))
        db.get(Deal, d_cn).status = DealStatus.EXECUTION
        db.add(ExecutionStage(deal_id=d_cn, code="production", title=f"Производство {T}", sort=1, planned_on=today - timedelta(days=2)))
        db.commit()
    d = _ok(client.get("/api/china/overview", headers=H(GD)))
    nums = [x["id"] for p in d["phases"] for x in p["deals"]]
    assert d_cn in nums and d_de not in nums
    assert d_cn in [x["id"] for x in next(p for p in d["phases"] if p["key"] == "execution")["deals"]]
    w = [x for x in d["factories_waiting"] if x["deal_id"] == d_cn]
    assert w and w[0]["factory"] == f"Shandong {T}" and w[0]["days"] >= 3
    st = [x for x in d["stages"] if x["deal_id"] == d_cn]
    assert st and st[0]["overdue"] == 2 and d["stages_overdue"] >= 1
    assert d["money"] is not None and "items" in d["money"]


def test_china_access(client):
    assert client.get("/api/china/overview", headers=H(MGR)).status_code == 403
    who = f"cn.{T}@example.com"
    _ok(client.post("/api/admin/users", headers=H(GD), json={"email": who, "display_name": f"Швецова {T}", "roles": ["intl_cn"]}), 201)
    d = _ok(client.get("/api/china/overview", headers=H(who)))
    assert d["deals_total"] >= 1
