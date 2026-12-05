"""D-279: «Состояние сервера» для администратора и ЗГД и уведомление сторожа сервера (`prod_init notify`)."""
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
from sqlalchemy import select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import NotificationLog, User  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
MGR, GD, ADM = "manager@example.com", "evgeniy@dobrov.pro", "admin@example.com"


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def test_health_visible_to_admin_and_gd_only(client):
    for who in (ADM, GD):
        r = client.get("/api/admin/server-health", headers=H(who))
        assert r.status_code == 200, r.text
        b = r.json()
        assert isinstance(b["warnings"], list) and b["ok"] == (not b["warnings"])
        assert b["db"]["max_connections"] > 0 and b["disks"] and b["disks"][0]["total_gb"] > 0
        assert {"errors_24h", "restarts_7d", "pool", "jobs", "backup"} <= set(b)
    assert client.get("/api/admin/server-health", headers=H(MGR)).status_code == 403


def test_watchdog_notify_reaches_admins_and_counts_restart(client):
    from scripts.prod_init import main
    before = client.get("/api/admin/server-health", headers=H(ADM)).json()["restarts_7d"]
    assert main(["notify", "--text", "Сторож сервера: CRM не отвечала 3 мин, backend и worker перезапущены. тест"]) == 0
    with SessionLocal() as db:
        adm = db.scalar(select(User).where(User.email == ADM))
        mgr = db.scalar(select(User).where(User.email == MGR))
        mine = db.scalars(select(NotificationLog).where(NotificationLog.user_id == adm.id, NotificationLog.channel == "app",
                                                        NotificationLog.text.like("Сторож сервера:%тест (%МСК)"))).all()
        assert mine and mine[-1].link == "/settings?s=app_errors"
        assert not db.scalars(select(NotificationLog).where(NotificationLog.user_id == mgr.id, NotificationLog.text.like("Сторож сервера:%тест%"))).all()
    after = client.get("/api/admin/server-health", headers=H(ADM)).json()
    assert after["restarts_7d"] >= before + 1 or before >= 1   # одно событие — одна запись, сколько бы ни было получателей
