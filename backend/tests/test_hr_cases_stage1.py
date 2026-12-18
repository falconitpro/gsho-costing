"""«Персонал», этап 1: дела кадрового и расчётного участка (только синтетические данные).

Отпуск — полный маршрут с приказом Канцелярии; больничный — видят только бухгалтер по зарплате, ЗГД и ФД (остальным — «Отсутствие»);
ведомости — независимые статусы; закрытие месяца — серверные блокировки, ручные подтверждения, повторное открытие с причиной;
версии настроек сроков, идемпотентность, конфликт версий, напоминания без дублей, область работодателя, журнал без значений.
"""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from tests.test_api_flow import client, _ok, H, FD, MGR  # noqa: F401
from scripts.seed import TEST_LOGIN as GD

PAYROLL = "payroll@example.com"
CLERK = "clerk@example.com"


def _employer(tag: str) -> str:
    from app.db import SessionLocal
    from app.models import LegalEntity
    with SessionLocal() as db:
        le = LegalEntity(code=f"t{tag}"[:16], name=f"ООО «Тест {tag}»", country="RU", is_employer=True, doc_prefix="ТС")
        db.add(le)
        db.commit()
        return le.id


def _hire(client, employer_id: str, tag: str, start_days: int = -400) -> dict:
    d0 = (date.today() + timedelta(days=start_days)).isoformat()
    dep = _ok(client.post("/api/hr/departments", headers=H(GD), json={"employer_id": employer_id, "name": f"Отдел {tag}", "valid_from": d0}))
    pos = _ok(client.post("/api/hr/positions", headers=H(GD), json={"employer_id": employer_id, "name": f"Инженер {tag}", "category": "specialist"}))
    e = _ok(client.post("/api/hr/employees", headers=H(GD), json={"last_name": f"Синтетов{tag}", "first_name": "Тест", "middle_name": "Тестович",
                                                                   "hire": {"employer_id": employer_id, "start_date": d0, "department_id": dep["id"], "position_id": pos["id"]}}))
    return e


def _uid(client, email):
    users = _ok(client.get("/api/admin/users", headers=H(GD)))
    return next(u for u in (users if isinstance(users, list) else users["items"]) if u["email"] == email)["id"]


def _setting(client, employer_id, key, value, valid_from="2020-01-01"):
    return _ok(client.post("/api/hr/ops/settings", headers=H(PAYROLL), json={"employer_id": employer_id, "key": key, "value": value,
                                                                            "valid_from": valid_from, "source": "Синтетический локальный акт", "checked_on": "2026-12-01"}))


def _sign(doc_id):
    from app.db import SessionLocal
    from app.models import OfficeDoc
    with SessionLocal() as db:
        d = db.get(OfficeDoc, doc_id)
        d.status, d.number, d.signed_on = "signed", f"ТС-{uuid.uuid4().hex[:4]}-к", date.today()
        db.commit()


def _step(client, who, c, code, **kw):
    return client.post(f"/api/hr/ops/cases/{c['id']}/steps/{code}", headers=H(who), json={"version": c["version"], **kw})


@pytest.fixture()
def org(client):  # noqa: F811
    tag = uuid.uuid4().hex[:6]
    emp_id = _employer(tag)
    e = _hire(client, emp_id, tag)
    # ФД и бухгалтер могли быть ограничены областью в других тестах — добавляем тестового работодателя
    sc = _ok(client.get("/api/hr/scopes", headers=H(GD)))
    for who in (FD, PAYROLL):
        uid = _uid(client, who)
        if sc.get(uid):
            _ok(client.put(f"/api/hr/scopes/{uid}", headers=H(GD), json={"employer_ids": [*sc[uid], emp_id]}))
    return {"tag": tag, "employer": emp_id, "employee": e, "employment": e["employments"][0]["id"]}


