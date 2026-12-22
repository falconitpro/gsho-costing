"""Synthetic S1 regression data; no production identifiers or amounts."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select

from app.models import Deal, DealPlanBaseline, DealVersion, ExecutionStage, Variant, FinanceAllocation, FinanceTransaction, FinanceObligation
from app.services.finance import obligations, planfact, economy, sources, liquidity
from app.services import plan_vs_fact
from tests.test_personal_purge import db  # noqa: F401


TODAY = date(2030, 3, 10)
VIS = SimpleNamespace(obligation=lambda _: True, transaction=lambda _: True, account=lambda _: True, entities=None)
PAID = {"confirmed": Decimal(0), "provisional": Decimal(0)}


def test_forecast_date_is_not_legal_overdue(db):
    o = db.get(FinanceObligation, "2")
    o.forecast_on = TODAY - timedelta(days=4)
    x = obligations.status_of(o, PAID, TODAY)
    assert x["status"] == "forecast_overdue" and x["days_overdue"] == 0 and x["forecast_overdue_days"] == 4
    o.forecast_on = TODAY
    assert obligations.status_of(o, PAID, TODAY)["status"] == "due_today"
    o.legal_due_on = TODAY - timedelta(days=2)
    assert obligations.status_of(o, PAID, TODAY)["status"] == "overdue"


def test_stale_stage_never_shows_on_time(db):
    d = db.get(Deal, "2")
    s = ExecutionStage(deal_id=d.id, code="delivery", title="Synthetic stage", planned_on=TODAY-timedelta(days=8))
    db.add(s)
    db.flush()
    b = DealPlanBaseline(deal_id=d.id, data={"stages": [{"stage_id": s.id, "code": s.code, "title": s.title, "kind": "date", "on": s.planned_on.isoformat()}]})
    db.add(b)
    db.flush()
    x = plan_vs_fact._dates(db, d, b, 5, TODAY)[0]
    assert x["date_status"] == "overdue" and x["deviation_days"] == 8 and x["breach"] is True and x["forecast_stale"] is True
    s.actual_on = s.planned_on
    db.flush()
    x = plan_vs_fact._dates(db, d, b, 5, TODAY)[0]
    assert x["date_status"] == "completed_on_time" and x["deviation_days"] == 0


def test_net_revenue_gross_cash_and_currency_preserved(db):
    d = db.get(Deal, "2")
    var = Variant(deal_id=d.id, name="Synthetic", is_default=True)
    db.add(var)
    db.flush()
    ver = DealVersion(deal_id=d.id, version_no=1, reason="approval", calc_input={"client_vat_pct": 22}, calc_result={"variants": {var.id: {"base": {"payment_dates": [
        {"no": 1, "on": TODAY.isoformat(), "amount_rub": 100, "event": "contract"},
        {"no": 2, "on": TODAY.isoformat(), "amount_rub": 1000, "amount_ccy": 10, "currency": "CNY", "event": "delivery"}]}}}})
    db.add(ver)
    db.flush()
    d.approved_version_id, d.won_variant_id = ver.id, var.id
    sources.sync_calculation(db, d)
    db.flush()
    rows = list(db.scalars(select(FinanceObligation).where(FinanceObligation.source_id == ver.id)))
    assert {o.currency: o.amount for o in rows} == {"RUB": Decimal("122.00"), "CNY": Decimal("12.20")}
    rub = next(o for o in rows if o.currency == "RUB")
    assert economy._revenue_forecast(db, [rub], TODAY) == (Decimal("100.00"), [])
    # Missing CNY rate cannot create a silently partial profit forecast.
    val, missing = economy._revenue_forecast(db, rows, TODAY)
    assert val is None and missing
    sources.sync_calculation(db, d)
    assert len(list(db.scalars(select(FinanceObligation).where(FinanceObligation.source_id == ver.id)))) == 2


def test_historical_allocation_not_lost_after_supersession(db):
    o = db.get(FinanceObligation, "2")
    o.is_active = False
    o.forecast_on = TODAY
    t = FinanceTransaction(direction="in", amount=3, currency="RUB", booked_at=datetime(2030, 3, 9, tzinfo=timezone.utc), status="posted", idempotency_key="s1-tx")
    db.add(t)
    db.flush()
    db.add(FinanceAllocation(transaction_id=t.id, obligation_id=o.id, amount_tx=3, amount_obligation=3, status="confirmed", allocated_on=TODAY, idempotency_key="s1-allocation"))
    db.flush()
    by = planfact.build(db, VIS, TODAY, back=0, forward=0, currency="RUB", direction="in")
    assert by["series"][0]["rows"][0]["fact"] == "3.00"
    det = planfact.items(db, VIS, TODAY, "2030-03", "RUB", "in", "fact")
    assert det["total"] == "3.00"
    assert det["items"][0]["obligation_id"] == o.id


def test_currency_with_only_beyond_horizon_stays_visible(db):
    o = db.get(FinanceObligation, "2")
    o.currency = "CNY"
    o.forecast_on = TODAY + timedelta(days=120)
    db.flush()
    d = liquidity.build(db, VIS, TODAY, 30, "day")
    cny = next(c for c in d["currencies"] if c["currency"] == "CNY")
    assert cny["beyond_horizon"]["in"] == "10.00" and cny["opening_balance"] is None


def test_contract_vat_on_top_cash_gross_profit_net(db):
    from app.models import Contract
    from app.services import legal_contracts
    c = Contract(deal_id="2", kind="client_supply", direction="income", number="SYNTHETIC-VAT", status="active", cp_kind="client",
                 amount=100, currency="RUB", vat_mode="on_top", vat_rate=22, signed_on=TODAY,
                 payment_terms=[{"no": 1, "share_pct": 40, "event": "contract"}, {"no": 2, "amount": 60, "event": "contract"}])
    db.add(c)
    db.flush()
    assert [r["amount"] for r in legal_contracts.schedule(db, c, TODAY)] == [48.8, 73.2]
    obligations.sync_contract(db, c, today=TODAY)
    rows = list(db.scalars(select(FinanceObligation).where(FinanceObligation.source_id == c.id)))
    assert sum(o.amount for o in rows) == Decimal("122.00")
    assert economy._revenue_forecast(db, rows, TODAY) == (Decimal("100.00"), [])
    # Old unsynchronised on-top projections must not be interpreted as gross.
    rows[0].basis_snapshot = {}
    val, missing = economy._revenue_forecast(db, rows, TODAY)
    assert val is None and missing
    c.vat_rate = None
    assert legal_contracts.line_amount(c, c.payment_terms[0]) is None


def test_economy_does_not_show_bank_fact_outside_account_scope(db):
    o = db.get(FinanceObligation, "2")
    t = FinanceTransaction(direction="in", amount=3, currency="RUB", booked_at=datetime(2030, 3, 9, tzinfo=timezone.utc), status="posted", idempotency_key="s1-private-tx")
    db.add(t)
    db.flush()
    db.add(FinanceAllocation(transaction_id=t.id, obligation_id=o.id, amount_tx=3, amount_obligation=3, status="confirmed", allocated_on=TODAY, idempotency_key="s1-private-allocation"))
    db.flush()
    scope = SimpleNamespace(obligation=lambda _: True, transaction=lambda _: False)
    result = economy.cash(db, scope, "2", TODAY)
    assert result["fact_rows"] == [] and result["fact"]["in_rub"] is None
