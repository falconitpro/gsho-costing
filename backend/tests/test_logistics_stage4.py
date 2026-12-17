"""Логистика, этап 4: новая структура расчёта — раздельные статьи утильсбора и сбора за ДТ, сбор по шкале на партию,
сертификация в валюте, документ соответствия, машина и ЗИП одним комплектом."""
from tests.test_api_flow import client, _ok, H, MGR, LOG, CD  # noqa: F401
from tests.test_logistics_batches import D2D, _items
from app.calc.costing import customs_fee_by_scale
from app.services.settings_service import DEFAULTS


def _deal(client, zip_=False, price=1000000):
    clients = _ok(client.get("/api/refs/clients", headers=H(MGR)))
    factories = _ok(client.get("/api/refs/factories", headers=H(MGR)))
    did = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": clients[0]["id"], "site": "Этап 4"}), 201)["id"]
    mk = lambda model, mt, p: _ok(client.post(f"/api/deals/{did}/positions", headers=H(MGR), json={
        "factory_id": factories[0]["id"], "model": model, "machine_type": mt, "qty": 2, "unit_price": p, "currency": "CNY"}), 201)
    m = mk("LG-4", "ПДМ", price)
    z = mk("LG-4-ZIP", "Комплект ЗИП", 50000) if zip_ else None
    _ok(client.post(f"/api/deals/{did}/send-to-calc", headers=H(MGR)))
    return did, m, z


def _put(client, did, pid, body):
    return _ok(client.put(f"/api/deals/{did}/logistics/positions/{pid}", headers=H(LOG), json=body))["logistics"]


def test_customs_fee_scale():
    sc = DEFAULTS["customs_fee_scale"]
    assert customs_fee_by_scale(150_000, sc) == 1231 and customs_fee_by_scale(200_000, sc) == 1231
    assert customs_fee_by_scale(200_000.01, sc) == 2462 and customs_fee_by_scale(9_000_000, sc) == 49240
    assert customs_fee_by_scale(25_000_000, sc) == 73860 and customs_fee_by_scale(0, sc) == 0


def test_util_and_customs_fee_are_separate_items(client):
    did, m, _ = _deal(client)
    lg = _put(client, did, m["id"], {"hs_code": "8429519000", "util_applies": True, "util_base_rate_rub": 172500, "util_coefficient": 4,
                                     "conformity": {"type": "СС", "scheme": "1с", "comment": "орган по сертификации"}})
    assert lg["util_fee_rub"] == 690000 and lg["util_basis"] == "81" and lg["conformity"] == {"type": "СС", "scheme": "1с", "comment": "орган по сертификации"}
    _ok(client.post(f"/api/deals/{did}/logistics/batches", headers=H(LOG), json={"name": "Партия 1", "items": D2D, "position_ids": [m["id"]]}), 201)
    _ok(client.post(f"/api/deals/{did}/logistics/complete", headers=H(LOG)))
    items, _ = _items(client, did)
    assert items["util_fee"] == 690000 * 2                       # один расчёт на машину, × 2 машины
    assert items["broker_util"] == 200000 * 2                    # «Брокер и СВХ» — без утильсбора
    assert items["customs_fee"] == 73860                         # один сбор на декларацию (партию), не на машину


def test_manual_customs_fee_on_batch(client):
    did, m, _ = _deal(client)
    _put(client, did, m["id"], {"hs_code": "8429519000", "util_applies": False, "util_exempt_reason": "не самоходная"})
    b = _ok(client.post(f"/api/deals/{did}/logistics/batches", headers=H(LOG), json={
        "name": "Партия 1", "items": {**D2D, "customs_fee_rub": 50000}, "position_ids": [m["id"]]}), 201)
    assert b["items"]["customs_fee_rub"] == 50000
    _ok(client.post(f"/api/deals/{did}/logistics/complete", headers=H(LOG)))
    items, _ = _items(client, did)
    assert items["customs_fee"] == 50000 and items["util_fee"] == 0
    r = client.patch(f"/api/deals/{did}/logistics/batches/{b['id']}", headers=H(LOG), json={"items": {**D2D, "customs_fee_rub": -1}})
    assert r.status_code in (409, 422)


