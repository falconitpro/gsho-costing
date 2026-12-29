"""D-284: финансовое планирование, этап 1 — версии плана, ввод, утверждение ЗГД, «Выручка план/факт» на пульте."""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import date
from decimal import Decimal

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import today as msk_today  # noqa: E402
from app.core.workflow import DealStatus  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Deal, FinanceRecognitionEvent  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
GD, FD, CD, MGR, LAW = "evgeniy@dobrov.pro", "fd@example.com", "cd@example.com", "manager@example.com", "lawyer@example.com"
ACC = "accountant@example.com"
YEAR = 2091   # отдельный год: план не пересекается с другими тестами


@pytest.fixture(scope="module")
def c():
    seed()
    with TestClient(app) as cl:
        yield cl


def test_plan_rights_draft_approve_and_new_version(c):
    assert c.get("/api/finance/plan/versions", headers=H(MGR)).status_code == 403
    assert c.get("/api/finance/plan/versions", headers=H(LAW)).status_code == 403
    v = c.post("/api/finance/plan/versions", headers=H(FD), json={"year": YEAR, "fx_rates": {"cny": "12.5", "rub": "1", "usd": "-1"}}).json()
    assert v["status"] == "draft" and v["fx_rates"] == {"CNY": "12.5"}
    cells = [{"metric": "revenue", "line": "gsho", "month": m, "amount": "1000000"} for m in (1, 2, 3)]
    r = c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(CD), json={"cells": cells + [{"metric": "contracting", "line": "service", "month": 1, "amount": "5"}]})
    assert r.status_code == 422                                   # сервис контрактацию не планирует
    assert c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(CD), json={"cells": cells}).json()["changed"] == 3
    assert c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(CD), json={"cells": [{"metric": "revenue", "line": "gsho", "month": 4, "amount": "-1"}]}).status_code == 422
    # пустая ячейка — «план не задан», не ноль
    c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(CD), json={"cells": [{"metric": "revenue", "line": "gsho", "month": 3, "amount": None}]})
    g = c.get(f"/api/finance/plan/versions/{v['id']}", headers=H(FD)).json()["grid"]["revenue"]["gsho"]
    assert g[:4] == ["1000000.00", "1000000.00", None, None]
    # утверждает только ЗГД; утверждённый не меняется
    assert c.post(f"/api/finance/plan/versions/{v['id']}/approve", headers=H(FD)).status_code == 403
    assert c.post(f"/api/finance/plan/versions/{v['id']}/approve", headers=H(GD)).json()["status"] == "approved"
    assert c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(CD), json={"cells": cells}).status_code == 409
    # новая версия утверждённого — только с причиной; копирует строки; при утверждении прежняя уходит в архив
    assert c.post("/api/finance/plan/versions", headers=H(FD), json={"year": YEAR, "based_on_id": v["id"]}).status_code == 422
    v2 = c.post("/api/finance/plan/versions", headers=H(FD), json={"year": YEAR, "based_on_id": v["id"], "reason": "пересмотр после I квартала"}).json()
    assert v2["kind"] == "reforecast" and v2["fx_rates"] == {"CNY": "12.5"}
    assert c.get(f"/api/finance/plan/versions/{v2['id']}", headers=H(FD)).json()["grid"]["revenue"]["gsho"][0] == "1000000.00"
    c.post(f"/api/finance/plan/versions/{v2['id']}/approve", headers=H(GD))
    st = {x["id"]: x["status"] for x in c.get(f"/api/finance/plan/versions?year={YEAR}", headers=H(GD)).json()["items"]}
    assert st[v["id"]] == "archived" and st[v2["id"]] == "approved"


