from tests.test_api_flow import client, _ok, H, MGR, GD, FD


def draft(client, **values):
    meta = _ok(client.get("/api/office/meta", headers=H(MGR)))
    data = dict(entity_id=next(e["id"] for e in meta["entities"] if e["code"] == "ru"), doc_type_id="work-1")
    data.update(values)
    return _ok(client.put("/api/office/work/draft/new", headers=H(MGR), json=data))


def test_draft_access(client):
    assert len(_ok(client.get("/api/office/work/types", headers=H(MGR)))) >= 15
    d = draft(client, amount="350000.21", visibility="secret")
    url = "/api/office/docs/" + d["id"]
    assert client.get(url, headers=H(FD)).status_code == 404
    assert client.get(url, headers=H("office@example.com")).status_code == 404
    assert _ok(client.get(url, headers=H(GD)))["amount"] == "350000.21"
    data = dict(entity_id=d["entity_id"], doc_type_id="work-1", stamp=d["stamp"], subject="Тема")
    edit = "/api/office/work/draft/" + d["id"]
    assert _ok(client.put(edit, headers=H(MGR), json=data))["subject"] == "Тема"
    assert client.put(edit, headers=H(MGR), json=data).status_code == 409
    doc = _ok(client.post(url+"/files", headers=H(MGR), files={"file": ("note.txt", b"test")}), 201)
    file = "/files/" + doc["files"][0]["id"]
    assert client.get(url+file, headers=H(FD)).status_code == 404
    assert not _ok(client.delete(edit+file, headers=H(MGR)))["files"]
