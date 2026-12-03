"""D-252: очереди «закрыть хвосты» на рабочем месте — юрист, ФД, логист (у ЗГД — как в D-149)."""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import date, timedelta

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
T = uuid.uuid4().hex[:6]


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def _tails(client, email):
    r = client.get("/api/workplace", headers=H(email))
    assert r.status_code == 200, r.text[:400]
    return {t["key"]: t for t in (r.json().get("tails") or [])}


def test_keys_by_role(client):
    assert set(_tails(client, GD)) == {"data_quality", "stages", "no_scan", "reconciliation"}
    assert set(_tails(client, "lawyer@example.com")) == {"no_scan", "contracts_review", "poa_no_scan", "claims_overdue"}
    assert {"reconciliation", "fin_overdue", "fin_no_date", "fin_stale"} <= set(_tails(client, "fd@example.com"))
    assert set(_tails(client, "logist@example.com")) == {"logistics_late", "stages_logistician"}
    r = client.get("/api/workplace", headers=H("manager@example.com")).json()
    assert r.get("tails") is None


def test_logistics_late_counts(client):
    from app.db import SessionLocal
    from app.models import Task
    before = _tails(client, "logist@example.com")["logistics_late"]["value"]
    cl = client.get("/api/refs/clients", headers=H("manager@example.com")).json()[0]
    did = client.post("/api/deals", headers=H("manager@example.com"), json={"client_id": cl["id"], "site": f"T-{T}"}).json()["id"]
    with SessionLocal() as db:
        t = Task(deal_id=did, role="logistician", title=f"Расчёт {T}", block="logistics", due=date.today() - timedelta(days=3))
        db.add(t)
        db.commit()
        tid = t.id
    assert _tails(client, "logist@example.com")["logistics_late"]["value"] == before + 1
    with SessionLocal() as db:
        db.get(Task, tid).done_at = db.get(Task, tid).created_at
        db.commit()
