"""D-349: «Анализ и отчёты» — итоги периода, семь отчётов, выгрузка и права. Данные вымышленные."""
from __future__ import annotations

import io
import os
from datetime import date
from decimal import Decimal

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

from openpyxl import load_workbook  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.services.finance import reports  # noqa: E402
from tests.test_finance_liquidity import FD, H, MGR  # noqa: E402
from tests.test_finance_operations_d347 import w  # noqa: E402,F401

U = "/api/finance/reports"
GD = "evgeniy@dobrov.pro"
Q = {"date_from": "2024-01-01", "date_to": "2024-03-31"}


def test_issue_files_are_personal(w):   # noqa: F811
    from datetime import datetime, timezone
    from app.models import FinanceReportIssue, User
    from sqlalchemy import select
    c = w["c"]
    at = datetime(2024, 4, 1, 6, tzinfo=timezone.utc)
    with SessionLocal() as db:
        uid = db.scalar(select(User.id).where(User.email == FD))
        row = FinanceReportIssue(user_id=uid, period_kind="quarter", date_from=date(2024, 1, 1),
                                 date_to=date(2024, 3, 31), scheduled_at=at, generated_at=at,
                                 status="ready", xlsx=b"frozen-xlsx", pdf=b"frozen-pdf")
        db.add(row)
        db.flush()
        key = row.id
        db.commit()
        try:
            path = f"{U}/issues/{key}/download"
            meta = next(x for x in c.get(U + "/issues", headers=H(FD)).json() if x["id"] == key)
            assert "xlsx" not in meta and "pdf" not in meta
            for f in ("xlsx", "pdf"):
                res = c.get(path, headers=H(FD), params={"format": f})
                assert res.content == ("frozen-" + f).encode()
                assert "no-store" in res.headers["cache-control"]
                assert c.get(path, headers=H(GD), params={"format": f}).status_code == 404
                assert c.get(path, headers=H(MGR), params={"format": f}).status_code == 403
            assert c.get(path, headers=H(FD), params={"format": "csv"}).status_code == 422
        finally:
            db.delete(row)
            db.commit()


def _get(w, path="", who=FD, **p):   # noqa: F811
    r = w["c"].get(U + path, headers=H(who), params={**Q, **p})
    assert r.status_code == 200, r.text
    return r.json()


def _col(sec, title):
    return next(i for i, c in enumerate(sec["columns"]) if c["title"] == title)


def test_period_titles_and_comparison():
    P = reports.Period
    q = P(date(2025, 10, 1), date(2025, 12, 31))
    assert q.prev == (date(2025, 7, 1), date(2025, 9, 30))
    assert P(date(2025, 10, 1), date(2025, 12, 31), "year").prev == (date(2024, 10, 1), date(2024, 12, 31))
    assert P(date(2024, 2, 1), date(2024, 2, 29)).prev == (date(2024, 1, 1), date(2024, 1, 31))
    assert P(date(2025, 1, 1), date(2025, 6, 30)).prev == (date(2024, 7, 1), date(2024, 12, 31))
    assert P(date(2025, 1, 1), date(2025, 12, 31), "none").prev is None
    assert P(date(2025, 1, 11), date(2025, 1, 20)).prev == (date(2025, 1, 1), date(2025, 1, 10))


def test_bad_periods_and_unknown_report(w):   # noqa: F811
    for p in ({"date_from": "2024-03-31", "date_to": "2024-01-01"}, {"date_from": "2010-01-01", "date_to": "2024-01-01"}):
        assert w["c"].get(U, headers=H(FD), params=p).status_code == 422
    assert w["c"].get(f"{U}/view/none", headers=H(FD), params=Q).status_code == 404
    assert w["c"].get(f"{U}/export", headers=H(FD), params={**Q, "kinds": "cash,none"}).status_code == 422


