"""Примерка цены (D-313): показатели по пробной цене без записи в историю цен и журнал."""
import os

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="нужна БД")


def test_preview_matches_fixed_price_and_writes_nothing():
    from fastapi.testclient import TestClient
    from sqlalchemy import func, select

    from app.db import SessionLocal
    from app.main import app
    from app.models import AuditLog, OfferPrice, Variant
    from scripts.seed import run as seed
    from tests.test_api_flow import CD, H, MGR, _ok
    from tests.test_competitors import _deal

    seed()
    with TestClient(app) as client:
        did, vid = _deal(client, "Примерка цены")
        _ok(client.post(f"/api/deals/{did}/price", headers=H(CD), json={"variant_id": vid, "mode": "margin", "value": 8.0}))
        calc = _ok(client.get(f"/api/deals/{did}/calc", headers=H(CD)))
        cur_price = calc["result"]["variants"][vid]["base"]["price_rub"]

        def counts():
            with SessionLocal() as db:
                return (db.scalar(select(func.count()).select_from(OfferPrice).where(OfferPrice.deal_id == did)),
                        db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.deal_id == did)),
                        db.get(Variant, vid).price_rub)
        before = counts()
        r = _ok(client.post(f"/api/deals/{did}/price/preview", headers=H(CD), json={"variant_id": vid, "trials": [
            {"mode": "margin", "value": 2.0}, {"mode": "margin", "value": 15.0}, {"mode": "amount", "value": round(cur_price * 1.1), "currency": "RUB", "per_unit": False}]}))
        assert counts() == before                                     # ни цены, ни истории, ни журнала
        low, high, amt = r["trials"]
        assert low["result"]["base"]["margin_pct"] == pytest.approx(2.0, abs=0.05)
        assert high["result"]["base"]["margin_pct"] == pytest.approx(15.0, abs=0.05)
        assert low["approval_flags"]["margin_below_threshold"] and not high["approval_flags"]["margin_below_threshold"]
        assert amt["price_rub"] == pytest.approx(round(cur_price * 1.1), abs=1)
        assert set(low["result"]) == {"pessimistic", "base", "optimistic"} and low["result"]["base"]["cashflow"]
        # зафиксированная цена даёт те же показатели, что и примерка
        _ok(client.post(f"/api/deals/{did}/price", headers=H(CD), json={"variant_id": vid, "mode": "margin", "value": 15.0}))
        fixed = _ok(client.get(f"/api/deals/{did}/calc", headers=H(CD)))["result"]["variants"][vid]["base"]
        assert fixed["price_rub"] == pytest.approx(high["price_rub"], abs=0.01)
        assert fixed["margin_pct"] == pytest.approx(high["result"]["base"]["margin_pct"], abs=0.001)
        assert counts()[0] == before[0] + 1
        # менеджер примерять не может (как и назначать цену); лимит — 4 цены
        assert client.post(f"/api/deals/{did}/price/preview", headers=H(MGR), json={"variant_id": vid, "trials": [{"value": 1}]}).status_code == 403
        assert client.post(f"/api/deals/{did}/price/preview", headers=H(CD), json={"variant_id": vid, "trials": [{"value": 1}] * 5}).status_code == 422
