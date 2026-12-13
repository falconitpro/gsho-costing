"""«Персонал», этап 3: график отпусков, увольнение, требования СФР (только синтетические данные).

График — сбор пожеланий → проект → согласование руководителями → приказ в Канцелярии → ознакомление; утверждённая версия не меняется,
изменение — новая версия с причиной. Отпуск вне графика — только с согласованием руководителя. Увольнение — дело по событию кадров,
отмена события отменяет дело. Требование СФР — позиции, ответ, отправка и квитанция — разные статусы; срок по рабочим дням.
"""
import uuid
from datetime import date, timedelta

from tests.test_api_flow import client, _ok, H, FD, MGR  # noqa: F401
from tests.test_hr_cases_stage1 import GD, PAYROLL, _hire, _setting, _sign, _step, _uid, org  # noqa: F401

YEAR = 2033


def _schedule(client, org):
    r = _ok(client.post("/api/hr/ops/vacation-schedules", headers=H(PAYROLL), json={"employer_id": org["employer"], "year": YEAR}))
    return r, r["schedule"]["id"]


def _sched(client, sid):
    return _ok(client.get(f"/api/hr/ops/vacation-schedules/{sid}", headers=H(PAYROLL)))


def _case(client, cid):
    return _ok(client.get(f"/api/hr/ops/cases/{cid}", headers=H(PAYROLL)))


def _add(client, sid, m, d1, d2, **kw):
    return client.post(f"/api/hr/ops/vacation-schedules/{sid}/items", headers=H(PAYROLL),
                       json={"employment_id": m, "date_from": d1, "date_to": d2, **kw})


def _approve_all(client, sid):
    for i in _sched(client, sid)["items"]:
        if not i["approved_at"]:
            _ok(client.post(f"/api/hr/ops/vacation-plan/{i['id']}/decision", headers=H(GD), json={"version": i["version"], "approve": True}))


def _approved(client, org, d1, d2):
    """Утверждённый график на YEAR с одной частью отпуска основного сотрудника."""
    c, sid = _schedule(client, org)
    _ok(_add(client, sid, org["employment"], d1, d2))
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "wishes"))
    c = _ok(_step(client, PAYROLL, c, "draft"))
    _approve_all(client, sid)
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "approve"))
    r = _ok(client.post(f"/api/hr/ops/cases/{c['id']}/order", headers=H(PAYROLL)))
    _sign(r["office_doc_id"])
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "order"))
    return c, sid


