"""Компании группы: продавец по умолчанию (ЗГД) и продавец в сделке (ФД, ЗГД, КД); второе юрлицо в РФ."""
from __future__ import annotations

import os
import tempfile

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
MGR, CD, GD = "manager@example.com", "cd@example.com", "evgeniy@dobrov.pro"


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text)
    return r.json()


def test_second_ru_seller():
    seed()
    with TestClient(app) as c:
        own = _ok(c.get("/api/legal/own", headers=H(GD)))
        assert own["can_set_default"] and "stats" in own["items"][0]
        ru2 = next((e for e in own["items"] if e["code"] == "ru2t"), None)
        if ru2 is None:
            ru2 = _ok(c.post("/api/parts/entities", headers=H(CD), json={"code": "ru2t", "name": "ООО «Тест-Продавец 2»", "country": "RU", "currency": "RUB",
                                                                       "sells_to_clients": True}), 201)
        client_id = _ok(c.get("/api/refs/clients", headers=H(MGR)))[0]["id"]
        d = _ok(c.post("/api/deals", headers=H(MGR), json={"client_id": client_id}), 201)
        first = _ok(c.get(f"/api/deals/{d['id']}", headers=H(MGR)))["seller"]
        assert first["id"] and first["id"] != ru2["id"] and not first["can_change"]
        url = f"/api/deals/{d['id']}/seller"
        assert c.patch(url, headers=H(MGR), json={"entity_id": ru2["id"]}).status_code == 403
        r = _ok(c.patch(url, headers=H(CD), json={"entity_id": ru2["id"]}))
        assert r["seller"]["id"] == ru2["id"]
        assert _ok(c.get(f"/api/deals/{d['id']}", headers=H(CD)))["seller"]["can_change"]
        # продавец по умолчанию — только ЗГД; заведённые сделки не меняются
        url2 = f"/api/legal/own/{ru2['id']}/default-seller"
        assert c.post(url2, headers=H(CD)).status_code == 403
        _ok(c.post(url2, headers=H(GD)))
        d2 = _ok(c.post("/api/deals", headers=H(MGR), json={"client_id": client_id}), 201)
        assert _ok(c.get(f"/api/deals/{d2['id']}", headers=H(MGR)))["seller"]["id"] == ru2["id"]
        # с продавца по умолчанию нельзя снять отметку «продаёт клиентам»
        bad = c.put(f"/api/parts/entities/{ru2['id']}", headers=H(CD), json={"code": "ru2t", "name": ru2["name"], "country": "RU", "currency": "RUB", "sells_to_clients": False})
        assert bad.status_code == 409
        # вернуть основную компанию по умолчанию
        _ok(c.post(f"/api/legal/own/{first['id']}/default-seller", headers=H(GD)))
        own = _ok(c.get("/api/legal/own", headers=H(GD)))
        assert [e["id"] for e in own["items"] if e["is_default_seller"]] == [first["id"]]
        _ok(c.put(f"/api/parts/entities/{ru2['id']}", headers=H(CD), json={"code": "ru2t", "name": ru2["name"], "country": "RU", "currency": "RUB", "sells_to_clients": False}))
