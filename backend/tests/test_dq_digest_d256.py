"""D-256: «Качество данных» на рабочем месте ЗГД и в его утренней сводке."""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import datetime

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import TEST_LOGIN as GD, run as seed  # noqa: E402

H = lambda e: {"X-Dev-User": e}  # noqa: E731
T = uuid.uuid4().hex[:6]


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def test_workplace_and_digest(client, monkeypatch):
    from app import adapters
    from app.core.clock import MSK
    from app.db import SessionLocal
    from app.models import Factory, User
    from app.services import notify_digest
    with SessionLocal() as db:
        db.add(Factory(name=f"Без страны {T}", country=""))
        db.commit()
    tails = {t["key"]: t for t in client.get("/api/workplace", headers=H(GD)).json()["tails"]}
    assert tails["data_quality"]["value"] >= 1 and tails["data_quality"]["url"] == "/data-quality"
    assert "мешают работе" in tails["data_quality"]["title"]
    ex = {t["key"] for t in client.get("/api/workplace/executive", headers=H(GD)).json()["tails"]}
    assert "data_quality" in ex
    # утренняя сводка: у ЗГД — раздел «Качество данных» даже без уведомлений; у ФД — нет
    client.post("/api/notifications/read", headers=H(GD), json={})
    mailed = []
    monkeypatch.setattr(adapters, "mail", lambda *a, **k: type("M", (), {"send": lambda self, m: mailed.append(m)})())
    with SessionLocal() as db:
        for u in db.scalars(select(User).where(User.email.in_((GD, "fd@example.com")))).all():
            n = dict(((u.prefs or {}).get("notify") or {}))
            n.pop("digest_sent", None)
            n["digest"] = True
            u.prefs = {**(u.prefs or {}), "notify": n}
        db.commit()
        notify_digest.send_all(db, datetime(2030, 1, 10, 9, 20, tzinfo=MSK))
        db.commit()
    gd = [m for m in mailed if GD in m.to]
    assert len(gd) == 1 and "качество данных" in gd[0].subject and "Заводы без страны" in gd[0].body_html
    assert all("Качество данных" not in m.body_html for m in mailed if "fd@example.com" in m.to)
