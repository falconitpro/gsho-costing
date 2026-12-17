"""D-334: «Заполнить по письму» — ИИ предлагает реквизиты ответа из текста входящего и справочника клиентов."""
import json

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Client
from app.services import office_ai
from tests.test_api_flow import client, H, MGR, _ok  # noqa: F401
from tests.test_office import CLERK, _meta

LETTER = ("ООО «Северный рудник»\nИНН 7707083893\n628000, Ханты-Мансийский АО, г. Сургут, ул. Ленина, д. 5, офис 12\n"
          "Исх. № СР-118 от 10.12.2026\n\nО поставке запасных частей\n\nПросим сообщить сроки поставки фильтров для ПДМ.\n"
          "Ответ просим направить главному механику Петрову С.А. на адрес mech@sevrud.ru.\n\n"
          "Главный инженер                         Сидоров Пётр Ильич\nsidorov@sevrud.ru")
CARD = {"counterparty": "ООО «Северный рудник»", "sender_number": "СР-118", "sender_date": "2026-12-10", "subject": "О поставке запасных частей",
        "contact_name": "Сидоров Пётр Ильич", "contact_position": "Главный инженер",
        "address": "628000, Ханты-Мансийский АО, г. Сургут, ул. Ленина, д. 5, офис 12", "email": "sidorov@sevrud.ru", "inn": "7707083893",
        "reply_to": {"organization": "", "person": "Петров С.А.", "position": "главный механик", "address": "", "email": "mech@sevrud.ru"}}


def _fake(card):
    def fake(self, system, user, temperature=0.1, max_tokens=4000):
        from app.adapters.llm import LLMResult
        return LLMResult(json.dumps({"summary": "Просят сроки поставки фильтров", "letter_type": "request", "due_on": "", "due_quote": "",
                                     "needs_reply": True, "card": card}, ensure_ascii=False), "yandex", self.model, {})
    return fake


def _setup(monkeypatch, card):
    from app.adapters import llm as llm_mod
    monkeypatch.setenv("OFFICE_AI", "on")
    monkeypatch.setenv("LLM_YANDEX_API_KEY", "test")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "b1gtest")
    monkeypatch.setattr(llm_mod.OpenAIChat, "complete", _fake(card))


def test_card_keeps_only_values_found_in_letter():
    out = office_ai._card({**CARD, "inn": "7707083890", "email": "boss@other.ru", "contact_name": "Кузнецов А.А.",
                           "address": "101000, г. Москва, ул. Тверская, 1"}, LETTER)
    assert "inn" not in out and "email" not in out and "contact" not in out and "address" not in out   # неверный ИНН, чужие e-mail, ФИО, адрес
    out = office_ai._card(CARD, LETTER)
    assert out["contact"] == "Сидоров Пётр Ильич, главный инженер"
    assert out["address"].startswith("628000") and out["email"] == "sidorov@sevrud.ru" and out["inn"] == "7707083893"
    assert out["reply_to"] == {"contact": "Петров С.А., главный механик", "address": "mech@sevrud.ru"}
    assert office_ai.inn_ok("7707083893") and not office_ai.inn_ok("7707083894") and office_ai.inn_ok("500100732259")


