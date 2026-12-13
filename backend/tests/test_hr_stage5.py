"""«Персонал», этап 5 (ТЗ 6.8): кадровый учёт поверх кадровых событий и приказов (только синтетические данные).

Тесты ТЗ §12: № 1 (права: без hr_payroll условия оплаты не видны), № 3 (данные только по работодателям пользователя),
№ 19 (событие не переписывается: дата ЗУП и дата события раздельно), № 20 (ЕФС-1: «сформировано» ≠ «отправлено»),
№ 21 (бумажная книжка не создаётся автоматически), № 29 (идемпотентность), № 30 (конфликт версий).
"""
import uuid
from datetime import date, timedelta

import pytest

from tests.test_api_flow import client, _ok, H, MGR  # noqa: F401
from tests.test_hr_cases_stage1 import GD, PAYROLL, _hire, _setting, _step, _uid, org  # noqa: F401
from tests.test_hr_stage3 import _term_order

CLERK = "office@example.com"
LAWYER = "lawyer@example.com"
SECRET_PAY = "187654"


def _case(client, cid, who=PAYROLL):
    return _ok(client.get(f"/api/hr/ops/cases/{cid}", headers=H(who)))


def _wd_after(d: date, n: int) -> date:
    from app.calc.calendar import DEFAULT_CALENDAR as CAL
    return CAL.add_working_days(d, n)


def _contract_case(client, emp_id, kind="contract"):
    items = _ok(client.get(f"/api/hr/ops/cases?kind={kind}&employee_id={emp_id}", headers=H(PAYROLL)))["items"]
    return _case(client, items[-1]["id"]) if items else None


def _events(client, employer, employee_id):
    return _ok(client.get(f"/api/hr/ops/personnel/events?employer_id={employer}&employee_id={employee_id}", headers=H(PAYROLL)))


@pytest.fixture()
def clerk_ro(client, org):  # noqa: F811
    """Делопроизводитель: hr_core и hr_cases на чтение, без hr_payroll — на время теста."""
    uid = _uid(client, CLERK)
    ids = [client.post("/api/admin/access/overrides", headers=H(GD), json={"user_id": uid, "group": g, "level": 1, "comment": "тест этапа 5"}).json()["id"]
           for g in ("hr_core", "hr_cases")]
    _ok(client.put(f"/api/hr/scopes/{uid}", headers=H(GD), json={"employer_ids": [org["employer"]]}))
    yield uid
    for i in ids:
        client.delete(f"/api/admin/access/overrides/{i}", headers=H(GD))
    client.put(f"/api/hr/scopes/{uid}", headers=H(GD), json={"employer_ids": []})


