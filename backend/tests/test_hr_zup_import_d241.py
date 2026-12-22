"""D-241: загрузка кадровых данных из 1С ЗУП — проверка без записи, создание, повторная загрузка без дублей, перевод, увольнение,
личные данные и оклад зашифрованы, права, ответ без значений."""
import io
import json
import uuid
from datetime import date, timedelta

from openpyxl import Workbook

from tests.test_api_flow import client, _ok, H  # noqa: F401
from tests.test_hr_core_l1 import GD, _employers

D = lambda n: (date.today() + timedelta(days=n)).strftime("%d.%m.%Y")  # noqa: E731
HEAD = ["Сотрудник", "Табельный номер", "Организация", "Подразделение", "Должность", "Дата приема", "Дата увольнения",
        "Вид занятости", "Количество ставок", "Дата рождения", "Пол", "СНИЛС", "ИНН", "Паспорт", "Адрес по прописке", "Оклад"]


def _xlsx(rows):
    wb = Workbook()
    ws = wb.active
    ws.append(["Кадровые данные сотрудников"])
    ws.append(["Параметры: на 01.12.2026"])
    ws.append([])
    ws.append(HEAD)
    for r in rows:
        ws.append(r)
    ws.append(["Итого: " + str(len(rows))])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _send(client, who, emp, data, dry, name="kadry.xlsx"):
    return client.post("/api/hr/import/zup", headers=H(who), data={"employer_id": emp, "dry_run": "true" if dry else "false"},
                       files={"file": (name, data, "application/octet-stream")})


def test_zup_import_flow(client):  # noqa: F811
    t = uuid.uuid4().hex[:5]
    ru, _ = _employers(client)
    a = [f"Иванов{t} Иван Иванович", f"Z{t}01", "ООО Бергхаус", f"Сервис {t}", f"Инженер {t}", D(-300), None, "Основное место работы", 1,
         "15.05.1985", "Мужской", "123-456-789 01", "771234567890",
         "Паспорт гражданина РФ, серия: 45 08, № 123456, выдан: 01.02.2010, ОВД Тверской, код подр.: 770-001", "г. Москва, ул. Ленина, 1", 120000]
    b = [f"Петрова{t} Анна Сергеевна", f"Z{t}02", "ООО Бергхаус", f"Склад {t}", f"Кладовщик {t}", D(-100), None, "Внутреннее совместительство", 0.5,
         None, "Женский", None, None, None, None, None]
    bad = [f"Сидоров{t} Олег", f"Z{t}03", "", "", "", "32.13.2020", None, None, None, None, None, None, None, None, None, None]
    nohire = [f"Без{t} Даты", f"Z{t}04", "", f"Сервис {t}", "", None, None, None, None, None, None, None, None, None, None, None]
    data = _xlsx([a, b, bad, nohire])

    # кто без права «Персонал: правка» — не загрузит
    assert _send(client, "cd@example.com", ru, data, True).status_code == 403
    assert _send(client, GD, ru, b"x", True, name="kadry.pdf").status_code == 422
    assert _send(client, GD, ru, b"x", True, name="kadry.xls").status_code == 422

    # проверка — ничего не записано
    chk = _ok(_send(client, GD, ru, data, True))
    assert chk["dry_run"] and chk["counts"]["create"] == 2 and chk["counts"]["error"] == 1
    assert [e["row"] for e in chk["parse_errors"]] == [7]
    assert chk["created"] == {"departments": 2, "positions": 2}
    assert "120000" not in json.dumps(chk, ensure_ascii=False) and "123456" not in json.dumps(chk, ensure_ascii=False)
    lst = _ok(client.get("/api/hr/employees", headers=H(GD), params={"q": f"Иванов{t}"}))
    assert not (lst if isinstance(lst, list) else lst["items"])

    # загрузка
    res = _ok(_send(client, GD, ru, data, False))
    assert res["counts"] == {"create": 2, "update": 0, "none": 0, "error": 1}
    ia = next(r for r in res["rows"] if r["tab_no"] == f"Z{t}01")
    assert "оклад" in ia["changes"] and any(c.startswith("личные данные") for c in ia["changes"])
    from app.db import SessionLocal
    from app.models import HrEmployee, HrEmployment, HrEmployeePersonal, HrPayRecord, AuditLog
    from app.services import hr_crypto
    from sqlalchemy import select
    with SessionLocal() as db:
        m = db.scalars(select(HrEmployment).where(HrEmployment.external_id == f"Z{t}01")).one()
        e = db.get(HrEmployee, m.employee_id)
        assert (e.last_name, e.first_name, e.middle_name) == (f"Иванов{t}", "Иван", "Иванович") and e.personnel_no.startswith("П-")
        p = db.get(HrEmployeePersonal, e.id)
        assert "123456" not in p.data_enc
        pd = hr_crypto.unseal(p.data_enc, p.kid, f"personal|{e.id}")
        assert pd["passport_series"] == "4508" and pd["passport_number"] == "123456" and pd["passport_division_code"] == "770-001"
        assert pd["passport_issue_date"] == "2010-02-01" and pd["passport_issued_by"].startswith("ОВД Тверской")
        assert pd["birth_date"] == "1985-05-15" and pd["gender"] == "m" and pd["snils"] == "123-456-789 01"
        pay = db.scalars(select(HrPayRecord).where(HrPayRecord.employment_id == m.id)).all()
        assert len(pay) == 1 and hr_crypto.unseal(pay[0].data_enc, pay[0].kid, f"pay|{pay[0].id}")["amount"] == 120000
        mb = db.scalars(select(HrEmployment).where(HrEmployment.external_id == f"Z{t}02")).one()
        assert mb.kind == "internal_part"
        logs = db.scalars(select(AuditLog).where(AuditLog.comment == "загрузка из 1С ЗУП", AuditLog.entity_id == e.id)).all()
        assert logs and "123456" not in json.dumps([x.after for x in logs], ensure_ascii=False)
    card = _ok(client.get(f"/api/hr/employees/{m.employee_id}", headers=H(GD)))
    assert f"Сервис {t}" in json.dumps(card, ensure_ascii=False)

    # повторная загрузка того же файла — без изменений и без дублей
    again = _ok(_send(client, GD, ru, data, False))
    assert again["counts"]["create"] == 0 and again["counts"]["none"] == 2 and again["created"] == {"departments": 0, "positions": 0}

    # перевод, ставка, увольнение
    a2 = list(a); a2[3] = f"Монтаж {t}"; a2[8] = 0.75; a2[15] = 130000
    b2 = list(b); b2[6] = D(-1)
    upd = _ok(_send(client, GD, ru, _xlsx([a2, b2]), False))
    ra = next(r for r in upd["rows"] if r["tab_no"] == f"Z{t}01")
    rb = next(r for r in upd["rows"] if r["tab_no"] == f"Z{t}02")
    assert "перевод: подразделение" in ra["changes"] and "ставка" in ra["changes"] and "оклад" in ra["changes"]
    assert rb["changes"] == ["увольнение"]
    with SessionLocal() as db:
        mb = db.scalars(select(HrEmployment).where(HrEmployment.external_id == f"Z{t}02")).one()
        assert mb.end_date == date.today() - timedelta(days=1)

    # совпадение без табельного номера — по ФИО и дате приёма
    a3 = list(a2); a3[1] = ""
    with SessionLocal() as db:
        db.execute(HrEmployment.__table__.update().where(HrEmployment.external_id == f"Z{t}01").values(external_id=""))
        db.commit()
    r3 = _ok(_send(client, GD, ru, _xlsx([a3]), False))
    assert r3["counts"]["create"] == 0