def test_revenue_fact_by_document_and_cockpit_tile(c):
    today = msk_today()
    cl = c.get("/api/refs/clients", headers=H(MGR)).json()[0]
    did = c.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": f"plan-{uuid.uuid4().hex[:6]}"}).json()["id"]
    with SessionLocal() as db:
        d = db.get(Deal, did)
        old = d.status
        d.status = DealStatus.EXECUTION
        ev = FinanceRecognitionEvent(kind="revenue", deal_id=d.id, amount=Decimal("2500000"), currency="RUB", amount_rub=Decimal("2500000"),
                                     recognized_on=today, basis_type="primary_document", document_type="УПД", document_number=f"T-{uuid.uuid4().hex[:6]}",
                                     document_date=today, source_type="manual", source_id=uuid.uuid4().hex)
        db.add(ev)
        db.commit()
        deal_id, ev_id = d.id, ev.id
    try:
        v = c.post("/api/finance/plan/versions", headers=H(FD), json={"year": today.year, "title": "тест D-284"}).json()
        c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(FD), json={"cells": [{"metric": "revenue", "line": "gsho", "month": today.month, "amount": "100000000000"}]})
        rep = c.get("/api/finance/plan/report", headers=H(FD)).json()
        gs = next(x for x in rep["metrics"]["revenue"]["lines"] if x["line"] == "gsho")
        assert Decimal(gs["fact"][today.month - 1]) >= Decimal("2500000") and gs["month"]["plan"] is not None
        f = c.get(f"/api/finance/plan/facts?metric=revenue&line=gsho&month={today.month}", headers=H(FD)).json()["items"]
        assert any(x["url"].startswith(f"/deals/{deal_id}") and x["note"] == "по документу" for x in f)
        # пульт ЗГД: первая плитка — «Выручка план/факт», с расшифровкой по направлениям
        wp = c.get("/api/workplace/executive?fresh=1", headers=H(GD)).json()["executive"]
        k = wp["kpis"][0]
        assert k["key"] == "revenue_plan" and k["drilldown"]["list"] == "revenue_plan" and k["url"] == "/plan"
        assert {r["title"] for r in wp["drill"]["revenue_plan"]["rows"]} >= {"ГШО", "Запчасти", "Сервис", "С начала года"}
        # у кого нет права — плитки нет
        assert c.get("/api/finance/plan/report", headers=H(MGR)).status_code == 403
    finally:
        with SessionLocal() as db:
            db.delete(db.get(FinanceRecognitionEvent, ev_id))
            db.get(Deal, deal_id).status = old
            from app.models import FinPlanVersion
            for x in db.query(FinPlanVersion).filter(FinPlanVersion.title == "тест D-284").all():
                db.delete(x)
            db.commit()


def test_forecast_overdue_delivery_and_scenarios(c):
    """Этап 3: просроченная доставка выигранной сделки — в «выручка зависла»; три сценария; без права — 403."""
    from datetime import timedelta
    from app.models import ExecutionStage
    today = msk_today()
    cl = c.get("/api/refs/clients", headers=H(MGR)).json()[0]
    did = c.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": f"fc-{uuid.uuid4().hex[:6]}"}).json()["id"]
    with SessionLocal() as db:
        d = db.get(Deal, did)
        d.status, d.contract_signed_at = DealStatus.EXECUTION, today - timedelta(days=60)
        st = ExecutionStage(deal_id=did, code="delivery", title="Доставка клиенту", sort=120, planned_on=today - timedelta(days=5))
        db.add(st)
        db.commit()
        sid = st.id
    try:
        fc = c.get("/api/finance/plan/forecast", headers=H(FD)).json()
        assert fc["available"] and {"cautious", "base", "optimistic"} <= set(fc["quarter"]["revenue"]) and fc["year"]["contracting"]["base"]
        row = next(x for x in fc["overdue"] if x["url"].startswith(f"/deals/{did}"))
        assert "просрочена" in row["note"] and row["amount"] is None and fc["no_price"] >= 1   # без цены — в прогноз не входит, но видна
        assert fc["weights_state"].startswith("утверждены владельцем")
        assert c.get("/api/finance/plan/forecast", headers=H(MGR)).status_code == 403
        assert c.get("/api/finance/plan/forecast?year=2091", headers=H(FD)).json()["available"] is False
    finally:
        with SessionLocal() as db:
            db.delete(db.get(ExecutionStage, sid))
            db.commit()


