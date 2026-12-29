"""Разнесение, сопоставимость долга и открытого календаря, прогноз."""
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("Нужна тестовая БД", allow_module_level=True)

from fastapi.testclient import TestClient
from app.main import app
from app.core.clock import today
from app.db import SessionLocal
from app.models import Contract, FinanceObligation, FinanceTransaction, FinanceAllocation
from scripts.seed import run as seed
from tests.test_finance_liquidity import H, FD, MGR, _entity_with_accounts, _ob


def test_payment_calendar_control():
    seed()
    run, day = uuid.uuid4().hex[:10], today()
    with TestClient(app) as c:
        ent, acc = _entity_with_accounts(c, run)
        oid = _ob(ent, "in", "100", "RUB", None, run, "partial")
        other = _ob(ent, "in", "90", "RUB", day, run, "other")
        late = _ob(ent, "in", "40", "RUB", day - timedelta(days=1), run, "late")
        fx = _ob(ent, "in", "40", "XZZ", day, run, "fx")
        with SessionLocal() as db:
            k = Contract(number="К-" + run, cp_name="Клиент", own_entity_id=ent, kind="other", status="active", direction="income")
            db.add(k)
            db.flush()
            ob = db.get(FinanceObligation, oid)
            ob.contract_id = k.id
            db.get(FinanceObligation, other).counterparty_name_snapshot = "Клиент"
            db.get(FinanceObligation, fx).contract_id = k.id
            def payment(amount, days=0):
                t = FinanceTransaction(account_id=acc["RUB"]["id"], direction="in", amount=Decimal(amount), currency="RUB",
                    booked_at=datetime.now(timezone.utc) + timedelta(days=days), status="posted", purpose="Аванс по договору",
                    counterparty_name="Клиент", contract_id=k.id, idempotency_key=uuid.uuid4().hex)
                db.add(t)
                db.flush()
                return t.id
            tid = payment(90)
            for target, amount, status, days in [(oid, 20, "confirmed", 0), (oid, 30, "provisional", 0), (late, 10, "provisional", 1)]:
                db.add(FinanceAllocation(transaction_id=payment(amount, days), obligation_id=target, amount_tx=amount,
                    amount_obligation=amount, allocated_on=day, status=status, idempotency_key=uuid.uuid4().hex))
            db.commit()

        def get(url):
            res = c.get("/api/finance/" + url, headers=H(FD))
            assert res.status_code == 200, res.text
            return res.json()

        url = f"transactions/{tid}/matches"
        assert c.get("/api/finance/" + url, headers=H(MGR)).status_code in (403, 404)
        matches = get(url)
        assert matches["advance"] and [m["id"] for m in matches["items"]] == [oid]
        m = matches["items"][0]
        assert (m["remaining"], m["suggested"], m["leftover"]) == ("80.00", "50.00", "40.00")
        assert get(f"transactions/{tid}")["unallocated"] == "90.00"
        debt = get("debt?legal_entity_id=" + ent)
        check = next(r for r in debt["control"] if r["currency"] == "RUB")
        assert check["dated"] == "130.00" and check["undated"] == "80.00" and check["difference"] == "0.00"
        assert get("obligations?status=undated&legal_entity_id=" + ent)["items"][0]["id"] == oid
        liq = get("liquidity?group_by=day&legal_entity_id=" + ent + "&currency=RUB")["currencies"][0]
        assert liq["risk_in"] == "40.00" and liq["cautious_min"] is None
        report = get("plan/cash?year=" + str(day.year))
        assert report["missing_calendar"]["XZZ"] >= 1
        month = report["control"][day.month - 1]
        assert month["delta"] is None and Decimal(month["risk"]) >= 40
        assert Decimal(month["base"]) == Decimal(month["fact"]) + Decimal(month["calendar_net"]) - Decimal(month["vat"])
        with SessionLocal() as db:
            db.get(FinanceTransaction, tid).contract_id = None
            db.commit()
        assert not get(url)["items"]