def test_zup_parse_and_rights_unit():
    from app.services import hr_zup_import as zi
    rows = [["ФИО", "Таб. №", "Подразделение", "Должность", "Дата приёма"],
            ["Кузнецов Пётр", "001", "Цех", "Слесарь", "01.02.2024"],
            ["", "", "", "", ""],
            ["Всего", "", "", "", ""]]
    recs, errs, cols = zi.parse(rows)
    assert len(recs) == 1 and not errs and recs[0]["tab_no"] == "001" and recs[0]["middle_name"] == ""
    assert zi._passport("серия 4510 номер 654321 выдан 03.04.2015 УФМС") == {
        "passport_series": "4510", "passport_number": "654321", "passport_issue_date": "2015-04-03", "passport_issued_by": "УФМС"}
    try:
        zi.find_header([["a", "b"], ["c", "d"]])
        raise AssertionError
    except ValueError as e:
        assert "Сотрудник" in str(e)


def test_zup_mixed_employers_cannot_commit(client):
    t = uuid.uuid4().hex[:8]
    ru, _ = _employers(client)
    a = [f"Приемка{t} Иван Иванович", f"M{t}01", "Организация 1", f"Цех {t}", f"Инженер {t}", D(-30)]
    b = [f"Приемка{t} Петр Петрович", f"M{t}02", "Организация 2", f"Цех {t}", f"Инженер {t}", D(-30)]
    data = _xlsx([a, b])
    chk = _ok(_send(client, GD, ru, data, True))
    assert chk["dry_run"] and len(chk["orgs"]) == 2
    from app.db import SessionLocal
    from app.models import HrEmployment, HrDepartment, HrPosition
    from sqlalchemy import select
    with SessionLocal() as db:
        assert not db.scalars(select(HrEmployment).where(HrEmployment.external_id.in_([a[1], b[1]]))).all()
    # Direct API call with dry_run=false must also be rejected, not merely hidden in UI.
    r = _send(client, GD, ru, data, False)
    assert r.status_code == 422 and "несколько организаций" in r.json()["detail"]
    with SessionLocal() as db:
        assert not db.scalars(select(HrEmployment).where(HrEmployment.external_id.in_([a[1], b[1]]))).all()
        assert not db.scalars(select(HrDepartment).where(HrDepartment.name == a[3])).all()
        assert not db.scalars(select(HrPosition).where(HrPosition.name == a[4])).all()