def test_contract_route_pay_rights_and_lawyer_task(client, org, clerk_ro):  # noqa: F811
    e = org["employee"]
    c = _contract_case(client, e["id"])
    assert c and c["number"].startswith("HR-Д-") and c["contract"]["kind"] == "contract" and c["contract"]["status"] == "draft"
    start = date.fromisoformat(e["employments"][0]["start_date"])
    assert c["due_on"] == _wd_after(start, 3).isoformat()   # ст. 67 ТК: 3 рабочих дня со дня допуска
    assert _step(client, PAYROLL, c, "terms", ext_date=date.today().isoformat()).status_code == 422   # режим работы обязателен
    assert _step(client, PAYROLL, c, "terms", schedule="5/2", probation_months=7).status_code == 422   # ст. 70 ТК
    assert _step(client, PAYROLL, c, "terms", schedule="5/2", probation_months=4).status_code == 422   # больше 3 — только руководителям
    c = _ok(_step(client, PAYROLL, c, "terms", schedule="Пятидневка 8 ч", probation_months=3, pay={"salary": SECRET_PAY, "bonus": "по положению"}))
    k = c["contract"]
    assert k["has_pay"] and k["probation_months"] == 3 and c["step"] == "legal"
    # задача юристу — в «Задачах», без условий оплаты
    assert k["lawyer_task_id"]
    t = _ok(client.get(f"/api/work-tasks/{k['lawyer_task_id']}", headers=H(LAWYER)))
    assert "трудового договора" in t["title"] and SECRET_PAY not in str(t)
    assert SECRET_PAY not in str(c)   # ни в деле, ни в истории
    # без hr_payroll: признак есть, значения нет
    assert client.get(f"/api/hr/ops/personnel/contracts/{k['id']}/pay", headers=H(CLERK)).status_code == 403
    assert _ok(client.get(f"/api/hr/ops/personnel/contracts/{k['id']}/pay", headers=H(PAYROLL)))["pay"]["salary"] == SECRET_PAY
    assert SECRET_PAY not in str(_ok(client.get(f"/api/hr/ops/personnel/contracts?employer_id={org['employer']}", headers=H(CLERK))))
    c = _ok(_step(client, PAYROLL, c, "legal", ext_no="закл. 12", ext_date=date.today().isoformat()))
    # согласует руководитель подразделения или ЗГД — бухгалтер не может
    assert _step(client, PAYROLL, c, "approve", result="ok").status_code == 403
    c = _ok(_step(client, GD, c, "approve", result="issues", comment="уточнить режим"))
    assert c["step"] == "approve"   # замечания не закрывают шаг
    c = _ok(_step(client, GD, c, "approve", result="ok"))
    d0 = start.isoformat()
    assert _step(client, PAYROLL, c, "sign", ext_no="ТД-1", ext_date=d0).status_code == 422   # нужны даты подписи
    assert _step(client, PAYROLL, c, "sign", ext_no="ТД-1", ext_date=d0, employer_signed_on=(start - timedelta(days=1)).isoformat(),
                 employee_signed_on=d0).status_code == 422
    late = (start + timedelta(days=30)).isoformat()
    assert _step(client, PAYROLL, c, "sign", ext_no="ТД-1", ext_date=d0, employer_signed_on=late, employee_signed_on=late).status_code == 422
    c = _ok(_step(client, PAYROLL, c, "sign", ext_no="ТД-1", ext_date=d0, employer_signed_on=d0, employee_signed_on=d0))
    assert c["contract"]["status"] == "signed" and c["contract"]["number"] == "ТД-1"
    assert _step(client, PAYROLL, c, "archive").status_code == 422   # нужен скан
    up = _ok(client.post(f"/api/hr/ops/cases/{c['id']}/files", headers=H(PAYROLL), data={"step": "archive"},
                         files={"file": ("td.pdf", b"%PDF-1.4 synthetic", "application/pdf")}))
    c = _ok(_step(client, PAYROLL, up, "archive"))
    assert c["status"] == "done"
    # журнал — без значений
    from app.db import SessionLocal
    from app.models import AuditLog
    with SessionLocal() as db:
        rows = db.query(AuditLog).filter(AuditLog.entity == "hr_contract", AuditLog.entity_id == k["id"]).all()
        assert rows and SECRET_PAY not in str([(r.before, r.after, r.comment) for r in rows])
    # подписанный договор не отменяется
    assert client.post(f"/api/hr/ops/cases/{c['id']}/cancel", headers=H(PAYROLL), json={"version": c["version"], "reason": "x"}).status_code == 409


