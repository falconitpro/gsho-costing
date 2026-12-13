"""«Персонал», этап 4: ведомости (состав, дубли, получение), НДФЛ, вычеты, исполнительные документы (только синтетические данные).

Тесты ТЗ §12: № 3 (только hr_core / hr_cases без hr_writs — данных исполнительных документов нет ни в одном ответе),
№ 13 (дубль начисления, расхождение удержания, сроки НДФЛ), № 15 (в уведомлениях и журнале нет сумм и реквизитов);
идемпотентность и конфликт версий.
"""
import uuid
from datetime import date, timedelta

import pytest

from tests.test_api_flow import client, _ok, H, FD, MGR  # noqa: F401
from tests.test_hr_cases_stage1 import GD, PAYROLL, _hire, _setting, _step, _uid, org  # noqa: F401

CLERK = "office@example.com"   # делопроизводитель: на время теста — hr_core и hr_cases без hr_payroll и hr_writs
SECRET_ACC = "40817810000000000777"
SECRET_DOC = "ФС-0347-777"


def _ndfl_settings(client, emp):
    _setting(client, emp, "ndfl_notice_day", {"h1": 25, "h2": 3})
    _setting(client, emp, "ndfl_pay_day", {"h1": 28, "h2": 5})


def _writ_settings(client, emp):
    _setting(client, emp, "writ_transfer_days", {"days": 3})
    _setting(client, emp, "writ_return_days", {"days": 1})
    _setting(client, emp, "writ_limit_pct", {"general": 50, "priority": 70})
    _setting(client, emp, "subsistence_min", {"rub": 20000})


def _sheet(client, emp, kind, no, period="2034-02-01"):
    return _ok(client.post("/api/hr/ops/cases/sheet", headers=H(PAYROLL), json={"employer_id": emp, "period": period, "kind": kind,
                                                                               "ext_no": no, "ext_date": period, "headcount": 1}))


def _case(client, cid, who=PAYROLL):
    return _ok(client.get(f"/api/hr/ops/cases/{cid}", headers=H(who)))


def _wd(d: date) -> date:
    from app.calc.calendar import DEFAULT_CALENDAR as CAL
    while not CAL.is_workday(d):
        d += timedelta(days=1)
    return d


@pytest.fixture()
def clerk_hr(client, org):  # noqa: F811
    """Делопроизводитель с правами hr_core и hr_cases (чтение), без hr_payroll и hr_writs — на время теста."""
    uid = _uid(client, CLERK)
    ids = [client.post("/api/admin/access/overrides", headers=H(GD), json={"user_id": uid, "group": g, "level": 1, "comment": "тест этапа 4"}).json()["id"]
           for g in ("hr_core", "hr_cases")]
    _ok(client.put(f"/api/hr/scopes/{uid}", headers=H(GD), json={"employer_ids": [org["employer"]]}))
    yield uid
    for i in ids:
        client.delete(f"/api/admin/access/overrides/{i}", headers=H(GD))
    client.put(f"/api/hr/scopes/{uid}", headers=H(GD), json={"employer_ids": []})


def _pay_sheet(client, emp, kind, no, paid_on, period="2034-02-01", to=FD):
    s = _sheet(client, emp, kind, no, period)
    s = _ok(_step(client, PAYROLL, s, "review", result="ok"))
    s = _ok(_step(client, PAYROLL, s, "handover", handover_to=_uid(client, to), ext_date=paid_on))
    return _ok(_step(client, PAYROLL, s, "pay", ext_date=paid_on))


# ------------------------------------------------------------------ НДФЛ