def test_deviation_explanation_flow(c):
    """Этап 4 (D-286): отклонение больше порога за прошлый месяц → запрос ответственному; ответ; возврат и принятие ЗГД; просрочка — на пульте."""
    from datetime import date as _d, timedelta
    from app.models import FinPlanExplanation, FinPlanLine, FinPlanVersion
    from app.services.finance import plan_explain as pe
    today = msk_today()
    y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    with SessionLocal() as db:
        for old in db.query(FinPlanVersion).filter(FinPlanVersion.year == y, FinPlanVersion.status == "approved").all():
            old.status = "archived"
        v = FinPlanVersion(year=y, title="тест D-286", status="approved")
        db.add(v)
        db.flush()
        db.add(FinPlanLine(version_id=v.id, metric="receipts", line="service", month=m, amount=Decimal("90000000000")))
        db.query(FinPlanExplanation).filter(FinPlanExplanation.year == y, FinPlanExplanation.month == m).delete()
        db.commit()
        vid = v.id
    try:
        pe._LAST_RUN.clear()
        with SessionLocal() as db:
            assert pe.check(db, today) >= 1
            db.commit()
            pe._LAST_RUN.clear()
            assert pe.check(db, today) == 0          # повтор не дублирует
            db.commit()
            e = db.query(FinPlanExplanation).filter_by(year=y, month=m, metric="receipts", line="service").one()
            eid, resp = e.id, e.responsible_id
        fd_items = c.get("/api/finance/plan/explanations", headers=H(FD)).json()["items"]
        it = next(x for x in fd_items if x["id"] == eid)
        assert it["responsible"] and it["status"] == "requested" and it["can_answer"]          # ФД — ответственный за поступления
        assert c.get("/api/finance/plan/explanations", headers=H(MGR)).json()["items"] == []   # чужие не видны
        bad = c.post(f"/api/finance/plan/explanations/{eid}/answer", headers=H(FD), json={"reason_code": "xx", "comment": "длинный комментарий"})
        assert bad.status_code == 422
        r = c.post(f"/api/finance/plan/explanations/{eid}/answer", headers=H(FD), json={"reason_code": "shift", "comment": "оплаты сдвинулись на начало месяца",
                                                                                     "expected_on": str(today), "expected_amount": "5000000", "measure": "звонок клиенту"})
        assert r.json()["status"] == "answered"
        assert c.post(f"/api/finance/plan/explanations/{eid}/review", headers=H(FD), json={"accept": True}).status_code == 403
        assert c.post(f"/api/finance/plan/explanations/{eid}/review", headers=H(GD), json={"accept": False}).status_code == 422
        assert c.post(f"/api/finance/plan/explanations/{eid}/review", headers=H(GD), json={"accept": False, "comment": "какой клиент?"}).json()["status"] == "returned"
        # просрочка ответа → сигнал на пульте ЗГД
        with SessionLocal() as db:
            db.get(FinPlanExplanation, eid).due_on = today - timedelta(days=2)
            db.commit()
        esc = c.get("/api/workplace/executive?fresh=1", headers=H(GD)).json()["executive"]["escalations"]
        assert any(x["key"] == f"fin_plan_explain:{eid}" for x in esc)
        c.post(f"/api/finance/plan/explanations/{eid}/answer", headers=H(FD), json={"reason_code": "shift", "comment": "клиент АО «Рудник», оплата 03.12"})
        assert c.post(f"/api/finance/plan/explanations/{eid}/review", headers=H(GD), json={"accept": True}).json()["status"] == "accepted"
        assert resp
    finally:
        with SessionLocal() as db:
            db.query(FinPlanExplanation).filter(FinPlanExplanation.year == y, FinPlanExplanation.month == m).delete()
            db.delete(db.get(FinPlanVersion, vid))
            db.commit()