def test_amendment_zup_marks_and_month_close(client, org):  # noqa: F811
    emp, m, eid = org["employer"], org["employment"], org["employee"]["id"]
    # договор, заключённый до CRM, — «как есть»
    k = _ok(client.post("/api/hr/ops/personnel/contracts/existing", headers={**H(PAYROLL), "Idempotency-Key": "ex-" + org["tag"]},
                        json={"employment_id": m, "number": "ТД-7", "doc_date": "2020-01-10", "schedule": "5/2"}))
    k2 = _ok(client.post("/api/hr/ops/personnel/contracts/existing", headers={**H(PAYROLL), "Idempotency-Key": "ex-" + org["tag"]},
                         json={"employment_id": m, "number": "ТД-7", "doc_date": "2020-01-10"}))
    assert k2["id"] == k["id"] and k["source"] == "existing" and k["confirm_label"] == "подтверждено вручную"
    pos = _ok(client.post("/api/hr/positions", headers=H(GD), json={"employer_id": emp, "name": f"Ведущий {org['tag']}", "category": "specialist"}))
    eff = date(2033, 3, 15)
    r = _ok(client.post(f"/api/hr/employments/{m}/events", headers=H(PAYROLL), json={"kind": "transfer", "effective_from": eff.isoformat(),
                                                                                    "position_id": pos["id"]}))
    ev = next(x for x in r["employments"][0]["events"] if x["kind"] == "transfer")
    c = _contract_case(client, eid, "amendment")
    assert c["number"].startswith("HR-ДС-") and c["contract"]["parent_id"] == k["id"] and c["contract"]["version_no"] == 2
    assert c["due_on"] == eff.isoformat()   # ст. 72 ТК: до даты изменения
    assert _step(client, PAYROLL, c, "terms").status_code == 422   # что меняется — обязательно
    c = _ok(_step(client, PAYROLL, c, "terms", changes="Должность: ведущий инженер"))
    assert c["contract"]["changes"].startswith("Должность")
    # закрытие марта 2033: событие не проведено в ЗУП — блокирует
    chk = _ok(client.get(f"/api/hr/ops/periods/{emp}/2033-03", headers=H(PAYROLL)))
    z = next(x for x in chk["checks"] if x["code"] == "zup_events")
    assert z["state"] == "blocked" and "не проведено в ЗУП" in z["items"][0]["text"]
    # дата в ЗУП другая — только с причиной; событие не переписывается
    url = f"/api/hr/ops/personnel/events/{ev['id']}/zup"
    assert client.post(url, headers=H(PAYROLL), json={"doc_no": "КП-5", "posted_on": "2033-03-16", "zup_effective_from": "2033-03-16"}).status_code == 422
    assert client.post(url, headers=H(PAYROLL), json={"doc_no": "", "posted_on": "2033-03-16"}).status_code == 422
    key = {**H(PAYROLL), "Idempotency-Key": "z-" + org["tag"]}
    row = _ok(client.post(url, headers=key, json={"doc_no": "КП-5", "posted_on": "2033-03-16", "zup_effective_from": "2033-03-16",
                                                  "comment": "в ЗУП проведено со следующего дня"}))
    assert _ok(client.post(url, headers=key, json={"doc_no": "КП-5", "posted_on": "2033-03-16"}))["zup"]["id"] == row["zup"]["id"]
    assert row["zup_state"] == "diff" and row["effective_from"] == eff.isoformat() and row["zup"]["confirm_label"] == "подтверждено вручную"
    assert client.post(url, headers=H(PAYROLL), json={"doc_no": "КП-6", "posted_on": "2033-03-16"}).status_code == 409   # исправление — через отмену
    chk = _ok(client.get(f"/api/hr/ops/periods/{emp}/2033-03", headers=H(PAYROLL)))
    z = next(x for x in chk["checks"] if x["code"] == "zup_events")
    assert z["state"] == "ok" and z["items"] and z["items"][0].get("info")   # расхождение с причиной — к сведению
    assert client.post(url, headers=H(PAYROLL), json={"cancels_id": row["zup"]["id"]}).status_code == 422   # причина обязательна
    _ok(client.post(url, headers=H(PAYROLL), json={"cancels_id": row["zup"]["id"], "comment": "сторно в ЗУП"}))
    row = _ok(client.post(url, headers=H(PAYROLL), json={"doc_no": "КП-6", "posted_on": "2033-03-17"}))
    assert row["zup_state"] == "ok" and row["zup"]["doc_no"] == "КП-6"
    from app.db import SessionLocal
    from app.models import HrEventZup
    with SessionLocal() as db:
        assert db.query(HrEventZup).filter(HrEventZup.event_id == ev["id"]).count() == 3   # история только дописывается
    # отмена перевода: открытое допсоглашение отменяется, ЕФС-1 не отправлен → «не требуются»
    _ok(client.post(f"/api/hr/employments/{m}/events", headers=H(PAYROLL), json={"kind": "cancel", "cancels_id": ev["id"], "comment": "ошибка"}))
    assert _case(client, c["id"])["status"] == "cancelled"
    efs = _ok(client.get(f"/api/hr/ops/personnel/efs?employer_id={emp}", headers=H(PAYROLL)))
    assert next(i for i in efs if i["event_id"] == ev["id"])["status"] == "cancelled"
    # МЕНЕДЖЕР без доступа к «Персоналу» — 403
    assert client.get(f"/api/hr/ops/personnel/events?employer_id={emp}", headers=H(MGR)).status_code == 403