def test_old_tabs_still_work_and_rights(client, org):  # noqa: F811
    # регрессия: прежние API «Персонала» на месте
    for url in ("/api/hr/employees", "/api/hr/departments", "/api/hr/employers"):
        assert client.get(url, headers=H(PAYROLL)).status_code == 200
    # права: менеджер — нет доступа к делам; ЗГД, ФД и бухгалтер — есть
    assert client.get("/api/hr/ops/cases", headers=H(MGR)).status_code == 403
    assert client.get("/api/hr/ops/workday", headers=H(MGR)).status_code == 403
    for who in (GD, FD, PAYROLL):
        assert client.get("/api/hr/ops/cases", headers=H(who)).status_code == 200
    me = _ok(client.get("/api/auth/me", headers=H(PAYROLL)))
    perms = me.get("perms") or me.get("permissions") or {}
    if perms:
        assert perms.get("hr_cases") == 2 and perms.get("hr_sick") == 2 and perms.get("hr_period_reopen", 0) == 0


def test_vacation_full_route(client, org):  # noqa: F811
    m = org["employment"]
    d1 = date.today() + timedelta(days=40)
    d2 = d1 + timedelta(days=13)
    _setting(client, org["employer"], "vacation_pay_days_before", {"days": 3})
    key = uuid.uuid4().hex
    c = _ok(client.post("/api/hr/ops/cases/absence", headers={**H(PAYROLL), "Idempotency-Key": key},
                        json={"kind": "vacation", "employment_id": m, "date_from": d1.isoformat(), "date_to": d2.isoformat()}))
    again = _ok(client.post("/api/hr/ops/cases/absence", headers={**H(PAYROLL), "Idempotency-Key": key},
                            json={"kind": "vacation", "employment_id": m, "date_from": d1.isoformat(), "date_to": d2.isoformat()}))
    assert again["id"] == c["id"] and c["number"].startswith("HR-О-")       # повтор не создал дубль, номер нейтральный
    assert c["step"] == "request" and c["due_on"] is None and not c["due_set"]   # срок приказа не настроен — честно
    # пересечение дат — сервер не даёт создать второе отсутствие
    assert client.post("/api/hr/ops/cases/absence", headers=H(PAYROLL), json={"kind": "vacation", "employment_id": m,
                       "date_from": (d1 + timedelta(days=2)).isoformat(), "date_to": (d2 + timedelta(days=2)).isoformat()}).status_code == 409
    # шаги по порядку, без подтверждения — 422, со старой версией — 409
    assert _step(client, PAYROLL, c, "check").status_code == 409
    assert _step(client, PAYROLL, c, "request").status_code == 422
    c = _ok(_step(client, PAYROLL, c, "request", ext_no="З-1", ext_date=date.today().isoformat()))
    assert client.post(f"/api/hr/ops/cases/{c['id']}/steps/check", headers=H(PAYROLL), json={"version": c["version"] - 1}).status_code == 409
    assert _step(client, PAYROLL, c, "check").status_code == 422                 # нет остатка
    b = _ok(client.post(f"/api/hr/ops/employees/{org['employee']['id']}/vacation-balance", headers=H(PAYROLL),
                        json={"employment_id": m, "days": 10, "as_of": date.today().isoformat()}))
    assert b["source_label"] == "подтверждено вручную"
    assert _step(client, PAYROLL, c, "check").status_code == 422                 # 14 > 10 — нужно основание
    c = _ok(_step(client, PAYROLL, c, "check", comment="Остаток по графику с учётом будущего периода"))
    assert c["step"] == "order"
    assert _step(client, PAYROLL, c, "order").status_code == 409                 # приказ не подписан
    r = _ok(client.post(f"/api/hr/ops/cases/{c['id']}/order", headers=H(PAYROLL)))
    assert client.post(f"/api/hr/ops/cases/{c['id']}/order", headers=H(PAYROLL)).status_code == 409   # второй приказ — нет
    c = r["case"]
    assert any(ln["kind"] == "office_doc" and not ln["signed"] for ln in c["links"])
    _sign(r["office_doc_id"])
    c = _ok(_step(client, PAYROLL, c, "order"))
    assert c["history"][-1]["confirm"] == "crm"
    c = _ok(_step(client, GD, c, "ack", ext_no="ЭКДО-5", ext_date=date.today().isoformat()))   # ЗГД может править дела
    assert c["due_on"] == (d1 - timedelta(days=3)).isoformat()                  # срок выплаты — по версии настройки
    c = _ok(_step(client, FD, c, "zup", ext_no="ЗУП-0007", ext_date=date.today().isoformat()))  # ФД тоже
    assert c["absence"]["zup_posted"] and c["absence"]["zup_confirm_label"] == "подтверждено вручную"
    c = _ok(_step(client, PAYROLL, c, "pay", ext_date=date.today().isoformat()))
    up = _ok(client.post(f"/api/hr/ops/cases/{c['id']}/files", headers=H(PAYROLL), data={"step": "archive"},
                         files={"file": ("scan.pdf", b"%PDF-1.4 synthetic", "application/pdf")}))
    c = _ok(_step(client, PAYROLL, up, "archive"))
    assert c["status"] == "done" and c["progress"] == [7, 7]
    fid = c["files"][0]["id"]
    assert client.get(f"/api/hr/ops/files/{fid}", headers=H(PAYROLL)).status_code == 200
    assert client.get(f"/api/hr/ops/files/{fid}", headers=H(MGR)).status_code == 403
    # история — только добавление
    from app.db import SessionLocal
    from app.models import HrCaseEntry
    from sqlalchemy import text
    with SessionLocal() as db:
        with pytest.raises(Exception):
            db.execute(text("UPDATE hr_case_entries SET comment = 'x' WHERE case_id = :c"), {"c": c["id"]})
            db.flush()
        db.rollback()
        assert db.query(HrCaseEntry).filter_by(case_id=c["id"]).count() >= 8


