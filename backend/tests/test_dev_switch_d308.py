"""D-308: стенд открыт в интернет — «Войти как» (X-Dev-User) снаружи только из уже открытой сессии администратора.

Через Caddy (есть X-Forwarded-For) заголовок без входа игнорируется; из сессии администратора или из сессии, открытой
переключателем, — работает. Напрямую к backend (локально, CI, тесты) — как раньше.
"""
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

from app.core.auth import SESSION_COOKIE  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.services import auth_session as sess  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

XFF = {"X-Forwarded-For": "203.0.113.7"}
ADMIN, MGR = "admin@example.com", "manager@example.com"


def _password_cookie(email: str) -> str:
    """Сессия, как после входа по паролю (method=password)."""
    s = get_settings()
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == email))
        row = sess.create(db, u, s, method="password")
        db.commit()
        return sess.token(row, u, s)


def test_outside_without_session_header_ignored():
    seed()
    with TestClient(app) as c:
        r = c.get("/api/auth/me", headers={**XFF, "X-Dev-User": ADMIN})
        assert r.status_code == 401
        r = c.get("/api/auth/dev-users", headers={**XFF, "X-Dev-User": ADMIN})
        assert r.status_code == 401


def test_outside_non_admin_password_session_cannot_switch():
    seed()
    with TestClient(app) as c:
        c.cookies.set(SESSION_COOKIE, _password_cookie(MGR))
        me = c.get("/api/auth/me", headers={**XFF, "X-Dev-User": ADMIN}).json()
        assert me["email"] == MGR   # остался собой, админом не стал


def test_outside_admin_session_can_switch_and_back():
    seed()
    with TestClient(app) as c:
        c.cookies.set(SESSION_COOKIE, _password_cookie(ADMIN))
        assert c.get("/api/auth/me", headers=XFF).json()["email"] == ADMIN
        assert c.get("/api/auth/me", headers={**XFF, "X-Dev-User": MGR}).json()["email"] == MGR
        # сессия переключателя (method=dev) позволяет переключиться обратно
        assert c.get("/api/auth/me", headers=XFF).json()["email"] == MGR
        assert c.get("/api/auth/me", headers={**XFF, "X-Dev-User": ADMIN}).json()["email"] == ADMIN


def test_direct_backend_unchanged():
    seed()
    with TestClient(app) as c:
        assert c.get("/api/auth/me", headers={"X-Dev-User": ADMIN}).json()["email"] == ADMIN