def test_vacation_schedule_full_route_and_revision(client, org):  # noqa: F811
    _setting(client, org["employer"], "vacation_schedule_days_before_year", {"days": 14})
    _setting(client, org["employer"], "vacation_notice_days_before", {"days": 14})
    m1 = org["employment"]
    e2 = _hire(client, org["employer"], org["tag"] + "b")
    m2 = e2["employments"][0]["id"]
    key = uuid.uuid4().hex
    c = _ok(client.post("/api/hr/ops/vacation-schedules", headers={**H(PAYROLL), "Idempotency-Key": key},
                        json={"employer_id": org["employer"], "year": YEAR}))
    again = _ok(client.post("/api/hr/ops/vacation-schedules", headers={**H(PAYROLL), "Idempotency-Key": key},
                            json={"employer_id": org["employer"], "year": YEAR}))
    assert again["id"] == c["id"] and c["number"].startswith("HR-Г-")
    assert c["due_on"] == f"{YEAR - 1}-12-17"                       # за две недели до нового года (ст. 123 ТК)
    assert client.post("/api/hr/ops/vacation-schedules", headers=H(PAYROLL), json={"employer_id": org["employer"], "year": YEAR}).status_code == 409
    assert client.post("/api/hr/ops/vacation-schedules", headers=H(MGR), json={"employer_id": org["employer"], "year": YEAR + 1}).status_code == 403
    sid = c["schedule"]["id"]
    # сбор пожеланий: без пожеланий и без причины — нельзя
    assert _step(client, PAYROLL, c, "wishes").status_code == 409
    _ok(_add(client, sid, m1, f"{YEAR}-07-04", f"{YEAR}-07-17", wish_from=f"{YEAR}-07-01", wish_to=f"{YEAR}-07-14", wish_note="летом"))
    assert _add(client, sid, m1, f"{YEAR}-07-10", f"{YEAR}-07-20").status_code == 409          # пересечение частей
    assert _add(client, sid, m1, f"{YEAR + 1}-01-10", f"{YEAR + 1}-01-20").status_code == 422  # другой год
    s = _ok(_add(client, sid, m1, f"{YEAR}-11-01", f"{YEAR}-11-07"))
    nov = next(i for i in s["items"] if i["date_from"] == f"{YEAR}-11-01")
    assert nov["days"] == 6                                        # 4 ноября — нерабочий праздник, в дни отпуска не входит
    assert client.post(f"/api/hr/ops/vacation-schedules/{sid}/exclusion", headers=H(PAYROLL),
                       json={"version": s["version"], "employment_id": m2, "reason": ""}).status_code == 200   # снять — без причины можно
    s = _sched(client, sid)
    s = _ok(client.post(f"/api/hr/ops/vacation-schedules/{sid}/exclusion", headers=H(PAYROLL),
                        json={"version": s["version"], "employment_id": m2, "reason": "отпуск по уходу за ребёнком"}))
    assert next(x for x in s["staff"] if x["employment_id"] == m2)["excluded"] == "отпуск по уходу за ребёнком"
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "wishes"))
    c = _ok(_step(client, PAYROLL, c, "draft"))
    assert c["step"] == "approve" and c["schedule"]["status"] == "draft"
    # согласование: руководитель не указан в оргструктуре — ЗГД; бухгалтер за него — только по служебной записке
    assert _step(client, PAYROLL, c, "approve").status_code == 409
    mine = _ok(client.get("/api/hr/ops/approvals", headers=H(GD)))
    rows = [x for x in mine if x.get("type") == "schedule" and x["case_id"] == c["id"]]
    assert len(rows) == 2
    jul = next(x for x in rows if x["date_from"] == f"{YEAR}-07-04")
    assert client.post(f"/api/hr/ops/vacation-plan/{jul['item_id']}/decision", headers=H(PAYROLL),
                       json={"version": jul["version"], "approve": True}).status_code == 422
    assert client.post(f"/api/hr/ops/vacation-plan/{jul['item_id']}/decision", headers=H(MGR),
                       json={"version": jul["version"], "approve": True}).status_code in (403, 404)
    _ok(client.post(f"/api/hr/ops/vacation-plan/{jul['item_id']}/decision", headers=H(PAYROLL),
                    json={"version": jul["version"], "approve": True, "ext_no": "СЗ-7", "ext_date": "2026-12-10"}))
    n = next(x for x in rows if x["date_from"] == f"{YEAR}-11-01")
    assert client.post(f"/api/hr/ops/vacation-plan/{n['item_id']}/decision", headers=H(GD),
                       json={"version": n["version"], "approve": False}).status_code == 422          # отказ — с причиной
    _ok(client.post(f"/api/hr/ops/vacation-plan/{n['item_id']}/decision", headers=H(GD), json={"version": n["version"], "approve": True}))
    s = _sched(client, sid)
    assert {i["approve_confirm"] for i in s["items"]} == {"crm", "manual"}
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "approve"))
    assert c["step"] == "order"
    # части меняются только до приказа
    i0 = s["items"][0]
    assert client.patch(f"/api/hr/ops/vacation-plan/{i0['id']}", headers=H(PAYROLL),
                        json={"version": i0["version"], "date_from": f"{YEAR}-07-05", "date_to": f"{YEAR}-07-18"}).status_code == 409
    assert _step(client, PAYROLL, c, "order").status_code == 409                # приказа нет
    r = _ok(client.post(f"/api/hr/ops/cases/{c['id']}/order", headers=H(PAYROLL)))
    doc = _ok(client.get(f"/api/office/docs/{r['office_doc_id']}", headers=H(GD)))
    assert doc["subject"] == f"Об утверждении графика отпусков на {YEAR} год" and doc["status"] == "draft"
    _sign(r["office_doc_id"])
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "order"))
    assert c["step"] == "ack" and c["schedule"]["status"] == "approved" and c["due_on"] == f"{YEAR - 1}-12-31"
    # ознакомление: у сотрудника нет входа в CRM — вручную, с датой и способом
    assert _step(client, PAYROLL, c, "ack").status_code == 409
    s = _sched(client, sid)
    assert client.post(f"/api/hr/ops/vacation-schedules/{sid}/ack", headers=H(PAYROLL),
                       json={"version": s["version"], "employment_id": m1, "ack_on": "2026-12-15"}).status_code == 422
    s = _ok(client.post(f"/api/hr/ops/vacation-schedules/{sid}/ack", headers=H(PAYROLL),
                        json={"version": s["version"], "employment_id": m1, "ack_on": date.today().isoformat(), "ack_ref": "лист ознакомления"}))
    assert all(i["ack_confirm"] == "manual" for i in s["items"])
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "ack"))
    assert c["status"] == "done" and c["progress"] == [5, 5]
    # утверждённый график не правится: новая версия — с причиной, одна за раз
    assert client.post(f"/api/hr/ops/vacation-schedules/{sid}/revise", headers=H(PAYROLL), json={"version": s["version"], "reason": ""}).status_code == 422
    c2 = _ok(client.post(f"/api/hr/ops/vacation-schedules/{sid}/revise", headers=H(PAYROLL),
                         json={"version": s["version"], "reason": "перенос по заявлению работника"}))
    assert client.post(f"/api/hr/ops/vacation-schedules/{sid}/revise", headers=H(PAYROLL),
                       json={"version": _sched(client, sid)["version"], "reason": "ещё"}).status_code == 409
    assert c2["step"] == "draft" and c2["schedule"]["version_no"] == 2 and c2["schedule"]["parent_id"] == sid
    sid2 = c2["schedule"]["id"]
    s2 = _sched(client, sid2)
    j2 = next(i for i in s2["items"] if i["date_from"] == f"{YEAR}-07-04")
    assert j2["approved_at"] and j2["ack_on"] and j2["changed"] is False       # копия с прежним согласованием и ознакомлением
    s2 = _ok(client.patch(f"/api/hr/ops/vacation-plan/{j2['id']}", headers=H(PAYROLL),
                          json={"version": j2["version"], "date_from": f"{YEAR}-08-01", "date_to": f"{YEAR}-08-14"}))
    j2 = next(i for i in s2["items"] if i["id"] == j2["id"])
    assert j2["changed"] and j2["was"]["date_from"] == f"{YEAR}-07-04" and not j2["approved_at"] and not j2["ack_on"]
    c2 = _ok(_step(client, PAYROLL, _case(client, c2["id"]), "draft"))
    assert c2["due_on"] == f"{YEAR}-07-18"                                       # 1 августа − 14 дней извещения
    _approve_all(client, sid2)
    c2 = _ok(_step(client, PAYROLL, _case(client, c2["id"]), "approve"))
    r2 = _ok(client.post(f"/api/hr/ops/cases/{c2['id']}/order", headers=H(PAYROLL)))
    doc2 = _ok(client.get(f"/api/office/docs/{r2['office_doc_id']}", headers=H(GD)))
    assert doc2["subject"].startswith("О внесении изменений в график отпусков") and "перенос по заявлению" in doc2["body"]
    _sign(r2["office_doc_id"])
    _ok(_step(client, PAYROLL, _case(client, c2["id"]), "order"))
    assert _sched(client, sid)["status"] == "superseded" and _sched(client, sid2)["status"] == "approved"
    lst = _ok(client.get(f"/api/hr/ops/vacation-schedules?employer_id={org['employer']}&year={YEAR}", headers=H(PAYROLL)))
    assert [x["version_no"] for x in lst["items"]] == [2, 1]
    assert client.get(f"/api/hr/ops/vacation-schedules/{sid2}", headers=H(MGR)).status_code == 403