def test_sick_masking(client, org):  # noqa: F811
    m = org["employment"]
    d1 = date.today() - timedelta(days=2)
    assert client.post("/api/hr/ops/cases/absence", headers=H(GD), json={"kind": "sick", "employment_id": m, "date_from": d1.isoformat()}).status_code == 403
    c = _ok(client.post("/api/hr/ops/cases/absence", headers=H(PAYROLL), json={"kind": "sick", "employment_id": m, "date_from": d1.isoformat(),
                                                                               "eln_no": "900000000001"}))
    assert c["number"].startswith("HR-О-") and c["absence"]["kind_label"] == "Больничный"
    # ЗГД и ФД видят «Больничный», но шаги ведёт бухгалтер
    for who in (GD, FD):
        x = _ok(client.get(f"/api/hr/ops/cases/{c['id']}", headers=H(who)))
        assert x["absence"]["kind_label"] == "Больничный"
    assert _step(client, GD, c, "open", ext_date=d1.isoformat()).status_code == 403
    # у кого есть доступ к кадровому ядру, но нет права на больничный — «Отсутствие», без номера и дела; дело — 404
    uid = _uid(client, MGR)
    ids = []
    for g, lvl in (("hr_core", 1), ("hr_cases", 1)):
        r = client.post("/api/admin/access/overrides", headers=H(GD), json={"user_id": uid, "group": g, "level": lvl, "reason": "тест", "comment": "тест"})
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    _ok(client.put(f"/api/hr/scopes/{uid}", headers=H(GD), json={"employer_ids": [org["employer"]]}))
    try:
        rows = _ok(client.get(f"/api/hr/ops/absences?employee_id={org['employee']['id']}", headers=H(MGR)))
        a = next(x for x in rows if x["id"] == c["absence_id"])
        assert a["kind_label"] == "Отсутствие" and a["kind"] == "absence"
        assert "case_id" not in a and "has_eln_no" not in a and "zup_doc_no" not in a
        assert client.get(f"/api/hr/ops/cases/{c['id']}", headers=H(MGR)).status_code == 404
        assert all(x["id"] != c["id"] for x in _ok(client.get("/api/hr/ops/cases", headers=H(MGR)))["items"])
        cal = _ok(client.get(f"/api/hr/ops/calendar?month={d1:%Y-%m}", headers=H(MGR)))
        assert all("Больнич" not in str(e) for e in cal["events"] + cal["absences"])
        assert "Больнич" not in str(_ok(client.get("/api/hr/ops/workday", headers=H(MGR))))
        ov = _ok(client.get(f"/api/hr/ops/employees/{org['employee']['id']}/overview", headers=H(MGR)))
        assert "Больнич" not in str(ov)
        # назначить его наблюдателем больничного нельзя
        assert client.post(f"/api/hr/ops/cases/{c['id']}/assign", headers=H(PAYROLL), json={"version": c["version"], "watcher_ids": [uid]}).status_code == 422
    finally:
        for i in ids:
            client.delete(f"/api/admin/access/overrides/{i}", headers=H(GD))
        _ok(client.put(f"/api/hr/scopes/{uid}", headers=H(GD), json={"employer_ids": []}))
    c = _ok(_step(client, PAYROLL, c, "open", ext_date=d1.isoformat()))
    assert all("900000000001" not in str(h) for h in c["history"])           # номер ЭЛН — не в истории
    t = _ok(client.post(f"/api/hr/ops/cases/{c['id']}/task", headers=H(PAYROLL), json={"assignee_id": _uid(client, FD)}))
    from app.db import SessionLocal
    from app.models import WorkTask
    with SessionLocal() as db:
        wt = db.get(WorkTask, t["task_id"])
        assert "больнич" not in wt.title.lower() and wt.hr_case_id == c["id"]


