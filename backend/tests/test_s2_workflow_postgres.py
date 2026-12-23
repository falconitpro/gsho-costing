"""S2 regressions on the disposable PostgreSQL database."""
from datetime import datetime, timezone

from tests.test_api_flow import CD, GD, MGR, H, _ok, client, kp_rcpt  # noqa: F401
from tests.test_negotiation import _approved
from app.core.workflow import DealStatus
from app.db import SessionLocal
from app.models import Deal, Task


def test_outcome_group_keeps_archived_deleted_and_reopens_unapproved_draft(client):
    did, vid, _ = _approved(client)
    with SessionLocal() as db:
        cid = db.get(Deal, did).client_id
    children = [_ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cid, "site": "Synthetic S2 related"}), 201)["id"] for _ in range(3)]
    with SessionLocal() as db:
        group = "synthetic-s2-" + did[:12]
        for key in [did, *children]:
            db.get(Deal, key).request_group_id = group
        db.get(Deal, children[1]).archived_at = datetime.now(timezone.utc)
        db.get(Deal, children[2]).deleted_at = datetime.now(timezone.utc)
        db.commit()
    u = f"/api/deals/{did}/outcome"
    assert client.post(u, headers=H(CD), json={"outcome": "won", "reason": "Synthetic", "won_variant_id": "foreign"}).status_code == 422
    result = _ok(client.post(u, headers=H(CD), json={"outcome": "won", "reason": "Synthetic", "won_variant_id": vid}))
    with SessionLocal() as db:
        first = db.get(Deal, children[0])
        assert first.status == DealStatus.LOST and first.outcome_at and result["closed_related"] == [first.number]
        assert db.get(Deal, children[1]).status == DealStatus.DRAFT
        assert db.get(Deal, children[2]).status == DealStatus.DRAFT
    u = f"/api/deals/{children[0]}/reopen"
    assert _ok(client.post(u, headers=H(GD), json={"reason": "Synthetic"}))["status"] == "draft"
    with SessionLocal() as db:
        assert db.query(Task).filter(Task.deal_id == children[0], Task.block == "manager", Task.done_at.is_(None)).count() == 1
    assert client.post(f"/api/deals/{children[1]}/send-to-calc", headers=H(GD), json={"force": True}).status_code == 409


def test_reopen_sent_offer_restores_followup_and_not_fake_dispatch(client):
    did, _, _ = _approved(client)
    base = f"/api/deals/{did}"
    _ok(client.post(base + "/kp-sent", headers=H(MGR), json={"recipients": [kp_rcpt(client, did)]}))
    _ok(client.post(base + "/outcome", headers=H(MGR), json={"outcome": "lost", "reason": "Synthetic"}))
    assert _ok(client.post(base + "/reopen", headers=H(GD), json={"reason": "Synthetic"}))["status"] == "kp_sent"
    with SessionLocal() as db:
        assert db.query(Task).filter(Task.deal_id == did, Task.block == "waiting", Task.done_at.is_(None)).count() == 1


def test_sent_offer_price_and_terms_cannot_be_overwritten(client):
    did, vid, _ = _approved(client)
    base = f"/api/deals/{did}"
    _ok(client.post(base + "/kp-sent", headers=H(MGR), json={"recipients": [kp_rcpt(client, did)]}))
    assert client.post(base + "/price", headers=H(CD), json={"variant_id": vid, "mode": "margin", "value": 10}).status_code == 409
    assert client.post(base + "/payment-terms", headers=H(CD), json={"client_payments": []}).status_code == 409


def test_rework_must_finish_calculation_before_new_approval(client):
    did, _, _ = _approved(client)
    base = f"/api/deals/{did}"
    _ok(client.post(base + "/rework", headers=H(CD), json={"block": "logistics", "reason": "Synthetic"}))
    assert client.post(base + "/submit", headers=H(CD)).status_code == 409