def test_pnl_budget_items_assign_and_rule(c):
    """Этап 5 (D-287): списание без разнесения → «без статьи»; бухгалтер присваивает статью и запоминает для контрагента;
    новая операция того же контрагента получает статью сама; БДР показывает расход; без права — 403."""
    from datetime import datetime, timezone
    from app.models import FinanceTransaction, FinBudgetRule, FinTxBudget
    today = msk_today()
    inn = "77" + uuid.uuid4().hex[:8].translate(str.maketrans("abcdef", "123456"))
    def tx(amount):
        with SessionLocal() as db:
            t = FinanceTransaction(direction="out", amount=Decimal(amount), currency="RUB", booked_at=datetime.now(timezone.utc), status="posted",
                                   counterparty_name="ООО «Аренда-Тест»", counterparty_inn=inn, purpose="аренда офиса за месяц", idempotency_key=uuid.uuid4().hex)
            db.add(t)
            db.commit()
            return t.id
    t1 = tx("150000")
    try:
        assert c.get("/api/finance/plan/budget/unassigned", headers=H(MGR)).status_code == 403
        un = c.get("/api/finance/plan/budget/unassigned", headers=H(ACC)).json()
        assert any(x["id"] == t1 for x in un["items"])
        assert c.post("/api/finance/plan/budget/assign", headers=H(ACC), json={"tx_ids": [t1], "item_code": "nope"}).status_code == 422
        assert c.post("/api/finance/plan/budget/assign", headers=H(ACC), json={"tx_ids": [t1], "item_code": "rent", "remember": True}).json()["assigned"] == 1
        t2 = tx("150000")
        p = c.get("/api/finance/plan/pnl", headers=H(FD)).json()
        rent = next(r for r in p["rows"] if r["key"] == "opex:rent")
        assert Decimal(rent["fact"][today.month - 1]) >= Decimal("300000")          # вторая операция — по запомненной статье
        assert {r["key"] for r in p["rows"]} >= {"revenue", "cogs", "gross", "opex", "ebit", "other"} and p["can_cost"]
        with SessionLocal() as db:
            assert db.get(FinTxBudget, t2).auto is True
        # справочник ведут ФД и ЗГД; КД — нет
        assert c.put("/api/finance/plan/budget/items", headers=H(CD), json={"code": "z_test", "title": "Тест"}).status_code == 403
        assert c.put("/api/finance/plan/budget/items", headers=H(FD), json={"code": "Плохой", "title": "x"}).status_code == 422
        # план статьи вводится в черновик; неизвестная статья — 422
        v = c.post("/api/finance/plan/versions", headers=H(FD), json={"year": YEAR + 1, "title": "тест D-287"}).json()
        assert c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(FD), json={"cells": [{"metric": "opex", "line": "rent", "month": 1, "amount": "200000"}]}).json()["changed"] == 1
        assert c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(FD), json={"cells": [{"metric": "opex", "line": "nope", "month": 1, "amount": "1"}]}).status_code == 422
        g = c.get(f"/api/finance/plan/versions/{v['id']}", headers=H(FD)).json()["grid"]
        assert g["opex"]["rent"][0] == "200000.00" and "cogs" in g
    finally:
        with SessionLocal() as db:
            for t in (t1, locals().get("t2")):
                if t:
                    db.query(FinTxBudget).filter_by(transaction_id=t).delete()
                    db.query(FinanceTransaction).filter_by(id=t).delete()
            db.query(FinBudgetRule).filter(FinBudgetRule.cp_key == f"inn:{inn}").delete()
            db.commit()