def test_reply_ai_fills_from_letter_and_client_directory(client, monkeypatch):
    ru = next(e["id"] for e in _meta(client)["entities"] if e["code"] == "ru")
    with SessionLocal() as db:
        c = db.scalar(select(Client).where(Client.inn == "7707083893"))   # ИНН может уже быть у клиента из других тестов
        if c is None:
            c = Client(name="ООО «Северный рудник»", full_name="Общество с ограниченной ответственностью «Северный рудник»", inn="7707083893")
            db.add(c)
        c.address = "628000, г. Сургут, ул. Ленина, 5"
        db.commit()
    parent = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": ru, "kind": "in", "channel": "email", "letter_type": "request",
                                                                        "subject": "Запрос по фильтрам", "body": LETTER}), 201)
    url = f"/api/office/docs/{parent['id']}/reply-ai"
    monkeypatch.delenv("OFFICE_AI", raising=False)
    assert client.post(url, headers=H(CLERK)).status_code == 409                  # ИИ не подключён
    _setup(monkeypatch, CARD)
    assert client.post(url, headers=H(MGR)).status_code in (403, 404)             # не исполнитель входящего
    r = _ok(client.post(url, headers=H(CLERK)))
    f = {k: v["value"] for k, v in r["fields"].items()}
    src = {k: v["source"] for k, v in r["fields"].items()}
    # просят ответить другому лицу — адресат ответа из «ответ направить …», организация — из письма
    assert f["contact"] == "Петров С.А., главный механик" and src["contact"] == "reply_to"
    assert f["address"] == "mech@sevrud.ru" and src["address"] == "reply_to"
    assert f["counterparty"] == "ООО «Северный рудник»" and src["counterparty"] == "letter"
    assert f["ref_number"] == "СР-118" and f["ref_date"] == "2026-12-10"
    assert r["client"]["matched_by"] == "inn" and r["client"]["inn"] == "7707083893"
    assert r["notes"] and "Петров С.А." in r["notes"][0]
    # без «ответ направить» и без адреса в письме — адрес из справочника клиентов
    _setup(monkeypatch, {k: v for k, v in CARD.items() if k not in ("reply_to", "address", "email")})
    f2 = _ok(client.post(url, headers=H(CLERK)))["fields"]
    assert f2["address"] == {"value": "628000, г. Сургут, ул. Ленина, 5", "source": "client"}
    assert f2["contact"]["value"] == "Сидоров Пётр Ильич, главный инженер"
    # конфиденциальное входящее в ИИ не уходит
    _ok(client.patch(f"/api/office/docs/{parent['id']}", headers=H(CLERK), json={"confidential": True}))
    assert client.post(url, headers=H(CLERK)).status_code == 409


def test_match_client_by_name_without_legal_form(client):
    with SessionLocal() as db:
        if db.scalar(select(Client).where(Client.name == "АО «Восточный разрез Д334»")) is None:
            db.add(Client(name="АО «Восточный разрез Д334»", inn="7701334004"))
            db.commit()
        c, how = office_ai.match_client(db, "", "Восточный разрез Д334")
        assert c is not None and how == "name"
        assert office_ai.match_client(db, "", "Западный разрез Д334")[0] is None


DRAFT = ("Уважаемый Сергей Александрович!\n\nНа Ваш запрос № СР-118 от 10.12.2026 сообщаем, что фильтры для ПДМ поставим в срок [срок поставки].\n"
         "Стоимость составит 450 000 руб.\n\nС уважением,\nГенеральный директор Добров Е.С.")


def test_reply_text_draft(client, monkeypatch):
    from app.adapters import llm as llm_mod
    from app.adapters.llm import LLMResult
    ru = next(e["id"] for e in _meta(client)["entities"] if e["code"] == "ru")
    parent = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": ru, "kind": "in", "channel": "email", "letter_type": "request",
                                                                        "subject": "Запрос по фильтрам (текст)", "body": LETTER}), 201)
    _setup(monkeypatch, CARD)
    seen = {}

    def fake(self, system, user, temperature=0.1, max_tokens=4000):
        seen["prompt"] = user
        return LLMResult(DRAFT, "yandex", self.model, {})
    monkeypatch.setattr(llm_mod.OpenAIChat, "complete", fake)
    url = f"/api/office/docs/{parent['id']}/reply-ai/text"
    r = _ok(client.post(url, headers=H(CLERK), json={"hint": "поставка в январе", "contact": "Петров С.А., главный механик"}))
    assert r["body"].startswith("Уважаемый Сергей Александрович!") and "С уважением" not in r["body"] and "Добров" not in r["body"]
    assert r["placeholders"] == ["[срок поставки]"]
    assert any("450000" in w for w in r["warnings"]) and not any("118" in w for w in r["warnings"])   # число не из письма — предупреждение
    assert "поставка в январе" in seen["prompt"] and "Петров С.А." in seen["prompt"] and "Сидоров" in seen["prompt"]
    # проект ответа уже создан — «Составить текст» в панели ИИ: было / стало, документ не меняется
    out = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": ru, "kind": "out", "subject": "Ответ по фильтрам",
                                                                     "reply_to_id": parent["id"], "body": "старый текст"}), 201)
    d = _ok(client.post(f"/api/office/docs/{out['id']}/ai", headers=H(CLERK), json={"action": "draft", "text": "поставка в январе"}))
    assert d["before"] == "старый текст" and d["after"].startswith("Уважаемый") and d["mode"] == "draft"
    assert _ok(client.get(f"/api/office/docs/{out['id']}", headers=H(CLERK)))["body"] == "старый текст"
    plain = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": ru, "kind": "out", "subject": "Не ответ", "body": "x"}), 201)
    assert client.post(f"/api/office/docs/{plain['id']}/ai", headers=H(CLERK), json={"action": "draft"}).status_code == 409