def test_ndfl_route_deadlines_and_obligation(client, org, clerk_hr):  # noqa: F811
    emp = org["employer"]
    _ndfl_settings(client, emp)
    _setting(client, emp, "salary_pay_days", {"advance_day": 25, "salary_day": 10})
    # выплата аванса НДФЛ не открывает; выплата зарплаты — открывает дело за половину месяца выплаты
    _pay_sheet(client, emp, "advance", "А-02", "2034-02-24")
    assert not _ok(client.get(f"/api/hr/ops/ndfl?employer_id={emp}", headers=H(PAYROLL)))["items"]
    _pay_sheet(client, emp, "salary", "З-02", "2034-03-10")
    items = _ok(client.get(f"/api/hr/ops/ndfl?employer_id={emp}", headers=H(PAYROLL)))["items"]
    assert len(items) == 1 and items[0]["period"] == "2034-03-01" and items[0]["half"] == 1
    n = items[0]
    assert n["notice_due"] == str(_wd(date(2034, 3, 25))) and n["pay_due"] == str(_wd(date(2034, 3, 28)))   # 25.03.2034 — суббота
    assert n["notice_due"] == "2034-03-27" and n["number"].startswith("HR-Н-")
    # повторная выплата той же половины — то же дело; ручное открытие идемпотентно
    key = uuid.uuid4().hex
    a = _ok(client.post("/api/hr/ops/ndfl", headers={**H(PAYROLL), "Idempotency-Key": key}, json={"employer_id": emp, "period": "2034-03-01", "half": 1}))
    assert a["id"] == n["case_id"]
    # 23–31 декабря: уведомление и уплата — последний рабочий день года
    dec = _ok(client.post("/api/hr/ops/ndfl", headers=H(PAYROLL), json={"employer_id": emp, "period": "2034-12-01", "half": 2}))
    d = date(2034, 12, 31)
    from app.calc.calendar import DEFAULT_CALENDAR as CAL
    while not CAL.is_workday(d):
        d -= timedelta(days=1)
    assert dec["ndfl"]["pay_due"] == str(d) and dec["ndfl"]["notice_due"] == str(d)
    assert client.post("/api/hr/ops/ndfl", headers=H(MGR), json={"employer_id": emp, "period": "2034-04-01", "half": 1}).status_code == 403
    # удержано: без суммы — 422; без права «Оплата труда» — 403; сумма не попадает в карточку и историю
    c = _case(client, n["case_id"])
    assert _step(client, PAYROLL, c, "withheld", ext_no="ЗУП-НДФЛ-1", ext_date="2034-03-10").status_code == 422
    c = _ok(_step(client, PAYROLL, c, "withheld", ext_no="ЗУП-НДФЛ-1", ext_date="2034-03-10", amount=13013.13))
    assert "13013" not in str(c) and c["ndfl"]["has_amount"] and c["step"] == "notice"
    assert _ok(client.get(f"/api/hr/ops/ndfl/{n['id']}/amount", headers=H(PAYROLL)))["amount"] == "13013.13"
    assert client.get(f"/api/hr/ops/ndfl/{n['id']}/amount", headers=H(CLERK)).status_code == 403
    clerk_case = _case(client, n["case_id"], CLERK)
    assert "13013" not in str(clerk_case) and not clerk_case["ndfl"]["amount_visible"]
    from app.db import SessionLocal
    from app.models import FinanceObligation
    with SessionLocal() as db:
        o = db.query(FinanceObligation).filter_by(source_type="hr_ndfl", source_id=n["id"]).one()
        assert float(o.amount) == 13013.13 and o.counterparty_name_snapshot == "ФНС России (ЕНП)" and str(o.legal_due_on) == n["pay_due"]
    # уведомление позже срока — только с причиной
    late = str(date(2034, 3, 29))
    assert _step(client, PAYROLL, c, "notice", ext_no="КВ-1", ext_date=late).status_code == 422
    c = _ok(_step(client, PAYROLL, c, "notice", ext_no="КВ-1", ext_date=late, comment="Сбой ТКС, синтетика"))
    # конфликт версий: старая версия — 409
    assert _step(client, PAYROLL, {**c, "version": c["version"] - 1}, "pay", ext_no="ПП-1", ext_date="2034-03-28").status_code == 409
    c = _ok(_step(client, PAYROLL, c, "pay", ext_no="ПП-1", ext_date="2034-03-28"))
    assert c["status"] == "done"
    with SessionLocal() as db:
        o = db.query(FinanceObligation).filter_by(source_type="hr_ndfl", source_id=n["id"]).one()
        assert o.event_is_fact
    # закрытие месяца: открытое дело декабря без удержания блокирует свой месяц, март — чисто
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2034-12", headers=H(PAYROLL)))
    ndfl = next(x for x in st["checks"] if x["code"] == "ndfl")
    assert ndfl["state"] == "blocked" and "не внесено" in ndfl["items"][0]["text"]
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2034-03", headers=H(PAYROLL)))
    assert next(x for x in st["checks"] if x["code"] == "ndfl")["state"] == "ok"
    assert not any("HR-Н-" in i["text"] for x in st["checks"] if x["code"] == "cases" for i in x["items"])