def test_vacation_outside_schedule_needs_approval(client, org):  # noqa: F811
    _approved(client, org, f"{YEAR}-06-06", f"{YEAR}-06-20")
    m = org["employment"]
    _ok(client.post(f"/api/hr/ops/employees/{org['employee']['id']}/vacation-balance", headers=H(PAYROLL),
                    json={"employment_id": m, "days": 40, "as_of": date.today().isoformat()}))

    def vac(d1, d2):
        c = _ok(client.post("/api/hr/ops/cases/absence", headers=H(PAYROLL),
                            json={"kind": "vacation", "employment_id": m, "date_from": d1, "date_to": d2}))
        return _ok(_step(client, PAYROLL, c, "request", ext_no="З-1", ext_date=date.today().isoformat()))
    # по графику — шаг закрывается, в истории — ссылка на часть графика
    c = vac(f"{YEAR}-06-06", f"{YEAR}-06-12")
    c = _ok(_step(client, PAYROLL, c, "check"))
    assert c["history"][-1]["data"]["schedule"] == "match" and c["absence"]["by_schedule"] is True
    # вне графика — без согласования нельзя
    c = vac(f"{YEAR}-09-05", f"{YEAR}-09-09")
    assert _step(client, PAYROLL, c, "check").status_code == 409
    mine = _ok(client.get("/api/hr/ops/approvals", headers=H(GD)))
    it = next(x for x in mine if x.get("type") == "vacation" and x["case_id"] == c["id"])
    assert client.post(f"/api/hr/ops/cases/{c['id']}/deviation-decision", headers=H(MGR), json={"version": it["version"], "approve": True}).status_code == 404
    _ok(client.post(f"/api/hr/ops/cases/{c['id']}/deviation-decision", headers=H(GD), json={"version": it["version"], "approve": True}))
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "check"))
    assert c["step"] == "order" and c["absence"]["by_schedule"] is False
    # или по служебной записке — подтверждено вручную
    c = vac(f"{YEAR}-10-03", f"{YEAR}-10-05")
    c = _ok(_step(client, PAYROLL, c, "check", ext_no="СЗ-9", ext_date=date.today().isoformat()))
    assert c["history"][-1]["confirm"] == "manual"
    # отклонения видны в утверждённом графике
    s = next(x for x in _ok(client.get(f"/api/hr/ops/vacation-schedules?employer_id={org['employer']}", headers=H(PAYROLL)))["items"])
    full = _sched(client, s["id"])
    assert len(full["deviations"]) == 2 and full["items"][0]["usage"]["state"] in ("booked", "planned", "soon", "late")