def test_cash_budget_rights_and_rows(c):
    """Этап 6 (D-288): БДДС — ФД видит (раздел «Финансы»), КД — нет (403), строки и план статьи движения."""
    from datetime import datetime, timezone
    from app.models import FinanceTransaction
    today = msk_today()
    with SessionLocal() as db:
        t = FinanceTransaction(direction="in", amount=Decimal("777000"), currency="RUB", booked_at=datetime.now(timezone.utc), status="posted",
                               counterparty_name="Прочий плательщик", purpose="возврат", idempotency_key=uuid.uuid4().hex)
        db.add(t)
        db.commit()
        tid = t.id
    try:
        assert c.get("/api/finance/plan/cash", headers=H(CD)).status_code == 403
        d = c.get("/api/finance/plan/cash", headers=H(FD)).json()
        keys = [r["key"] for r in d["rows"]]
        assert keys[0] == "in" and "out_opex" in keys and keys[-1] == "net"
        other = next(r for r in d["rows"] if r["key"] == "in_unknown")  # нет подтверждённой статьи
        assert Decimal(other["fact"][today.month - 1]) >= Decimal("777000")
        v = c.post("/api/finance/plan/versions", headers=H(FD), json={"year": YEAR + 2, "title": "тест D-288"}).json()
        assert c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(FD), json={"cells": [{"metric": "cash", "line": "out_factory", "month": 2, "amount": "1"}]}).json()["changed"] == 1
        assert c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(CD), json={"cells": [{"metric": "cash", "line": "out_factory", "month": 3, "amount": "1"}]}).status_code == 403
        assert "cash" not in c.get(f"/api/finance/plan/versions/{v['id']}", headers=H(CD)).json()["grid"]
    finally:
        with SessionLocal() as db:
            db.query(FinanceTransaction).filter_by(id=tid).delete()
            db.commit()


