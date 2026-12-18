"""Письмо Канцелярии на бланке: проект и зарегистрированное, адресат, «На № … от …», прощание, исполнитель, PDF."""
import shutil
from io import BytesIO

import pytest
from docx import Document
from sqlalchemy import select

from app.core.clock import today as msk_today
from app.db import SessionLocal
from app.models import HrEmployee, OfficeDoc, User
from tests.test_api_flow import client, H, GD, MGR, _ok  # noqa: F401
from tests.test_office import CLERK, _meta


def _text(raw: bytes) -> tuple[str, list[str]]:
    d = Document(BytesIO(raw))
    paras = [p.text for p in d.paragraphs]
    cells = [p.text for t in d.tables for row in t.rows for c in row.cells for p in c.paragraphs]
    return "\n".join(paras + cells), paras + cells


def _signer(client, ru):
    meta = _ok(client.post("/api/office/signers", headers=H(GD), json={
        "entity_id": ru, "full_name": "Бланков Пётр Сергеевич", "position": "Генеральный директор", "basis": "Устав"}), 201)
    return next(s["id"] for s in meta["signers"] if s["full_name"] == "Бланков Пётр Сергеевич")


def _reply(client, ru, parent_id, **extra):
    body = {"entity_id": ru, "kind": "out", "subject": "О сроках поставки", "reply_to_id": parent_id,
            "body": "Уважаемый Иван Иванович!\nПодтверждаем срок поставки — март 2027 года.\nС уважением,",
            "allow_extra_reply": True, **extra}   # второй ответ на то же входящее — осознанно (после слияния этапа 1)
    return _ok(client.post("/api/office/docs", headers=H(MGR), json=body), 201)


def _set(did, **fields):
    with SessionLocal() as db:
        d = db.get(OfficeDoc, did)
        for k, v in fields.items():
            setattr(d, k, v)
        db.commit()


@pytest.fixture(scope="module")
def letters(client):
    ru = next(e["id"] for e in _meta(client)["entities"] if e["code"] == "ru")
    mgr_id = next(u["id"] for u in _meta(client)["users"] if u["name"].startswith("Бочаров"))
    with SessionLocal() as db:   # исполнитель: связанный сотрудник «Персонала» с ФИО, рабочий телефон
        u = db.scalar(select(User).where(User.email == MGR))
        u.contacts = {**(u.contacts or {}), "work_phone": "+7 (495) 287-42-95 доб. 105"}
        # в полном прогоне учётная запись может быть уже связана с сотрудником из других тестов —
        # ФИО задаём явно, чтобы проверка не зависела от порядка тестов
        emps = db.scalars(select(HrEmployee).where(HrEmployee.user_id == u.id)).all()
        for emp in emps:
            emp.last_name, emp.first_name, emp.middle_name = "Бочаров", "Егор", "Андреевич"
        if not emps:
            db.add(HrEmployee(personnel_no="LTR-1", last_name="Бочаров", first_name="Егор", middle_name="Андреевич", user_id=u.id))
        db.commit()
    parent = _ok(client.post("/api/office/docs", headers=H(CLERK), json={
        "entity_id": ru, "kind": "in", "letter_type": "request", "channel": "email", "subject": "Запрос о сроках",
        "counterparty": "АО «СУЭК-Кузбасс»", "contact": "Иванов И.И., начальник отдела снабжения",
        "address": "652507, Кемеровская обл., г. Ленинск-Кузнецкий, ул. Васильева, 1",
        "sender_number": "СК-1234/12", "sender_date": "2026-12-15", "executor_id": mgr_id}), 201)
    signer = _signer(client, ru)
    project = _reply(client, ru, parent["id"])
    _set(project["id"], signer_id=signer, contact="начальник отдела снабжения\nИванов И.И.")   # плановый подписант, без подписи
    reg = _reply(client, ru, parent["id"], subject="О сроках поставки (рег.)", contact=parent["contact"])
    _ok(client.post(f"/api/office/docs/{reg['id']}/sign", headers=H(CLERK), json={"signer_id": signer}))
    return {"ru": ru, "parent": parent, "project": project, "reg": reg, "signer": signer}


def _get(client, did, ext="docx"):
    r = client.get(f"/api/office/docs/{did}/letter.{ext}", headers=H(CLERK))
    assert r.status_code == 200, r.text[:300]
    return r


def test_project_letter_has_mark_no_number_no_date_and_planned_signer(client, letters):
    text, parts = _text(_get(client, letters["project"]["id"]).content)
    assert "ПРОЕКТ" in parts and "Исх. № —" in parts
    assert msk_today().strftime("%d.%m.%Y") not in text            # дата пустая до регистрации
    assert "[номер]" not in text and "[дд.мм.гггг]" not in text
    assert "Генеральный директор" in parts and "П.С. Бланков" in parts   # плановый подписант
    assert "[Должность подписанта]" not in text


