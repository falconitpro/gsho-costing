from io import BytesIO
from uuid import uuid4
from lxml import html
from openpyxl import Workbook
import pytest
from tests.test_inquiry_inbox import ROOT, client, sample, add, payload, H, MGR, CD, LOG, _ok  # noqa: F401
from app.db import SessionLocal
from app.models import Deal, InquirySource
from app.services import tender_channels as ch, tender_inbox as box


def test_metal(client, sample):
    doc = dict(url="https://etp.metal-it.ru/trades/12345",
               text=sample["number"]+'-ТТ Поставка запасных частей на ПДМ FL-06\nПриём заявок\nОрганизатор\nА\nАО Тест\nОкончание приема предложений\n18.01.2027 14:00 (+00:00)')
    def send(**kw):
        return client.post(ROOT+"/metal", headers=H(MGR), json={**doc, **kw})
    assert send(url="https://example.org/trades/123").status_code == 422
    assert send(text=doc["text"][:-8]).status_code == 422
    key = _ok(send())["id"]
    assert _ok(send())["id"] == key
    lead = _ok(client.get(ROOT+"/"+key, headers=H(MGR)))
    assert lead["due"] == "2027-01-18T17:00:00+03:00" and lead["buyer"] == "АО Тест"
    assert not lead["notice"]["complete"] and lead["source"] == "Металл-ИТ"


def test_registry(client, sample):
    data = dict(buyer=sample["buyer"], group="Проверка", channel="Портал", url="https://example.org/")
    assert client.post(ROOT+"/targets", headers=H(MGR), json=data).status_code == 403
    _ok(client.post(ROOT+"/targets", headers=H(CD), json=data))
    t = _ok(client.get(ROOT+"/monitor", headers=H(MGR)))["targets"][0]
    assert client.get(ROOT+"/monitor", headers=H(LOG)).status_code == 403
    assert add(client, sample)[1]["targets"]
    _ok(client.post(ROOT+"/targets", headers=H(CD), json={**t,"active":False}))
    assert client.post(ROOT+"/targets", headers=H(CD), json=t).status_code == 409


def test_feed(client, sample, monkeypatch):
    code = str(uuid4())
    monkeypatch.setattr(ch, "fetch", lambda k: html.fromstring(
        f'<a href="/app/process/light/{code}"><div class="name">ПДМ FL-06</div></a>'))
    def run():
        _ok(client.post(ROOT+"/source", headers=H(CD), json=dict(channel="Bidzaar", enabled=False, run=True, terms=["ПДМ"])))
        box.step("Bidzaar")
        box.step("Bidzaar")
    run()
    items = _ok(client.get(ROOT, headers=H(CD)))["rows"]
    x = next(i for i in items if i["number"] == code)
    assert not x["due"] and x["source"] == "Bidzaar"
    url = ROOT+"/"+x["id"]+"/deadline"
    data = dict(revision=x["revision"], due="2027-02-01T11:30:00", proof="Извещение, стр. 1")
    assert client.post(url, headers=H(MGR), json=data).status_code == 422
    _ok(client.post(url, headers=H(MGR), json={**data, "due":data["due"]+"+03:00"}))
    run()
    with SessionLocal() as db:
        assert db.get(InquirySource,"Bidzaar").report["duplicate"] == 1
    monkeypatch.setattr(ch,"fetch",lambda k: html.fromstring("<div>Войдите</div>"))
    run()
    with SessionLocal() as db:
        assert db.get(InquirySource,"Bidzaar").report["errors"]


def test_dashboard(client, sample):
    url, r = add(client, sample)
    body = payload(client,r)
    rec = dict(revision=r["revision"], model="LH410", site="Рудник", proof="Проверка по паспорту", client=body["client"], confirmed=True)
    assert client.post(url+"/observe", headers=H(MGR), json=rec).status_code == 403
    _ok(client.post(url+"/observe", headers=H(CD), json=rec))
    data = _ok(client.get(ROOT+"/insights", headers=H(CD)))
    assert any(x["number"]==sample["number"] and x["matches"] is not None for x in data["fleet"])
    target = _ok(client.post(url+"/convert", headers=H(CD), json={**body,"revision":r["revision"]+1}))
    with SessionLocal() as db:
        d = db.get(Deal, target["id"])
        d.winner = dict(mode="manual", competitor="Поставщик", amount=12345, currency="RUB")
        db.commit()
    report = _ok(client.get(ROOT+"/insights", headers=H(CD)))
    assert any(x["price"]==12345 for x in report["outcomes"])
    mgr = _ok(client.get(ROOT+"/insights", headers=H(MGR)))
    assert not mgr["offers"] and all(x["price"] is None for x in mgr["outcomes"])
    assert client.get(ROOT+"/insights",headers=H(LOG)).status_code==403


def test_excel_evidence(client, sample):
    url,r = add(client,sample)
    book = Workbook()
    book.active.append(["Модель","Код"])
    book.active.append(["FL-06","54C-20-11850-9-01"])
    f=BytesIO()
    book.save(f)
    _ok(client.post(url+"/files", headers=H(MGR), data=dict(revision=r["revision"],category="client_spec"),
                    files={"file":("list.xlsx",f.getvalue(),"application/octet-stream")}))
    lead=_ok(client.get(url,headers=H(MGR)))
    assert any(t["value"]=="FL-06" and "Sheet!2" in t["quote"] for t in lead["analysis"]["traces"])


def test_channel_formats():
    assert box.classify("Перевозка ПДМ")=="Логистика / продажа"
    assert list(ch.entries("Павлик",html.fromstring("<table><tr><th>123456</th><td>дата</td><td>ПДМ</td><td>дата</td></tr></table>")))[0]["number"]=="123456"
    with pytest.raises(ValueError):
        list(ch.entries("Русолово",html.fromstring('<table><tr><td><a href="https://example.org/tender-11111/">ПДМ</a></td></tr></table>')))


def test_copied_table_does_not_auto_approve():
    text = ("12345-ТТ\nПДМ запчасти\nПриём заявок\nОрганизатор\nАО Тест\nДата поставки\n"
            "1\tДеталь\t300E020500 / описание\t1\tшт\tЗавод\tЗавод\tЗавод\t28.02.2027\n"
            "Условия подачи предложений\nОкончание приема предложений\n18.01.2027 17:00 (+03:00)")
    n = ch.metal("https://etp.metal-it.ru/trades/123456", text)
    assert n["rows"][0]["name"] == "Деталь · 300E020500 / описание"
    assert not n["complete"] and n["due"].endswith("17:00:00+03:00")
    assert "300E020500" in [t["value"] for t in box.traces(n, [])]


def test_changed_feed_needs_new_check(client, sample):
    with SessionLocal() as db, db.begin():
        n = {**sample, "preview":True, "due":"", "complete":False, "rows":[]}
        x, status = box.ingest(db, n, channel="Bidzaar")
        assert status == "new"
        x.notice = {**x.notice,"due":sample["due"],"complete":True}
        db.flush()
        _, status = box.ingest(db,{**n,"fields":{"Срок":"Иной срок"}},channel="Bidzaar")
        assert status=="updated" and not x.notice["due"] and not x.notice["complete"]
