from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from tests.test_api_flow import H, MGR, CD, LOG, client, _ok  # noqa: F401
from app.core import clock
from app.db import SessionLocal
from app.models import Deal, MachineType, Position, PartRequest, Attachment, InquirySource, Inquiry
from app.services import tender_source as src, tender_inbox as box, ai_gateway

ROOT = "/api/inquiries"


@pytest.fixture
def sample(client, monkeypatch):
    number = str(uuid4().int)[:10]
    data = dict(title="Подземная ПДМ", buyer="Тест", number=number, fields={}, complete=True, total=2,
                selective=True, cancelled=False, due=(clock.now()+timedelta(days=10)).isoformat(),
                url=f"https://www.b2b-center.ru/app/market-next/example/tender-{number}/",
                rows=[dict(no=str(k), name=f"ПДМ {k}", qty=k, unit="шт") for k in (1, 2)])
    monkeypatch.setattr(src, "read", lambda url: data)
    monkeypatch.setattr(ai_gateway, "llm_for", lambda *a: None)
    return data


def add(c, sample):
    r = _ok(c.post(ROOT + "/import", headers=H(MGR), json={"url": sample["url"]}))
    url = ROOT + "/" + r["id"]
    return url, _ok(c.get(url, headers=H(MGR)))


def payload(c, r):
    with SessionLocal() as db:
        mid = db.scalar(select(MachineType.id).where(MachineType.name == "ПДМ", MachineType.section_id.is_not(None)))
    return dict(client=_ok(c.get("/api/refs/clients", headers=H(MGR)))[0]["id"], revision=r["revision"],
                kind="gsho", items=[dict(no=str(k), qty=k, machine=mid) for k in (1, 2)])


def test_access_and_decision(client, sample):
    url, r = add(client, sample)
    assert add(client, sample)[0] == url
    assert client.get(url, headers=H(LOG)).status_code == 403
    def decide(a, **kw):
        return client.post(url + "/decision", headers=H(MGR), json={"action": a, "revision": r["revision"], **kw})
    assert decide("assign").status_code == 403
    assert decide("reject").status_code == 422
    _ok(decide("watch"))
    assert decide("take").status_code == 409
    r = _ok(client.get(url, headers=H(MGR)))
    _ok(decide("reject", reason="Цена или рентабельность"))
    r = _ok(client.get(url, headers=H(MGR)))
    assert r["state"] == "rejected"
    _ok(decide("reopen"))


def test_atomic(client, sample):
    sample["selective"] = False
    url, r = add(client, sample)
    body = payload(client, r)
    def convert(**kw):
        return client.post(url + "/convert", headers=H(MGR), json={**body, **kw})
    assert convert(items=body["items"][:1]).status_code == 422
    assert convert(items=[body["items"][0], dict(no="2", qty=1, machine="bad")]).status_code == 422
    with SessionLocal() as db:
        assert not db.scalar(select(Deal.id).where(Deal.tender_number == sample["number"]))
    result = _ok(convert())
    assert convert().status_code == 409
    with SessionLocal() as db:
        assert sorted(db.scalars(select(Position.qty).where(Position.deal_id == result["id"]))) == [1, 2]


def test_split_documents(client, sample):
    url, r = add(client, sample)
    _ok(client.post(url + "/files", headers=H(MGR), data={"revision": r["revision"], "category": "client_spec"},
                    files={"file": ("demo.txt", "Подземная ПДМ", "text/plain")}))
    r = _ok(client.get(url, headers=H(MGR)))
    body = payload(client, r)
    deal = _ok(client.post(url + "/convert", headers=H(MGR), json={**body, "items": body["items"][:1]}))
    r = _ok(client.get(url, headers=H(MGR)))
    assert r["state"] == "review"
    req = _ok(client.post(url + "/convert", headers=H(MGR), json={**body, "revision": r["revision"],
                    "kind": "parts", "items": body["items"][1:]}))
    with SessionLocal() as db:
        assert db.scalar(select(Attachment.id).where(Attachment.deal_id == deal["id"]))
        assert db.get(PartRequest, req["id"]).lines[0].qty == 2
    assert _ok(client.get(url, headers=H(CD)))["state"] == "converted"


