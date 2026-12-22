"""Integration with the existing isolated CI database and seeded users."""
from datetime import datetime, timezone

from sqlalchemy import select

from tests.test_api_flow import GD, H, MGR, _ok, client  # noqa: F401
from app.core.workflow import DealStatus
from app.db import SessionLocal
from app.models import Deal, DealVersion, User
from app.models.finance import FinanceObligation
from app.core.auth import CurrentUser, get_current_user
from app.core.roles import Role
from app.main import app


def test_archived_contract_projection(client, monkeypatch):  # noqa: F811
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    did = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "CI"}), 201)["id"]
    url = "/api/deals/" + did
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == GD))
        monkeypatch.setenv("DEAL_PURGE_USER_ID", uid)
        deal = db.get(Deal, did)
        deal.status = DealStatus.CONTRACT
        deal.archived_at = datetime.now(timezone.utc)
        version = DealVersion(deal_id=did, version_no=1, reason="approval", calc_input={}, calc_result={})
        db.add(version)
        db.flush()
        db.add(FinanceObligation(source_type="calculation", source_id=version.id, source_line_key="test",
                                 deal_id=did, direction="in", nature="forecast", amount=10, currency="RUB"))
        db.commit()
    assert client.post(url+"/purge-preview", headers=H(MGR)).status_code == 403
    assert client.post(url+"/purge-preview", headers=H(GD)).status_code == 403
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(uid, GD, "CI", {Role.GD}, {},
                                                                     step_up_fresh=True, auth_method="password")
    try:
        preview = _ok(client.post(url+"/purge-preview"))
        assert not preview["blockers"], preview
        _ok(client.post(url+"/purge", json={"number": preview["number"], "token": preview["token"]}))
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    with SessionLocal() as db:
        assert db.get(Deal, did) is None
        assert db.scalar(select(FinanceObligation.id).where(FinanceObligation.deal_id == did)) is None


def test_purge_with_actual_password_session(client, monkeypatch):
    from fastapi.testclient import TestClient
    from app.core.auth import hash_password
    from uuid import uuid4
    email = f"purge-{uuid4().hex}@example.org"
    password = "Synthetic-test-only-467!"
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    did = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "CI auth"}), 201)["id"]
    with SessionLocal() as db:
        owner = User(external_id=email, email=email, display_name="Synthetic purge owner", roles=["gd"],
                     password_hash=hash_password(password), password_set_at=datetime.now(timezone.utc), password_must_change=False)
        db.add(owner)
        db.flush()
        monkeypatch.setenv("DEAL_PURGE_USER_ID", owner.id)
        db.commit()
    url = f"/api/deals/{did}"
    with TestClient(app) as c:
        assert c.post(url+"/purge-preview").status_code == 401
        _ok(c.post("/api/auth/password-login", json={"login": email, "password": password}))
        assert _ok(c.get(url))["can_purge"] is True
        preview = _ok(c.post(url+"/purge-preview"))
        assert not preview["blockers"], preview
        body = {"number": preview["number"], "token": preview["token"]}
        # If login itself counts as a fresh step-up, explicitly expire that marker.
        from app.models import AuthSession
        with SessionLocal() as db:
            for session in db.scalars(select(AuthSession).where(AuthSession.user_id == owner.id)):
                session.last_step_up_at = None
            db.commit()
        assert c.post(url+"/purge", json=body).status_code == 403
        _ok(c.post("/api/auth/step-up", json={"password": password}))
        result = _ok(c.post(url+"/purge", json=body))
        assert _ok(c.get(f"/api/deals/purge-status/{result['purge_id']}"))["complete"] is True
        assert c.get(url).status_code == 404