def test_registered_letter_number_date_and_ref_line(client, letters):
    reg = _ok(client.get(f"/api/office/docs/{letters['reg']['id']}", headers=H(CLERK)))
    assert reg["number"]
    text, parts = _text(_get(client, reg["id"]).content)
    assert "ПРОЕКТ" not in parts
    assert f"Исх. № {reg['number']}" in parts
    assert reg["reg_date"][8:10] + "." + reg["reg_date"][5:7] + "." + reg["reg_date"][:4] in parts
    assert "На № СК-1234/12 от 15.12.2026" in parts                # реквизиты отправителя, без смешивания с нашим вх. номером


def test_ref_line_falls_back_to_our_incoming_number_and_doc_fields(client, letters):
    ru = letters["ru"]
    parent = _ok(client.post("/api/office/docs", headers=H(CLERK), json={
        "entity_id": ru, "kind": "in", "letter_type": "notice", "channel": "post", "subject": "Без исходящего номера",
        "received_on": "2026-12-16", "sender_date": "2026-12-01"}), 201)
    out = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": ru, "kind": "out", "subject": "Ответ",
                                                                       "body": "Текст", "reply_to_id": parent["id"]}), 201)
    _, parts = _text(_get(client, out["id"]).content)
    assert f"На № {parent['number']} от 16.12.2026" in parts         # наш вх. номер + дата регистрации, не дата отправителя
    from datetime import date
    with SessionLocal() as db:
        if not hasattr(OfficeDoc, "ref_number"):
            pytest.skip("поля ref_number/ref_date появятся с миграцией 132")
    _set(out["id"], ref_number="77-А", ref_date=date(2026, 12, 10))
    _, parts = _text(_get(client, out["id"]).content)
    assert "На № 77-А от 10.12.2026" in parts


def test_addressee_contact_and_address(client, letters):
    _, parts = _text(_get(client, letters["reg"]["id"]).content)
    # «Иванов И.И., начальник отдела снабжения» → «кому»: должность и ФИО в дательном падеже, организация, адрес (D-337)
    i = parts.index("Начальнику отдела снабжения")
    assert parts[i:i + 4] == ["Начальнику отдела снабжения", "АО «СУЭК-Кузбасс»", "Иванову И.И.",
                              "652507, Кемеровская обл., г. Ленинск-Кузнецкий, ул. Васильева, 1"]
    _, parts = _text(_get(client, letters["project"]["id"]).content)
    i = parts.index("Начальнику отдела снабжения")
    assert parts[i + 1:i + 3] == ["АО «СУЭК-Кузбасс»", "Иванову И.И."]
    assert not any(p.startswith("[") for p in parts)   # ни одной шаблонной заглушки


def test_addressee_fields_from_form_win_over_contact(client, letters):
    """D-337: выверенные в форме «кому» печатаются как есть; правка — только в черновике."""
    did = letters["project"]["id"]
    _ok(client.patch(f"/api/office/docs/{did}", headers=H(CLERK), json={"to_position": "Главному механику", "to_name": "Петровой  С.В."}))
    _, parts = _text(_get(client, did).content)
    i = parts.index("Главному механику")
    assert parts[i + 1:i + 3] == ["АО «СУЭК-Кузбасс»", "Петровой С.В."]
    assert "Начальнику отдела снабжения" not in parts
    _ok(client.patch(f"/api/office/docs/{did}", headers=H(CLERK), json={"to_position": "", "to_name": ""}))
    reg = letters["reg"]["id"]
    r = client.patch(f"/api/office/docs/{reg}", headers=H(CLERK), json={"to_name": "Сидорову А.А."})
    assert r.status_code == 409


def test_reply_draft_and_hint_endpoint_give_dative(client, letters):
    d = _ok(client.get(f"/api/office/docs/{letters['parent']['id']}/reply-draft", headers=H(MGR)))
    assert (d["to_position"], d["to_name"]) == ("Начальнику отдела снабжения", "Иванову И.И.")
    r = _ok(client.post("/api/office/addressee", headers=H(CLERK), json={"contact": "Смирнова Анна Олеговна, генеральный директор"}))
    assert r == {"to_position": "Генеральному директору", "to_name": "Смирновой А.О."}


def test_dative_rules():
    from app.services.russian_case import name_dative, position_dative
    assert position_dative("Заместитель генерального директора по производству") == "Заместителю генерального директора по производству"
    assert position_dative("технический директор") == "Техническому директору"
    assert position_dative("Управляющий директор") == "Управляющему директору"
    assert position_dative("Генеральному директору") == "Генеральному директору"   # уже «кому»
    assert name_dative("Петров Сергей Викторович") == "Петрову С.В."
    assert name_dative("С.В. Петрова") == "Петровой С.В."
    assert name_dative("Вишневский А.Ю.") == "Вишневскому А.Ю."
    assert name_dative("Шевчук Ольга Ивановна") == "Шевчук О.И."
    assert name_dative("Коваленко И.П.") == "Коваленко И.П."
    assert name_dative("Петрову С.В.") == "Петрову С.В."