def test_late_deduction_needs_recalc(client, org):  # noqa: F811
    emp, m = org["employer"], org["employment"]
    body = {"employment_id": m, "kind": "child", "basis": "application", "doc_no": "З-1", "doc_date": "2034-05-12",
            "received_on": "2034-05-12", "from_month": "2034-01-01"}
    key = uuid.uuid4().hex
    d = _ok(client.post("/api/hr/ops/deductions", headers={**H(PAYROLL), "Idempotency-Key": key}, json=body))
    again = _ok(client.post("/api/hr/ops/deductions", headers={**H(PAYROLL), "Idempotency-Key": key}, json=body))
    assert again["id"] == d["id"] and d["late"] and d["needs_recalc"]
    assert client.post("/api/hr/ops/deductions", headers=H(MGR), json=body).status_code == 403
    assert client.post("/api/hr/ops/deductions", headers=H(PAYROLL), json={**body, "basis": "ifns_notice", "doc_no": ""}).status_code == 422
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2034-05", headers=H(PAYROLL)))
    ndfl = next(x for x in st["checks"] if x["code"] == "ndfl")
    assert ndfl["state"] == "blocked" and "перерасчёт" in ndfl["items"][0]["text"]
    assert client.post(f"/api/hr/ops/deductions/{d['id']}/recalc", headers=H(PAYROLL),
                       json={"version": d["version"] + 5, "ext_no": "ПР-1", "ext_date": "2034-05-20"}).status_code == 409
    d = _ok(client.post(f"/api/hr/ops/deductions/{d['id']}/recalc", headers=H(PAYROLL),
                        json={"version": d["version"], "ext_no": "ПР-1", "ext_date": "2034-05-20"}))
    assert not d["needs_recalc"]
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2034-05", headers=H(PAYROLL)))
    assert next(x for x in st["checks"] if x["code"] == "ndfl")["state"] == "ok"


# ------------------------------------------------------------------ ведомости

def test_sheet_members_duplicates_and_receipt(client, org):  # noqa: F811
    emp, m = org["employer"], org["employment"]
    s1 = _sheet(client, emp, "advance", "А-1")
    s2 = _sheet(client, emp, "advance", "А-2")
    key = uuid.uuid4().hex
    s1 = _ok(client.put(f"/api/hr/ops/sheets/{s1['sheet']['id']}/members", headers={**H(PAYROLL), "Idempotency-Key": key},
                        json={"version": s1["version"], "employment_ids": [m]}))
    again = _ok(client.put(f"/api/hr/ops/sheets/{s1['sheet']['id']}/members", headers={**H(PAYROLL), "Idempotency-Key": key},
                           json={"version": s1["version"] - 1, "employment_ids": [m]}))
    assert again["version"] == s1["version"] and s1["sheet"]["members_count"] == 1
    assert client.put(f"/api/hr/ops/sheets/{s2['sheet']['id']}/members", headers=H(PAYROLL),
                      json={"version": s2["version"] - 1, "employment_ids": [m]}).status_code == 409   # конфликт версий
    s2 = _ok(client.put(f"/api/hr/ops/sheets/{s2['sheet']['id']}/members", headers=H(PAYROLL), json={"version": s2["version"], "employment_ids": [m]}))
    assert s2["sheet"]["dups"] and not s2["sheet"]["dups"][0]["ok"]
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2034-02", headers=H(PAYROLL)))
    sh = next(x for x in st["checks"] if x["code"] == "sheets")
    assert sh["state"] == "blocked" and sum("в двух ведомостях" in i["text"] for i in sh["items"]) == 1
    # дубль в авансе блокирует передачу на выплату
    s2 = _ok(_step(client, PAYROLL, s2, "review", result="ok"))
    fd = _uid(client, FD)
    assert _step(client, PAYROLL, s2, "handover", handover_to=fd, ext_date="2034-02-24").status_code == 409
    assert client.post(f"/api/hr/ops/sheets/{s2['sheet']['id']}/dup-ok", headers=H(PAYROLL),
                       json={"version": s2["version"], "employment_id": m, "reason": ""}).status_code == 422
    s2 = _ok(client.post(f"/api/hr/ops/sheets/{s2['sheet']['id']}/dup-ok", headers=H(PAYROLL),
                         json={"version": s2["version"], "employment_id": m, "reason": "Доплата аванса за совмещение"}))
    s2 = _ok(_step(client, PAYROLL, s2, "handover", handover_to=fd, ext_date="2034-02-24"))
    assert not s2["sheet"]["members_editable"]
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2034-02", headers=H(PAYROLL)))
    assert not any("в двух ведомостях" in i["text"] for x in st["checks"] if x["code"] == "sheets" for i in x["items"])
    # получение подтверждает только получатель; уведомление — без суммы
    sid = s2["sheet"]["id"]
    assert any(i["sheet_id"] == sid for i in _ok(client.get("/api/hr/ops/handover-inbox", headers=H(FD)))["items"])
    assert client.post(f"/api/hr/ops/sheets/{sid}/received", headers=H(PAYROLL)).status_code == 404
    _ok(client.post(f"/api/hr/ops/sheets/{sid}/received", headers=H(FD)))
    _ok(client.post(f"/api/hr/ops/sheets/{sid}/received", headers=H(FD)))   # повтор — без второй записи
    c = _case(client, s2["id"])
    assert c["sheet"]["received_by"] and sum(h["action"] == "received" for h in c["history"]) == 1
    assert not any(i["sheet_id"] == sid for i in _ok(client.get("/api/hr/ops/handover-inbox", headers=H(FD)))["items"])