def test_plan_excel_roundtrip(c):
    """D-289: выгрузка плана в Excel, правка, предпросмотр и загрузка в черновик; ошибки — без записи; утверждённый — 409."""
    import io
    from openpyxl import load_workbook
    v = c.post("/api/finance/plan/versions", headers=H(FD), json={"year": YEAR + 3, "title": "тест D-289"}).json()
    c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(FD), json={"cells": [{"metric": "revenue", "line": "gsho", "month": 1, "amount": "2000000"}]})
    r = c.get(f"/api/finance/plan/versions/{v['id']}/xlsx", headers=H(FD))
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    wb = load_workbook(io.BytesIO(r.content))
    ws = wb["План"]
    rows = {(x[0].value, x[1].value): x for x in ws.iter_rows(min_row=2)}
    assert rows[("revenue", "gsho")][4].value == 2.0 and ("cash", "out_factory") in rows and ("opex", "rent") in rows
    rows[("revenue", "gsho")][5].value = 1.5          # фев — 1,5 млн
    rows[("revenue", "gsho")][4].value = None         # янв — план снят
    rows[("opex", "rent")][6].value = "0,25"          # мар — 250 тыс., запятая
    buf = io.BytesIO()
    wb.save(buf)
    files = {"file": ("plan.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    pv = c.post(f"/api/finance/plan/versions/{v['id']}/xlsx", headers=H(FD), files=files).json()
    assert pv["changed"] == 3 and not pv["errors"] and pv["applied"] is False
    assert c.get(f"/api/finance/plan/versions/{v['id']}", headers=H(FD)).json()["grid"]["revenue"]["gsho"][0] == "2000000.00"   # предпросмотр не пишет
    assert c.post(f"/api/finance/plan/versions/{v['id']}/xlsx?apply=true", headers=H(FD), files=files).json()["applied"] is True
    g = c.get(f"/api/finance/plan/versions/{v['id']}", headers=H(FD)).json()["grid"]
    assert g["revenue"]["gsho"][:2] == [None, "1500000.00"] and g["opex"]["rent"][2] == "250000.00"
    # ошибка — ничего не пишется
    rows[("revenue", "gsho")][7].value = "много"
    buf2 = io.BytesIO()
    wb.save(buf2)
    bad = c.post(f"/api/finance/plan/versions/{v['id']}/xlsx?apply=true", headers=H(FD), files={"file": ("p.xlsx", buf2.getvalue(), "application/octet-stream")})
    assert bad.status_code == 422
    assert c.post(f"/api/finance/plan/versions/{v['id']}/xlsx", headers=H(FD), files={"file": ("x.xlsx", b"not excel", "application/octet-stream")}).status_code == 422
    assert c.post(f"/api/finance/plan/versions/{v['id']}/xlsx", headers=H(MGR), files=files).status_code == 403
    c.post(f"/api/finance/plan/versions/{v['id']}/approve", headers=H(GD))
    assert c.post(f"/api/finance/plan/versions/{v['id']}/xlsx", headers=H(FD), files=files).status_code == 409


def test_sales_docs_manual_and_1c_import(c):
    """D-290: УПД вручную (бухгалтер), загрузка из 1С с подбором по договору, повтор не дублирует, сторно; менеджер — 403."""
    import io
    from openpyxl import Workbook
    today = msk_today()
    cl = c.get("/api/refs/clients", headers=H(MGR)).json()[0]
    did = c.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": f"upd-{uuid.uuid4().hex[:6]}"}).json()["id"]
    contract = f"Д-{uuid.uuid4().hex[:6]}"
    with SessionLocal() as db:
        d = db.get(Deal, did)
        d.status, d.contract_number = DealStatus.EXECUTION, contract
        db.commit()
    assert c.get("/api/finance/plan/documents", headers=H(MGR)).status_code == 403
    r = c.post("/api/finance/plan/documents", headers=H(ACC), json={"deal_id": did, "type": "УПД", "number": "101", "date": str(today), "amount_net": "1000000"})
    assert r.status_code == 201, r.text
    again = c.post("/api/finance/plan/documents", headers=H(ACC), json={"deal_id": did, "type": "УПД", "number": "101", "date": str(today), "amount_net": "1000000"})
    assert again.json()["id"] == r.json()["id"]                       # повтор того же документа не дублирует
    wb = Workbook()
    ws = wb.active
    ws.append(["Реализация товаров и услуг"])
    ws.append(["Дата", "Номер", "Контрагент", "ИНН", "Договор", "Сумма", "НДС", "Валюта"])
    ws.append([today.strftime("%d.%m.%Y"), "УТ-555", "ООО Клиент", "", f"Договор поставки {contract} от 01.10", "1 220 000,00", "220000", "руб."])
    ws.append([today.strftime("%d.%m.%Y"), "УТ-556", "ООО Неизвестный", "1234567890", "Дог. 999", "500000", "0", "RUB"])
    ws.append(["", "", "", "", "", "", "", ""])
    buf = io.BytesIO()
    wb.save(buf)
    pv = c.post("/api/finance/plan/documents/import", headers=H(ACC), files={"file": ("real.xlsx", buf.getvalue(), "application/octet-stream")}).json()
    row = next(x for x in pv["rows"] if x["number"] == "УТ-555")
    assert row["deal_id"] == did and row["match"] == "по договору" and row["amount_net"] == "1000000.00" and row["status"] == "ready"
    assert next(x for x in pv["rows"] if x["number"] == "УТ-556")["status"] == "no_deal"
    assert c.post("/api/finance/plan/documents/import/apply", headers=H(ACC), json={"rows": pv["rows"]}).json()["created"] == 1
    pv2 = c.post("/api/finance/plan/documents/import", headers=H(ACC), files={"file": ("real.xlsx", buf.getvalue(), "application/octet-stream")}).json()
    assert next(x for x in pv2["rows"] if x["number"] == "УТ-555")["status"] == "exists"
    reg = c.get("/api/finance/plan/documents", headers=H(FD)).json()["items"]
    mine = [x for x in reg if x["deal_url"] and x["deal_url"].startswith(f"/deals/{did}")]
    assert {x["source"] for x in mine} == {"вручную", "из 1С"}
    # в отчёте план/факт эта сделка — по документам
    f = c.get(f"/api/finance/plan/facts?metric=revenue&line=gsho&month={today.month}", headers=H(FD)).json()["items"]
    assert sum(Decimal(x["amount"]) for x in f if x["url"].startswith(f"/deals/{did}")) == Decimal("2000000")
    def doc_total():
        rows = c.get("/api/finance/plan/pnl", headers=H(FD)).json()["rows"]
        return Decimal(next(row for row in rows if row["key"] == "doc:revenue")["ytd_fact"])
    before_reverse = doc_total()
    assert c.post(f"/api/finance/plan/documents/{mine[0]['id']}/reverse", headers=H(ACC), json={"reason": "ошибка"}).json()["ok"]
    assert before_reverse - doc_total() == Decimal("1000000")
    assert c.post("/api/finance/plan/documents/import", headers=H(ACC), files={"file": ("x.csv", "ничего;нет\n1;2".encode(), "text/csv")}).status_code == 422


def test_entity_split_payments_and_fx_rights(c):
    """D-291: план и факт по компании группы (доп. разрез); оплата по договорам в отчёте; бюджетный курс — только ФД и ЗГД."""
    from app.models import LegalEntity
    with SessionLocal() as db:
        ents = db.query(LegalEntity).order_by(LegalEntity.code).all()
        if not ents:
            db.add(LegalEntity(code="ru", name="Берг-Хаус", country="Россия", currency="RUB", sells_to_clients=True))
            db.commit()
            ents = db.query(LegalEntity).all()
        eid = ents[0].id
    v = c.post("/api/finance/plan/versions", headers=H(FD), json={"year": YEAR + 4, "title": "тест D-291"}).json()
    assert c.post("/api/finance/plan/versions", headers=H(CD), json={"year": YEAR + 4, "fx_rates": {"USD": "90"}}).status_code == 403
    assert c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(CD), json={"cells": [], "fx_rates": {"USD": "90"}}).status_code == 403
    assert c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(FD), json={"cells": [], "fx_rates": {"USD": "90"}}).status_code == 200
    # план компании — отдельно от плана группы
    assert c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(CD), json={"entity_id": eid, "cells": [{"metric": "revenue", "line": "gsho", "month": 1, "amount": "700000"}]}).json()["changed"] == 1
    assert c.put(f"/api/finance/plan/versions/{v['id']}", headers=H(CD), json={"entity_id": eid, "cells": [{"metric": "opex", "line": "rent", "month": 1, "amount": "1"}]}).status_code == 422
    g_ent = c.get(f"/api/finance/plan/versions/{v['id']}?entity_id={eid}", headers=H(FD)).json()["grid"]
    g_all = c.get(f"/api/finance/plan/versions/{v['id']}", headers=H(FD)).json()["grid"]
    assert g_ent["revenue"]["gsho"][0] == "700000.00" and g_all["revenue"]["gsho"][0] is None
    meta = c.get(f"/api/finance/plan/versions?year={YEAR + 4}", headers=H(CD)).json()
    assert meta["entities"] and meta["can_fx"] is False
    rep = c.get(f"/api/finance/plan/report?entity_id={eid}", headers=H(FD)).json()
    assert rep["entity_id"] == eid and rep["payments"] is not None and {"due", "paid", "overdue", "rows"} <= set(rep["payments"])
    wp = c.get("/api/workplace/executive?fresh=1", headers=H(GD)).json()["executive"]
    assert wp["kpis"][0]["key"] == "revenue_plan"


