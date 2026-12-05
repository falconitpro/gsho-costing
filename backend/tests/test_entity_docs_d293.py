"""D-293: документы компаний группы — загрузка, новая редакция с историей, убрать (прежняя снова действует), права, сроки."""
from __future__ import annotations

import os
import tempfile
from datetime import timedelta

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import today as msk_today  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import EntityDocument, LegalEntity, NotificationLog  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
GD, LAW, ACC, MGR, FD = "evgeniy@dobrov.pro", "lawyer@example.com", "accountant@example.com", "manager@example.com", "fd@example.com"


@pytest.fixture(scope="module")
def c():
    seed()
    with TestClient(app) as cl:
        yield cl


def _entity():
    with SessionLocal() as db:
        e = db.query(LegalEntity).order_by(LegalEntity.code).first()
        if e is None:
            e = LegalEntity(code="ru", name="Берг-Хаус", country="RU", currency="RUB", sells_to_clients=True)
            db.add(e)
            db.commit()
        return e.id


def test_upload_replace_history_remove_and_rights(c):
    eid = _entity()
    f = {"file": ("ustav.pdf", b"%PDF-1.4 test", "application/pdf")}
    assert c.get(f"/api/entities/{eid}/documents", headers=H(MGR)).status_code == 403
    assert c.post(f"/api/entities/{eid}/documents", headers=H(ACC), files=f, data={"kind": "charter"}).status_code == 403   # бухгалтер видит, не загружает
    assert c.post(f"/api/entities/{eid}/documents", headers=H(LAW), files=f, data={"kind": "bad"}).status_code == 422
    d1 = c.post(f"/api/entities/{eid}/documents", headers=H(LAW), files=f, data={"kind": "charter", "number": "1", "issued_on": "2020-01-10"}).json()
    assert d1["status"] == "current" and d1["kind_title"].startswith("Устав")
    d2 = c.post(f"/api/entities/{eid}/documents", headers=H(LAW), files={"file": ("ustav2.pdf", b"%PDF-1.4 v2", "application/pdf")},
                data={"kind": "charter", "number": "2", "replaces_id": d1["id"]}).json()
    items = {x["id"]: x for x in c.get(f"/api/entities/{eid}/documents", headers=H(ACC)).json()["items"]}
    assert items[d1["id"]]["status"] == "replaced" and items[d2["id"]]["status"] == "current" and items[d2["id"]]["prev_id"] == d1["id"]
    assert c.get(d1["url"], headers=H(FD)).content == b"%PDF-1.4 test"               # прежняя редакция доступна
    assert c.post(f"/api/entities/{eid}/documents", headers=H(LAW), files=f, data={"kind": "charter", "replaces_id": d1["id"]}).status_code == 409
    assert c.delete(f"/api/entities/documents/{d2['id']}", headers=H(LAW)).json()["ok"]
    items = {x["id"]: x for x in c.get(f"/api/entities/{eid}/documents", headers=H(GD)).json()["items"]}
    assert items[d2["id"]]["status"] == "removed" and items[d1["id"]]["status"] == "current"   # ошибочная редакция убрана — прежняя действует


def test_expiry_watch_notifies_once(c):
    from app.api.entity_docs import expiry_watch
    eid = _entity()
    soon = (msk_today() + timedelta(days=10)).isoformat()
    d = c.post(f"/api/entities/{eid}/documents", headers=H(GD), files={"file": ("dealer.pdf", b"%PDF dealer", "application/pdf")},
               data={"kind": "dealer", "title": "Дилерский сертификат завода", "valid_until": soon}).json()
    assert d["expiry"] == "soon"
    with SessionLocal() as db:
        assert expiry_watch(db) >= 1
        db.commit()
        assert expiry_watch(db) == 0
        db.commit()
        assert db.query(NotificationLog).filter(NotificationLog.text.like("%Дилерский сертификат завода%")).count() >= 1
        db.get(EntityDocument, d["id"]).status = "removed"
        db.commit()
