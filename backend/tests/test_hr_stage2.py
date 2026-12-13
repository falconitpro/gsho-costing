"""«Персонал», этап 2: командировки, авансовые отчёты, табели (только синтетические данные).

Командировка — маршрут с согласованием руководителем (или ЗГД), приказом Канцелярии, ЗУП и подотчётом в Финансах;
пересечения с отпуском и больничным — 409, выходные — предупреждение. Авансовый отчёт — создаётся сам после возвращения,
документы с отметками, итог к возврату/доплате — только с правом «Подотчётные суммы». Табели — версии файлов без дублей,
расхождения, комплектность месяца; закрытие месяца — новые блокеры.
"""
import uuid
from datetime import date, timedelta

from tests.test_api_flow import client, _ok, H, FD, MGR  # noqa: F401

OFFICE = "office@example.com"   # делопроизводитель: без доступа к делам «Персонала»
from tests.test_hr_cases_stage1 import GD, PAYROLL, _hire, _setting, _sign, _step, _uid, org  # noqa: F401

D = lambda s: date.fromisoformat(s)  # noqa: E731


def _trip(client, org, d1="2032-05-10", d2="2032-05-14", who=PAYROLL, **kw):
    return client.post("/api/hr/ops/cases/trip", headers={**H(who), **kw.pop("headers", {})},
                       json={"employment_id": org["employment"], "date_from": d1, "date_to": d2, "destination": "г. Пермь, рудник",
                             "purpose": "Пусконаладка синтетической машины", **kw})


def _route(client, org):
    emp = org["employer"]
    _setting(client, emp, "per_diem_rub", {"rub": 700})
    _setting(client, emp, "advance_report_days", {"days": 3})
    assert client.get("/api/hr/ops/cases?kind=trip", headers=H(MGR)).status_code == 403
    key = uuid.uuid4().hex
    c = _ok(_trip(client, org, headers={"Idempotency-Key": key}))
    assert _ok(_trip(client, org, headers={"Idempotency-Key": key}))["id"] == c["id"]           # повтор — не дубль
    assert c["number"].startswith("HR-К-") and c["trip"]["days"] == 5 and c["absence"]["kind_label"] == "Командировка"
    assert c["trip"]["approver"] and "ЗГД" in c["history"][-1]["comment"]                       # руководителя нет — ЗГД
    assert c["trip"]["weekend_days"] == []
    # пересечения: другая командировка, отпуск — 409; выходные — только предупреждение
    assert _trip(client, org, "2032-05-12", "2032-05-20").status_code == 409
    assert client.post("/api/hr/ops/cases/absence", headers=H(PAYROLL), json={"kind": "vacation", "employment_id": org["employment"],
                                                                             "date_from": "2032-05-14", "date_to": "2032-05-20"}).status_code == 409
    w = _ok(_trip(client, org, "2032-06-05", "2032-06-07"))
    assert len(w["trip"]["weekend_days"]) >= 2
    # согласование: бухгалтер за руководителя — только с датой и номером записки
    c = _ok(_step(client, PAYROLL, c, "request", ext_no="СЗ-1", ext_date="2032-05-01"))
    assert _step(client, PAYROLL, c, "approve").status_code == 422
    c = _ok(_step(client, PAYROLL, c, "approve", ext_no="СЗ-1/с", ext_date="2032-05-02"))
    assert c["history"][-1]["confirm"] == "manual"
    r = _ok(client.post(f"/api/hr/ops/cases/{c['id']}/order", headers=H(PAYROLL)))
    _sign(r["office_doc_id"])
    c = _ok(_step(client, PAYROLL, r["case"], "order"))
    c = _ok(_step(client, PAYROLL, c, "ack", ext_no="ЭКДО-1", ext_date="2032-05-05"))
    c = _ok(_step(client, PAYROLL, c, "zup", ext_no="ЗУП-К1", ext_date="2032-05-06"))
    # подотчёт: без суммы и без причины — нет; с суммой — обязательство в Финансах, сумма зашифрована
    assert c["step"] == "advance" and _step(client, PAYROLL, c, "advance").status_code == 422
    c = _ok(_step(client, PAYROLL, c, "advance", amount=45000.5, ext_date="2032-05-07"))
    assert c["trip"]["advance"] == "45000.50" and c["trip"]["per_diem"] == "3500.00"            # 5 дн. × 700 по настройке
    from app.db import SessionLocal
    from app.models import AuditLog, FinanceObligation, HrTrip
    with SessionLocal() as db:
        t = db.get(HrTrip, c["trip"]["id"])
        assert "45000" not in t.advance_enc
        o = db.query(FinanceObligation).filter_by(source_type="hr_trip", source_id=t.id).one()
        assert float(o.amount) == 45000.5 and o.direction == "out" and o.nature == "operational" and o.legal_due_on == D("2032-05-07")
        logs = db.query(AuditLog).filter(AuditLog.entity_id == c["id"]).all()
        assert all("45000" not in str(x.after) for x in logs)
    # возвращение позже плана: даты отсутствия обновлены, отчёт создан сам, срок — 3 рабочих дня
    c = _ok(_step(client, PAYROLL, c, "return", ext_date="2032-05-15"))
    assert c["status"] == "done" and c["absence"]["date_to"] == "2032-05-15" and c["trip"]["report_case_id"]
    rep = _ok(client.get(f"/api/hr/ops/cases/{c['trip']['report_case_id']}", headers=H(PAYROLL)))
    assert rep["number"].startswith("HR-А-") and rep["report"]["issued"] == "45000.50" and rep["due_on"] == "2032-05-19"
    assert len(rep["report"]["docs"]) == 4
    return rep


