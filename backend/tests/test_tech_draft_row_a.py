from uuid import uuid4

from tests.test_api_flow import H, MGR, _ok, client  # noqa: F401


def test_manager_retry_new_row_without_delete_rights(client):
    headers = H(MGR)
    cid = _ok(client.get("/api/refs/clients", headers=headers))[0]["id"]
    fid = _ok(client.get("/api/refs/factories", headers=headers))[0]["id"]
    did = _ok(client.post("/api/deals", headers=headers, json={"client_id": cid, "site": "Новая строка"}), 201)["id"]
    pos = _ok(client.post(f"/api/deals/{did}/positions", headers=headers,
                          json={"factory_id": fid, "machine_type": "ПДМ", "model": "TEST", "qty": 1}), 201)
    path = f"/api/deals/{did}/positions/{pos['id']}/tech-params"
    original = _ok(client.get(path, headers=headers))["rows"]
    key = str(uuid4())
    draft = {"draft_id": key, "name_ru": "Параметр", "no": 888, "unit": "кВт", "section": "Моторы",
             "customer_requirement_ru": "50 кВт"}
    for value, expected in (("", "none"), ("50 А", "unknown"), ("50 кВт", "match")):
        draft["value_ru"] = value
        rows = _ok(client.put(path, headers=headers, json=[*original, draft]))["rows"]
        added = [r for r in rows if r["id"] == key]
        assert len(rows) == len(original) + 1 and len(added) == 1
        assert (added[0]["value_ru"], added[0]["req_status"]) == (value, expected)
    assert client.put(path, headers=headers, json=original).status_code == 403
    assert len(_ok(client.get(path, headers=headers))["rows"]) == len(original) + 1
