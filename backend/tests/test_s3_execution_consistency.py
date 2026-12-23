"""Synthetic S3 tests: accepted supply vs alternatives, signatures and payment projections."""
from datetime import date, timedelta, datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api import acceptance, execution, parts_fleet
from app.core.workflow import DealStatus
from app.core.roles import Role
from app.models import AcceptanceUnit, ClientMachine, Deal, ExecutionStage, PlanFactEntry, Position, User, Variant
from app.services import execution_service as ex
from app.services.legal_contracts import apply_signed_to_deal
from tests.test_personal_purge import db, actor  # noqa: F401


def owner(db):
    db.add(User(id="owner", external_id="synthetic-s3", email="owner@example.org", display_name="Synthetic owner", roles=["gd"]))
    db.flush()
    return actor()


def offer(db):
    d = db.get(Deal, "2")
    d.status = DealStatus.EXECUTION
    d.has_alternatives = True
    db.add_all([
        Position(id="p-win", deal_id=d.id, model="Synthetic A", qty=2, unit_price=100, currency="CNY"),
        Position(id="p-lose", deal_id=d.id, model="Synthetic B", qty=3, unit_price=200, currency="USD"),
        Variant(id="v-win", deal_id=d.id, name="Synthetic chosen", position_ids=["p-win"], price_rub=1000),
        Variant(id="v-lose", deal_id=d.id, name="Synthetic rejected", position_ids=["p-lose"], price_rub=2000),
    ])
    db.flush()
    d.won_variant_id = "v-win"
    db.commit()
    db.expire_all()
    return d


def test_only_won_positions_create_acceptance_and_fleet(db):
    user = owner(db)
    d = offer(db)
    assert [p.id for p in ex.supply_positions(d)] == ["p-win"]
    assert acceptance._init_units(db, d) == 2
    # historical erroneous row is retained, read-only and excluded from totals
    db.add(AcceptanceUnit(id="old", deal_id=d.id, position_id="p-lose", unit_no=1, decision="accepted"))
    db.commit()
    payload = acceptance.units(d.id, db, user)
    assert payload["machines_total"] == 2 and len(payload["units"]) == 2
    assert [x["id"] for x in payload["outside_supply"]] == ["old"]
    with pytest.raises(HTTPException) as exc:
        acceptance._unit(db, d.id, "old", user, write=True)
    assert exc.value.status_code == 409
    d.execution_closed_at = date.today()
    db.flush()
    assert parts_fleet.sync_from_deals(db, d.id, user.id) == 2
    assert parts_fleet.sync_from_deals(db, d.id, user.id) == 0
    assert {m.position_id for m in db.scalars(select(ClientMachine).where(ClientMachine.deal_id == d.id)).all()} == {"p-win"}
    assert db.get(AcceptanceUnit, "old") is not None


def test_missing_winner_does_not_guess_alternative(db):
    user = owner(db)
    d = offer(db)
    d.won_variant_id = None
    d.execution_closed_at = date.today()
    db.flush()
    assert ex.supply_positions(d) == []
    assert parts_fleet.sync_from_deals(db, d.id, user.id) == 0
    with pytest.raises(HTTPException) as exc:
        acceptance.init(d.id, db, user)
    assert exc.value.status_code == 409


def test_online_preliminary_does_not_create_fleet_machine(db, monkeypatch):
    user = owner(db)
    d = offer(db)
    acceptance._init_units(db, d)
    u = db.scalars(select(AcceptanceUnit).where(AcceptanceUnit.deal_id == d.id)).first()
    u.mode, u.is_final, u.serial = "online", False, "SYN-ONLINE"
    db.commit()
    # checklists evaluated in dedicated acceptance tests; target this handover invariant
    monkeypatch.setattr(acceptance.acs, "decision_error", lambda *a, **k: None)
    monkeypatch.setattr(acceptance, "notify", lambda *a, **k: None)
    result = acceptance.decide(d.id, u.id, acceptance.DecisionIn(decision="accepted"), db, user)
    assert result["decision"] == "accepted" and not result["machine_id"]
    assert not db.scalars(select(ClientMachine).where(ClientMachine.deal_id == d.id)).all()
    assert not acceptance.position_accepted(db, "p-win")


def test_stage_payment_projection_idempotent_and_clear(db):
    user = owner(db)
    d = db.get(Deal, "2")
    st = ExecutionStage(id="st", deal_id=d.id, code="client_advance", title="Synthetic payment", currency="RUB",
                        actual_on=date.today(), actual_amount=50)
    db.add(st)
    db.flush()
    for _ in range(2):
        ex.sync_stage_planfact(db, d, st, "payment_in", user.id)
        db.flush()
    q = select(PlanFactEntry).where(PlanFactEntry.deal_id == d.id, PlanFactEntry.ref == "stage:st")
    assert len(db.scalars(q).all()) == 1
    st.actual_amount = 70
    ex.sync_stage_planfact(db, d, st, "payment_in", user.id)
    db.flush()
    assert float(db.scalars(q).one().amount) == 70
    st.actual_on, st.actual_amount = None, None
    ex.sync_stage_planfact(db, d, st, "payment_in", user.id)
    db.flush()
    assert not db.scalars(q).all()


