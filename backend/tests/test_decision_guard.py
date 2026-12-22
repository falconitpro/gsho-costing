"""D-303. Решение фиксирует профильный процесс, даже если доступна кнопка на другом экране."""
from datetime import date

from tests.test_api_flow import client, _ok, H, MGR, CD, LOG
from app.db import SessionLocal
from app.models import Task


def test_manual_completion_policy(client):
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "BL01"}), 201)
    manager = _ok(client.get("/api/auth/me", headers=H(MGR)))["id"]
    logistician = _ok(client.get("/api/auth/me", headers=H(LOG)))["id"]
    decisions = ["visa", "pricing", "negotiation_review", "catalog_approve", "visa:fd"]
    with SessionLocal() as db:
        tasks = {kind: Task(deal_id=deal["id"], role="manager", title=kind, block=kind, due=date.today(),
                            assignee_id=logistician if kind == "revoked" else manager)
                 for kind in decisions + ["waiting", "revoked"]}
        db.add_all(tasks.values())
        db.commit()
    rows = {r["id"]: r for r in _ok(client.get("/api/tasks/my", headers=H(MGR)))}
    def complete(kind, who):
        return client.post(f"/api/tasks/{tasks[kind].id}/done", headers=H(who), json={}).status_code
    for kind in decisions:
        assert complete(kind, MGR) == 409
        assert complete(kind, CD) == 409
        assert not rows[tasks[kind].id]["can_close"]
    assert tasks["revoked"].id not in {r["id"] for r in _ok(client.get("/api/tasks/my", headers=H(LOG)))}
    assert complete("revoked", LOG) == 404
    assert complete("waiting", MGR) == 200
    assert complete("waiting", MGR) == 404
    with SessionLocal() as db:
        assert all(db.get(Task, tasks[k].id).done_at is None for k in decisions + ["revoked"])


def test_cache_follows_permissions(monkeypatch):
    from app.api import workplace as wp
    from app.core.auth import CurrentUser
    from app.core.roles import Role
    u = CurrentUser("test-scope", "", "", {Role.MANAGER}, {}, deal_grants={"deal": "full"})
    monkeypatch.setattr(wp, "CACHE_TTL", 60)
    monkeypatch.setattr(wp, "_cache", {})
    def read():
        return wp._cached("workplace", u, False, lambda: {"visible": bool(u.deal_grants)})
    assert read()["visible"] and read()["cached"]
    u.deal_grants.clear()
    assert not read()["visible"]
    u.acting_for.add("colleague")
    assert not read()["cached"]
    u.perms["finance_analytics"] = 0
    assert not read()["cached"]


def test_scoped_cache_invalidation_during_build(monkeypatch):
    from app.api import workplace as wp
    from app.core.auth import CurrentUser
    from app.core.roles import Role
    u = CurrentUser("test-scope", "", "", {Role.MANAGER}, {})
    monkeypatch.setattr(wp, "CACHE_TTL", 60)
    monkeypatch.setattr(wp, "_cache", {})
    def build():
        wp.drop_cache(u.id)
        return {"old": True}
    wp._cached("workplace", u, False, build)
    assert wp._cached("workplace", u, False, lambda: {"old": False})["old"] is False