def test_vat_forecast_and_tax_row(c):
    """D-292: в БДДС — строка «Налоги в бюджет (ЕНП, в т.ч. НДС)»; платёж в Казначейство — факт налогов; прогноз НДС с методикой."""
    from datetime import datetime, timezone
    from app.models import FinanceTransaction
    today = msk_today()
    with SessionLocal() as db:
        t = FinanceTransaction(direction="out", amount=Decimal("333000"), currency="RUB", booked_at=datetime.now(timezone.utc), status="posted",
                               counterparty_name="Казначейство России (ФНС России)", counterparty_inn="7727406020", purpose="ЕНП", idempotency_key=uuid.uuid4().hex)
        db.add(t)
        db.commit()
        tid = t.id
    try:
        d = c.get("/api/finance/plan/cash", headers=H(FD)).json()
        tax = next(r for r in d["rows"] if r["key"] == "out_tax")
        assert Decimal(tax["fact"][today.month - 1]) >= Decimal("333000")
        assert "22 %" in d["vat"]["method"] and isinstance(d["vat"]["rows"], list) and len(d["vat"]["months"]) == 12 and isinstance(d["vat"]["next12"], list)
    finally:
        with SessionLocal() as db:
            db.query(FinanceTransaction).filter_by(id=tid).delete()
            db.commit()


