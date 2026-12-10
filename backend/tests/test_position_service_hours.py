"""Ресурс сервиса по позиции: часть машин на 4000 м·ч, часть на 8000, модели без сервиса не рассчитываются."""
from tests.test_api_flow import client, _ok, H, MGR, LOG, SVC, CD  # noqa: F401

REGS = [{"name": "ТО-1", "interval_hours": 500, "operations": [{"name": "Осмотр", "hours": 2, "qualification": "mechanic", "spare_part_rows": []}]}]


def test_position_service_hours(client):
    customer = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]["id"]
    factory = _ok(client.get("/api/refs/factories", headers=H(MGR)))[0]["id"]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": customer, "site": "Ресурс по позициям",
                                                            "service_flag": True, "target_hours": 5000}), 201)
    root = "/api/deals/" + deal["id"]
    ids = [_ok(client.post(root + "/positions", headers=H(MGR), json={"factory_id": factory, "model": m, "qty": q, "machine_type": "ПДМ",
                                                                      "unit_price": 10000, "currency": "CNY"}), 201)["id"]
           for m, q in [("ACY307G", 3), ("ACY307G", 4), ("AJK320C", 3), ("AJK315H", 4)]]
    url = lambda pid: f"{root}/service/positions/{pid}/hours"
    assert client.put(url(ids[0]), headers=H(MGR), json={"hours": 4000, "reason": "п. 3 ТЗ"}).status_code == 403
    assert client.put(url(ids[0]), headers=H(CD), json={"hours": 4000, "reason": ""}).status_code == 422
    assert client.put(url(ids[0]), headers=H(CD), json={"hours": 50, "reason": "п. 3 ТЗ"}).status_code == 422
    _ok(client.put(url(ids[0]), headers=H(CD), json={"hours": 4000, "reason": "п. 3 ТЗ: партия 1"}))
    _ok(client.post(root + "/send-to-calc", headers=H(MGR)))
    _ok(client.put(url(ids[1]), headers=H(SVC), json={"hours": 8000, "reason": "п. 3 ТЗ: партия 2"}))
    _ok(client.put(url(ids[3]), headers=H(SVC), json={"hours": 0, "reason": "п. 5 ТЗ: без сервиса"}))
    hours = [_ok(client.get(f"{root}/service/positions/{p}/defaults", headers=H(SVC)))["target_hours"] for p in ids[:3]]
    assert hours == [4000, 8000, 5000]
    assert client.post(f"{root}/service/positions/{ids[3]}/calc", headers=H(SVC), json={"regulations": REGS}).status_code == 409
    runs = {}
    for p in ids[:3]:
        runs[p] = _ok(client.post(f"{root}/service/positions/{p}/calc", headers=H(SVC), json={"regulations": REGS, "hours_per_month": 400}))
    assert [runs[p]["executions"]["ТО-1"] for p in ids[:3]] == [8, 16, 10]
    # смена ресурса после расчёта сбрасывает расчёт позиции и завершение блока
    _ok(client.put(url(ids[2]), headers=H(SVC), json={"hours": 0, "reason": "клиент отказался от сервиса"}))
    d = _ok(client.get(root, headers=H(CD)))
    pos = {p["id"]: p for p in d["positions"]}
    assert pos[ids[2]]["service_hours"] == 0 and not pos[ids[2]]["service_calc"].get("result")
    assert _ok(client.post(root + "/service/complete", headers=H(SVC)))["status"] in ("logistics_calc", "service_calc", "calc_ready")
