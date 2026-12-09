from io import BytesIO
from docx import Document
from tests.test_api_flow import client, _ok, H, MGR, CD, LOG  # noqa: F401


def test_multi_model_kp(client):
    def get(path, who=MGR):
        return _ok(client.get(path, headers=H(who)))
    def post(path, body, who=CD, code=200):
        return _ok(client.post(path, headers=H(who), json=body), code)
    customer = get("/api/refs/clients")[0]["id"]
    factory = get("/api/refs/factories")[0]["id"]
    deal = post("/api/deals", {"client_id":customer,"site":"Проверка построчного КП"}, MGR, 201)
    root = "/api/deals/" + deal["id"]
    ids = []
    for model, qty in [("ACY307G",7),("AJK320C",3),("AJK315H",4)]:
        ids.append(post(root+"/positions", {"factory_id":factory,"model":model,"qty":qty,"machine_type":"ПДМ",
                        "unit_price":10000,"currency":"CNY"}, MGR, 201)["id"])
    vid = get(root)["offer"]["id"]
    post(root+"/send-to-calc",{},MGR)
    post(root+"/logistics/batches", {"position_ids":ids, "items":{"broker_rub":3000,"door_to_door":{"amount":10000,"currency":"CNY"},
                                      "comments":{"broker_rub":"подтверждено","door_to_door":"подтверждено"}}},LOG,201)
    for pid in ids:
        _ok(client.put(root+"/logistics/positions/"+pid,headers=H(LOG),json={"hs_code":"8429519000","util_applies":False}))
    post(root+"/logistics/complete",{},LOG)
    url = root+"/variants/"+vid+"/model-prices"
    p = {"prices":{pid:{"unit":unit} for pid,unit in zip(ids,[30000,40000,50000])}}
    assert client.post(url,headers=H(MGR),json=p).status_code == 403
    assert post(url,p)["amount"] == 530000
    assert get(root,CD)["offer"]["price_rub"] is None
    assert post(url+"?preview=false",p)["amount"] == 530000
    schemes = get("/api/refs/payment-schemes",CD)
    calc = get(root+"/calc",CD)
    post(root+"/payment-terms", {"client_payments":schemes[0]["lines"],"factory_payments":{i:calc["payment_terms"]["default_factory"] for i in ids}})
    assert post(root+"/submit",{})["status"] == "approved"
    p["prices"][ids[1]].update(count=1,discount={"kind":"amount","value":1000})
    before = post(url,p)
    assert before["amount"] == 529000
    r1 = post(url+"?preview=false",p)
    assert r1["no"] == 1
    p["discount"] = {"kind":"amount","value":1400}
    after = post(url,p)
    assert after["amount"] == 527600 and after["margin"] < before["margin"]
    assert all(after["models"][k]["margin"] < before["models"][k]["margin"] for k in ids)
    r2 = post(url+"?preview=false",p)
    assert r2["no"] == 2
    for rev,expected in [(r1,"39 000.00"),(r2,"38 900.00")]:
        f = client.get(root+"/kp/revisions/"+rev["id"]+"/file",headers=H(CD))
        assert f.status_code == 200
        text = " ".join(c.text for t in Document(BytesIO(f.content)).tables for row in t.rows for c in row.cells)
        assert expected in text and all(m in text for m in ["ACY307G","AJK320C","AJK315H"])
