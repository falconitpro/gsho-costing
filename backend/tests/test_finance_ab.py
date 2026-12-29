"""Раздельные контуры: прогноз, долг, банк и обработка выписок."""
import os
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("Нужна тестовая БД", allow_module_level=True)

from fastapi.testclient import TestClient
from app.main import app
from app.core.clock import today
from app.db import SessionLocal
from app.models import FinanceObligation
from app.services.finance import plan_cash
from scripts.seed import run as seed
from tests.test_finance_liquidity import H, FD, _entity_with_accounts, _ob


def test_cash_split_rounds_total_without_phantom_remainder():
    parts = list(plan_cash._parts(Decimal("100.00"), Decimal("3"), [Decimal("1")] * 3))
    assert parts == [Decimal("33.33"), Decimal("33.34"), Decimal("33.33")]
    assert sum(parts) == Decimal("100.00")


def test_expired_calculation_is_neither_debt_nor_new_cash():
    seed()
    key = uuid.uuid4().hex[:10]
    d = today()
    with TestClient(app) as c:
        ent, _ = _entity_with_accounts(c, key)
        with SessionLocal() as db:
            before = plan_cash._calendar(db, d.year, d)["in_clients"][d.month - 1]
        oid = _ob(ent, "in", "123456", "RUB", d - timedelta(days=4), key, "calc")
        with SessionLocal() as db:
            o = db.get(FinanceObligation, oid)
            o.legal_due_on, o.nature, o.source_type, o.counterparty_kind = None, "forecast", "calculation", "client"
            db.commit()
            assert plan_cash._calendar(db, d.year, d)["in_clients"][d.month - 1] == before
        def get(path):
            r = c.get("/api/finance/" + path, headers=H(FD))
            assert r.status_code == 200, r.text
            return r.json()
        debt = get("debt?legal_entity_id=" + ent)
        assert not debt["groups"] and oid in [x["id"] for x in debt["forecasts"]]
        liq = get("liquidity?legal_entity_id=" + ent)["currencies"][0]
        assert not any(Decimal(p["inflow"]) for p in liq["points"])
        ov = get("overview")
        assert oid not in [x["id"] for x in ov["upcoming"]["items"]]
        assert ov["reconciliation"]["total"] == get("reconciliation")["total"]
        assert any(i["object"]["id"] == oid for i in get("reconciliation?queue=expired")["items"])