def test_trip_route_finance_and_report(client, org):  # noqa: F811
    _route(client, org)


def test_advance_report_docs_and_rights(client, org):  # noqa: F811
    rep = _route(client, org)
    # без права «Подотчётные суммы» суммы не видны: делопроизводителю дела не видны вовсе, а праву hr_cases без hr_imprest — без сумм
    from app.db import SessionLocal
    from app.services import hr_trips as ht
    assert _step(client, PAYROLL, rep, "docs").status_code == 409                           # документы не получены
    docs = rep["report"]["docs"]
    for d in docs[:3]:
        assert client.post(f"/api/hr/ops/docs/{d['id']}", headers=H(PAYROLL), json={"version": d["version"], "state": "ok"}).status_code == 409
        rep = _ok(client.post(f"/api/hr/ops/docs/{d['id']}", headers=H(PAYROLL), json={"version": d["version"], "state": "received"}))
    d4 = docs[3]
    assert client.post(f"/api/hr/ops/docs/{d4['id']}", headers=H(PAYROLL), json={"version": 1, "state": "dropped"}).status_code == 422
    rep = _ok(client.post(f"/api/hr/ops/docs/{d4['id']}", headers=H(PAYROLL), json={"version": 1, "state": "dropped", "remark": "Чеков нет — оплата картой компании"}))
    rep = _ok(_step(client, PAYROLL, rep, "docs"))
    assert rep["step"] == "check"
    cur = {d["id"]: d for d in rep["report"]["docs"]}
    d1, d2, d3 = [cur[d["id"]] for d in docs[:3]]
    rep = _ok(client.post(f"/api/hr/ops/docs/{d1['id']}", headers=H(PAYROLL), json={"version": d1["version"], "state": "ok", "amount": 20000}))
    rep = _ok(client.post(f"/api/hr/ops/docs/{d2['id']}", headers=H(PAYROLL), json={"version": d2["version"], "state": "issues", "remark": "Нет посадочного"}))
    assert _step(client, PAYROLL, rep, "check").status_code == 409                          # замечание блокирует
    d2 = next(d for d in rep["report"]["docs"] if d["id"] == d2["id"])
    rep = _ok(client.post(f"/api/hr/ops/docs/{d2['id']}", headers=H(PAYROLL), json={"version": d2["version"], "state": "ok"}))
    rep = _ok(client.post(f"/api/hr/ops/docs/{d3['id']}", headers=H(FD), json={"version": d3["version"], "state": "ok", "amount": 30000}))
    assert client.post(f"/api/hr/ops/docs/{d3['id']}", headers=H(PAYROLL), json={"version": d3["version"], "state": "ok"}).status_code == 409   # старая версия
    rep = _ok(_step(client, PAYROLL, rep, "check"))
    assert rep["report"]["result"] == "extra" and rep["report"]["balance"] == "4999.50"      # 50 000 − 45 000,50 — доплата
    rep = _ok(_step(client, PAYROLL, rep, "register", ext_no="АО-17", ext_date="2032-05-20"))
    assert rep["history"][-1]["confirm_label"] == "подтверждено вручную"
    rep = _ok(_step(client, PAYROLL, rep, "settle", ext_date="2032-05-25"))
    from app.models import FinanceObligation
    with SessionLocal() as db:
        o = db.query(FinanceObligation).filter_by(source_type="hr_advance_report", source_id=rep["report"]["id"]).one()
        assert float(o.amount) == 4999.5 and o.direction == "out"
    # история документов — в истории дела (только добавление)
    assert sum(1 for h in rep["history"] if h["action"] == "doc") >= 7
    # пользователь с hr_cases, но без hr_imprest — суммы не отдаются
    class U:
        id = "x"
        def can(self, g, lvl=1):
            return g == "hr_cases"
    with SessionLocal() as db:
        from app.models import HrCase
        out = ht.extra_out(db, U(), db.get(HrCase, rep["id"]), True, {})
        assert "issued" not in out["report"] and all("amount" not in d for d in out["report"]["docs"]) and not out["report"]["money_visible"]
    assert client.get(f"/api/hr/ops/cases/{rep['id']}", headers=H(OFFICE)).status_code == 403


