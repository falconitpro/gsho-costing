"""D-347: страница «Операции» — фильтры, итоги, статьи, договор, выгрузка, виды и права. Данные вымышленные."""
from __future__ import annotations

import io
import os
import random
import tempfile
import uuid
from datetime import datetime, timezone

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Contract, FinanceTransaction  # noqa: E402
from tests.test_finance_liquidity import FD, H, MGR, _entity_with_accounts  # noqa: E402

T = "/api/finance/transactions"


@pytest.fixture(scope="module")
def w():
    """Один счёт в рублях и один в юанях; операции 2024 года — другие тесты этот период не трогают."""
    run = uuid.uuid4().hex[:10]
    inn = "77" + "".join(random.choice("0123456789") for _ in range(8))
    with TestClient(app) as c:
        eid, acc = _entity_with_accounts(c, run, ("RUB", "CNY"))
        rub, cny = acc["RUB"]["id"], acc["CNY"]["id"]
        rows = {
            "pay": (rub, "RUB", "out", "1000.50", 5, f"ООО Ромашка {run}", inn, "Оплата по счету № 15 за спецодежду", "posted"),
            "pay2": (rub, "RUB", "out", "200.00", 6, f"ООО Ромашка {run}", inn, "Оплата по счету № 16", "posted"),
            "fee": (rub, "RUB", "out", "60.00", 6, "Банк", "", "Комиссия за перевод согласно тарифам", "posted"),
            "in": (rub, "RUB", "in", "5000.00", 40, f"АО Заказчик {run}", "", "Оплата по договору поставки", "posted"),
            "dep": (rub, "RUB", "out", "900000.00", 7, "Банк", "", "Размещение средств в депозит", "posted"),
            "cny": (cny, "CNY", "out", "77.00", 8, f"Factory {run}", "", "PAYMENT UNDER CONTRACT", "posted"),
            "draft": (rub, "RUB", "out", "333.00", 9, f"ООО Черновик {run}", "", "Оплата", "draft"),
        }
        ids = {}
        with SessionLocal() as db:
            for k, (a, cur, d, amount, day, name, i, purpose, st) in rows.items():
                t = FinanceTransaction(account_id=a, currency=cur, direction=d, amount=amount, booked_at=datetime.fromordinal(datetime(2024, 1, 1).toordinal() + day).replace(hour=9, tzinfo=timezone.utc),
                                       counterparty_name=name, counterparty_inn=i, purpose=purpose, status=st, origin_type="manual", idempotency_key=f"d347-{run}-{k}", external_ref="", note="")
                db.add(t)
                db.flush()
                ids[k] = t.id
            db.commit()
        yield {"c": c, "run": run, "inn": inn, "rub": rub, "cny": cny, "acc": f"{rub},{cny}", "ids": ids, "eid": eid}


def _list(w, **p):
    r = w["c"].get(T, headers=H(FD), params={"account_id": w["acc"], **p})
    assert r.status_code == 200, r.text
    names = {v: k for k, v in w["ids"].items()}
    return {names[x["id"]] for x in r.json()["items"]}


def _sum(w, **p):
    r = w["c"].get(f"{T}/summary", headers=H(FD), params={"account_id": w["acc"], **p})
    assert r.status_code == 200, r.text
    return r.json()


def test_filters_narrow_list(w):
    assert _list(w) == set(w["ids"])
    assert _list(w, internal="hide") == set(w["ids"]) - {"dep"}
    assert _list(w, internal="auto") == set(w["ids"]) - {"dep"}
    assert _list(w, internal="only") == {"dep"}
    assert _list(w, internal="auto", category="deposit") == {"dep"}   # выбрали статью — не прячем
    assert _list(w, account_id=w["cny"]) == {"cny"}
    assert _list(w, currency="CNY") == {"cny"}
    assert _list(w, direction="in") == {"in"}
    assert _list(w, date_from="2024-01-06", date_to="2024-01-07") == {"pay", "pay2", "fee"}
    assert _list(w, amount_min="200", amount_max="1000,50") == {"pay", "pay2", "draft"}
    assert _list(w, search=w["inn"]) == {"pay", "pay2"}
    assert _list(w, search="1 000,5") == {"pay"}
    assert _list(w, status="draft") == {"draft"}
    assert _list(w, category="bank") == {"fee"}
    assert w["c"].get(T, headers=H(FD), params={"amount_min": "много"}).status_code == 422


def test_summary_counts_posted_only_and_keeps_currencies_apart(w):
    s = _sum(w, internal="hide")
    t = {x["currency"]: x for x in s["totals"]}
    assert t["RUB"]["in"] == "5000.00" and t["RUB"]["out"] == "1260.50" and t["RUB"]["net"] == "3739.50"
    assert t["CNY"]["out"] == "77.00"
    assert s["count"] == 6 and s["not_counted"] == 1   # черновик виден, но в суммы не входит
    assert s["hidden"]["count"] == 1 and s["hidden"]["totals"][0]["out"] == "900000.00"
    assert sum(float(p["out"]) for p in s["series"]["points"]) == 1260.5
    shown = _sum(w)
    assert {x["currency"]: x for x in shown["totals"]}["RUB"]["out"] == "901260.50" and shown["hidden"]["count"] == 0