def test_efs_formed_is_not_sent_and_cancel_form(client, org):  # noqa: F811
    emp = org["employer"]
    _setting(client, emp, "efs_hire_workdays", {"days": 1})
    _setting(client, emp, "efs_transfer_day", {"day": 25})
    e = _hire(client, emp, org["tag"] + "e", start_days=-20)
    eid = e["id"]
    hire_on = date.fromisoformat(e["employments"][0]["start_date"])
    items = [i for i in _ok(client.get(f"/api/hr/ops/personnel/efs?employer_id={emp}", headers=H(PAYROLL))) if i["employee_id"] == eid]
    assert len(items) == 1 and items[0]["kind"] == "hire" and items[0]["status"] == "todo"
    i = items[0]
    assert i["due_on"] == _wd_after(hire_on, 1).isoformat() and i["due_from"] == "event" and i["overdue"]
    # просроченный ЕФС-1 блокирует закрытие месяца срока
    due = date.fromisoformat(i["due_on"])
    chk = _ok(client.get(f"/api/hr/ops/periods/{emp}/{due:%Y-%m}", headers=H(PAYROLL)))
    if due < date.today():
        assert next(x for x in chk["checks"] if x["code"] == "efs")["state"] == "blocked"
    u = f"/api/hr/ops/personnel/efs/{i['id']}"
    i = _ok(client.post(f"{u}/formed", headers=H(PAYROLL), json={"version": i["version"], "on": date.today().isoformat()}))
    assert i["status"] == "formed" and i["sent_on"] is None and i["overdue"]   # сформировано — ещё не отправлено
    assert client.post(f"{u}/sent", headers=H(PAYROLL), json={"version": i["version"], "on": date.today().isoformat()}).status_code == 422
    assert client.post(f"{u}/sent", headers=H(PAYROLL), json={"version": i["version"], "on": date.today().isoformat(),
                                                             "receipt_no": "К-1"}).status_code == 422   # позже срока — причина
    assert client.post(f"{u}/sent", headers=H(PAYROLL), json={"version": i["version"] - 1, "on": date.today().isoformat(),
                                                             "receipt_no": "К-1", "comment": "x"}).status_code == 409
    i = _ok(client.post(f"{u}/sent", headers=H(PAYROLL), json={"version": i["version"], "on": date.today().isoformat(), "receipt_no": "К-1",
                                                              "comment": "задержка кадрового приказа"}))
    assert i["status"] == "sent" and i["sent_by"] and i["confirm_label"] == "подтверждено вручную" and not i["overdue"]
    i = _ok(client.post(f"{u}/accepted", headers=H(PAYROLL), json={"version": i["version"], "on": date.today().isoformat()}))
    assert i["status"] == "accepted" and len(i["history"]) == 3
    # перевод: срок — 25-е следующего месяца (рабочий день); временный перевод и ставка — без ЕФС-1
    m = e["employments"][0]["id"]
    pos = _ok(client.post("/api/hr/positions", headers=H(GD), json={"employer_id": emp, "name": f"Старший {org['tag']}", "category": "specialist"}))
    eff = date.today() - timedelta(days=5)
    r = _ok(client.post(f"/api/hr/employments/{m}/events", headers=H(PAYROLL), json={"kind": "transfer", "effective_from": eff.isoformat(),
                                                                                    "position_id": pos["id"]}))
    tr = next(x for x in r["employments"][0]["events"] if x["kind"] == "transfer")
    _ok(client.post(f"/api/hr/employments/{m}/events", headers=H(PAYROLL), json={"kind": "rate", "effective_from": eff.isoformat(), "rate": 0.5}))
    items = [i for i in _ok(client.get(f"/api/hr/ops/personnel/efs?employer_id={emp}", headers=H(PAYROLL))) if i["employee_id"] == eid]
    assert len(items) == 2
    t = next(i for i in items if i["event_id"] == tr["id"])
    nm = date(eff.year + (eff.month == 12), eff.month % 12 + 1, 25)
    from app.calc.calendar import DEFAULT_CALENDAR as CAL
    while not CAL.is_workday(nm):
        nm += timedelta(days=1)
    assert t["kind"] == "transfer" and t["due_on"] == nm.isoformat()
    t = _ok(client.post(f"/api/hr/ops/personnel/efs/{t['id']}/sent", headers=H(PAYROLL), json={"version": t["version"], "on": date.today().isoformat(),
                                                                                              "receipt_no": "К-2"}))
    # отправленный перевод отменён — нужна отменяющая форма
    _ok(client.post(f"/api/hr/employments/{m}/events", headers=H(PAYROLL), json={"kind": "cancel", "cancels_id": tr["id"], "comment": "ошибка ввода"}))
    items = [i for i in _ok(client.get(f"/api/hr/ops/personnel/efs?employer_id={emp}", headers=H(PAYROLL))) if i["event_id"] == tr["id"]]
    assert {i["purpose"]: i["status"] for i in items} == {"report": "sent", "cancel": "todo"}


