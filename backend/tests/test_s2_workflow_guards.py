"""Synthetic unit checks for workflow safety while PostgreSQL UI coverage runs in CI."""
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.api.common import lock_active_deal, lock_outcome_group
from app.core.roles import Role
from app.models import Deal
from tests.test_personal_purge import db, actor  # noqa: F401


@pytest.mark.parametrize("role", [Role.GD, Role.CD, Role.FD])
def test_archived_deal_read_only(db, role):
    deal = db.get(Deal, "2")
    deal.archived_at = datetime.now(timezone.utc)
    db.commit()
    with pytest.raises(HTTPException) as exc:
        lock_active_deal(db, deal.id, actor(role=role))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        lock_outcome_group(db, deal.id, actor(role=role))
    assert exc.value.status_code == 409


def test_group_lock_includes_only_same_group_and_preserves_identity(db):
    one, two = db.get(Deal, "1"), db.get(Deal, "2")
    one.request_group_id = two.request_group_id = "synthetic-group"
    db.commit()
    current, peers = lock_outcome_group(db, two.id, actor())
    assert current.id == two.id and [p.id for p in peers] == [one.id]
    one.request_group_id = "other"
    db.commit()
    current, peers = lock_outcome_group(db, two.id, actor())
    assert current.id == two.id and peers == []


def test_reopen_draft_from_group_never_creates_false_kp(db):
    from app.api.deals import ReopenIn, reopen
    from app.core.workflow import DealStatus
    from app.models import AuditLog, Task, User
    db.add(User(id="owner", external_id="s2-owner", email="s2-owner@example.org", display_name="Synthetic owner", roles=["gd"]))
    d = db.get(Deal, "2")
    d.status, d.outcome = DealStatus.LOST, "lost"
    db.add(AuditLog(deal_id=d.id, entity="deal", entity_id=d.id, action="status", before={"status": "draft"}, after={"status": "lost", "auto_group": True}))
    db.commit()
    result = reopen(d.id, ReopenIn(reason="Synthetic reopen"), db, actor())
    assert result["status"] == "draft" and d.outcome is None
    assert db.query(Task).filter(Task.deal_id == d.id, Task.block == "manager", Task.done_at.is_(None)).count() == 1


@pytest.mark.parametrize("pilot, expected_status", [(False, 422), (True, 409)])
def test_wrong_variant_from_other_deal_is_rejected_before_handover(db, monkeypatch, pilot, expected_status):
    from app.api.deals import OutcomeIn, outcome_ep
    from app.core.workflow import DealStatus
    from app.models import Variant
    one, two = db.get(Deal, "1"), db.get(Deal, "2")
    two.status = DealStatus.APPROVED
    monkeypatch.setenv("ACCEPTED_KP_PILOT", two.id if pilot else "")
    v = Variant(deal_id=one.id, name="Synthetic foreign")
    db.add(v)
    db.commit()
    with pytest.raises(HTTPException) as exc:
        outcome_ep(two.id, OutcomeIn(outcome="won", reason="Synthetic", won_variant_id=v.id), db, actor())
    assert exc.value.status_code == expected_status and two.status == DealStatus.APPROVED


def test_selected_offer_and_exact_partial_scope(db):
    from app.models import ClientRequest, ClientRequestItem, Position, Variant
    from app.services.outcomes import scope, check_lines, check_lost_scope
    d = db.get(Deal, "2")
    db.add_all([
        Position(id="p1", deal_id=d.id, model="Synthetic A", qty=2, unit_price=10),
        Position(id="p2", deal_id=d.id, model="Synthetic B", qty=1, unit_price=20),
        Variant(id="v1", deal_id=d.id, name="Synthetic offer A", position_ids=["p1"]),
        Variant(id="v2", deal_id=d.id, name="Synthetic offer B", position_ids=["p2"]),
        ClientRequest(id="r1", deal_id=d.id, status="confirmed"),
    ])
    db.flush()
    db.add_all([
        ClientRequestItem(id="i1", request_id="r1", no=1, machine_type="A", qty=2, position_id="p1"),
        ClientRequestItem(id="i2", request_id="r1", no=2, machine_type="B", qty=1, position_id="p2"),
    ])
    db.commit()
    assert scope(db, d)["gaps"] == []
    a, b = scope(db, d, "v1"), scope(db, d, "v2")
    assert [(g["request_item_id"], g["qty"]) for g in a["gaps"]] == [("i2", 1)]
    assert [(g["request_item_id"], g["qty"]) for g in b["gaps"]] == [("i1", 2)]
    def line(**kw):
        return {"name": "B", "qty": 1, "reason_code": "price", **kw}
    for invalid in (
        [line(request_item_id="foreign")],
        [line(request_item_id="i2", qty=2)],
        [line(request_item_id="i2", position_id="p1")],
        [line(), line()],
        [],
    ):
        with pytest.raises(ValueError):
            check_lost_scope(a, check_lines(invalid))
    valid = check_lines([line()])
    check_lost_scope(a, valid)
    assert valid[0]["request_item_id"] == "i2" and valid[0]["position_id"] == "p2"
    with pytest.raises(ValueError):
        scope(db, d, "foreign")


def test_partial_request_line_quantities_cannot_be_double_counted():
    from app.services.outcomes import check_lines, check_lost_scope
    data = {"request_version": 1, "gaps": [
        {"request_item_id": "a", "position_id": None, "qty": 3, "name": "Synthetic lot"}
    ]}
    def line(qty):
        return {"name": "Synthetic lot", "qty": qty, "reason_code": "price", "request_item_id": "a"}
    check_lost_scope(data, check_lines([line(1), line(2)]))
    for lines in ([line(2)], [line(2), line(2)], [line(3), line(1)]):
        with pytest.raises(ValueError):
            check_lost_scope(data, check_lines(lines))
