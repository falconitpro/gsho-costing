from io import BytesIO

from openpyxl import load_workbook
import pytest

from app.services import tech_obligations as ob
from tests.test_api_flow import H, MGR, LOG, client, _ok  # noqa: F401


@pytest.mark.parametrize("text,code", [
    ("Ширина машины", "technical"), ("Высота выработки", "conditions"),
    ("Ширина клети", "transport"), ("Ручные огнетушители", "equipment"),
    ("Автоматическое пожаротушение", "safety"), ("Обучение персонала", "supplier"),
    ("Гарантия", "warranty"), ("Поставка запасных частей", "spares"),
    ("Срок поставки", "commercial"), ("Сертификаты соответствия", "documents"),
    ("Страна производства", "identity"), ("Прочее", "other"),
    ("Энергия рекуперации", "technical"), ("Номинальная ёмкость ячейки", "technical"),
    ("Обозначение BMS", "technical"), ("10.7", "other"),
])
def test_category(text, code):
    assert ob.classify(text, "")[0] == code


def test_complex():
    assert ob.classify("Ширина", "2900 мм", section="Габариты клети")[0]=="transport"
    assert ob.classify("Высота", "4 м", section="Размеры выработок")[0]=="conditions"
    assert ob.classify("Ширина", "2200 мм", section="Габариты машины")[0]=="technical"
    assert ob.classify("Гарантия и обучение персонала", "да")[2]
    assert ob.classify("Статус поставщика", "Сервисный центр")[0] == "supplier"
    assert ob.classify("Ширина", "4 м", "id.site")[0] == "identity"


def test_register(client):  # noqa: F811
    h = H(MGR)
    cust = _ok(client.get("/api/refs/clients", headers=h))[0]
    deal = _ok(client.post("/api/deals", headers=h, json={"client_id":cust["id"],"site":"Registry L"}), 201)
    root = "/api/deals/" + deal["id"]
    api = root + "/technical"
    def overview():
        return _ok(client.get(api, headers=h))
    factory = overview()["factories"][0]["id"]
    groups = []
    for i in range(2):
        pid = _ok(client.post(root+"/positions",headers=h,json=dict(factory_id=factory,machine_type="ПДМ",
                  model="TestL"+str(i),qty=1,unit_price=1,currency="CNY")),201)["id"]
        url = api+"/"+pid
        _ok(client.post(url, headers=h,json=dict(action="setup",revision=0,profile="lhd-diesel",
            recipient=factory,details=dict(brand="BH",site="A",country="CN"))))
        items = _ok(client.post(url+"/intake",headers=h,data=dict(revision=1,text="Ширина: 2500 мм\nСтатус поставщика: дилер")))["items"]
        assert items[0]["topic"]=="Характеристики машины" and items[1]["internal"]
        _ok(client.post(url,headers=h,json=dict(action="requirements",revision=1,items=items)))
        groups.append(dict(pid=pid,revision=2,keys=["common.width"]))
    def change(groups, headers=h, **patch):
        return client.post(api+"/batch/tracking",headers=headers,json=dict(groups=groups,**patch))
    assert change(groups, H(LOG), stage="work").status_code in (403,404)
    assert change(groups, due="2026-02-31").status_code==422
    assert change(groups, stage="accept").status_code==422
    assert change([groups[0],dict(groups[1],revision=1)],stage="done").status_code==409
    assert all(p["revision"]==2 for p in overview()["positions"])
    assert _ok(change(groups,stage="work",assignee="Контроль",team="Продажи",due="2020-01-01",
                      note="=PRIVATE",category="technical"))["updated"]==2
    for p in overview()["positions"]:
        assert p["revision"]==3 and p["data"]["edition"]==2
        r=next(x for x in p["data"]["rows"] if x["key"]=="common.width")
        assert r["obligation"]["late"] and not r["offer"] and not r["contract"]
        assert not r.get("answer") and not r.get("decision")
        data=client.get(api+"/"+p["id"]+"/rfq?revision=3",headers=h)
        table=str(list(load_workbook(BytesIO(data.content)).active.values))
        assert "PRIVATE" not in table and "дилер" not in table
    report=client.get(api+"/register/obligations",headers=h)
    sheet=load_workbook(BytesIO(report.content)).active
    assert sheet.max_row==6 and sum(c.value=="=PRIVATE" and c.data_type=="s" for c in sheet["Q"])==2
    _ok(change([dict(groups[1],revision=3)],stage="done"))
    def width():
        p=next(x for x in overview()["positions"] if x["id"]==pid)
        return next(x for x in p["data"]["rows"] if x["key"]=="common.width")
    assert not width()["obligation"]["late"] and not width()["offer"]
    _ok(client.post(url,headers=h,json=dict(action="requirements",revision=4,items=[dict(key="common.width",value="2300 мм")])))
    assert width()["obligation"]["stage"]=="open" and not width()["obligation"]["assignee"]
    old=_ok(client.get(url+"/history?version=4",headers=h))
    assert next(x for x in old["rows"] if x["key"]=="common.width")["obligation"]["stage"]=="done"