def test_work_books_never_auto_and_termination_issue(client, org):  # noqa: F811
    emp, eid, m = org["employer"], org["employee"]["id"], org["employment"]
    _setting(client, emp, "termination_efs_workdays", {"days": 1})
    reg = _ok(client.get(f"/api/hr/ops/personnel/books?employer_id={emp}", headers=H(PAYROLL)))
    row = next(r for r in reg if r["employee_id"] == eid)
    assert row["book"] is None and row["issues"] == ["Форма трудовой книжки не указана"]   # не создаётся автоматически
    from app.db import SessionLocal
    from app.models import HrWorkBook
    with SessionLocal() as db:
        assert db.query(HrWorkBook).filter(HrWorkBook.employer_id == emp).count() == 0
    assert client.post("/api/hr/ops/personnel/books", headers=H(PAYROLL), json={"employee_id": eid, "employer_id": emp, "form": "paper",
                                                                               "basis": "first_job"}).status_code == 422
    pay = _uid(client, PAYROLL)
    b = _ok(client.post("/api/hr/ops/personnel/books", headers=H(PAYROLL), json={"employee_id": eid, "employer_id": emp, "form": "paper",
                                                                                "basis": "application", "basis_ref": "заявл. 3",
                                                                                "chosen_on": "2020-12-01", "responsible_id": pay}))
    assert b["state"] == "not_received" and b["responsible"]
    assert client.post("/api/hr/ops/personnel/books", headers=H(PAYROLL), json={"employee_id": eid, "employer_id": emp, "form": "paper"}).status_code == 409
    u = f"/api/hr/ops/personnel/books/{b['id']}"
    assert client.post(f"{u}/moves", headers=H(PAYROLL), json={"kind": "issued", "on": date.today().isoformat()}).status_code == 409
    b = _ok(client.post(f"{u}/moves", headers={**H(PAYROLL), "Idempotency-Key": "mv-" + org["tag"]},
                        json={"kind": "received", "on": "2020-12-01", "storage": "Сейф отдела кадров"}))
    b = _ok(client.post(f"{u}/moves", headers={**H(PAYROLL), "Idempotency-Key": "mv-" + org["tag"]}, json={"kind": "received", "on": "2020-12-01"}))
    assert b["state"] == "on_hand" and b["storage"] == "Сейф отдела кадров" and len(b["moves"]) == 1
    ev = next(x for x in _events(client, emp, eid) if x["kind"] == "hire")
    b = _ok(client.post(f"{u}/entries", headers=H(PAYROLL), json={"event_id": ev["id"], "entry_no": "1", "entry_on": ev["effective_from"],
                                                                 "text": "Принят в отдел"}))
    assert b["entries"][0]["event_id"] == ev["id"]
    row = next(r for r in _ok(client.get(f"/api/hr/ops/personnel/books?employer_id={emp}", headers=H(PAYROLL))) if r["employee_id"] == eid)
    assert row["issues"] == []
    # увольнение: шаг «Трудовая книжка» → движение «выдана»; шаг ЕФС-1 → пункт ЕФС-1 принят
    last = date.today()
    r = _ok(client.post(f"/api/hr/employments/{m}/events", headers=H(PAYROLL), json={"kind": "terminate", "effective_from": last.isoformat(),
                                                                                    "reason": "по собственному"}))
    te = next(x for x in r["employments"][0]["events"] if x["kind"] == "terminate")
    row = next(r for r in _ok(client.get(f"/api/hr/ops/personnel/books?employer_id={emp}", headers=H(PAYROLL))) if r["employee_id"] == eid)
    assert any("не выдана" in s for s in row["issues"]) and any("увольнение" in s for s in row["issues"])
    c = _ok(client.get(f"/api/hr/ops/cases?kind=termination&employee_id={eid}", headers=H(PAYROLL)))["items"][0]
    c = _case(client, c["id"])
    c = _ok(_step(client, PAYROLL, c, "basis", ext_no="заявление", ext_date=last.isoformat()))
    _term_order(te["id"], emp)
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "order"))
    c = _ok(_step(client, PAYROLL, c, "efs", ext_no="КВ-77", ext_date=last.isoformat()))
    efs = next(i for i in _ok(client.get(f"/api/hr/ops/personnel/efs?employer_id={emp}", headers=H(PAYROLL))) if i["event_id"] == te["id"])
    assert efs["status"] == "accepted" and efs["receipt_no"] == "КВ-77" and efs["due_from"] == "order"
    c = _ok(_step(client, PAYROLL, c, "balance", days=0))
    c = _ok(_step(client, PAYROLL, c, "zup", ext_no="УВ-1", ext_date=last.isoformat()))
    c = _ok(_step(client, PAYROLL, c, "pay", ext_date=last.isoformat(), amount=1000))
    c = _ok(_step(client, PAYROLL, c, "book", ext_date=last.isoformat(), option="paper"))
    b = _ok(client.get(u, headers=H(PAYROLL)))
    assert b["state"] == "issued" and b["moves"][-1]["kind"] == "issued"
    row = next(r for r in _ok(client.get(f"/api/hr/ops/personnel/books?employer_id={emp}", headers=H(PAYROLL))) if r["employee_id"] == eid)
    assert not any("не выдана" in s for s in row["issues"])
    # электронная форма: записи в бумажную книжку не вносятся; обратно на бумажную нельзя
    e2 = _hire(client, emp, org["tag"] + "w")
    b2 = _ok(client.post("/api/hr/ops/personnel/books", headers=H(PAYROLL), json={"employee_id": e2["id"], "employer_id": emp, "form": "paper"}))
    u2 = f"/api/hr/ops/personnel/books/{b2['id']}"
    assert client.patch(u2, headers=H(PAYROLL), json={"version": b2["version"], "form": "electronic"}).status_code == 422
    assert client.patch(u2, headers=H(PAYROLL), json={"version": b2["version"] + 5, "storage": "x"}).status_code == 409
    b2 = _ok(client.patch(u2, headers=H(PAYROLL), json={"version": b2["version"], "form": "electronic", "basis_ref": "заявл. 9",
                                                       "chosen_on": date.today().isoformat()}))
    assert b2["form"] == "electronic" and b2["moves"][-1]["kind"] == "form"
    assert client.post(f"{u2}/entries", headers=H(PAYROLL), json={"entry_on": date.today().isoformat(), "text": "x"}).status_code == 409
    assert client.patch(u2, headers=H(PAYROLL), json={"version": b2["version"], "form": "paper"}).status_code == 409