def test_report_without_trip_and_auto_and_escalation(client, org):  # noqa: F811
    assert client.post("/api/hr/ops/cases/advance-report", headers=H(PAYROLL), json={"employment_id": org["employment"], "basis": ""}).status_code == 422
    r = _ok(client.post("/api/hr/ops/cases/advance-report", headers=H(PAYROLL),
                        json={"employment_id": org["employment"], "basis": "Хозяйственные расходы: канцтовары", "issued": 1500}))
    assert r["report"]["trip_id"] is None and r["report"]["issued"] == "1500.00" and len(r["report"]["docs"]) == 1
    # командировка закончилась, возвращение не отмечено — отчёт создаётся сам; просрочка — напоминание и эскалация
    _setting(client, org["employer"], "advance_report_days", {"days": 3})
    d1 = date.today() - timedelta(days=20)
    c = _ok(_trip(client, org, d1.isoformat(), (d1 + timedelta(days=2)).isoformat()))
    from app.db import SessionLocal
    from app.models import HrCase, HrTrip, NotificationLog as Notification
    from app.services import hr_case_watch, hr_trips as ht
    with SessionLocal() as db:
        assert ht.auto_reports(db, date.today()) >= 1
        db.commit()
        t = db.query(HrTrip).filter_by(case_id=c["id"]).one()
        rc = db.get(HrCase, t.report_case_id)
        assert rc is not None and rc.due_on and rc.due_on < date.today()
        assert ht.auto_reports(db, date.today()) == 0 or db.query(HrTrip).filter_by(case_id=c["id"]).one().report_case_id == rc.id
        from datetime import datetime, timezone
        from app.calc.calendar import DEFAULT_CALENDAR as CAL
        wd = date.today()
        while not CAL.is_workday(wd):
            wd += timedelta(days=1)
        hr_case_watch.check(db, datetime(wd.year, wd.month, wd.day, 7, 0, tzinfo=timezone.utc))   # 10:00 МСК рабочего дня
        db.commit()
        ev = {n.event for n in db.query(Notification).filter(Notification.link.like(f"%case={rc.id}%")).all()}
        assert {"hr_case_overdue", "hr_advance_escalated"} <= ev, ev
    # отменить командировку с отчётом — нельзя, пока отчёт не отменён
    c = _ok(client.get(f"/api/hr/ops/cases/{c['id']}", headers=H(PAYROLL)))
    assert client.post(f"/api/hr/ops/cases/{c['id']}/cancel", headers=H(PAYROLL), json={"version": c["version"], "reason": "Отмена"}).status_code == 409


def test_approver_from_orgstructure(client, org):  # noqa: F811
    """Руководитель подразделения из оргструктуры согласует сам, без доступа к делам «Персонала»."""
    from app.db import SessionLocal
    from app.models import HrDepartment, HrEmployee, HrEmployeeEvent
    boss = _hire(client, org["employer"], org["tag"] + "h")
    mgr = _uid(client, MGR)
    with SessionLocal() as db:
        for e in db.query(HrEmployee).filter(HrEmployee.user_id == mgr).all():
            e.user_id = None
        db.flush()
        db.get(HrEmployee, boss["id"]).user_id = mgr
        ev = db.query(HrEmployeeEvent).filter_by(employment_id=org["employment"], kind="hire").first()
        db.get(HrDepartment, ev.data["department_id"]).head_employee_id = boss["id"]
        db.commit()
    c = _ok(_trip(client, org, "2032-09-07", "2032-09-09"))
    assert c["trip"]["approver_id"] == mgr
    c = _ok(_step(client, PAYROLL, c, "request", ext_no="СЗ-2", ext_date="2032-09-01"))
    mine = _ok(client.get("/api/hr/ops/approvals", headers=H(MGR)))
    item = next(x for x in mine if x["case_id"] == c["id"])
    assert client.post(f"/api/hr/ops/trips/{item['trip_id']}/decision", headers=H(OFFICE), json={"version": item["version"], "approve": True}).status_code == 404
    assert client.post(f"/api/hr/ops/trips/{item['trip_id']}/decision", headers=H(MGR), json={"version": item["version"], "approve": False}).status_code == 422
    r = _ok(client.post(f"/api/hr/ops/trips/{item['trip_id']}/decision", headers=H(MGR), json={"version": item["version"], "approve": True}))
    assert r["step"] == "order"
    c = _ok(client.get(f"/api/hr/ops/cases/{c['id']}", headers=H(PAYROLL)))
    assert c["history"][-1]["confirm"] == "crm" and c["history"][-1]["data"]["decision"] == "approved"


