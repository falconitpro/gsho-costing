"""D-259: регламент ТО по моточасам и календарю (что раньше), отметка ТО по комплекту, состав машины и замены узлов, аналитика парка."""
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
SRV = "service@example.com"


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:600])
    return r.json()


def _machine(client, model: str, **kw):
    cl = _ok(client.get("/api/refs/clients", headers=H(GD)))[0]
    return _ok(client.post("/api/parts/fleet/machines", headers=H(GD), json={"client_id": cl["id"], "other_manufacturer": "Komatsu", "other_model": model,
                                                                             "serial": f"S-{uuid.uuid4().hex[:5]}", **kw}), 201)


def test_maintenance_plan(client):
    today = date.today()
    m = _machine(client, f"HD-{T}", commissioned_on=(today - timedelta(days=200)).isoformat(), delivered_on=(today - timedelta(days=210)).isoformat())
    om = m["other_model_id"]
    kit = _ok(client.post("/api/parts/fleet/kits", headers=H(GD), json={"other_model_id": om, "name": "ТО-500", "interval_hours": 500, "interval_months": 6}), 201)
    assert kit["interval_months"] == 6
    # моточасы: 300 сейчас → по моточасам ещё не скоро, а по календарю (6 мес. с ввода) — уже просрочено
    _ok(client.post(f"/api/parts/fleet/machines/{m['id']}/hours", headers=H(GD), json={"on": (today - timedelta(days=100)).isoformat(), "hours": 150}), 201)
    _ok(client.post(f"/api/parts/fleet/machines/{m['id']}/hours", headers=H(GD), json={"on": today.isoformat(), "hours": 300}), 201)
    p = _ok(client.get(f"/api/fleet/machines/{m['id']}/passport", headers=H(GD)))
    plan = p["to_plan"][0]
    assert plan["name"] == "ТО-500" and plan["overdue"] and plan["basis"] == "календарь" and plan["next_hours"] == 500
    assert p["light"]["tone"] == "red" and any("ТО просрочено" in r for r in p["light"]["reasons"])
    # отметка ТО по комплекту: без моточасов — нельзя; с ними — следующее от неё
    assert client.post(f"/api/fleet/machines/{m['id']}/events", headers=H(SRV), data={"on": today.isoformat(), "kind": "maintenance", "kit_id": kit["id"]}).status_code == 422
    assert client.post(f"/api/fleet/machines/{m['id']}/events", headers=H(SRV), data={"on": today.isoformat(), "kind": "note", "kit_id": kit["id"], "hours": "300"}).status_code == 422
    _ok(client.post(f"/api/fleet/machines/{m['id']}/events", headers=H(SRV), data={"on": today.isoformat(), "kind": "maintenance", "kit_id": kit["id"], "hours": "300"}), 201)
    p = _ok(client.get(f"/api/fleet/machines/{m['id']}/passport", headers=H(GD)))
    plan = p["to_plan"][0]
    assert not plan["overdue"] and plan["next_hours"] == 800 and plan["last"]["hours"] == 300
    assert plan["by_date"] and plan["due_on"] <= plan["by_date"]
    assert any(e["title"] == "Выполнено ТО-500" for e in p["timeline"])


def test_components(client):
    today = date.today()
    m = _machine(client, f"PC-{T}")
    eng = _ok(client.post(f"/api/fleet/machines/{m['id']}/components", headers=H(SRV), json={"name": "Двигатель", "position": "силовая установка",
                                                                                              "part_number": "SAA6D", "serial": "E-111", "original": True}), 201)
    assert client.post(f"/api/fleet/machines/{m['id']}/components", headers=H(SRV), json={"name": " "}).status_code == 422
    # опечатка в номере — исправляется, пока узел стоит
    _ok(client.put(f"/api/fleet/components/{eng['id']}", headers=H(SRV), json={"serial": "E-112"}))
    # замена: без причины — нельзя; с причиной — старый снят, новый установлен, событие в ленте
    assert client.post(f"/api/fleet/components/{eng['id']}/replace", headers=H(SRV), json={"removed_on": today.isoformat(), "removal_reason": ""}).status_code == 422
    r = _ok(client.post(f"/api/fleet/components/{eng['id']}/replace", headers=H(SRV), json={"removed_on": today.isoformat(), "removed_hours": 4100,
                                                                                            "removal_reason": "разрушение вкладышей", "new": {"name": "", "serial": "E-900"}}))
    assert r["removed"]["removed_on"] and r["removed"]["replaced_by_id"] == r["installed"]["id"]
    assert r["installed"]["original"] is False and r["installed"]["name"] == "Двигатель" and r["installed"]["installed_hours"] == 4100
    assert r["installed"]["part_number"] == "SAA6D"                       # артикул наследуется от снятого
    assert client.put(f"/api/fleet/components/{eng['id']}", headers=H(SRV), json={"serial": "X"}).status_code == 409
    assert client.post(f"/api/fleet/components/{eng['id']}/replace", headers=H(SRV), json={"removed_on": today.isoformat(), "removal_reason": "x"}).status_code == 409
    p = _ok(client.get(f"/api/fleet/machines/{m['id']}/passport", headers=H(GD)))
    assert len(p["components"]) == 2 and any(e["title"] == "Замена: Двигатель № E-112 → № E-900" for e in p["timeline"])
    assert client.post(f"/api/fleet/machines/{m['id']}/components", headers=H("lawyer@example.com"), json={"name": "x"}).status_code == 403


def test_analytics(client):
    m = _machine(client, f"AN-{T}")
    for comp in ("Гидронасос", "гидронасос"):
        _ok(client.post(f"/api/fleet/machines/{m['id']}/cases", headers=H(GD), json={"component": comp, "symptom": "шум"}), 201)
    a = _ok(client.get("/api/fleet/analytics", headers=H(GD)))
    model = f"Komatsu AN-{T}"
    assert any(d["model"] == model and d["component"] == "гидронасос" and d["cases"] == 2 for d in a["defects"])
    assert any(r["machine_id"] == m["id"] and r["cases"] == 2 for r in a["repeat_machines"])
    assert a["cases"]["open"] >= 2 and "overdue" in a["maintenance"] and a["fleet"]["machines"] >= 1
    assert client.get("/api/fleet/analytics", headers=H("lawyer@example.com")).status_code == 403