def test_staffing_mismatch_org_orders_and_scope(client, org, clerk_ro):  # noqa: F811
    emp = org["employer"]
    d0 = (date.today() - timedelta(days=100)).isoformat()
    dep = _ok(client.post("/api/hr/departments", headers=H(GD), json={"employer_id": emp, "name": f"Цех {org['tag']}", "valid_from": d0}))
    pos = _ok(client.post("/api/hr/positions", headers=H(GD), json={"employer_id": emp, "name": f"Слесарь {org['tag']}", "category": "worker"}))
    pos2 = _ok(client.post("/api/hr/positions", headers=H(GD), json={"employer_id": emp, "name": f"Токарь {org['tag']}", "category": "worker"}))
    slot = _ok(client.post("/api/hr/staff-slots", headers=H(GD), json={"employer_id": emp, "department_id": dep["id"], "position_id": pos["id"],
                                                                       "fte": 1, "valid_from": d0}))
    chk = lambda **kw: _ok(client.post("/api/hr/ops/personnel/staffing/check", headers=H(PAYROLL), json={"employer_id": emp, **kw}))["warnings"]  # noqa: E731
    assert chk(staff_slot_id=slot["id"]) == []
    assert any("Ставок больше" in w for w in chk(staff_slot_id=slot["id"], rate=1.5))
    assert any("Нет штатной единицы" in w for w in chk(position_id=pos2["id"], department_id=dep["id"]))
    for tag in ("s1", "s2"):
        _ok(client.post("/api/hr/employees", headers=H(GD), json={"last_name": f"Штатов{tag}{org['tag']}", "first_name": "Т", "middle_name": "",
                                                                  "hire": {"employer_id": emp, "start_date": d0, "staff_slot_id": slot["id"]}}))
    rep = _ok(client.get(f"/api/hr/ops/personnel/staffing?employer_id={emp}", headers=H(PAYROLL)))
    assert rep["has_schedule"] and rep["over"] and rep["over"][0]["occupied"] == 2
    assert any("Нет штатной единицы" in s for r in rep["rows"] for s in r["issues"])   # сотрудник org без штатной единицы
    _ok(client.post(f"/api/hr/staff-slots/{slot['id']}/close", headers=H(GD), json={"valid_to": (date.today() - timedelta(days=2)).isoformat(),
                                                                                   "comment": "сокращение"}))
    assert any("закрыта" in w for w in chk(staff_slot_id=slot["id"]))
    # приказ по организации — черновик в Канцелярии, в «Персонале» — ссылка; повтор не создаёт дубль
    key = {**H(PAYROLL), "Idempotency-Key": "oo-" + org["tag"]}
    rows = _ok(client.post("/api/hr/ops/personnel/org-orders", headers=key, json={"employer_id": emp, "topic": "pvtr", "effective_on": "2027-01-01"}))
    rows = _ok(client.post("/api/hr/ops/personnel/org-orders", headers=key, json={"employer_id": emp, "topic": "pvtr"}))
    assert len(rows) == 1 and rows[0]["status"] == "draft" and rows[0]["url"].startswith("/office?doc=")
    from app.db import SessionLocal
    from app.models import OfficeDoc
    with SessionLocal() as db:
        d = db.get(OfficeDoc, rows[0]["office_doc_id"])
        assert d.kind == "order" and d.category == "od" and d.entity_id == emp
    assert client.post("/api/hr/ops/personnel/org-orders", headers=H(CLERK), json={"employer_id": emp, "topic": "bonus"}).status_code == 403
    # область работодателя: чужой работодатель — 404
    from tests.test_hr_cases_stage1 import _employer
    other = _employer(uuid.uuid4().hex[:6])
    assert client.get(f"/api/hr/ops/personnel/books?employer_id={other}", headers=H(CLERK)).status_code == 404
    # карточка сотрудника: события, договоры, книжка, ЕФС-1
    blk = _ok(client.get(f"/api/hr/ops/personnel/employee/{org['employee']['id']}", headers=H(CLERK)))
    assert blk["events"] and blk["contracts"] and blk["books"][0]["book"] is None and blk["efs"]