def test_groups_match_list_when_opened(w):
    s = _sum(w, internal="hide")
    for kind, param in (("categories", "category"), ("counterparties", "cp_key"), ("accounts", "account_id")):
        assert sum(g["count"] for g in s[kind]) == s["count"], kind
        for g in s[kind]:
            r = w["c"].get(T, headers=H(FD), params={"account_id": w["acc"], "internal": "hide", param: g["key"]}).json()
            assert r["total"] == g["count"], (kind, g)


def test_category_manual_remember_and_back(w):
    c, ids = w["c"], w["ids"]
    r = c.post(f"{T}/category", headers=H(FD), json={"ids": [ids["pay2"]], "code": "supplier", "remember": True})
    assert r.status_code == 200 and r.json()["assigned"] >= 1, r.text
    cat = {k: c.get(f"{T}/{ids[k]}", headers=H(FD)).json()["category"] for k in ("pay", "pay2")}
    assert cat["pay2"]["code"] == "supplier"
    assert cat["pay"]["code"] == "supplier" and cat["pay"]["how"] == "rule"   # тот же контрагент — по правилу
    assert c.post(f"{T}/category", headers=H(FD), json={"ids": [ids["pay"]], "code": "clients"}).status_code == 422   # статья прихода у списания
    assert c.post(f"{T}/category", headers=H(FD), json={"ids": [ids["pay"]], "code": "нет-такой"}).status_code == 422
    assert c.post(f"{T}/category", headers=H(FD), json={"ids": [], "code": "supplier"}).status_code == 422
    c.post(f"{T}/category", headers=H(FD), json={"ids": [ids["fee"]], "code": "supplier"})
    assert c.get(f"{T}/{ids['fee']}", headers=H(FD)).json()["category"]["how"] == "manual"
    c.post(f"{T}/category", headers=H(FD), json={"ids": [ids["fee"]], "code": ""})
    back = c.get(f"{T}/{ids['fee']}", headers=H(FD)).json()["category"]
    assert back["code"] == "bank" and back["how"] == "auto"


def test_category_for_all_checks_expected_count(w):
    p = {"account_id": w["acc"], "category": "bank"}
    r = w["c"].post(f"{T}/category", headers=H(FD), params=p, json={"all": True, "expected": 99, "code": "supplier"})
    assert r.status_code == 409 and w["c"].get(f"{T}/{w['ids']['fee']}", headers=H(FD)).json()["category"]["code"] == "bank"


def test_contract_bind_and_unbind(w):
    c, tid = w["c"], w["ids"]["pay"]
    with SessionLocal() as db:
        k = Contract(number=f"К-{w['run']}", cp_number=f"Д-{w['run']}", cp_name="Ромашка", cp_inn=w["inn"], own_entity_id=w["eid"], kind="other")
        db.add(k)
        db.commit()
        cid = k.id
    opts = c.get(f"{T}/{tid}/contract-options", headers=H(FD)).json()
    assert [o["id"] for o in opts] == [cid] and opts[0]["mine"]
    assert cid in [o["id"] for o in c.get(f"{T}/{w['ids']['in']}/contract-options", headers=H(FD), params={"search": w["run"]}).json()]
    r = c.post(f"{T}/{tid}/contract", headers=H(FD), json={"contract_id": cid})
    assert r.status_code == 200 and r.json()["contract"]["id"] == cid, r.text
    assert _list(w, contract="yes") == {"pay"} and "pay" not in _list(w, contract="no")
    assert c.post(f"{T}/{tid}/contract", headers=H(FD), json={"contract_id": "нет"}).status_code == 404
    assert c.post(f"{T}/{tid}/contract", headers=H(FD), json={"contract_id": ""}).json()["contract"] is None


def test_export_follows_filters(w):
    from openpyxl import load_workbook
    r = w["c"].get(f"{T}/export", headers=H(FD), params={"account_id": w["acc"], "direction": "in"})
    assert r.status_code == 200, r.text
    text = " ".join(str(v) for ws in load_workbook(io.BytesIO(r.content)) for row in ws.iter_rows(values_only=True) for v in row if v is not None)
    assert f"АО Заказчик {w['run']}" in text and "Ромашка" not in text


def test_saved_views_are_personal(w):
    c, title = w["c"], f"Мой вид {w['run']}"
    v = c.post(f"{T}/views", headers=H(FD), json={"title": title, "query": "flow=out"}).json()
    again = c.post(f"{T}/views", headers=H(FD), json={"title": title, "query": "flow=in"}).json()
    assert again["id"] == v["id"] and again["query"] == "flow=in"
    other = "evgeniy@dobrov.pro"
    assert v["id"] not in [x["id"] for x in c.get(f"{T}/views", headers=H(other)).json()]
    assert c.delete(f"{T}/views/{v['id']}", headers=H(other)).status_code == 404
    assert c.delete(f"{T}/views/{v['id']}", headers=H(FD)).status_code == 204


def test_no_finance_right_no_access(w):
    c, tid = w["c"], w["ids"]["pay"]
    for path in ("", "/summary", "/export", "/views", f"/{tid}/contract-options"):
        assert c.get(T + path, headers=H(MGR)).status_code == 403, path
    assert c.post(f"{T}/category", headers=H(MGR), json={"ids": [tid], "code": "supplier"}).status_code == 403
    assert c.post(f"{T}/{tid}/contract", headers=H(MGR), json={"contract_id": ""}).status_code == 403
