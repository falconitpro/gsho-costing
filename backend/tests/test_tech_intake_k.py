from tests.test_api_flow import H, MGR, client, _ok  # noqa: F401
from app.services import tech_intake as ti, technical_case as tc


def test_preview_units_no_mutation():
    assert ti.measurement("не более 2,45 м", "мм").endswith("не более 2450 мм")
    assert ti.measurement("от 3 до 4 т", "кг").endswith("от 3000 до 4000 кг")
    assert "границы" in ti.measurement("4–3 м", "мм")
    assert "Сверьте" in ti.measurement("23 кг", "мм")
    assert "не указана" in ti.measurement("23", "мм")
    assert not ti.measurement("≤ 2400 мм", "мм")
    rows = {"common.width": dict(name="Ширина", unit="мм")}
    items = ti.proposals(tc.classify([("t", "Ширина: 2,45 м")], rows), rows)
    assert items[0]["measurement"] and items[0]["value"] == "2,45 м"


def test_profile_memory_conflicts():
    def snapshot(key):
        return dict(profile="truck-bev", rows={key: dict(name=key, source={"alias":"Размер поперёк"})})
    snaps = [snapshot(k) for k in ("common.width", "common.length")]
    assert not ti.memory(snaps, "truck-diesel")
    rows = {k:v for s in snaps for k,v in s["rows"].items()}
    def check(history):
        items = tc.classify([("t", "Размер поперек: 2400 мм")],rows)
        return ti.proposals(items, rows, ti.memory(history,"truck-bev"))[0]["key"]
    assert check(snaps[:1]) == "common.width" and not check(snaps)
    assert not ti.learnable("custom.xx", {}, "Свойство")
    assert not ti.learnable("common.width", {}, "Ширина клети")
    assert not ti.learnable("common.width", {}, "Статус поставщика")


def test_deal_distribution(client):  # noqa: F811
    h = H(MGR)
    customer = _ok(client.get("/api/refs/clients", headers=h))[0]
    deal = _ok(client.post("/api/deals", headers=h, json=dict(client_id=customer["id"], site="Test K")),201)
    root = "/api/deals/" + deal["id"]
    api = root + "/technical"
    def get():
        return _ok(client.get(api, headers=h))
    f = get()["factories"][0]
    def create(index,profile):
        pid = _ok(client.post(root+"/positions",headers=h,json=dict(factory_id=f["id"],machine_type="ПДМ",
                    model="K"+str(index),qty=1,unit_price=1,currency="CNY")),201)["id"]
        _ok(client.post(api+"/"+pid,headers=h,json=dict(action="setup",revision=0,profile=profile,
                recipient=f["id"],details=dict(brand="X",site="A",country="CN"))))
        return pid
    a,b,c,d = [create(i,"lhd-bev" if i==4 else "lhd-diesel") for i in range(1,5)]
    k = "common.width"
    text = "Поперечный размер: 2450 мм"
    _ok(client.post(api+"/"+a,headers=h,json=dict(action="requirements",revision=1,items=[
        dict(name="Поперечный размер",key=k,value="2450 мм",quote=text,remember=True),
        dict(name="Клиренс",key="common.clearance",value="350 мм")])))
    def parse(pid):
        return _ok(client.post(api+"/"+pid+"/intake",headers=h,data=dict(text=text,revision=1)))["items"][0]
    assert parse(b)["method"]=="learned" and not parse(d)["key"]
    def group(pid,version=1):
        return dict(pid=pid,revision=version,keys=[k])
    def apply(*groups):
        return client.post(api+"/batch/requirements",headers=h,json=dict(source=group(a,2),targets=groups))
    assert apply(group(b),group(c,0)).status_code==409
    assert apply(group(b),group(d)).status_code==409
    assert apply(group(b),group(b)).status_code>=400
    assert _ok(apply(group(b),group(c)))["copied"]==2
    assert apply(group(b,2)).status_code==409
    for p in get()["positions"]:
        if p["id"] in (b,c):
            row=next(r for r in p["data"]["rows"] if r["key"]==k)
            assert p["revision"]==2 and row["requirement"]=="2450 мм" and row["source"]["position"]==a
            assert not row.get("answer") and not row.get("decision")