def test_sheet_statuses_period_close_reopen(client, org):  # noqa: F811
    emp = org["employer"]
    month = date(2031, 3, 1)
    _setting(client, emp, "salary_pay_days", {"advance_day": 25, "salary_day": 10})
    # отпуск в этом месяце, не проведённый в ЗУП, блокирует закрытие
    hire2 = _hire(client, emp, org["tag"] + "b", start_days=-10)
    c = _ok(client.post("/api/hr/ops/cases/absence", headers=H(PAYROLL), json={"kind": "vacation", "employment_id": hire2["employments"][0]["id"],
                                                                               "date_from": "2031-03-10", "date_to": "2031-03-12"}))
    s = _ok(client.post("/api/hr/ops/cases/sheet", headers=H(PAYROLL), json={"employer_id": emp, "period": "2031-03-01", "kind": "salary",
                                                                             "ext_no": "В-03", "ext_date": "2031-03-31", "headcount": 2, "amount": 123456.78}))
    assert s["number"].startswith("HR-В-") and s["sheet"]["pay_due"] == "2031-04-10" and s["sheet"]["has_amount"]
    assert "123456" not in str(s) and "123456" not in str(_ok(client.get("/api/hr/ops/sheets?month=2031-03", headers=H(PAYROLL))))
    amt = _ok(client.get(f"/api/hr/ops/sheets/{s['sheet']['id']}/amount", headers=H(PAYROLL)))
    assert amt["amount"] == "123456.78"
    from app.db import SessionLocal
    from app.models import AuditLog
    with SessionLocal() as db:
        logs = db.query(AuditLog).filter(AuditLog.entity_id.in_([s["sheet"]["id"], s["id"]])).all()
        assert logs and all("123456" not in str(x.after) + str(x.before) for x in logs)
    # замечания не закрывают шаг; повторная проверка — да
    s = _ok(_step(client, PAYROLL, s, "review", result="issues", comment="Не совпадает число сотрудников"))
    assert s["step"] == "review" and s["sheet"]["review_status"] == "issues"
    st = _ok(client.get(f"/api/hr/ops/periods/{emp}/2031-03", headers=H(PAYROLL)))
    codes = {x["code"]: x for x in st["checks"]}
    assert codes["absences"]["state"] == "blocked" and codes["sheets"]["state"] == "blocked" and not st["can_close"]
    assert codes["deductions"]["state"] == "ok"   # этап 4: проверка по данным CRM; исполнительных документов нет
    assert client.post(f"/api/hr/ops/periods/{emp}/2031-03/close", headers=H(PAYROLL), json={}).status_code == 409   # прямой вызов не обходит
    s = _ok(_step(client, PAYROLL, s, "review", result="ok"))
    s = _ok(_step(client, PAYROLL, s, "handover", handover_to=_uid(client, FD), ext_date="2031-04-08"))
    assert s["sheet"]["handover_status"] == "done" and s["sheet"]["paid_status"] == "pending"
    s = _ok(_step(client, PAYROLL, s, "pay", ext_date="2031-04-10"))
    assert s["sheet"]["paid_confirm_label"] == "подтверждено вручную"
    # отпуск: переносим дело на следующий период с причиной, отсутствие проводим в ЗУП (через дело — по порядку)
    assert client.post(f"/api/hr/ops/cases/{c['id']}/defer", headers=H(PAYROLL), json={"version": c["version"], "to": "2031-04-05", "reason": ""}).status_code == 422
    from app.models import HrAbsence
    with SessionLocal() as db:
        a = db.get(HrAbsence, c["absence_id"])
        a.zup_posted_on, a.zup_doc_no, a.zup_confirm = date(2031, 3, 5), "ЗУП-1", "manual"
        db.commit()
    c = _ok(client.post(f"/api/hr/ops/cases/{c['id']}/defer", headers=H(PAYROLL), json={"version": c["version"], "to": "2031-04-05", "reason": "Ждём скан"}))
    open_sheet = s["status"] == "open"
    if open_sheet:
        s = _ok(client.post(f"/api/hr/ops/cases/{s['id']}/defer", headers=H(PAYROLL), json={"version": s["version"], "to": "2031-04-05", "reason": "Архив в апреле"}))
    # налоги — только после табелей
    assert client.post(f"/api/hr/ops/periods/{emp}/2031-03/confirm", headers=H(PAYROLL), json={"check": "taxes", "ext_date": "2031-04-03"}).status_code == 409
    assert client.post(f"/api/hr/ops/periods/{emp}/2031-03/confirm", headers=H(MGR), json={"check": "timesheet", "ext_date": "2031-04-01"}).status_code == 403
    _ok(client.post(f"/api/hr/ops/periods/{emp}/2031-03/confirm", headers=H(PAYROLL), json={"check": "timesheet", "ext_date": "2031-04-01", "ext_no": "Т-3"}))
    st = _ok(client.post(f"/api/hr/ops/periods/{emp}/2031-03/confirm", headers=H(PAYROLL), json={"check": "taxes", "ext_date": "2031-04-03"}))
    assert st["can_close"], st
    key = uuid.uuid4().hex
    st = _ok(client.post(f"/api/hr/ops/periods/{emp}/2031-03/close", headers={**H(PAYROLL), "Idempotency-Key": key}, json={"version": st["version"]}))
    assert st["state"] == "closed"
    assert client.post(f"/api/hr/ops/periods/{emp}/2031-03/close", headers={**H(PAYROLL), "Idempotency-Key": key}, json={}).status_code == 200
    # закрытый месяц блокирует изменения
    assert client.post("/api/hr/ops/cases/sheet", headers=H(PAYROLL), json={"employer_id": emp, "period": "2031-03-01", "kind": "bonus",
                                                                            "ext_no": "П-1", "ext_date": "2031-03-31"}).status_code == 409
    # повторно открыть: бухгалтер — нет; ФД — с причиной
    assert client.post(f"/api/hr/ops/periods/{emp}/2031-03/reopen", headers=H(PAYROLL), json={"reason": "x"}).status_code == 403
    assert client.post(f"/api/hr/ops/periods/{emp}/2031-03/reopen", headers=H(FD), json={"reason": ""}).status_code == 422
    st = _ok(client.post(f"/api/hr/ops/periods/{emp}/2031-03/reopen", headers=H(FD), json={"reason": "Исправление в ЗУП"}))
    assert st["state"] == "open" and not st["can_close"]                  # ручные подтверждения после открытия — заново
    assert [h["action"] for h in st["history"]][:2] == ["reopen", "close"]