def test_worker(client, sample, monkeypatch):
    monkeypatch.setattr(src, "discover", lambda t: {sample["number"]: sample["url"]})
    _ok(client.post(ROOT + "/source", headers=H(CD), json=dict(enabled=False, terms=["ПДМ"], run=True)))
    box.tick()
    box.tick()
    with SessionLocal() as db:
        assert db.get(InquirySource, box.SOURCE).report["new"] == 1
        assert db.scalar(select(Inquiry.id).where(Inquiry.external_id == sample["number"]))


def test_origin():
    with pytest.raises(ValueError):
        src.canonical("https://invalid.example/market/example/tender-123456/")
    assert box.classify("Разработка программы испытаний ПДМ") == "Сигнал"
    assert box.classify("ПДМ запасные части") == "ЗИП"


def test_ai_evidence(client, sample, monkeypatch):
    class Model:
        def complete_json(self, *args, **kwargs):
            return {"kind": "ГШО", "findings": [
                {"source": "Извещение", "quote": sample["title"], "note": "Проверить габариты"},
                {"source": "Извещение", "quote": "Придуманный факт", "note": "Недостоверно"}]}
    monkeypatch.setattr(ai_gateway, "llm_for", lambda *a: Model())
    _, row = add(client, sample)
    assert row["ai"] and len(row["analysis"]["findings"]) == 1
    assert row["analysis"]["coverage"] == "Без документации"


def test_concurrent_choice(client, sample):
    from concurrent.futures import ThreadPoolExecutor
    url, row = add(client, sample)
    body = payload(client, row)
    def launch(who):
        return client.post(url + "/convert", headers=H(who), json=body).status_code
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(launch, [MGR, MGR])) == [200, 409]


def test_existing_link(client, sample):
    url, row = add(client, sample)
    body = payload(client, row)
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": body["client"]}), 201)
    linked = _ok(client.post(url+"/convert", headers=H(MGR), json={**body,"kind":"link","number":deal["number"]}))
    assert linked["id"] == deal["id"]
    with SessionLocal() as db:
        assert not db.get(Deal, deal["id"]).tender_number


def test_reordered_columns():
    from lxml import html
    doc = html.fromstring("<table><tr><th>№</th><th>Наименование</th><th>Код</th><th>Заказчик</th>"
                          "<th>Количество</th><th>Единицы измерения</th></tr>"
                          "<tr><td>1</td><td>Деталь</td><td>345</td><td>Клиент</td><td>12</td><td>шт</td></tr></table>")
    assert src.read_positions(doc) == [{"name": "Деталь", "unit": "шт", "no": "1", "qty": 12}]


def test_extended_time_and_lot(monkeypatch):
    from lxml import html
    doc = html.fromstring('<div><h1>Запрос № 123456<div class="s2">Техника</div></h1><table>'
                          '<tr><td>Организатор:</td><td>Завод</td></tr><tr><td>Количество:</td><td>1 лот</td></tr>'
                          '<tr><td>Дата окончания подачи заявок:</td><td>11.01.2027 13:00 (было продлено на 2 нед.)</td></tr>'
                          '</table></div>')
    monkeypatch.setattr(src, "page", lambda path: doc)
    result = src.legacy("/market/example/tender-123456/", "123456")
    assert result["due"] == "2027-01-11T13:00:00+03:00"
    assert not result["complete"] and not result["rows"]


def test_verified_list(client, sample):
    sample.update(complete=False, selective=False, rows=[])
    url, row = add(client, sample)
    body = payload(client, row)
    assert client.post(url+"/convert", headers=H(MGR), json=body).status_code == 409
    data = dict(revision=row["revision"], reference="Выгрузка, лист 1", rows=[dict(name="Тип 1", qty=2, unit="шт")])
    assert client.post(url+"/verify", headers=H(MGR), json=data).status_code == 422
    data["rows"].append(dict(name="Тип 2", qty=1, unit="шт"))
    _ok(client.post(url+"/verify", headers=H(MGR), json=data))
    _, updated = add(client, sample)
    assert updated["notice"]["manual"] and not updated["notice"]["selective"]
    assert updated["notice"]["original"]["rows"] == []
    sample["title"] += " (изменение)"
    _, changed = add(client, sample)
    assert not changed["notice"]["complete"]