def _term_order(event_id, employer_id):
    from app.db import SessionLocal
    from app.models import HrEventOrder, OfficeDoc
    with SessionLocal() as db:
        d = OfficeDoc(entity_id=employer_id, kind="order", category="hr", subject="Об увольнении", summary="", body="синтетический",
                      status="signed", number=f"ТС-{uuid.uuid4().hex[:4]}-у", signed_on=date.today(), files=[], history=[], comments=[],
                      pay_restricted=False, viewer_ids=[], planned_acks=[])
        db.add(d)
        db.flush()
        db.add(HrEventOrder(event_id=event_id, office_doc_id=d.id))
        db.commit()
        return d.id


def test_termination_case_route_and_cancel(client, org):  # noqa: F811
    _setting(client, org["employer"], "termination_efs_workdays", {"days": 1})
    m = org["employment"]
    last = date.today() + timedelta(days=3)
    r = _ok(client.post(f"/api/hr/employments/{m}/events", headers=H(PAYROLL), json={"kind": "terminate", "effective_from": last.isoformat(),
                                                                                    "reason": "по собственному"}))
    te = next(x for x in r["employments"][0]["events"] if x["kind"] == "terminate")
    cases = _ok(client.get(f"/api/hr/ops/cases?kind=termination&employee_id={org['employee']['id']}", headers=H(PAYROLL)))["items"]
    assert len(cases) == 1 and cases[0]["number"].startswith("HR-У-") and cases[0]["due_on"] == last.isoformat()
    c = _case(client, cases[0]["id"])
    assert client.post("/api/hr/ops/terminations", headers=H(PAYROLL), json={"event_id": te["id"]}).status_code == 409   # одно дело на событие
    c = _ok(_step(client, PAYROLL, c, "basis", ext_no="заявление", ext_date=date.today().isoformat()))
    assert _step(client, PAYROLL, c, "order").status_code == 409                # приказа нет
    _term_order(te["id"], org["employer"])
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "order"))
    from app.calc.calendar import DEFAULT_CALENDAR as CAL
    assert c["step"] == "efs" and c["due_on"] == CAL.add_working_days(date.today(), 1).isoformat()
    assert c["history"][-1]["confirm"] == "crm"
    c = _ok(_step(client, PAYROLL, c, "efs", ext_no="КВ-1", ext_date=date.today().isoformat()))
    assert _step(client, PAYROLL, c, "balance").status_code == 422
    c = _ok(_step(client, PAYROLL, c, "balance", days=3.5))
    assert c["termination"]["comp_days"] == 3.5
    c = _ok(_step(client, PAYROLL, c, "zup", ext_no="УВ-1", ext_date=last.isoformat()))
    assert _step(client, PAYROLL, c, "pay", ext_date=(last + timedelta(days=2)).isoformat()).status_code == 422   # позже — с причиной
    c = _ok(_step(client, PAYROLL, c, "pay", ext_date=last.isoformat(), amount=123456.78))
    assert c["termination"]["amount"] == "123456.78" and c["termination"]["finance_obligation_id"]
    assert "123456" not in str(_ok(client.get(f"/api/hr/ops/cases/{c['id']}", headers=H(PAYROLL)))["history"])
    assert _step(client, PAYROLL, c, "book", ext_date=last.isoformat(), option="x").status_code == 422
    c = _ok(_step(client, PAYROLL, c, "book", ext_date=last.isoformat(), option="std"))
    up = _ok(client.post(f"/api/hr/ops/cases/{c['id']}/files", headers=H(PAYROLL), data={"step": "archive"},
                         files={"file": ("scan.pdf", b"%PDF-1.4 synthetic", "application/pdf")}))
    c = _ok(_step(client, PAYROLL, up, "archive"))
    assert c["status"] == "done" and c["progress"] == [8, 8]
    # второе увольнение отменено в кадрах — открытое дело отменяется с причиной
    e2 = _hire(client, org["employer"], org["tag"] + "t")
    m2 = e2["employments"][0]["id"]
    r = _ok(client.post(f"/api/hr/employments/{m2}/events", headers=H(GD), json={"kind": "terminate", "effective_from": last.isoformat(), "reason": "соглашение"}))
    te2 = next(x for x in r["employments"][0]["events"] if x["kind"] == "terminate")
    _ok(client.post(f"/api/hr/employments/{m2}/events", headers=H(GD), json={"kind": "cancel", "cancels_id": te2["id"], "comment": "работник передумал"}))
    c2 = _ok(client.get(f"/api/hr/ops/cases?status=cancelled&kind=termination&employee_id={e2['id']}", headers=H(PAYROLL)))["items"]
    assert len(c2) == 1
    assert isinstance(_ok(client.get("/api/hr/ops/terminations/missing", headers=H(PAYROLL)))["items"], list)