def test_timesheet_versions_and_period(client, org):  # noqa: F811
    emp = org["employer"]
    _setting(client, emp, "timesheet_receive_day", {"day": 3})
    assert client.post("/api/hr/ops/settings", headers=H(PAYROLL), json={"employer_id": emp, "key": "timesheet_receive_day", "value": {"day": 40},
                                                                        "valid_from": "2033-01-01", "source": "x"}).status_code == 422
    _setting(client, emp, "timesheet_sender", {"rotation": _uid(client, FD), "shift": None, "salary": None})
    assert client.post("/api/hr/ops/settings", headers=H(PAYROLL), json={"employer_id": emp, "key": "timesheet_sender", "value": {"rotation": "nope"},
                                                                        "valid_from": "2033-01-01", "source": "x"}).status_code == 422
    month = "2032-07-01"
    t = _ok(client.post("/api/hr/ops/cases/timesheet", headers=H(PAYROLL), json={"employer_id": emp, "period": month, "schedule": "rotation",
                                                                                "label": "Вахта 1", "employment_ids": [org["employment"]]}))
    assert t["number"].startswith("HR-Т-") and t["timesheet"]["sender"] and t["due_on"] == "2032-08-03"
    assert client.post("/api/hr/ops/cases/timesheet", headers=H(PAYROLL), json={"employer_id": emp, "period": month, "schedule": "rotation",
                                                                               "label": "Вахта 1"}).status_code == 409
    assert _step(client, PAYROLL, t, "receive").status_code == 422                          # нет файла
    f = lambda b: client.post(f"/api/hr/ops/cases/{t['id']}/files", headers=H(PAYROLL), data={"step": "receive"},  # noqa: E731
                              files={"file": ("tabel.xlsx", b, "application/octet-stream")})
    t = _ok(f(b"synthetic v1"))
    assert f(b"synthetic v1").status_code == 409                                             # тот же файл — не дубль
    t = _ok(_step(client, PAYROLL, t, "receive"))
    t = _ok(_step(client, PAYROLL, t, "review", result="issues", comment="Расхождение: 2 дня у сотрудника"))
    assert t["step"] == "review" and t["timesheet"]["review_status"] == "issues"
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2032-07", headers=H(PAYROLL)))
    codes = {x["code"]: x for x in st["checks"]}
    assert codes["timesheet"]["source"] == "crm" and codes["timesheet"]["state"] == "blocked"
    t = _ok(_step(client, PAYROLL, t, "review", result="ok"))
    assert t["step"] == "zup"
    t = _ok(f(b"synthetic v2"))                                                              # новая версия — сверка заново
    assert t["step"] == "review" and t["timesheet"]["files_count"] == 2 and t["timesheet"]["review_status"] == "pending"
    t = _ok(_step(client, PAYROLL, t, "review", result="ok"))
    t = _ok(_step(client, PAYROLL, t, "zup", ext_no="ТБ-7", ext_date="2032-08-02"))
    assert t["status"] == "done"
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2032-07", headers=H(PAYROLL)))
    codes = {x["code"]: x for x in st["checks"]}
    assert codes["timesheet"]["state"] == "ok" and codes["trips"]["state"] == "ok"
    comp = _ok(client.get(f"/api/hr/ops/timesheets/{emp}/2032-07", headers=H(PAYROLL)))
    assert comp["missing"] == [] and comp["sheets"][0]["headcount"] == 1


def test_period_blocks_open_trip(client, org):  # noqa: F811
    _ok(_trip(client, org, "2032-10-05", "2032-10-07"))
    st = _ok(client.get(f"/api/hr/ops/periods/{org['employer']}/2032-10", headers=H(PAYROLL)))
    codes = {x["code"]: x for x in st["checks"]}
    assert codes["trips"]["state"] == "blocked" and codes["absences"]["state"] == "blocked"   # командировка не в ЗУП
    assert codes["timesheet"]["source"] == "manual"                                         # табели не зарегистрированы — вручную
