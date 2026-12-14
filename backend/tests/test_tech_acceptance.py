from types import SimpleNamespace

import pytest

from app.services.tech_impact import pricing, consequences
from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def test_questions_and_undo(client):  # noqa: F811
    api, url, factory, _ = fixture(client)
    h = H(MGR)
    req = dict(revision=2, recipient="factory", lang="zh", due="2030-04-01")
    for _ in range(2):
        record = _ok(client.post(url+"/question-log", json=req, headers=h))
        assert record["target_id"] == factory["id"] and record["count"]
    assert len(_ok(client.get(api+"/question-log", headers=h))) == 1
    assert client.get(url+"/questions/factory?revision=2", headers=h).status_code == 200
    decision = dict(action="decision", keys=["common.width"], revision=2, kind="reject", note="Тест")
    assert _ok(client.post(url, json=decision, headers=H(CD)))["revision"] == 3
    assert client.post(url+"/question-log", json=req, headers=h).status_code == 409
    undo = dict(action="undo_decision", keys=decision["keys"], revision=3, terms=True)
    assert client.post(url, json=undo, headers=h).status_code == 403
    assert _ok(client.post(url, json=undo, headers=H(CD)))["revision"] == 4
    assert client.post(url, json=undo, headers=H(CD)).status_code == 409
    assert len(_ok(client.get(url+"/history", headers=h))) == 4
    row = next(r for r in _ok(client.get(api, headers=h))["positions"][0]["data"]["rows"]
               if r["key"] == "common.width")
    assert not row.get("decision")


@pytest.mark.parametrize("per_unit,factor", [(True, 3), (False, 1)])
def test_impact(per_unit, factor):
    option = SimpleNamespace(id="a", per_unit=per_unit, qty=2, cost=100, currency="CNY",
                             install_cost_rub=15, needs_install=True, supplier_lead_days=30, install_days=2,
                             installer="service", supplier="Service")
    pos = SimpleNamespace(local_option_rows=[option], qty=3, model="Series")
    approved = {"a":{}}
    pricing(pos, approved)
    x = approved["a"]["impact"]
    assert x["qty"] == 2*factor and x["purchase"] == str(200*factor) and x["install"] == str(15*factor)
    old = dict(qty=2, model="Series", rows={"common.width":dict(legacy=["position.old"], name="Ширина",
               unit="мм", requirement="2300", critical=True)})
    delta = consequences(pos, old, [dict(id="old", name_ru="Ширина", unit="мм", customer_requirement_ru="2100")])
    assert delta == [["Количество",2,3,"Проверить расчёт и документы"],
                     ["Ширина","2300 мм","2100 мм","Повторное согласование"]]
