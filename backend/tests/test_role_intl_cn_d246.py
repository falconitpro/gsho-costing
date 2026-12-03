"""D-246: роль «Руководитель международных проектов (Китай)» — сделки, договоры и «Финансы» китайского направления."""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import TEST_LOGIN as GD, run as seed  # noqa: E402

H = lambda e: {"X-Dev-User": e}  # noqa: E731
MGR = "manager@example.com"
T = uuid.uuid4().hex[:6]


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:600])
    return r.json() if r.content else None


def _setup(client):
    from app.db import SessionLocal
    from app.models import BankProfile, Deal, Factory, FinanceAccount, FinanceTransaction, LegalEntity, LegalProfile, Position
    from app.models import Contract
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    d_cn = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": f"CN-{T}"}), 201)["id"]
    d_de = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": f"DE-{T}"}), 201)["id"]
    with SessionLocal() as db:
        fcn = Factory(name=f"Shandong {T}", country="CN", default_currency="CNY")
        fde = Factory(name=f"Bauer {T}", country="DE", default_currency="EUR")
        cn = LegalEntity(code=f"c{T}", name=f"BH China {T}", country="CN", currency="CNY")
        ru = LegalEntity(code=f"r{T}", name=f"Компания РФ {T}", country="RU", currency="RUB")
        db.add_all([fcn, fde, cn, ru])
        db.flush()
        db.add(Position(deal_id=d_cn, factory_id=fcn.id, model="CN-1", machine_type="Самосвал", qty=1, unit_price=100, currency="CNY"))
        db.add(Position(deal_id=d_de, factory_id=fde.id, model="DE-1", machine_type="Самосвал", qty=1, unit_price=100, currency="EUR"))
        accs = {}
        for e, cur in ((cn, "CNY"), (ru, "RUB")):
            p = LegalProfile(owner_kind="own", owner_id=e.id, kind="own", country=e.country, title=e.name, is_default=True, names={})
            db.add(p)
            db.flush()
            b = BankProfile(profile_id=p.id, title=cur, currency=cur, account=f"40702{uuid.uuid4().hex[:10]}")
            db.add(b)
            db.flush()
            a = FinanceAccount(legal_entity_id=e.id, bank_profile_id=b.id, title=f"Счёт {e.code}", currency=cur)
            db.add(a)
            db.flush()
            accs[e.country] = a.id
            db.add(FinanceTransaction(account_id=a.id, direction="in", amount=Decimal("100"), currency=cur, booked_at=datetime.now(timezone.utc),
                                      counterparty_name=f"тест {T}", status="draft", idempotency_key=uuid.uuid4().hex))
        k_cn = Contract(kind="supplier", direction="expense", number=f"CN-{T}", status="draft", own_entity_id=cn.id, cp_kind="other", cp_name="x")
        k_fac = Contract(kind="supplier", direction="expense", number=f"F-{T}", status="draft", own_entity_id=ru.id, cp_kind="factory", cp_id=fcn.id)
        k_ru = Contract(kind="services", direction="expense", number=f"RU-{T}", status="draft", own_entity_id=ru.id, cp_kind="other", cp_name="Склад")
        db.add_all([k_cn, k_fac, k_ru])
        db.commit()
        return {"d_cn": d_cn, "d_de": d_de, "acc_cn": accs["CN"], "acc_ru": accs["RU"], "k_cn": k_cn.id, "k_fac": k_fac.id, "k_ru": k_ru.id}


def test_intl_cn_scope(client):
    from app.core.roles import DEFAULT_MATRIX, Role
    assert DEFAULT_MATRIX[Role.INTL_CN]["finance_section"] == 1 and DEFAULT_MATRIX[Role.INTL_CN]["execution_payments"] == 2
    ids = _setup(client)
    who = f"m.shv{T}@example.com"
    u = _ok(client.post("/api/admin/users", headers=H(GD), json={"email": who, "display_name": f"Швецова {T}", "roles": ["intl_cn"]}), 201)
    assert u["roles"] == ["intl_cn"] or [r.get("code", r) if isinstance(r, dict) else r for r in u["roles"]] == ["intl_cn"]
    me = _ok(client.get("/api/auth/me", headers=H(who)))
    assert me["perms"]["cost"] == 1 and me["perms"]["finance_section"] == 1

    # сделки: только китайского направления
    deals = {d["id"] for d in _ok(client.get("/api/deals", headers=H(who)))}
    assert ids["d_cn"] in deals and ids["d_de"] not in deals
    _ok(client.get(f"/api/deals/{ids['d_cn']}", headers=H(who)))
    assert client.get(f"/api/deals/{ids['d_de']}", headers=H(who)).status_code in (403, 404)

    # договоры: китайской компании и с заводом КНР — видны и правятся; российский — нет
    reg = {x["id"] for x in _ok(client.get("/api/legal/contracts", headers=H(who)))["items"]}
    assert {ids["k_cn"], ids["k_fac"]} <= reg and ids["k_ru"] not in reg
    assert _ok(client.get(f"/api/legal/contracts/{ids['k_cn']}", headers=H(who)))["can_edit"] is True

    # «Финансы»: счета и операции только китайской компании
    accs = {a["id"] for a in _ok(client.get("/api/finance/accounts", headers=H(who)))["items"]}
    assert ids["acc_cn"] in accs and ids["acc_ru"] not in accs
    txs = _ok(client.get("/api/finance/transactions", headers=H(who), params={"search": f"тест {T}"}))["items"]
    assert [t["account_id"] for t in txs] == [ids["acc_cn"]]
    assert client.get(f"/api/finance/accounts/{ids['acc_ru']}/balance-snapshots", headers=H(who)).status_code == 404
    bad = client.post("/api/finance/transactions", headers={**H(who), "Idempotency-Key": f"k1{T}"},
                      json={"account_id": ids["acc_ru"], "direction": "out", "amount": "10", "currency": "RUB", "booked_at": datetime.now(timezone.utc).isoformat()})
    assert bad.status_code == 404
    ok = _ok(client.post("/api/finance/transactions", headers={**H(who), "Idempotency-Key": f"k2{T}"},
                         json={"account_id": ids["acc_cn"], "direction": "out", "amount": "10", "currency": "CNY", "booked_at": datetime.now(timezone.utc).isoformat()}), 201)
    assert ok["account_id"] == ids["acc_cn"]
    ov = _ok(client.get("/api/finance/overview", headers=H(who)))
    assert {x["currency"] for x in ov["available"]} <= {"CNY"}
    # ЗГД по-прежнему видит всё
    accs_gd = {a["id"] for a in _ok(client.get("/api/finance/accounts", headers=H(GD)))["items"]}
    assert {ids["acc_cn"], ids["acc_ru"]} <= accs_gd


def test_payment_in_only_fd():
    from app.core.roles import Role
    from app.services.china_scope import china_only

    class U:
        def __init__(self, *roles):
            self.roles = set(roles)

        def has(self, *r):
            return bool(self.roles & set(r))

        def can(self, g, lvl=1):
            return True
    assert china_only(U(Role.INTL_CN)) and not china_only(U(Role.INTL_CN, Role.FD))
    from app.models import ExecutionStage
    from app.services.execution_service import STAGE_DEFS, can_set
    code_in = next(k for k, v in STAGE_DEFS.items() if v["kind"] == "payment_in")
    code_out = next(k for k, v in STAGE_DEFS.items() if v["kind"] == "payment_out")
    assert can_set(U(Role.INTL_CN), ExecutionStage(code=code_in)) is False
    assert can_set(U(Role.INTL_CN), ExecutionStage(code=code_out)) is True