def test_settings_versions_and_scope(client, org):  # noqa: F811
    emp = org["employer"]
    _setting(client, emp, "sick_calc_days", {"days": 10}, "2025-01-01")
    _setting(client, emp, "sick_calc_days", {"days": 7}, "2030-01-01")
    assert client.post("/api/hr/ops/settings", headers=H(PAYROLL), json={"employer_id": emp, "key": "sick_calc_days", "value": {"days": 5},
                                                                         "valid_from": "2029-01-01", "source": "x"}).status_code == 409
    from app.db import SessionLocal
    from app.services import hr_cases as hcs
    with SessionLocal() as db:
        assert hcs.setting_int(db, emp, "sick_calc_days", "days", date(2026, 6, 1)) == 10
        assert hcs.setting_int(db, emp, "sick_calc_days", "days", date(2031, 6, 1)) == 7
        assert hcs.setting_int(db, emp, "period_close_day", "day", date(2031, 6, 1)) is None   # не настроено — не выдумываем
    assert client.post("/api/hr/ops/settings", headers=H(PAYROLL), json={"employer_id": emp, "key": "nope", "value": {}, "valid_from": "2030-01-01",
                                                                         "source": "x"}).status_code == 422
    # область: ФД ограничен другим работодателем — дела, календарь и период этого работодателя ему не видны
    fd = _uid(client, FD)
    before = _ok(client.get("/api/hr/scopes", headers=H(GD))).get(fd, [])
    other = _employer(uuid.uuid4().hex[:6])
    c = _ok(client.post("/api/hr/ops/cases/absence", headers=H(PAYROLL), json={"kind": "vacation", "employment_id": org["employment"],
                                                                               "date_from": "2031-05-04", "date_to": "2031-05-08"}))
    _ok(client.put(f"/api/hr/scopes/{fd}", headers=H(GD), json={"employer_ids": [other]}))
    try:
        assert client.get(f"/api/hr/ops/cases/{c['id']}", headers=H(FD)).status_code == 404
        assert all(x["id"] != c["id"] for x in _ok(client.get("/api/hr/ops/cases", headers=H(FD)))["items"])
        assert client.get(f"/api/hr/ops/periods/{emp}/2031-05", headers=H(FD)).status_code == 404
        assert all(e.get("employer_id") != emp for e in _ok(client.get("/api/hr/ops/calendar?month=2031-05", headers=H(FD)))["absences"])
        assert _step(client, FD, c, "request", ext_no="1", ext_date="2031-04-01").status_code == 404
    finally:
        _ok(client.put(f"/api/hr/scopes/{fd}", headers=H(GD), json={"employer_ids": before or []}))


