"""Логистика, этап 3: сохранение без потерь. Правка партии не стирает поля, которых нет в форме логиста;
позиция сохраняет комментарий к ручной ставке и данные других экранов."""
from tests.test_api_flow import client, _ok, H, MGR, LOG  # noqa: F401
from tests.test_logistics_batches import _deal, D2D


def _patch(client, did, bid, body):
    return _ok(client.patch(f"/api/deals/{did}/logistics/batches/{bid}", headers=H(LOG), json=body))


def test_batch_patch_keeps_fields_outside_form(client):
    did, pos = _deal(client)
    b = _ok(client.post(f"/api/deals/{did}/logistics/batches", headers=H(LOG), json={
        "name": "Партия А", "items": {**D2D, "insurance_amount": {"amount": 5000, "currency": "CNY"}, "extra_note": "из исполнения"},
        "position_ids": [pos["id"]], "weight_kg": 17240, "volume_m3": 51.4, "ready_from": "2026-12-01", "ready_to": "2026-12-10",
        "border_actual": "2026-12-15", "payments": [{"amount": 1000, "on": "2026-12-20"}]}), 201)
    # форма логиста присылает только свои поля (как LogisticsBlock.saveBatch)
    out = _patch(client, did, b["id"], {"name": "Партия А", "route": "новый маршрут", "transport_units": 2, "transit_days": 15, "customs_days": 5,
                                        "rf_delivery_days": 5, "border_planned": None, "allocation": "cost",
                                        "items": {**D2D, "broker_rub": 210000, "per_unit": True}, "position_ids": [pos["id"]]})
    assert out["route"] == "новый маршрут" and out["transport_units"] == 2
    assert out["weight_kg"] == 17240 and out["volume_m3"] == 51.4
    assert str(out["ready_from"]) == "2026-12-01" and str(out["ready_to"]) == "2026-12-10"
    assert str(out["border_actual"]) == "2026-12-15"
    assert out["payments"] == [{"amount": 1000, "on": "2026-12-20"}]
    assert out["items"]["broker_rub"] == 210000 and out["items"]["extra_note"] == "из исполнения"
    assert out["items"]["insurance_amount"] == {"amount": 5000, "currency": "CNY"}


def test_batch_patch_without_positions_keeps_membership(client):
    did, pos = _deal(client)
    b = _ok(client.post(f"/api/deals/{did}/logistics/batches", headers=H(LOG), json={"name": "Партия Б", "items": D2D, "position_ids": [pos["id"]]}), 201)
    _patch(client, did, b["id"], {"transit_days": 20})
    deal = _ok(client.get(f"/api/deals/{did}", headers=H(LOG)))
    assert next(p for p in deal["positions"] if p["id"] == pos["id"])["batch_id"] == b["id"]


def test_batch_patch_switches_insurance_mode(client):
    did, pos = _deal(client)
    b = _ok(client.post(f"/api/deals/{did}/logistics/batches", headers=H(LOG), json={
        "name": "Партия В", "items": {**D2D, "insurance_amount": {"amount": 5000, "currency": "CNY"}}, "position_ids": [pos["id"]]}), 201)
    out = _patch(client, did, b["id"], {"items": {**D2D, "insurance_pct": 0.3}})
    assert out["items"]["insurance_pct"] == 0.3 and "insurance_amount" not in out["items"]


def test_position_save_keeps_other_keys(client):
    did, pos = _deal(client)
    url = f"/api/deals/{did}/logistics/positions/{pos['id']}"
    _ok(client.put(url, headers=H(LOG), json={"hs_code": "8429519000", "util_applies": False, "certifications": ["ДС, схема 1д"]}))
    out = _ok(client.put(url, headers=H(LOG), json={"hs_code": "8429519000", "util_applies": False, "volume_m3": 40}))
    assert out["logistics"]["certifications"] == ["ДС, схема 1д"] and out["logistics"]["volume_m3"] == 40