@pytest.mark.parametrize("table", ["quarters", "period"])
def test_cash_adds_up_and_matches_turnover(w, table):   # noqa: F811
    d = _get(w, table=table)
    turn = {t["currency"]: t for t in w["c"].get("/api/finance/turnover", headers=H(FD), params={**Q, "internal": "hide"}).json()["totals"]}
    for f in d["tiles"]["flows"]:
        if f["currency"] in turn:
            assert {k: f["now"][k] for k in ("in", "out", "net")} == {k: turn[f["currency"]][k] for k in ("in", "out", "net")}
    for sec in d["cash"]["sections"]:
        nums = [i for i, c in enumerate(sec["columns"]) if c["type"] == "money" and not c.get("prev")]
        total = next(i for i, c in enumerate(sec["columns"]) if c.get("total"))
        group, sums = None, {}
        for r in sec["rows"]:
            assert sum(Decimal(r["cells"][i]) for i in nums if i != total) == Decimal(r["cells"][total])
            if r["level"] == 0:
                group = r["cells"][0]
                sums[group] = [Decimal(r["cells"][i]) for i in nums]
                left = list(sums[group])
            else:
                left = [a - Decimal(r["cells"][i]) for a, i in zip(left, nums)]
                sums[group + "/rest"] = left
        assert all(x == 0 for k, v in sums.items() if k.endswith("/rest") for x in v)
        assert sums["Чистый поток"] == [a - b for a, b in zip(sums["Поступления"], sums["Платежи"])]


def test_internal_and_draft_are_not_in_cash_but_reported(w):   # noqa: F811
    d = _get(w, date_from="2024-01-08", date_to="2024-01-08", table="period")   # в этот день только размещение депозита
    assert all(Decimal(f["now"]["out"]) == 0 for f in d["tiles"]["flows"])
    d = _get(w)
    assert any(x["text"].startswith("Черновики") and "tx_status=draft" in x["url"] for x in d["warnings"])


def test_empty_period_points_to_last_operations(w):   # noqa: F811
    assert _get(w)["last"] is None   # операции есть — подсказка не нужна
    d = _get(w, date_from="2099-01-01", date_to="2099-03-31")
    assert d["count"] == 0 and d["last"] >= "2024-02-10"


def test_balance_unknown_is_not_zero(w):   # noqa: F811
    sec = _get(w, "/view/accounts")["sections"][0]
    row = next(r for r in sec["rows"] if (r.get("drill") or {}).get("account") == w["rub"])
    assert row["cells"][_col(sec, "На начало")] is None and row["cells"][_col(sec, "На конец")] is None
    assert Decimal(row["cells"][_col(sec, "Списано")]) == Decimal("901260.50")   # с депозитом: это движение по счёту
    assert any("остатка" in x["text"] for x in _get(w)["warnings"])


def test_every_report_opens_and_rows_fit_columns(w):   # noqa: F811
    for r in _get(w)["reports"]:
        d = _get(w, f"/view/{r['kind']}")
        assert d["title"] == r["title"] and d["sections"]
        for s in d["sections"]:
            assert all(len(x["cells"]) == len(s["columns"]) for x in s["rows"]), r["kind"]


def test_export_files_and_journal(w):   # noqa: F811
    r = w["c"].get(f"{U}/export", headers=H(GD), params=Q)
    assert r.status_code == 200, r.text
    b = load_workbook(io.BytesIO(r.content))
    assert b.sheetnames == [*(t for t, _ in reports.KINDS.values()), "Пояснения"]
    r = w["c"].get(f"{U}/export", headers=H(FD), params={**Q, "format": "pdf", "kinds": "cash"})
    assert r.status_code == 200 and r.content[:5] == b"%PDF-"
    import pymupdf
    text = "".join(p.get_text() for p in pymupdf.open("pdf", r.content))
    assert "Движение денег" in text and "Поступления" in text
    with SessionLocal() as db:
        assert db.query(AuditLog).filter(AuditLog.action == "export", AuditLog.entity_id == "reports").count() >= 2


@pytest.mark.parametrize("a,b", [("2024-01-01", "2024-06-30"), ("2024-01-01", "2024-12-31"), ("2023-02-01", "2024-07-31"), ("2021-01-01", "2025-12-31")])
def test_pdf_columns_fit_the_page(w, a, b):   # noqa: F811
    import pymupdf
    d = pymupdf.open("pdf", w["c"].get(f"{U}/export", headers=H(FD), params={"date_from": a, "date_to": b, "format": "pdf"}).content)
    text = "".join(p.get_text() for p in d)
    assert "Изменение" in text and "Итого" in text
    for p in d:
        assert all(x[2] <= p.rect.width - 30 for x in p.get_text("words")), p.number + 1


def test_only_fd_and_gd(w):   # noqa: F811
    for path in ("", "/view/cash", "/export"):
        assert w["c"].get(U + path, headers=H(MGR), params=Q).status_code == 403, path
        assert w["c"].get(U + path, headers=H("accountant@example.com"), params=Q).status_code == 403, path
    _get(w, who=GD)
