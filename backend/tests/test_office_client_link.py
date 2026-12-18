"""D-336: письма канцелярии привязаны к клиенту по ИНН и названию, контакт из письма — в контактах клиента."""
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Client, ClientContact, ClientContactLink
from app.services import office_clients
from tests.test_api_flow import client, H, _ok  # noqa: F401
from tests.test_office import CLERK, _meta

INN = "7701336001"
NAME = "АО «Тест-рудник Д336»"


def _client() -> str:
    with SessionLocal() as db:
        c = db.scalar(select(Client).where(Client.inn == INN))
        if c is None:
            c = Client(name=NAME, inn=INN)
            db.add(c)
            db.commit()
        return c.id


def _contacts(cid: str) -> list[ClientContact]:
    with SessionLocal() as db:
        return list(db.scalars(select(ClientContact).join(ClientContactLink, ClientContactLink.contact_id == ClientContact.id)
                               .where(ClientContactLink.client_id == cid)))


def test_split_contact_and_same_person():
    assert office_clients.split_contact("Петров С.А., главный механик") == ("Петров С.А.", "главный механик")
    assert office_clients.split_contact("главный механик, Петров С.А.") == ("Петров С.А.", "главный механик")
    assert office_clients.split_contact("Отдел снабжения") == ("", "")
    assert office_clients.split_contact("mech@x.ru") == ("", "")
    assert office_clients.same_person("Петров Сергей Александрович", "Петров С.А.")
    assert office_clients.same_person("С.А. Петров", "Петров Сергей")
    assert not office_clients.same_person("Петров И.И.", "Петров С.А.")
    assert office_clients.inns_in_text("ИНН 7701 336 001, КПП 770101001") == [INN]


def test_letters_link_to_client_and_contacts(client):
    cid = _client()
    ru = next(e["id"] for e in _meta(client)["entities"] if e["code"] == "ru")
    base = {"entity_id": ru, "kind": "in", "channel": "email", "letter_type": "request"}
    # по ИНН из текста; название в письме — другое написание
    d = _ok(client.post("/api/office/docs", headers=H(CLERK), json={**base, "subject": "Запрос Д336", "counterparty": "Теструдник",
                                                                     "body": f"АО Теструдник, ИНН {INN}\nПросим цену.", "contact": "Петров С.А., главный механик",
                                                                     "address": "Петрову С.А. mech@tr336.ru"}), 201)
    assert d["client_id"] == cid and d["client"] == NAME and d["contact_id"]
    people = _contacts(cid)
    assert len(people) == 1 and people[0].full_name == "Петров С.А." and people[0].position == "главный механик"
    assert people[0].work_email == "mech@tr336.ru" and "Из письма" in people[0].comment
    # ответ — к клиенту входящего; тот же человек с полным ФИО не дублируется
    r = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": ru, "kind": "out", "subject": "Ответ Д336", "reply_to_id": d["id"],
                                                                     "contact": "Петров Сергей Александрович, главный механик", "body": "Цена — в КП."}), 201)
    assert r["client_id"] == cid and r["contact_id"] == d["contact_id"] and len(_contacts(cid)) == 1
    # по названию без ИНН; только фамилия и должность — тоже контакт
    n = _ok(client.post("/api/office/docs", headers=H(CLERK), json={**base, "subject": "Уведомление Д336", "counterparty": "ООО Тест-рудник Д336",
                                                                     "contact": "Иванова, начальник отдела закупок"}), 201)
    assert n["client_id"] == cid and len(_contacts(cid)) == 2
    # не человек — контакт не заводится
    x = _ok(client.post("/api/office/docs", headers=H(CLERK), json={**base, "subject": "Письмо Д336", "counterparty": NAME, "contact": "Отдел снабжения"}), 201)
    assert x["client_id"] == cid and x["contact_id"] is None and len(_contacts(cid)) == 2
    # неизвестная организация — без привязки; привязка вручную и снятие
    u = _ok(client.post("/api/office/docs", headers=H(CLERK), json={**base, "subject": "Письмо Д336-2", "counterparty": "ООО Неизвестный Д336"}), 201)
    assert u["client_id"] is None
    u = _ok(client.patch(f"/api/office/docs/{u['id']}", headers=H(CLERK), json={"client_id": cid, "contact": "Сидоров П.И., главный инженер"}))
    assert u["client_id"] == cid and u["contact_id"] and len(_contacts(cid)) == 3
    u = _ok(client.patch(f"/api/office/docs/{u['id']}", headers=H(CLERK), json={"client_id": None}))
    assert u["client_id"] is None and u["contact_id"] is None
    assert client.patch(f"/api/office/docs/{u['id']}", headers=H(CLERK), json={"client_id": "nope"}).status_code == 422
    # переписка клиента для карточки
    items = _ok(client.get(f"/api/office/clients/{cid}/docs", headers=H(CLERK)))["items"]
    ids = {i["id"] for i in items}
    assert {d["id"], r["id"], n["id"], x["id"]} <= ids and u["id"] not in ids
    reply = next(i for i in items if i["id"] == r["id"])
    assert reply["reply_to_number"] == d["number"] and reply["contact"] == "Петров С.А."
    assert client.get("/api/office/clients/nope/docs", headers=H(CLERK)).status_code == 404