def test_review_and_midnight():
    from app.models import FinanceTransaction
    from datetime import datetime, time
    from zoneinfo import ZoneInfo
    from tests.test_finance_liquidity import MGR, GD
    seed()
    key = uuid.uuid4().hex[:10]
    at = datetime.combine(today() - timedelta(days=2), time.min, tzinfo=ZoneInfo("Europe/Moscow"))
    with TestClient(app) as c:
        _, accounts = _entity_with_accounts(c, key)
        aid = accounts["RUB"]["id"]
        with SessionLocal() as db:
            rows = [FinanceTransaction(account_id=aid, direction="out", amount=Decimal("12.34"), currency="RUB", booked_at=at,
                       status="posted", purpose=p, counterparty_name="Тестовый банк", idempotency_key=uuid.uuid4().hex)
                    for p in ("Перевод под отчёт", "Возврат займа")]
            db.add_all(rows)
            db.commit()
            ids = {t.id for t in rows}
        url = f"/api/finance/accounts/{aid}/balance-snapshots"
        body = {"as_of": at.isoformat(), "boundary": "start", "amount": "100"}
        assert c.post(url, headers=H(FD, "start-" + key), json=body).json()["account"]["balance"] == "75.32"
        assert c.post(url, headers=H(FD, "end-" + key), json={**body, "boundary": "end"}).json()["account"]["balance"] == "100.00"
        def preview():
            data = c.get("/api/finance/reconciliation?queue=unallocated", headers=H(FD)).json()
            for i in data["items"]:
                if i["object"]["id"] in ids:
                    assert i["account_id"] == aid and "…" in i["account_title"]
            return [dict(id=i["object"]["id"], account_id=i["account_id"], amount=i["amount"], currency=i["currency"], direction=i["direction"],
                         party=i["counterparty"], purpose=i["purpose"], on=i["on"], code=i["proposal"]["code"], budget=i["proposal"]["budget"],
                         confidence=i["proposal"]["confidence"], reason=i["proposal"]["reason"])
                    for i in data["items"] if i["object"]["id"] in ids]
        proposed = preview()
        assert {r["code"] for r in proposed} == {"accountable", "loan_out"}
        def apply(rows, who=FD):
            return c.post("/api/finance/review/apply", headers=H(who), json=rows)
        assert apply(proposed, MGR).status_code == 403
        assert apply([{**proposed[0], "account_id": None}]).status_code == 409
        assert all(r["reason"] and r["confidence"] == "medium" for r in proposed)
        assert apply([{**proposed[0], "confidence": "high"}]).status_code == 409
        assert apply([{**proposed[0], "reason": "изменено"}]).status_code == 409
        assert apply([proposed[0], {**proposed[1], "amount": "999"}]).status_code == 409
        assert len(preview()) == 2
        batch = apply(proposed).json()["batch"]
        assert not preview() and apply(proposed).status_code == 409
        url = f"/api/finance/review/{batch}/undo"
        assert c.post(url, headers=H(GD)).status_code == 404
        assert c.post(url, headers=H(FD)).status_code == 200
        assert len(preview()) == 2 and c.post(url, headers=H(FD)).status_code == 409
        batch = apply(proposed).json()["batch"]
        assert c.post("/api/finance/transactions/category", headers=H(FD), json={"ids": [proposed[0]["id"]], "code": "insurance"}).status_code == 200
        assert c.post(f"/api/finance/review/{batch}/undo", headers=H(FD)).status_code == 409


def test_statement_balances():
    from tests.test_statement_formats_d247 import ONEC, OUR, MT940, CAMT
    from app.services.finance import statement_formats as sf
    full = ONEC.replace("КонецРасчСчет", "КонечныйОстаток=1305000.50\nКонецРасчСчет")
    assert sf.parse_1c(full.encode(), OUR)["balance_check"]["ok"]
    assert sf.parse_1c(full.replace("1305000.50", "1305000.49").encode(), OUR)["balance_check"]["delta"] == "0.01"
    assert sf.parse_mt940(MT940.encode())["balance_check"]["ok"]
    bal = '<Bal><Tp><CdOrPrtry><Cd>{}</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">{}</Amt><CdtDbtInd>CRDT</CdtDbtInd></Bal>'
    xml = CAMT.replace("<Stmt>", "<Stmt>" + bal.format("OPBD", 10000) + bal.format("CLBD", 1))
    assert not sf.parse_camt053(xml.encode())["balance_check"]["ok"]


def test_statement_opening_is_opt_in_and_atomic():
    from tests.test_statement_formats_d247 import ONEC, OUR, _account
    seed()
    run = uuid.uuid4().hex[:8]
    with TestClient(app) as c:
        aid = _account(c, run, OUR)
        def preview(closing):
            raw = ONEC.replace("КонецРасчСчет", f"КонечныйОстаток={closing}\nКонецРасчСчет")
            r = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": aid},
                       files={"file": ("test.txt", raw.encode("cp1251"), "text/plain")})
            assert r.status_code == 201, r.text
            return r.json()
        def confirm(b, **kwargs):
            return c.post(f"/api/finance/imports/{b['id']}/confirm", headers=H(FD, uuid.uuid4().hex), json=kwargs)
        assert confirm(preview("1.00")).status_code == 409
        good = preview("1305000.50")
        assert good["mapping"]["balance_check"]["can_open"]
        assert confirm(good, rows=[1], use_opening=True).status_code == 409
        url = f"/api/finance/accounts/{aid}/balance-snapshots"
        assert not c.get(url, headers=H(FD)).json()["items"]
        r = confirm(good, use_opening=True)
        assert r.status_code == 200, r.text
        assert confirm(good, use_opening=True).status_code == 200
        assert len(c.get(url, headers=H(FD)).json()["items"]) == 1
