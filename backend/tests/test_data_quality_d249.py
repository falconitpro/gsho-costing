"""D-249: «Качество данных» — проверки по участкам, видимость по ролям, сломанная проверка не роняет экран."""
from __future__ import annotations

import os
import tempfile
import uuid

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


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:600])
    return r.json()


def _check(d, key):
    return next(c for a in d["areas"] for c in a["checks"] if c["key"] == key)


def test_gd_sees_all_areas_and_counts(client):
    from app.db import SessionLocal
    from app.models import Factory, LegalEntity, MachineType, User
    with SessionLocal() as db:
        db.add_all([Factory(name=f"Без страны {T}", country=""), Factory(name=f"ООО Поставщик {T}", country="RU", inn=""),
                    LegalEntity(code=f"q{T}", name=f"Компания без счёта {T}", country="KZ", currency="KZT", is_active=True),
                    MachineType(name=f"Тип {T}", status="pending"),
                    User(email=f"noroles.{T}@example.com", external_id=f"noroles.{T}@example.com", display_name=f"Безролевой {T}", roles=[])])
        db.commit()
    d = _ok(client.get("/api/data-quality", headers=H(GD)))
    assert [a["key"] for a in d["areas"]] == ["finance", "legal", "refs", "team"]
    assert f"Без страны {T}" in _check(d, "factories_no_country")["sample"] or _check(d, "factories_no_country")["count"] > 5
    assert _check(d, "factories_ru_no_inn")["count"] >= 1
    assert _check(d, "fin_accounts")["count"] >= 1 and _check(d, "fin_accounts")["severity"] == "bad"
    assert _check(d, "machine_types_pending")["count"] >= 1
    assert _check(d, "users_no_roles")["count"] >= 1
    assert all(c["error"] is False for a in d["areas"] for c in a["checks"])
    assert d["issues"] >= 5 and d["checked"] == sum(len(a["checks"]) for a in d["areas"])


def test_roles_see_own_area_only(client):
    assert [a["key"] for a in _ok(client.get("/api/data-quality", headers=H("fd@example.com")))["areas"]] == ["finance", "legal"]
    assert client.get("/api/data-quality", headers=H("manager@example.com")).status_code == 403


def test_broken_check_does_not_break_screen(client, monkeypatch):
    from app.api import data_quality as dq
    def boom(db):
        raise RuntimeError("тест")
    checks = [list(c) for c in dq.CHECKS]
    checks[0][7] = boom
    monkeypatch.setattr(dq, "CHECKS", [tuple(c) for c in checks])
    d = _ok(client.get("/api/data-quality", headers=H(GD)))
    first = d["areas"][0]["checks"][0]
    assert first["error"] is True and first["count"] is None
    assert any(c["count"] is not None for a in d["areas"] for c in a["checks"])
    assert d["errors"] >= 1 and first["status"] == "error"
    from app.db import SessionLocal
    with SessionLocal() as db:
        q = dq.summary(db)
        assert q["errors"] >= 1 and q["checked"] < q["total"] and q["bad"] >= 1