def test_reminders_once(client, org):  # noqa: F811
    _setting(client, org["employer"], "vacation_order_days_before", {"days": 14})
    _setting(client, org["employer"], "remind_days_before", {"days": 2})
    d1 = date.today() + timedelta(days=10)                       # срок приказа уже прошёл (за 14 дней)
    c = _ok(client.post("/api/hr/ops/cases/absence", headers=H(PAYROLL), json={"kind": "vacation", "employment_id": org["employment"],
                                                                               "date_from": d1.isoformat(), "date_to": (d1 + timedelta(days=2)).isoformat()}))
    assert c["overdue"]
    from app.db import SessionLocal
    from app.models import NotificationLog
    from app.services.hr_case_watch import check
    from app.calc.calendar import DEFAULT_CALENDAR as CAL
    day = date.today()                                            # ближайший рабочий день, 10:00 МСК (не фиксированная дата —
    while not CAL.is_workday(day):                                #  срок приказа считается от сегодняшнего дня)
        day += timedelta(days=1)
    now = datetime(day.year, day.month, day.day, 7, 0, tzinfo=timezone.utc)
    assert CAL.is_workday(now.date())
    with SessionLocal() as db:
        check(db, now)
        db.commit()
        n1 = db.query(NotificationLog).filter(NotificationLog.event == "hr_case_overdue", NotificationLog.link.like(f"%{c['id']}%")).count()
        check(db, now + timedelta(hours=1))
        db.commit()
        n2 = db.query(NotificationLog).filter(NotificationLog.event == "hr_case_overdue", NotificationLog.link.like(f"%{c['id']}%")).count()
    assert n1 >= 1 and n1 == n2