# ------------------------------------------------------------------ исполнительные документы

def _writ(client, m, **kw):
    body = {"employment_id": m, "kind": "alimony", "source": "bailiff", "doc_kind": "writ", "received_on": "2034-01-15", "method": "share",
            "share_pct": 25, "secret": {"doc_no": SECRET_DOC, "doc_date": "2033-12-20", "issuer": "Синтетический районный суд",
                                        "proceeding_no": "ИП-1/34", "recipient": "Взыскатель Синтетический", "recipient_details": SECRET_ACC}}
    body.update(kw)
    return client.post("/api/hr/ops/writs", headers=H(PAYROLL), json=body)


def test_writs_rights_privacy_and_reconciliation(client, org, clerk_hr):  # noqa: F811
    emp, m = org["employer"], org["employment"]
    _writ_settings(client, emp)
    key = uuid.uuid4().hex
    w1 = _ok(_writ(client, m))
    assert _writ(client, m).status_code == 409                                    # тот же документ второй раз
    assert _writ(client, m, kind="other", keep_min=True, secret={"doc_no": "X-1", "doc_date": "2034-01-01"}).status_code == 200
    assert _writ(client, m, keep_min=True, secret={"doc_no": "X-2", "doc_date": "2034-01-01"}).status_code == 422   # ПМ — не по алиментам
    body = {"employment_id": m, "kind": "other", "source": "claimant", "doc_kind": "court_order", "received_on": "2034-01-20",
            "method": "debt", "share_pct": 50, "secret": {"doc_no": "СП-9", "doc_date": "2034-01-10", "debt_amount": "10000"}}
    w2 = _ok(client.post("/api/hr/ops/writs", headers={**H(PAYROLL), "Idempotency-Key": key}, json=body))
    assert _ok(client.post("/api/hr/ops/writs", headers={**H(PAYROLL), "Idempotency-Key": key}, json=body))["id"] == w2["id"]
    assert w1["number"].startswith("HR-И-")
    # список — без реквизитов; карточка — с ними и записью о просмотре без значений
    lst = _ok(client.get(f"/api/hr/ops/writs?employer_id={emp}", headers=H(PAYROLL)))
    assert SECRET_ACC not in str(lst) and SECRET_DOC not in str(lst) and len(lst["items"]) == 3
    full = _ok(client.get(f"/api/hr/ops/writs/{w1['id']}", headers=H(PAYROLL)))
    assert full["secret"]["recipient_details"] == SECRET_ACC
    # тест № 3: только hr_core / hr_cases — 403 и ни одного поля; менеджер без HR — 403
    for who in (CLERK, MGR):
        for url in (f"/api/hr/ops/writs?employer_id={emp}", f"/api/hr/ops/writs/{w1['id']}"):
            rr = client.get(url, headers=H(who))
            assert rr.status_code == 403 and SECRET_ACC not in rr.text and w1["number"] not in rr.text
    assert _writ(client, m, secret={"doc_no": "Z", "doc_date": "2034-01-01"}).status_code == 200   # PAYROLL может
    # сверка за февраль: доход после НДФЛ 100 000; алименты 25 % = 25 000; долг 50 % ограничен остатком 10 000
    _ok(client.post(f"/api/hr/ops/writs/{w1['id']}/months", headers=H(PAYROLL),
                    json={"period": "2034-02-01", "paid_on": "2034-03-10", "income": "100000", "withheld": "25000"}))
    k2 = uuid.uuid4().hex
    _ok(client.post(f"/api/hr/ops/writs/{w2['id']}/months", headers={**H(PAYROLL), "Idempotency-Key": k2},
                    json={"period": "2034-02-01", "paid_on": "2034-03-10", "income": "100000", "withheld": "5000"}))
    _ok(client.post(f"/api/hr/ops/writs/{w2['id']}/months", headers={**H(PAYROLL), "Idempotency-Key": k2},
                    json={"period": "2034-02-01", "paid_on": "2034-03-10", "income": "100000", "withheld": "5000"}))
    f2 = _ok(client.get(f"/api/hr/ops/writs/{w2['id']}", headers=H(PAYROLL)))
    mo = f2["months"][0]
    assert len(f2["months"]) == 1 and mo["due"] == "10000.00" and mo["has_diff"] and "ограничено остатком долга" in mo["notes"]
    assert mo["transfer_due"] == str(_wd(date(2034, 3, 13)))
    f1 = _ok(client.get(f"/api/hr/ops/writs/{w1['id']}", headers=H(PAYROLL)))
    assert f1["months"][0]["due"] == "25000.00" and not f1["months"][0]["has_diff"]
    # закрытие месяца: расхождение без причины и невнесённые документы — блокеры; без права — только число
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2034-02", headers=H(PAYROLL)))
    ded = next(x for x in st["checks"] if x["code"] == "deductions")
    assert ded["state"] == "blocked" and any(w2["number"] in i["text"] and "причину" in i["text"] for i in ded["items"])
    cl = client.get(f"/api/hr/ops/periods/{emp}/2034-02", headers=H(CLERK))
    if cl.status_code == 200:
        dd = next(x for x in cl.json()["checks"] if x["code"] == "deductions")
        assert dd["state"] == "blocked" and len(dd["items"]) == 1 and "HR-И-" not in cl.text and "Вопросов" in dd["items"][0]["text"]
    # превышение предела; конфликт версий; причина расхождения снимает блокер
    assert client.patch(f"/api/hr/ops/writs/{w2['id']}/months/{mo['id']}", headers=H(PAYROLL),
                        json={"version": mo["version"] + 3, "diff_reason": "x"}).status_code == 409
    _ok(client.patch(f"/api/hr/ops/writs/{w2['id']}/months/{mo['id']}", headers=H(PAYROLL),
                     json={"version": mo["version"], "withheld": "60000", "diff_reason": "Синтетика: проверка предела"}))
    mo = _ok(client.get(f"/api/hr/ops/writs/{w2['id']}", headers=H(PAYROLL)))["months"][0]
    assert mo["over_limit"]
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2034-02", headers=H(PAYROLL)))
    ded = next(x for x in st["checks"] if x["code"] == "deductions")
    assert any("больше предела" in i["text"] for i in ded["items"])
    _ok(client.patch(f"/api/hr/ops/writs/{w2['id']}/months/{mo['id']}", headers=H(PAYROLL),
                     json={"version": mo["version"], "withheld": "5000", "diff_reason": "Очерёдность по ЗУП"}))
    mo = _ok(client.get(f"/api/hr/ops/writs/{w2['id']}", headers=H(PAYROLL)))["months"][0]
    assert not mo["over_limit"] and mo["diff_reason"]
    # перечисление: без номера — 422; после — отметка
    assert client.patch(f"/api/hr/ops/writs/{w2['id']}/months/{mo['id']}", headers=H(PAYROLL),
                        json={"version": mo["version"], "transferred_on": "2034-03-11"}).status_code == 422
    _ok(client.patch(f"/api/hr/ops/writs/{w2['id']}/months/{mo['id']}", headers=H(PAYROLL),
                     json={"version": mo["version"], "transferred_on": "2034-03-11", "transfer_ref": "ПП-77"}))
    # окончание (увольнение) → вернуть не позднее следующего дня; уведомление без имени, сумм и реквизитов
    w1 = _ok(client.get(f"/api/hr/ops/writs/{w1['id']}", headers=H(PAYROLL)))
    w1 = _ok(client.post(f"/api/hr/ops/writs/{w1['id']}/end", headers=H(PAYROLL),
                         json={"version": w1["version"], "reason": "dismissal", "ended_on": "2034-03-31"}))
    assert w1["status"] == "ending" and w1["return_due"] == "2034-04-01"
    assert client.post(f"/api/hr/ops/writs/{w1['id']}/return", headers=H(PAYROLL),
                       json={"version": w1["version"], "returned_on": "2034-04-03", "ref": "РПО-1"}).status_code == 422   # позже срока без причины
    w1 = _ok(client.post(f"/api/hr/ops/writs/{w1['id']}/return", headers=H(PAYROLL),
                         json={"version": w1["version"], "returned_on": "2034-04-01", "ref": "РПО-1"}))
    assert w1["status"] == "ended"
    from app.db import SessionLocal
    from app.models import AuditLog, NotificationLog
    last = org["employee"]["last_name"]
    with SessionLocal() as db:
        notes = db.query(NotificationLog).filter(NotificationLog.text.like(f"%{w1['number']}%")).all()
        assert notes and all(last not in n.text and SECRET_ACC not in n.text and "25000" not in n.text for n in notes)
        logs = db.query(AuditLog).filter(AuditLog.entity.in_(("hr_writ", "hr_writ_month"))).all()
        assert logs and all(SECRET_ACC not in str(x.after) and SECRET_DOC not in str(x.after) and "100000" not in str(x.after) for x in logs)
        assert any(x.action == "view" and x.entity_id == w1["id"] for x in logs)


