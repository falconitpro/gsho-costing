"""Таблица «Сделки»: срок приёма КП клиентом (дата, время, площадка, № закупки), дни на этапе, «ждём», ответы заводов."""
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
MGR, CD, LOG = "manager@example.com", "cd@example.com", "logist@example.com"


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text)
    return r.json()


def test_kp_deadline_and_list_fields():
    seed()
    with TestClient(app) as c:
        client_id = _ok(c.get("/api/refs/clients", headers=H(MGR)))[0]["id"]
        d = _ok(c.post("/api/deals", headers=H(MGR), json={"client_id": client_id, "kp_due": "2027-01-20", "kp_due_time": "10:00",
                                                           "tender_platform": "ЭТП ГПБ", "tender_number": "32614000001"}), 201)
        assert d["kp_due_time"] == "10:00" and d["tender_platform"] == "ЭТП ГПБ"
        url = f"/api/deals/{d['id']}/kp-deadline"
        assert c.patch(url, headers=H(LOG), json={"kp_due": "2027-01-25"}).status_code in (403, 404)
        assert c.patch(url, headers=H(MGR), json={"kp_due": "2027-01-25", "kp_due_time": "25:00"}).status_code == 422
        assert c.patch(url, headers=H(MGR), json={"kp_due_time": "12:00"}).status_code == 422   # время без даты
        r = _ok(c.patch(url, headers=H(MGR), json={"kp_due": "2027-01-25", "kp_due_time": "12:00", "tender_platform": "B2B-Center", "tender_number": "№ 77"}))
        assert r["kp_due"] == "2027-01-25" and r["kp_due_time"] == "12:00" and r["tender_number"] == "№ 77"
        _ok(c.patch(url, headers=H(CD), json={"kp_due": "2027-01-26", "kp_due_time": "", "tender_platform": "", "tender_number": ""}))
        row = next(x for x in _ok(c.get("/api/deals", headers=H(MGR))) if x["id"] == d["id"])
        assert row["kp_due"] == "2027-01-26" and row["kp_due_time"] == ""
        assert row["stage_days"] == 0 and row["stage_since"]
        assert isinstance(row["waiting"], list) and row["waiting_more"] >= 0
        assert "factories" not in row and "payments" not in row
        hist = _ok(c.get(f"/api/deals/{d['id']}/audit", headers=H(CD))) if c.get(f"/api/deals/{d['id']}/audit", headers=H(CD)).status_code == 200 else None
        if hist is not None:
            assert any((h.get("action") == "kp_deadline") for h in (hist if isinstance(hist, list) else hist.get("rows", [])))