def test_sfr_request_route(client, org):  # noqa: F811
    emp = org["employer"]
    _setting(client, emp, "sfr_answer_workdays", {"docs": 10, "efs_fix": 5, "sick": 10, "other": 10})
    _setting(client, emp, "sfr_notice_workdays", {"days": 1})
    _setting(client, emp, "sfr_mail_workdays", {"days": 6})
    from app.calc.calendar import DEFAULT_CALENDAR as CAL
    posted = date(2032, 3, 1)
    body = {"employer_id": emp, "kind": "docs", "req_no": "123-СФР", "req_date": "2032-02-26", "channel": "mail", "posted_on": posted.isoformat(),
            "items": ["Приказы о приёме", "Расчётные листки"]}
    assert client.post("/api/hr/ops/sfr", headers=H(PAYROLL), json={**body, "items": []}).status_code == 422
    c = _ok(client.post("/api/hr/ops/sfr", headers=H(PAYROLL), json=body))
    rec = CAL.add_working_days(posted, 6)
    assert c["number"].startswith("HR-С-") and c["sfr"]["received_on"] == rec.isoformat()
    assert c["due_on"] == CAL.add_working_days(rec, 10).isoformat()
    assert client.post("/api/hr/ops/sfr", headers=H(PAYROLL), json=body).status_code == 409             # дубль номера и даты
    assert client.post("/api/hr/ops/sfr", headers=H(MGR), json={**body, "req_no": "x"}).status_code == 403
    assert _step(client, PAYROLL, c, "collect").status_code == 409
    a, b = c["sfr"]["items"]
    assert client.patch(f"/api/hr/ops/sfr-items/{a['id']}", headers=H(PAYROLL), json={"version": a["version"], "state": "ready"}).status_code == 422
    assert client.patch(f"/api/hr/ops/sfr-items/{b['id']}", headers=H(PAYROLL), json={"version": b["version"], "state": "dropped"}).status_code == 422
    _ok(client.patch(f"/api/hr/ops/sfr-items/{a['id']}", headers=H(PAYROLL), json={"version": a["version"], "state": "ready", "remark": "копии в папке"}))
    _ok(client.patch(f"/api/hr/ops/sfr-items/{b['id']}", headers=H(PAYROLL), json={"version": b["version"], "state": "dropped", "remark": "запрошены ошибочно"}))
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "collect"))
    assert _step(client, PAYROLL, c, "answer").status_code == 422               # нужен файл ответа
    up = _ok(client.post(f"/api/hr/ops/cases/{c['id']}/files", headers=H(PAYROLL), data={"step": "answer"},
                         files={"file": ("answer.pdf", b"%PDF-1.4 synthetic", "application/pdf")}))
    c = _ok(_step(client, PAYROLL, up, "answer"))
    assert c["sfr"]["answer_status"] == "ready" and c["sfr"]["answer_label"] == "ответ готов, не отправлен"
    late = CAL.add_working_days(rec, 12).isoformat()
    assert _step(client, PAYROLL, c, "send", ext_date=late, option="tks").status_code == 422   # позже срока — с причиной
    c = _ok(_step(client, PAYROLL, c, "send", ext_date=rec.isoformat(), option="tks"))
    assert c["sfr"]["answer_status"] == "sent"
    c = _ok(_step(client, PAYROLL, c, "receipt", result="rejected", comment="нет подписи"))
    assert c["step"] == "answer" and c["sfr"]["answer_status"] == "rejected"
    c = _ok(_step(client, PAYROLL, c, "answer"))
    c = _ok(_step(client, PAYROLL, c, "send", ext_date=rec.isoformat(), option="tks"))
    assert _step(client, PAYROLL, c, "receipt", result="accepted").status_code == 422
    c = _ok(_step(client, PAYROLL, c, "receipt", result="accepted", ext_no="КВ-77", ext_date=rec.isoformat()))
    assert c["status"] == "done" and c["sfr"]["answer_status"] == "accepted"


