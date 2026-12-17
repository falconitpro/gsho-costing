"""Решение владельца 17.12: оплаты в договоре необязательны (рамочный, сервис с ежемесячными актами / УПД);
ранее подписанный договор регистрируется без маршрута согласования и подтверждается ЗГД, ФД или КД — в том числе внесённый юристом."""
from __future__ import annotations

import os
import tempfile
from datetime import date

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
CD, GD, FD, LAW, LOG = "cd@example.com", "evgeniy@dobrov.pro", "fd@example.com", "lawyer@example.com", "logist@example.com"
PDF = ("scan.pdf", b"%PDF-1.4 test", "application/pdf")


def _signed(c: TestClient, who: str, ent: str, **extra) -> dict:
    k = c.post("/api/legal/contracts", headers=H(who), json={"kind": "logistics", "own_entity_id": ent, "cp_name": "ООО «Сервис-Тест»", "cp_inn": "7701234567",
                                                            "subject": "ремонт и обслуживание, акты / УПД раз в месяц", **extra}).json()
    c.put(f"/api/legal/contracts/{k['id']}", headers=H(who), json={"signed_on": date.today().isoformat()})
    c.post(f"/api/legal/contracts/{k['id']}/files", headers=H(who), files={"file": PDF}, data={"kind": "signed_scan"})
    return k


def test_no_payments_and_registration_confirm():
    seed()
    with TestClient(app) as c:
        ent = c.get("/api/legal/contracts", headers=H(LAW)).json()["entities"][0]["id"]
        # рамочный без цены и без графика оплат — ошибок нет, только предупреждение
        k = c.post("/api/legal/contracts", headers=H(LOG), json={"kind": "logistics", "own_entity_id": ent, "cp_name": "ООО «Рамка»", "subject": "перевозки по заявкам"}).json()
        k = c.put(f"/api/legal/contracts/{k['id']}", headers=H(LOG), json={"is_framework": True}).json()
        assert k["check"]["ok"], k["check"]["errors"]
        assert any("График оплат не задан" in w for w in k["check"]["warnings"])

        # сервис: оплата через 20 дней после акта / УПД, сумма — по каждому акту (без доли и суммы) — не ошибка; в «Финансы» строка не ставится
        k = c.post("/api/legal/contracts", headers=H(LOG), json={"kind": "logistics", "own_entity_id": ent, "cp_name": "ООО «Акты»", "subject": "услуги по актам"}).json()
        k = c.put(f"/api/legal/contracts/{k['id']}", headers=H(LOG), json={"amount": 1000000, "payment_terms": [{"event": "act_signed", "offset_days": 20, "offset_kind": "calendar"}]}).json()
        assert k["check"]["ok"], k["check"]["errors"]
        assert "сумма по документу" in k["terms_text"]
        k = c.put(f"/api/legal/contracts/{k['id']}", headers=H(LOG), json={"payment_terms": [{"event": "contract", "offset_days": 5, "offset_kind": "calendar"}]}).json()
        assert any("доля или сумма" in e for e in k["check"]["errors"])   # аванс после подписания без суммы — по-прежнему ошибка

        # юрист вносит ранее подписанный договор без оплат: действует без маршрута, но ждёт ЗГД / ФД / КД
        k = _signed(c, LAW, ent, amount=500000)
        assert k["can_register"] and k["register_needs_confirm"]
        k = c.post(f"/api/legal/contracts/{k['id']}/status", headers=H(LAW), json={"status": "active"}).json()
        assert k["status"] == "active" and k["unconfirmed"] and not k["approval"].get("steps")
        assert any("ждёт подтверждения" in (h.get("comment") or "") for h in k["history"])
        assert c.post(f"/api/legal/contracts/{k['id']}/confirm", headers=H(LAW)).status_code == 403
        tasks = c.get("/api/tasks/my", headers=H(CD)).json()
        assert any(k["id"] in (t.get("url") or "") and "Подтвердить регистрацию" in t["title"] for t in tasks if t.get("kind") == "contract_unconfirmed")
        dq = {x["key"]: x for b in c.get("/api/data-quality", headers=H(GD)).json()["areas"] for x in b["checks"]}
        assert dq["legal_registered_unconfirmed"]["count"] >= 1
        k = c.post(f"/api/legal/contracts/{k['id']}/confirm", headers=H(CD)).json()
        assert not k["unconfirmed"] and k["locked"]
        assert not any(k["id"] in (t.get("url") or "") for t in c.get("/api/tasks/my", headers=H(CD)).json())

        # ЗГД / ФД регистрирует сам — подтверждение не нужно
        for who in (GD, FD):
            k = _signed(c, who, ent, amount=100000)
            assert not k["register_needs_confirm"]
            k = c.post(f"/api/legal/contracts/{k['id']}/status", headers=H(who), json={"status": "active"}).json()
            assert k["status"] == "active" and not k["unconfirmed"] and k["locked"]
