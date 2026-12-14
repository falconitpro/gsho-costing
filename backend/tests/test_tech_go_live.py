from io import BytesIO
from uuid import uuid4

from openpyxl import load_workbook

from app.calc.types import LocalOptionInput
from app.services.tech_impact import simulate
from tests.fixtures import sample_deal
from tests.test_api_flow import CD, MGR, GD, H, client, _ok  # noqa: F401
from tests.test_tech_matrix import fixture


def test_compare_full_price_and_margin():
    inp = sample_deal(price_b=120_000_000)
    opt = LocalOptionInput(id="addon", name="Система мониторинга", qty=3, cost=100000,
                           install_cost_rub=120000, install_days=7, install_stage="before_handover")
    inp.positions[0].local_options.append(opt)
    original = inp.model_dump()
    data = simulate(inp, inp.positions[0].id, opt.id)
    assert len(data) == 2 and inp.model_dump() == original
    for r in data:
        assert r["after"]["cost"] > r["before"]["cost"]
        assert r["after"]["days"] >= r["before"]["days"]
        assert r["after"]["margin"] < r["before"]["margin"]
    inp.variants[0].price_rub = None
    assert simulate(inp, inp.positions[0].id, opt.id)[0]["after"]["margin"] is None


def test_global_extension(client):  # noqa: F811
    api, url, factory, _ = fixture(client)
    endpoint = api + "/profile-fields"
    h = H(GD)
    def read():
        return _ok(client.get(endpoint, headers=h))

    def post(body, code=200, who=GD):
        res = client.post(endpoint, headers=H(who), json=body)
        assert res.status_code == code, res.text
        return res.json()

    uid = uuid4().hex[:9]
    version = read()["version"]
    cmd = dict(action="add", version=version, profiles=["lhd-bev"], name="Глубина ниши "+uid,
               en="Bay depth "+uid, zh="安装深度"+uid, section="Монтаж", unit="мм", critical=True)
    post(cmd, 403, CD)
    post(cmd, 403, MGR)
    post(dict(cmd, name="Статус поставщика"), 422)
    post(dict(cmd, profiles=["unknown"]), 422)
    plan = post(cmd)
    assert read()["version"] == version
    post(dict(cmd, name="Другой параметр", token=plan["token"]), 409)
    row = post(dict(cmd,token=plan["token"]))
    post(dict(cmd,token=plan["token"]), 409)
    post(dict(cmd,version=read()["version"]), 422)
    assert uid not in client.get(api,headers=h).text
    assert uid in client.get(api+"/handbook",headers=h).text
    setup = dict(action="setup", revision=2, terms=True, recipient=factory["id"], profile="lhd-bev",
                 details=dict(brand="Test",country="CN",site="Test"))
    _ok(client.post(url,headers=h,json=setup))
    def sheet():
        r = client.get(url+"/rfq?revision=3", headers=h)
        assert r.status_code == 200, r.text[:100]
        return load_workbook(BytesIO(r.content)).active
    assert row["code"] in [cell.value for cell in sheet()["A"]]
    for action in ["archive","restore","archive"]:
        change = dict(action=action, code=row["code"], version=read()["version"])
        posted = post(dict(change, token=post(change)["token"]))
        assert posted["archived"] == (action == "archive")
        assert (uid in client.get(api+"/handbook",headers=h).text) == (action == "restore")
    assert row["code"] in [cell.value for cell in sheet()["A"]]
    assert client.get(url+"/option-impact/missing?stamp=x",headers=H(MGR)).status_code == 403
    assert client.get(url+"/option-impact/missing?stamp=x",headers=H(CD)).status_code == 409


def test_conservative_ranges():
    from app.services.tech_bounds import compare
    from app.services.technical_case import status
    assert compare("≥ 280 мм","не менее 250","мм")[0] == "match"
    assert compare("≥ 280 мм","> 280","мм")[0] == "unknown"
    assert compare("≥ 280 мм","< 280","мм")[0] == "mismatch"
    assert compare("≥ 0,3 м","не менее 250","мм")[0] == "match"
    assert compare("≤ 2400 мм","не более 2,5 м","мм")[0] == "match"
    assert compare("≥ 20 кг","≤ 20 мм","мм")[0] == "unknown"
    assert compare("200 ± 20 мм","≤ 190 мм","мм")[0] == "unknown"
    assert "6002" in compare("5802 ± 200 мм","не более 5850","мм")[1]
    assert compare("200 ± 20 мм","≤ 179 мм","мм")[0] == "mismatch"
    assert compare("3150 мм","указать","мм")[0] == "fact"
    assert compare("указать","указать","мм")[0] == "unknown"
    assert compare("3150 мм","указать не менее 3800","мм")[0] == "unknown"
    assert status(dict(key="width", unit="мм", requirement="указать",answer=dict(value="2279",confirmed=False)))=="verify"
    assert compare("120 кг","120 кг","мм")[0]=="unknown"
    assert compare("120 кг","120 ± 5 кг","ч")[0]=="unknown"
    assert compare("120 кг","указать","мм")[0]=="unknown"
    assert compare("120","<120","мм")[0]=="mismatch"
    assert compare(">120",">=120","мм")[0]=="match"
    from app.services.tech_quality import question
    advice=question(dict(state="diff", name="Ковш с поплавковой подвеской", requirement="да"))
    assert advice[0]=="major" and "подвески" in advice[1]
