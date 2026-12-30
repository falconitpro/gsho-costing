"""Синтетическая выписка. Тесты не обращаются к внешним сервисам."""
import os
import uuid
from datetime import datetime, timezone, timedelta
from decimal import Decimal

import pytest
if not os.environ.get("DATABASE_URL"):
    pytest.skip("Нужна тестовая БД", allow_module_level=True)

from fastapi.testclient import TestClient
from app.main import app
from app.core.clock import today
from app.db import SessionLocal
from app.models import BankProfile, Contract, FinanceAccount, FinanceObligation, FinanceTransaction, FinanceAllocation, FxRate
from app.services.finance import legacy
from scripts.seed import run as seed
from tests.test_finance_liquidity import H, FD, MGR, _entity_with_accounts, _ob

URL = "/api/finance/settlements"


def test_cbr_bank_and_legacy(monkeypatch):
    seed()
    run = uuid.uuid4().hex[:10]
    day = today() - timedelta(days=4000)
    cur = "XQZ"
    with TestClient(app) as c:
        ent, accounts = _entity_with_accounts(c, run)
        aid = accounts["RUB"]["id"]
        oid = _ob(ent, "in", "1000000", cur, day, run, "stage")
        with SessionLocal() as db:
            contract = Contract(number="R-" + run, cp_name="Клиент", cp_inn="7707083893", own_entity_id=ent, kind="other",
                                status="active", direction="income")
            db.add(contract)
            db.flush()
            o = db.get(FinanceObligation, oid)
            o.contract_id = contract.id
            tx = FinanceTransaction(account_id=aid, direction="in", amount=Decimal("12345600"), currency="RUB",
                booked_at=datetime.now(timezone.utc), value_date=day, status="posted", origin_type="bank_import",
                counterparty_name="Банк посредник", counterparty_inn="1234567890", idempotency_key=run,
                purpose=f"Платёж по ВРА № 23. Договор №{contract.number} от 01.01.2010. Клиент, ИНН 7707083893. Курс 12,3456 руб.")
            db.add(tx)
            db.flush()
            tid = tx.id
            old = legacy.record(db, None, origin_type="execution_legacy", origin_id=run, deal_id=None, source=("contract", o.source_id, o.source_line_key),
                                direction="in", amount=o.amount, currency=cur, on=day)["transaction_id"]
            db.add(FxRate(currency=cur, on=day, rate=12.3456, source="manual"))
            db.add(FxRate(currency=cur, on=day-timedelta(days=1), rate=12.3456, source="cbr"))
            db.commit()
        def report():
            res = c.get(URL, headers=H(FD))
            assert res.status_code == 200, res.text
            return res.json()
        def first():
            return next(r for r in report()["items"] if r["tx"] == tid)
        assert c.get(URL, headers=H(MGR)).status_code == 403
        assert "Нет курса" in first()["warning"]
        with SessionLocal() as db:
            rate = FxRate(currency=cur, on=day, rate=12.346, source="cbr")
            db.add(rate)
            db.commit()
            rid = rate.id
        assert "отличается" in first()["warning"]
        with SessionLocal() as db:
            db.get(FxRate, rid).rate = 12.3456
            db.commit()
        r = first()
        assert r["actionable"] and r["intermediary"] == "7707083893" and r["mark"] == old and r["difference"] == "0.00"
        body = dict(tx=tid, obligation=oid, mark=old, version=r["version"])
        assert c.post(URL + "/confirm", headers=H(FD, body["version"]), json={**body, "mark": None}).status_code == 409
        with SessionLocal() as db:
            assert not db.get(FinanceTransaction, old).withdrawn_at
            db.get(FinanceTransaction, tid).purpose += " Уточнение"
            db.commit()
        assert c.post(URL + "/confirm", headers=H(FD, body["version"]), json=body).status_code == 409
        body["version"] = first()["version"]
        from fastapi import HTTPException
        from app.services.finance import transactions
        def fail_after_withdraw(db, *args):
            assert db.get(FinanceTransaction, old).withdrawn_at
            raise HTTPException(409, "test")
        with monkeypatch.context() as patch:
            patch.setattr(transactions, "allocate", fail_after_withdraw)
            failed = c.post(URL + "/confirm", headers=H(FD, body["version"]), json=body)
            assert failed.status_code == 409 and "test" in failed.text
        with SessionLocal() as db:
            assert not db.get(FinanceTransaction, old).withdrawn_at
            assert db.query(FinanceAllocation).filter_by(transaction_id=old).one().status == "provisional"
            db.get(FinanceTransaction, tid).amount -= Decimal("0.01")
            db.commit()
        assert not first()["actionable"] and first()["difference"] == "-0.01"
        with SessionLocal() as db:
            db.get(FinanceTransaction, tid).amount += Decimal("0.01")
            db.commit()
        res = c.post(URL + "/confirm", headers=H(FD, body["version"]), json=body)
        assert res.status_code == 200, res.text
        assert c.post(URL + "/confirm", headers=H(FD, body["version"]), json=body).json() == res.json()
        with SessionLocal() as db:
            assert db.get(FinanceTransaction, old).withdrawn_at
            al = db.get(FinanceAllocation, res.json()["allocation"])
            assert al.fx_on == day and al.status == "confirmed" and al.amount_obligation == 1000000
            assert db.query(FinanceAllocation).filter_by(transaction_id=tid).count() == 1
            assert db.query(FinanceAllocation).filter_by(transaction_id=old).one().status == "reversed"
            assert legacy.record(db, None, origin_type="execution_legacy", origin_id=run, deal_id=None,
                                 direction="in", amount=1000000, currency=cur, on=day)["status"] == "confirmed_in_finance"
        assert not any(x["tx"] == tid for x in report()["items"])


def test_conflict_and_normal_rub_payment():
    seed()
    run = uuid.uuid4().hex[:10]
    with TestClient(app) as c:
        _, accounts = _entity_with_accounts(c, run)
        aid = accounts["RUB"]["id"]
        with SessionLocal() as db:
            b = db.get(BankProfile, db.get(FinanceAccount, aid).bank_profile_id)
            b.account = "40702156" + "0" * 12
            db.add(FinanceTransaction(account_id=aid, direction="out", amount=Decimal("1100"), currency="RUB",
                booked_at=datetime.now(timezone.utc), status="posted", origin_type="bank_import",
                counterparty_name="Банк", purpose="По МТ103 реф. 1 сумма 1,100.00 CNY", idempotency_key=run))
            db.commit()
        data = c.get(URL, headers=H(FD)).json()
        assert any(x["id"] == aid and x["encoded"] == "CNY" and x["alerts"] == 1 for x in data["accounts"])
        assert any(x["account_id"] == aid and "МТ103" in x["reason"] for x in data["conflicts"])
        res = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": aid},
                     files={"file": ("test.csv", "Дата;Сумма\n01.01.2024;100", "text/csv")})
        assert res.status_code == 409 and "CNY" in res.text, res.text


def test_bank_inn_and_refund():
    from types import SimpleNamespace
    from app.services.finance import categories
    t = SimpleNamespace(counterparty_name="Банк", direction="in", purpose="Платеж по ВРА, ИНН 1234567894")
    assert categories.guess(t, None) == "clients"
    t.purpose = "Возврат по аккредитиву, ИНН 1234567894"
    assert categories.guess(t, None) == "refund_in"
    t.purpose += " ИНН 1111111111"
    assert categories.intermediary(t) == ""
    t.direction = "out"
    t.purpose = "Ежемес. комиссия за обслуживание счета в валюте CNY"
    assert categories.guess(t, None) == "bank"