def test_pipeline_weights_refined_kp_and_contract(c):
    """Решение владельца 05.12 (вечер): 10 / 25 / 50 / 80 % — уточнённое КП (вторая редакция отправлена) 50 %, договор на согласовании 80 %;
    утверждённое, но не отправленное КП в прогноз не входит."""
    from app.models import KpDispatch
    cl = c.get("/api/refs/clients", headers=H(MGR)).json()[0]
    d1 = c.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": f"kp2-{uuid.uuid4().hex[:6]}"}).json()["id"]
    d2 = c.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": f"ctr-{uuid.uuid4().hex[:6]}"}).json()["id"]
    with SessionLocal() as db:
        db.get(Deal, d1).status = DealStatus.KP_SENT
        db.get(Deal, d2).status = DealStatus.CONTRACT
        for rev in (1, 2):
            db.add(KpDispatch(deal_id=d1, revision_no=rev, method="manual", dispatch_key=uuid.uuid4().hex))
        db.commit()
    fc = c.get("/api/finance/plan/forecast", headers=H(FD)).json()
    assert fc["weights"] == {"kp_sent": 0.1, "negotiation": 0.25, "kp_refined": 0.5, "contract": 0.8}
    from app.services.finance import plan as fp
    from app.services.finance import plan_explain as pe
    with SessionLocal() as db:
        rows = {r["url"].split("/")[2]: r for r in fp.pipeline_rows(db, pe._system_user(db))}
    assert rows[d1]["stage"] == "kp_refined" and rows[d1]["weight"] == 0.5
    assert rows[d2]["stage"] == "contract" and rows[d2]["weight"] == 0.8


def test_fx_ai_suggest_only_public_data(c, monkeypatch):
    """D-295: предложение бюджетного курса от ИИ — только ФД/ЗГД; в запрос уходят лишь курсы ЦБ; неправдоподобный курс отбрасывается."""
    from datetime import timedelta
    from app.models import FxRate
    from app.services import ai_gateway as gw
    from app.api import fin_plan
    today = date(1981, 4, 17)  # независимый период: другие тесты записывают синтетические курсы на сегодня
    monkeypatch.setattr(fin_plan, "msk_today", lambda: today)
    with SessionLocal() as db:
        for k in range(0, 60, 10):
            on = today - timedelta(days=k)
            for cur, rate in (("USD", "90"), ("CNY", "12.5")):
                if not db.query(FxRate).filter_by(currency=cur, on=on, source="cbr").first():
                    db.add(FxRate(currency=cur, on=on, rate=Decimal(rate), source="cbr"))
        db.commit()
    seen = {}

    class Fake:
        def complete_json(self, system, user):
            seen["user"] = user
            return {"USD": {"rate": 98.5, "comment": "запас на ослабление"}, "CNY": {"rate": 99, "comment": "ошибка"}}
    monkeypatch.setattr(gw, "llm_for", lambda db, uid, task: Fake())
    assert c.post("/api/finance/plan/fx-suggest", headers=H(CD)).status_code == 403
    r = c.post("/api/finance/plan/fx-suggest", headers=H(FD)).json()
    assert r["suggest"]["USD"]["rate"] == "98.5000" and "CNY" in r["dropped"]           # 99 для юаня — вне ±40 %, отброшено
    assert "cbr_monthly_avg" in seen["user"] and "Рудник" not in seen["user"]           # только курсы ЦБ, без данных компании