def test_no_duplicate_farewell(client, letters):
    _, parts = _text(_get(client, letters["reg"]["id"]).content)
    assert sum(p.strip() == "С уважением," for p in parts) == 1
    out = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": letters["ru"], "kind": "out", "subject": "Без прощания",
                                                                       "body": "Сообщаем о смене адреса.", "counterparty": "Ростехнадзор"}), 201)
    _, parts = _text(_get(client, out["id"]).content)
    assert sum(p.strip() == "С уважением," for p in parts) == 1   # шаблонная строка на месте
    out = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": letters["ru"], "kind": "out", "subject": "Другое прощание",
                                                                       "body": "Благодарим за сотрудничество.\n\nС наилучшими пожеланиями\n\n"}), 201)
    _, parts = _text(_get(client, out["id"]).content)
    assert "С уважением," not in parts and parts.count("С наилучшими пожеланиями,") == 1


def test_executor_only_when_chosen_company_phone_and_email(client, letters):
    """D-337: без выбранного исполнителя внизу письма ничего нет (ни подписанта, ни автора, ни mail@);
    с исполнителем — «Исп.: ФИО» и «Тел. <рабочий Берг-Хаус>, e-mail исполнителя»."""
    reg = letters["reg"]["id"]
    text, parts = _text(_get(client, reg).content)
    assert "Бочаров Егор Андреевич" not in text and "mail@berg-haus.com" not in parts and not any(p.startswith("Исп.") for p in parts)
    mgr_id = next(u["id"] for u in _meta(client)["users"] if u["name"].startswith("Бочаров"))
    _set(reg, letter_executor_id=mgr_id)
    text, parts = _text(_get(client, reg).content)
    assert "Исп.: Бочаров Егор Андреевич" in parts and "(менеджер)" not in text
    assert "Тел. +7 (495) 287-42-95 доб. 105, manager@example.com" in parts   # добавочный Берг-Хаус сохраняется
    with SessionLocal() as db:   # мобильный не печатается — общий рабочий телефон
        u = db.scalar(select(User).where(User.email == MGR))
        keep = dict(u.contacts or {})
        u.contacts = {"mobile": "+7 999 000-00-00"}
        db.commit()
    _, parts = _text(_get(client, reg).content)
    assert "Тел. +7 (495) 287-42-95, manager@example.com" in parts
    with SessionLocal() as db:
        db.scalar(select(User).where(User.email == MGR)).contacts = keep
        db.commit()
    # исполнитель через форму: черновик, без «Персонала» — имя учётной записи без пояснения в скобках
    clerk_id = next(u["id"] for u in _meta(client)["users"] if u["name"].startswith("Ланская"))
    out = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": letters["ru"], "kind": "out", "subject": "Исполнитель",
                                                                       "body": "Текст", "letter_executor_id": clerk_id}), 201)
    assert out["letter_executor_id"] == clerk_id
    text, parts = _text(_get(client, out["id"]).content)
    assert "Исп.: Ланская Мария" in parts and "(офис-менеджер)" not in text
    _ok(client.patch(f"/api/office/docs/{out['id']}", headers=H(CLERK), json={"letter_executor_id": None}))
    _, parts = _text(_get(client, out["id"]).content)
    assert not any(p.startswith("Исп.") for p in parts)
    bad = client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": letters["ru"], "kind": "out", "subject": "X",
                                                                  "letter_executor_id": "нет-такого"})
    assert bad.status_code == 422


def test_template_layout(client, letters):
    """D-337: тема не жирная и не шире блока номера, обращение по центру."""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from app.services.letterhead import FILES
    d = Document(FILES["main"])
    st = {s.name: s for s in d.styles}
    subj = st["БХ Заголовок к тексту"]
    assert not subj.font.bold
    meta_left = d.tables[0].columns[0].width
    page = d.sections[0].page_width - d.sections[0].left_margin - d.sections[0].right_margin
    assert page - subj.paragraph_format.right_indent <= meta_left
    assert st["БХ Обращение"].paragraph_format.alignment == WD_ALIGN_PARAGRAPH.CENTER


def test_letter_pdf(client, letters):
    out_in = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": letters["ru"], "kind": "in", "channel": "email",
                                                                          "subject": "Входящее"}), 201)
    assert client.get(f"/api/office/docs/{out_in['id']}/letter.pdf", headers=H(CLERK)).status_code == 422
    if not (shutil.which("soffice") or shutil.which("libreoffice")):
        pytest.skip("LibreOffice (soffice) не установлен")
    r = _get(client, letters["reg"]["id"], "pdf")
    assert r.headers["content-type"].startswith("application/pdf") and r.content.startswith(b"%PDF")
    assert ".pdf" in r.headers["content-disposition"]


def test_letter_pdf_failure_is_503(client, letters, monkeypatch):
    from app.services import office_letter

    def boom(*a, **k):
        raise RuntimeError("Не удалось сформировать PDF")
    monkeypatch.setattr(office_letter, "docx_to_pdf", boom)
    r = client.get(f"/api/office/docs/{letters['reg']['id']}/letter.pdf", headers=H(CLERK))
    assert r.status_code == 503 and r.json()["detail"] == "Не удалось сформировать PDF"
