from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401


def test_pilot_read_only_on_copy(client):  # noqa: F811
    c = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    f = _ok(client.get("/api/refs/factories", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": c["id"], "site": "Пилот"}), 201)
    base = f"/api/deals/{deal['id']}/positions"
    p = _ok(client.post(base, headers=H(MGR), json={"factory_id": f["id"], "machine_type": "ПДМ", "model": "Пилот",
                                                   "qty": 1, "unit_price": 1, "currency": "CNY"}), 201)
    base += "/" + p["id"]
    table = base + "/tech-params"
    desk = f"/api/deals/{deal['id']}/tech-desk"
    initial = _ok(client.get(desk, headers=H(MGR)))
    assert initial[0]["id"] == p["id"] and "unit_price" not in initial[0]
    assert _ok(client.get(desk, headers=H(MGR))) == initial
    url = base + "/tech-profile/pilot-1/"
    before = _ok(client.get(table, headers=H(MGR)))["rows"]
    for profile in ("lhd-bev", "truck-bev", "lhd-diesel", "truck-diesel"):
        preview = _ok(client.get(url + profile, headers=H(MGR)))
        assert preview["version"] == "pilot-1"
        r = client.get(url + profile + "?xlsx=true", headers=H(MGR))
        assert r.status_code == 200 and r.content[:2] == b"PK"
        reviewed = _ok(client.post(url + profile + "/review", headers=H(MGR), files={"file": ("response.xlsx", r.content)}))
        assert reviewed["answered"] == 0
    assert _ok(client.get(table, headers=H(MGR)))["rows"] == before
    assert client.get(url + "other", headers=H(MGR)).status_code == 404
    # При явном конфликте до выбора сотрудника обязательно требовать проверки.
    before.append(dict(name_ru="Дизельный двигатель", required=True, customer_requirement_ru="указать модель"))
    _ok(client.put(table, headers=H(CD), json=before))
    rows = _ok(client.get(desk, headers=H(MGR)))[0]["rows"]
    assert any(r["state"] == "missing" and r["name"] == "Дизельный двигатель" for r in rows)
    r = client.get(url + "lhd-bev?xlsx=true", headers=H(MGR))
    assert r.status_code == 409 and "Дизельный двигатель: «указать модель»" in r.json()["detail"]
    view = _ok(client.get(url + "lhd-bev", headers=H(MGR)))
    assert len(view["blocking"]) == 1 and any(f["blocking"] for f in view["excluded"])