def test_sfr_sick_hidden_and_period_block(client, org):  # noqa: F811
    emp = org["employer"]
    _setting(client, emp, "sfr_answer_workdays", {"docs": 10, "efs_fix": 5, "sick": 10, "other": 10})
    _setting(client, emp, "sfr_notice_workdays", {"days": 1})
    c = _ok(client.post("/api/hr/ops/sfr", headers=H(PAYROLL), json={"employer_id": emp, "kind": "sick", "req_no": "П-1", "req_date": "2026-11-02",
                                                                    "channel": "tks", "received_on": "2026-11-02", "items": ["Сведения по ЭЛН"]}))
    assert client.post("/api/hr/ops/sfr", headers=H(FD), json={"employer_id": emp, "kind": "sick", "req_no": "П-2", "req_date": "2026-11-02",
                                                               "channel": "tks", "received_on": "2026-11-02", "items": ["x"]}).status_code == 403
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2026-11", headers=H(PAYROLL)))
    sfr = next(x for x in st["checks"] if x["code"] == "sfr")
    assert sfr["state"] == "blocked" and c["number"] in sfr["items"][0]["text"]
    # уведомление о невозможности ответить в срок с новым сроком снимает просрочку
    c = _ok(client.post(f"/api/hr/ops/cases/{c['id']}/sfr-notice", headers=H(PAYROLL),
                        json={"version": c["version"], "notice_on": "2026-11-03", "extended_to": "2027-01-29", "ref": "ТКС-5"}))
    assert c["due_on"] == "2027-01-29"
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2026-11", headers=H(PAYROLL)))
    assert next(x for x in st["checks"] if x["code"] == "sfr")["state"] == "ok"
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2026-12", headers=H(PAYROLL)))
    vs = next(x for x in st["checks"] if x["code"] == "vacation_schedule")
    assert vs["state"] == "blocked" and "2027" in vs["title"]