def test_termination_ends_writ_and_opens_ndfl(client, org):  # noqa: F811
    """Увольнение: выплата окончательного расчёта → дело НДФЛ; исполнительный документ → окончание, вернуть не позднее следующего дня.
    Дело «У» об удержаниях ничего не сообщает (кто ведёт увольнение без hr_writs — не узнает о документе)."""
    from tests.test_hr_stage3 import _term_order
    emp, m = org["employer"], org["employment"]
    _writ_settings(client, emp)
    _ndfl_settings(client, emp)
    _setting(client, emp, "termination_efs_workdays", {"days": 1})
    w = _ok(_writ(client, m, received_on=date.today().isoformat()))
    last = date.today() + timedelta(days=3)
    r = _ok(client.post(f"/api/hr/employments/{m}/events", headers=H(PAYROLL), json={"kind": "terminate", "effective_from": last.isoformat(),
                                                                                    "reason": "по собственному"}))
    te = next(x for x in r["employments"][0]["events"] if x["kind"] == "terminate")
    cid = _ok(client.get(f"/api/hr/ops/cases?kind=termination&employee_id={org['employee']['id']}", headers=H(PAYROLL)))["items"][0]["id"]
    c = _ok(_step(client, PAYROLL, _case(client, cid), "basis", ext_no="заявление", ext_date=date.today().isoformat()))
    _term_order(te["id"], emp)
    c = _ok(_step(client, PAYROLL, _case(client, cid), "order"))
    c = _ok(_step(client, PAYROLL, c, "efs", ext_no="КВ-1", ext_date=date.today().isoformat()))
    c = _ok(_step(client, PAYROLL, c, "balance", days=1))
    c = _ok(_step(client, PAYROLL, c, "zup", ext_no="УВ-1", ext_date=last.isoformat()))
    c = _ok(_step(client, PAYROLL, c, "pay", ext_date=last.isoformat(), amount=50000))
    assert "HR-И-" not in str(c) and SECRET_ACC not in str(c)
    w = _ok(client.get(f"/api/hr/ops/writs/{w['id']}", headers=H(PAYROLL)))
    assert w["status"] == "ending" and w["end_reason"] == "dismissal" and w["return_due"] == (last + timedelta(days=1)).isoformat()
    items = _ok(client.get(f"/api/hr/ops/ndfl?employer_id={emp}", headers=H(PAYROLL)))["items"]
    assert any(i["period"] == last.replace(day=1).isoformat() and i["half"] == (1 if last.day <= 22 else 2) for i in items)