def test_certification_in_currency(client):
    did, m, _ = _deal(client)
    lg = _put(client, did, m["id"], {"hs_code": "8429519000", "util_applies": False, "certification_rub": 10000, "certification_currency": "CNY",
                                     "vat_included": {"certification_rub": True}})
    assert lg["certification_currency"] == "CNY" and lg["vat_included"] == {}     # «с НДС» — только для рублей
    r = client.put(f"/api/deals/{did}/logistics/positions/{m['id']}", headers=H(LOG), json={"hs_code": "8429519000", "certification_currency": "GBP"})
    assert r.status_code == 422
    _ok(client.post(f"/api/deals/{did}/logistics/batches", headers=H(LOG), json={"name": "Партия 1", "items": D2D, "position_ids": [m["id"]]}), 201)
    _ok(client.post(f"/api/deals/{did}/logistics/complete", headers=H(LOG)))
    items, _ = _items(client, did)
    assert items["certification"] > 20000 * 5                     # 2 × 10 000 юаней по курсу, а не 20 000 рублей


def test_zip_in_kit_with_machine(client):
    did, m, z = _deal(client, zip_=True)
    _put(client, did, m["id"], {"hs_code": "8429519000", "duty_pct": 0, "util_applies": True, "util_base_rate_rub": 172500, "util_coefficient": 2})
    # ЗИП по умолчанию — в комплекте: код и утильсбор не нужны, даже если их прислали
    lz = _put(client, did, z["id"], {"hs_code": "", "util_applies": True, "util_coefficient": 3, "certification_rub": 5000})
    assert lz["util_fee_rub"] == 0 and lz["certification_rub"] == 0 and lz["hs_code"] == ""
    b1 = _ok(client.post(f"/api/deals/{did}/logistics/batches", headers=H(LOG), json={"name": "Партия 1", "items": D2D, "position_ids": [m["id"]]}), 201)
    _ok(client.post(f"/api/deals/{did}/logistics/complete", headers=H(LOG)))      # код ТН ВЭД у ЗИП в комплекте не требуется
    deal = _ok(client.get(f"/api/deals/{did}", headers=H(LOG)))
    assert next(p for p in deal["positions"] if p["id"] == z["id"])["batch_id"] == b1["id"]   # ЗИП — в партии своей машины
    items, _ = _items(client, did)
    assert items["util_fee"] == 172500 * 2 * 2                    # утильсбор — только у машин (2 шт.), у ЗИП нет


def test_zip_separate_needs_own_code(client):
    did, m, z = _deal(client, zip_=True)
    _put(client, did, m["id"], {"hs_code": "8429519000", "util_applies": False})
    lz = _put(client, did, z["id"], {"kit_with": "separate", "hs_code": ""})
    assert lz["kit_with"] == "separate"
    r = client.post(f"/api/deals/{did}/logistics/complete", headers=H(LOG))
    assert r.status_code == 422 and r.json()["detail"]["message"] == "Не задан код ТН ВЭД"
    bad = client.put(f"/api/deals/{did}/logistics/positions/{z['id']}", headers=H(LOG), json={"kit_with": z["id"]})
    assert bad.status_code == 422


def test_zip_kit_calc_uses_machine_rates_and_one_declaration(client):
    did, m, z = _deal(client, zip_=True)
    _put(client, did, m["id"], {"hs_code": "8429519000", "duty_pct": 5, "hs_manual_comment": "по ответу представителя", "util_applies": False})
    _put(client, did, z["id"], {"hs_code": ""})
    _ok(client.post(f"/api/deals/{did}/logistics/batches", headers=H(LOG), json={"name": "Партия 1", "items": D2D, "position_ids": [m["id"], z["id"]]}), 201)
    _ok(client.post(f"/api/deals/{did}/logistics/complete", headers=H(LOG)))
    calc = _ok(client.get(f"/api/deals/{did}/calc", headers=H(CD)))
    base = next(iter(calc["result"]["variants"].values()))["base"]
    assert base["items_rub"]["customs_fee"] == 73860              # машина и ЗИП — одна ДТ, один сбор
    pcs = {pc["position_id"]: pc for pc in base["positions"]}
    zc = pcs[z["id"]]
    assert zc["items_rub"]["customs_duty"] > 0 and abs(zc["items_rub"]["customs_duty"] - zc["customs_value_rub"] * 0.05) < 1