def test_employee_plan_list(client, org):  # noqa: F811
    _approved(client, org, f"{YEAR}-06-06", f"{YEAR}-06-20")
    r = _ok(client.get(f"/api/hr/ops/vacation-plan?employee_id={org['employee']['id']}", headers=H(PAYROLL)))
    assert len(r["items"]) == 1 and r["items"][0]["year"] == YEAR and r["items"][0]["usage"]["state"] == "planned"
    assert client.get(f"/api/hr/ops/vacation-plan?employee_id={org['employee']['id']}", headers=H(MGR)).status_code == 403


def test_schedule_blocks_terminated_employee(client, org):  # noqa: F811
    e2 = _hire(client, org["employer"], org["tag"] + "q")
    m2 = e2["employments"][0]["id"]
    c, sid = _schedule(client, org)
    _ok(_add(client, sid, org["employment"], f"{YEAR}-05-10", f"{YEAR}-05-23"))
    _ok(_add(client, sid, m2, f"{YEAR}-06-07", f"{YEAR}-06-20"))
    c = _ok(_step(client, PAYROLL, _case(client, c["id"]), "wishes"))
    # увольнение до начала года — часть отпуска остаётся в проекте, CRM помечает её и не пускает дальше
    _ok(client.post(f"/api/hr/employments/{m2}/events", headers=H(PAYROLL),
                    json={"kind": "terminate", "effective_from": (date.today() + timedelta(days=5)).isoformat(), "reason": "по собственному"}))
    s = _sched(client, sid)
    assert next(i for i in s["items"] if i["employment_id"] == m2)["outside"] is True
    r = _step(client, PAYROLL, c, "draft")
    assert r.status_code == 409 and "не работают" in r.json()["detail"]
    i = next(i for i in s["items"] if i["employment_id"] == m2)
    _ok(client.post(f"/api/hr/ops/vacation-plan/{i['id']}/remove", headers=H(PAYROLL), json={"version": i["version"], "reason": "увольнение"}))
    _ok(_step(client, PAYROLL, _case(client, c["id"]), "draft"))