def test_unbatched_delivery_chain_and_reverse_guard(db):
    d = offer(db)
    t = date.today()
    # two unbatched positions: a finished stage on one must not satisfy the other
    stages = [
        ExecutionStage(id="a", deal_id=d.id, position_id="p-win", code="shipment", title="A shipment"),
        ExecutionStage(id="b", deal_id=d.id, position_id="p-lose", code="shipment", title="B shipment", actual_on=t),
        ExecutionStage(id="c", deal_id=d.id, position_id="p-win", code="border", title="A border"),
    ]
    db.add_all(stages)
    db.flush()
    assert ex.previous_open(db, d, stages[2], t)
    stages[0].actual_on = stages[2].actual_on = t
    db.flush()
    assert ex.previous_open(db, d, stages[2], t) is None
    assert ex.following_actual_conflict(db, d, stages[0], None)
    assert ex.following_actual_conflict(db, d, stages[0], t + timedelta(days=1))
    assert ex.following_actual_conflict(db, d, stages[0], t) is None


def test_cannot_bypass_contract_signature_or_change_winner(db):
    user = owner(db)
    d = offer(db)
    d.status = DealStatus.CONTRACT
    st = ExecutionStage(id="signed", deal_id=d.id, code="contract_signed", title="Signature", responsible_roles=["manager"])
    db.add(st)
    db.commit()
    with pytest.raises(HTTPException) as exc:
        execution.set_actual(d.id, st.id, execution.ActualIn(actual_on=date.today()), db, user)
    assert exc.value.status_code == 409 and d.contract_signed_at is None
    with pytest.raises(HTTPException) as exc:
        execution.contract(d.id, execution.ContractIn(won_variant_id="v-lose"), db, user)
    assert exc.value.status_code == 409 and d.won_variant_id == "v-win"
    with pytest.raises(HTTPException) as exc:
        execution.contract(d.id, execution.ContractIn(contract_number="SYN", contract_signed_at=date.today()+timedelta(days=1)), db, user)
    assert exc.value.status_code == 422 and d.contract_signed_at is None


def test_other_expense_contract_cannot_sign_factory(db):
    from app.models import Contract
    d = offer(db)
    c = Contract(deal_id=d.id, doc_type="contract", kind="logistics", direction="expense", number="SYN-LOG", signed_on=date.today())
    apply_signed_to_deal(db, c)
    assert d.factory_contract_number in (None, "") and d.factory_contract_signed_at is None


@pytest.mark.parametrize("role_archived", [True, False])
def test_no_acceptance_init_before_win_or_in_archive(db, role_archived):
    user = owner(db)
    d = offer(db)
    if role_archived:
        d.archived_at = datetime.now(timezone.utc)
    else:
        d.status = DealStatus.DRAFT
    db.commit()
    with pytest.raises(HTTPException) as exc:
        acceptance.init(d.id, db, user)
    assert exc.value.status_code == 409


def test_registry_signature_updates_existing_stage_and_step(db):
    from app.models import Contract
    user = owner(db)
    d = offer(db)
    d.status = DealStatus.CONTRACT
    st = ExecutionStage(id="registry-stage", deal_id=d.id, code="contract_signed", title="Signature")
    c = Contract(deal_id=d.id, doc_type="contract", kind="client_supply", direction="income", number="SYN-C", signed_on=date.today())
    db.add(st)
    db.flush()
    apply_signed_to_deal(db, c, user_id=user.id)
    assert st.actual_on == c.signed_on == d.contract_signed_at
    assert d.contract_steps["client_signed"]["on"] == c.signed_on.isoformat()
    assert len(st.date_history) == 1
    apply_signed_to_deal(db, c, user_id=user.id)
    assert len(st.date_history) == 1
    c.signed_on -= timedelta(days=1)
    apply_signed_to_deal(db, c, overwrite=True, user_id=user.id)
    assert st.actual_on == c.signed_on == d.contract_signed_at
    assert d.contract_steps["client_signed"]["on"] == c.signed_on.isoformat()
    assert len(st.date_history) == 2
    d.archived_at = datetime.now(timezone.utc)
    db.flush()
    c.signed_on -= timedelta(days=1)
    apply_signed_to_deal(db, c, overwrite=True, user_id=user.id)
    assert st.actual_on != c.signed_on and d.contract_signed_at == st.actual_on

@pytest.mark.parametrize("role", list(Role))
def test_acceptance_initialization_for_each_role(db, role):
    owner(db)
    d = offer(db)
    user = actor(uid="manager" if role == Role.MANAGER else "owner", role=role)
    if role in (Role.GD, Role.CD, Role.MANAGER, Role.SERVICE_HEAD):
        assert acceptance.init(d.id, db, user)["created"] == 2
    else:
        with pytest.raises(HTTPException) as exc:
            acceptance.init(d.id, db, user)
        assert exc.value.status_code == 403
        assert not db.scalars(select(AcceptanceUnit).where(AcceptanceUnit.deal_id == d.id)).all()


def test_unrelated_manager_cannot_initialize_acceptance(db):
    owner(db)
    d = offer(db)
    with pytest.raises(HTTPException) as exc:
        acceptance.init(d.id, db, actor(uid="owner", role=Role.MANAGER))
    assert exc.value.status_code == 404
