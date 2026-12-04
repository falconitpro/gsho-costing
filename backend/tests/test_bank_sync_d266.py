"""D-266: автоматическая загрузка выписки — подключение банка к счёту, расписание (вчера после 06:00, сегодня в рабочие часы),
предпросмотр через тот же конвейер (ИНН, договор), замена открытого предпросмотра дня, без пакета при отсутствии новых строк,
уведомление ФД и бухгалтерии; разбор операции Sber API; права."""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import date, datetime
from decimal import Decimal

import pytest

from app.services.finance import bank_sync as bs


def test_parse_sber_and_ready():
    t = bs.parse_sber({"operationId": "op-1", "operationDate": "2026-12-03T10:00:00", "direction": "CREDIT", "amount": {"amount": "1500.50", "currencyName": "RUB"},
                       "paymentPurpose": "Оплата по договору № 45-П", "rurTransfer": {"payerName": "АО Рудник", "payerInn": "7707083893", "payerAccount": "40702810100000000001",
                                                                                  "payeeName": "ООО Берг-Хаус", "payeeInn": "7700000000"}}, "40702810938000012345")
    assert (t.booked_on, t.direction, t.amount, t.counterparty, t.counterparty_inn, t.external_ref) == (date(2026, 12, 3), "in", Decimal("1500.50"), "АО Рудник", "7707083893", "op-1")
    o = bs.parse_sber({"documentDate": "2026-12-03", "number": "77", "direction": "DEBIT", "amountRub": {"amount": "-20"},
                       "rurTransfer": {"payeeName": "ООО Брокер", "payeeInn": "7701000000", "payeeAccount": "40702810200000000002"}}, "x")
    assert o.direction == "out" and o.amount == Decimal("20") and o.counterparty == "ООО Брокер" and o.external_ref == "№ 77 от 2026-12-03, сч. …000002"
    assert bs.parse_sber({"operationDate": "bad"}, "x") is None
    ok, why = bs.SberApiProvider().ready()
    assert not ok and "SBER_API_CLIENT_ID" in why                              # без настроек — понятно, чего не хватает
    assert bs.AlfaApiProvider().ready()[0] is False


if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import MSK  # noqa: E402
from app.main import app  # noqa: E402
from scripts.seed import TEST_LOGIN as GD, run as seed  # noqa: E402
from tests.test_statement_formats_d247 import FD, H, OUR, _account  # noqa: E402

ACC = "accountant@example.com"


def test_demo_sync_flow():
    seed()
    run = uuid.uuid4().hex[:6]
    with TestClient(app) as c:
        aid = _account(c, run, OUR)
        assert c.put(f"/api/finance/bank-connections/{aid}", headers=H(ACC), json={"provider": "demo", "enabled": True}).status_code == 403   # подключают ФД и ЗГД
        r = c.put(f"/api/finance/bank-connections/{aid}", headers=H(FD), json={"provider": "demo", "enabled": True})
        assert r.status_code == 200, r.text
        lst = c.get("/api/finance/bank-connections", headers=H(ACC)).json()
        row = next(x for x in lst["items"] if x["account_id"] == aid)
        assert row["connected"] and row["provider_ready"] and any(p["code"] == "sber_api" and not p["ready"] for p in lst["providers"])
        r = c.post(f"/api/finance/bank-connections/{aid}/sync", headers=H(ACC))                   # «Обновить сейчас» — бухгалтер может
        assert r.status_code == 200, r.text
        res = r.json()["result"]
        assert res["error"] == "" and len(res["batches"]) >= 1
        b = c.get(f"/api/finance/imports/{res['batches'][-1]}", headers=H(ACC)).json()
        assert b["status"] == "preview" and b["rows_valid"] == 2 and b["mapping"]["source"] == "bank_api"
        assert b["rows"][0]["counterparty_inn"] == "7707083893" and b["rows"][0]["contract"]["status"] == "missing"   # конвейер: ИНН, договор
        # повторная загрузка того же дня — открытый предпросмотр заменён, а не продублирован
        r2 = c.post(f"/api/finance/bank-connections/{aid}/sync", headers=H(ACC)).json()["result"]
        assert c.get(f"/api/finance/imports/{res['batches'][-1]}", headers=H(ACC)).status_code == 404 and len(r2["batches"]) >= 1
        # провели — следующая загрузка дня не создаёт пакета (всё уже есть)
        last = r2["batches"][-1]
        assert c.post(f"/api/finance/imports/{last}/confirm", headers={**H(ACC), "Idempotency-Key": f"k{run}"}, json={}).status_code == 200
        r3 = c.post(f"/api/finance/bank-connections/{aid}/sync", headers=H(ACC)).json()
        assert r3["result"]["error"] == "" and r3["last_ok_at"]
    from app.db import SessionLocal
    from app.models import NotificationLog, User
    from app.models.finance import BankConnection
    with SessionLocal() as db:
        fd = db.query(User).filter(User.email == FD).one()
        assert db.query(NotificationLog).filter(NotificationLog.user_id == fd.id, NotificationLog.text.like("Выписка из банка%")).count() >= 1
        conn = db.query(BankConnection).filter(BankConnection.account_id == aid).one()
        # расписание: ночью ничего; после 06:00 — вчера; днём — вчера (если не загружено) и сегодня
        assert bs.sync(db, conn, now=datetime(2026, 12, 4, 3, 0, tzinfo=MSK))["days"] == []
        conn.loaded_through = None
        assert bs.sync(db, conn, now=datetime(2026, 12, 4, 7, 0, tzinfo=MSK))["days"] == ["2026-12-03"]
        assert conn.loaded_through == date(2026, 12, 3)
        assert bs.sync(db, conn, now=datetime(2026, 12, 4, 12, 0, tzinfo=MSK))["days"] == ["2026-12-04"]
        conn.provider = "sber_api"                                                # не настроен — ошибка в состоянии, не падение
        assert "SBER_API" in bs.sync(db, conn, now=datetime(2026, 12, 4, 12, 0, tzinfo=MSK))["error"]
        db.rollback()


def test_sber_authorize_requires_setup():
    seed()
    with TestClient(app) as c:
        aid = _account(c, uuid.uuid4().hex[:6], OUR)
        assert c.put(f"/api/finance/bank-connections/{aid}", headers=H(GD), json={"provider": "sber_api", "enabled": True}).status_code == 200
        r = c.get(f"/api/finance/bank-connections/{aid}/sber/authorize", headers=H(GD))
        assert r.status_code == 409 and "SBER_API_CLIENT_ID" in r.json()["detail"]
        assert c.get("/api/finance/bank/sber/callback?code=x&state=nope", headers=H(GD), follow_redirects=False).headers["location"].endswith("bank=error")
