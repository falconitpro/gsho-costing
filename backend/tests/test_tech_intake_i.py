from types import SimpleNamespace
from io import BytesIO
import pytest
from fastapi import HTTPException
from openpyxl import load_workbook
from tests.test_api_flow import H, MGR, client, _ok  # noqa: F401
from app.services import tech_intake as ti, technical_case as tc


def test_semantics_and_conflicts():
    rows = {"lhd.volume": {"name": "Вместимость ковша"}, "common.width": {"name": "Ширина"},
            "truck.volume": {"name": "Объём кузова", "blocked": True}}
    lines = [("a", "Объём ковша: 4 м³"), ("b", "Ёмкость ковша: 3 м³"),
             ("c", "Ширина: 1500 мм"), ("d", "Размеры выработок: Ширина | 4 м"),
             ("e", "Статус поставщика: представитель"), ("f", "Объём кузова: 8 м³")]
    out = ti.proposals(tc.classify(lines, rows), rows)
    assert all(x.get("conflict") and x["key"] == "lhd.volume" for x in out[:2])
    assert out[2]["method"] == "exact"
    assert not any(x["key"] for x in out[3:])
    assert out[4]["internal"]


def test_ai_only_existing_keys_and_exact_quotes():
    class Model:
        def complete_json(self, prompt, data, **kw):
            assert "Статус поставщика" not in data and "Внутреннее" not in data
            return {"links": [dict(source=0,parameter=0,quote="А"),dict(source=1,parameter=0,quote="не из ТЗ"),
                              dict(source=2,parameter=-1,quote="В"),dict(source=3,parameter=0,quote="Г"),
                              dict(source=3,parameter=1,quote="Г"),dict(source=False,parameter=1,quote="А")]}
    items = [SimpleNamespace(quote=q, value=q, internal=False, name=q, key="") for q in ["А","Б","В","Г","Статус поставщика"]]
    rows = {k:dict(name=k,unit="",section="",internal=k=="Внутреннее") for k in ["a","b","Внутреннее","id.site"]}
    assert ti.ai_links(Model(), items, rows) == [dict(index=0,key="a")]


def test_split_immutable_and_private(client):  # noqa: F811
    h = H(MGR)
    customer = _ok(client.get("/api/refs/clients", headers=h))[0]
    deal = _ok(client.post("/api/deals", headers=h,json=dict(client_id=customer["id"],site="Test I")),201)
    root = "/api/deals/" + deal["id"]
    api = root + "/technical"
    def get():
        return _ok(client.get(api, headers=h))
    f = get()["factories"][0]
    pid = _ok(client.post(root+"/positions",headers=h,json=dict(factory_id=f["id"],machine_type="ПДМ",model="ZZ",
                                                               qty=1,unit_price=1,currency="CNY")),201)["id"]
    url = api + "/" + pid
    def post(**data):
        return client.post(url,headers=h,json=data)
    _ok(post(action="setup",revision=0,profile="lhd-diesel",recipient=f["id"],details=dict(brand="X",site="A",country="CN")))
    raw = "Тест А: 12 мм\nСрок поставки: только внутри\nТест Б: нет"
    _ok(post(action="requirements",revision=1,items=[dict(name="Условия",value=raw,file="sample")]))
    parent = next(r for r in get()["positions"][0]["data"]["rows"] if r["name"]=="Условия")
    assert len(parent["parts"]) == 3
    assert post(action="split",keys=[parent["key"]],revision=1).status_code==409
    _ok(post(action="split",keys=[parent["key"]],revision=2))
    parts = [r for r in get()["positions"][0]["data"]["rows"] if r.get("parent")==parent["key"]]
    assert len(parts)==3 and all(not r.get("answer") and r["source"]["file"]=="sample" for r in parts)
    old = _ok(client.get(url+"/history?version=2",headers=h))
    assert any(r["requirement"]==raw for r in old["rows"])
    book = load_workbook(BytesIO(client.get(url+"/rfq?revision=3",headers=h).content))
    lines = str(list(book.active.values))
    assert "Тест А" in lines and "Тест Б" in lines and "только внутри" not in lines


def test_no_split_after_answer():
    row = dict(key="custom.x",requirement="1\n2",answer={"value":"x"})
    with pytest.raises(HTTPException):
        ti.split(dict(rows={"custom.x":row}), ["custom.x"], "test")
    private = dict(key="custom.y", requirement="Статус поставщика: X\nВысота: 1", internal=True)
    assert not ti.split_parts(private)


def test_local_pdf(monkeypatch):
    import json
    from app.services import tech_scan
    def fake(*args, **kw):
        return SimpleNamespace(stdout=json.dumps([[1,"Scan data",True,""],[2,"",True,"No text"]]))
    monkeypatch.setattr(tech_scan.subprocess,"run",fake)
    lines, unread = tech_scan.local_file("test.pdf","scan.pdf")
    assert lines[0]["ocr"] and not lines[0]["key"] and lines[0]["quote"]=="Scan data"
    assert unread[0]["page"] == 2


def test_profile_alias_keeps_units_and_context():
    def field(k, name, unit):
        return dict(key=k,name=name,unit=unit,source={},required=True,requirement="",original="",hint="")
    rows={k:field(k,"Дорожный просвет (клиренс)",unit) for k,unit in
          [("common.clearance","мм"),("position.a","мм"),("position.b","см"),("position.c","мм")]}
    tc.merge_profile(rows,{"position.c":{"section":"Размеры выработок"}})
    assert rows["common.clearance"]["legacy"]==["position.a"] and "position.b" in rows and "position.c" in rows
