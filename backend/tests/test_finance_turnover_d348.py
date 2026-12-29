"""D-348: «Обороты» — итоги по контрагентам, сравнение, нарастающий итог, выгрузка и права. Данные вымышленные."""
from __future__ import annotations

import io
import os
from decimal import Decimal

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

from openpyxl import load_workbook  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import AuditLog  # noqa: E402
from tests.test_finance_liquidity import FD, H, MGR  # noqa: E402
from tests.test_finance_operations_d347 import w  # noqa: E402,F401

U = "/api/finance/turnover"
GD = "evgeniy@dobrov.pro"


def _get(w, path="", who=FD, **p):   # noqa: F811
    r = w["c"].get(U + path, headers=H(who), params={"account_id": w["acc"], "internal": "hide", **p})
    assert r.status_code == 200, r.text
    return r.json()


def _key(w):   # noqa: F811
    return "inn:" + w["inn"]


def test_list_totals_and_details_agree(w):   # noqa: F811
    d = _get(w)
    assert d["currency"] == "RUB" and d["hidden"] == 1
    assert sum(g["count"] for g in d["items"]) == d["count"] == 6
    g = next(x for x in d["items"] if x["key"] == _key(w))
    assert g["totals"] == [{"currency": "RUB", "in": "0.00", "out": "1200.50", "net": "-1200.50", "n_in": 0, "n_out": 2}]
    assert g["inn"] == w["inn"] and g["last"] == "2024-01-07"
    turn = [sum(Decimal(t["in"]) + Decimal(t["out"]) for t in x["totals"] if t["currency"] == "RUB") for x in d["items"]]
    assert turn == sorted(turn, reverse=True)
    for x in d["items"]:   # строка списка = карточка контрагента
        y = _get(w, "/detail", cp_key=x["key"])
        assert y["totals"] == x["totals"] and y["count"] == x["count"] and y["last"] == x["last"]
        for cut in ("months", "categories", "contracts", "counterparties"):
            assert sum(c["count"] for c in y[cut]) == x["count"], cut


def test_compare_several(w):   # noqa: F811
    keys = [x["key"] for x in _get(w)["items"] if x["key"] == _key(w) or x["key"].startswith("name:заказчик")]
    assert len(keys) == 2
    d = _get(w, "/detail", cp_key="|".join(keys))
    assert {x["key"] for x in d["counterparties"]} == set(keys)
    assert d["totals"][0]["in"] == "5000.00" and d["totals"][0]["out"] == "1200.50" and d["totals"][0]["net"] == "3799.50"


def test_running_total_by_currency_and_pages(w):   # noqa: F811
    d = _get(w, "/operations")
    bal = {x["id"]: x["balance"] for x in d["items"]}
    i = w["ids"]
    assert bal[i["pay"]] == "-1000.50" and bal[i["in"]] == "3739.50" and bal[i["cny"]] == "-77.00"
    assert bal[i["draft"]] == "-1260.50"   # черновик итог не меняет
    last = _get(w, "/operations", limit=2, offset=4)
    assert last["total"] == 6 and [x["balance"] for x in last["items"]] == [bal[x["id"]] for x in d["items"][4:]]


def test_contract_filter_empty_for_unknown(w):   # noqa: F811
    assert _get(w, contract_id="нет-такого")["count"] == 0


def test_export_statement_and_journal_without_names(w):   # noqa: F811
    r = w["c"].get(f"{U}/export", headers=H(GD), params={"account_id": w["acc"], "internal": "hide", "cp_key": _key(w)})
    assert r.status_code == 200, r.text
    b = load_workbook(io.BytesIO(r.content))
    assert b.sheetnames == ["Обороты", "Операции", "По месяцам", "По статьям", "По договорам", "Пояснения"]
    assert b["Операции"].max_row == 3
    assert "Операции" not in load_workbook(io.BytesIO(w["c"].get(f"{U}/export", headers=H(FD), params={"account_id": w["acc"]}).content)).sheetnames
    with SessionLocal() as db:
        logs = db.query(AuditLog).filter(AuditLog.action == "export", AuditLog.entity_id == "turnover").all()
        assert logs and all(w["inn"] not in str(x.after) for x in logs)


def test_only_fd_and_gd(w):   # noqa: F811
    for path in ("", "/detail", "/operations", "/export"):
        assert w["c"].get(U + path, headers=H(MGR)).status_code == 403, path
    acct = "accountant@example.com"
    if w["c"].get("/api/finance/meta", headers=H(acct)).status_code == 200:   # раздел открыт, обороты — нет
        assert w["c"].get("/api/finance/meta", headers=H(acct)).json()["can_manage"] is False
        assert w["c"].get(U, headers=H(acct)).status_code == 403
    assert w["c"].get("/api/finance/meta", headers=H(GD)).json()["can_manage"] is True


def test_transit_bank_inn_is_not_shown_as_payee_inn(w):   # noqa: F811
    """Валютный перевод {VO…}: ИНН в выписке — банка-посредника, у контрагента его не показываем."""
    from datetime import datetime, timezone
    from app.models import FinanceTransaction
    with SessionLocal() as db:
        t = FinanceTransaction(account_id=w["rub"], currency="RUB", direction="out", amount="10.00", booked_at=datetime(2023, 5, 5, 9, tzinfo=timezone.utc), counterparty_name="Банк-посредник",
                               counterparty_inn="7700000001", purpose="{VO20100} ALPHA TEST LLC оплата по контракту", status="posted", origin_type="manual", idempotency_key=f"d348-{w['run']}", external_ref="", note="")
        db.add(t)
        db.commit()
        tid = t.id
    d = _get(w, date_from="2023-05-05", date_to="2023-05-05")
    assert len(d["items"]) == 1 and d["items"][0]["key"].startswith("fx:") and d["items"][0]["inn"] == ""
    assert w["c"].get(f"/api/finance/transactions/{tid}", headers=H(FD)).json()["party_inn"] == ""
