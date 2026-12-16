from tests.test_api_flow import GD, H, MGR, CD, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def test_scoped_form(client):
    base, url, _, _ = fixture(client)
    path = url + "/factory-form"
    def act(action, who=MGR, code=200):
        return _ok(client.post(path, headers=H(who), json=dict(action=action, revision=2)), code)
    assert not _ok(client.get(path+"?revision=2", headers=H(MGR)))["enabled"]
    act("issue", code=409)
    act("enable", CD, 403)
    act("enable", GD)
    def link():
        page, token = act("issue")["link"].split("#")
        assert client.get(page).status_code == 200
        return lambda **kw: client.post(page, json={"code": token, **kw})
    public = link()
    act("revoke")
    assert public().status_code == 410
    public = link()
    act("disable", GD)
    assert public().status_code == 410
    act("enable", GD)
    public = link()
    data = _ok(public())
    assert set(data) == {"model", "fields"} and data["model"] == "Alpha"
    assert all(not set(r).intersection({"source", "decision", "answer", "manual_by"}) for r in data["fields"])
    line = dict(value="2400", basis="Паспорт", confirmation="Да / 是")
    assert public(rows={"wrong": line}).status_code == 422
    assert public(rows={"common.width": dict(line, basis=" ")}).status_code == 422
    assert _ok(public(rows={"common.width": line}))["received"]
    assert public().status_code == 410
    answer = client.get(path+"?revision=2&download=true", headers=H(MGR))
    assert answer.status_code == 200
    review = _ok(client.post(url+"/answer", headers=H(MGR), data={"revision":2},
                             files={"file":("answer.xlsx", answer.content)}))
    assert len(review["changes"]) == 1 and review["changes"][0]["answer"]["value"] == "2400"
    assert review["changes"][0]["previous"] == ""
    act("issue", code=409)


def test_revision_closes_form(client):
    _, url, _, _ = fixture(client)
    path = url + "/factory-form"
    for action in ["enable", "issue"]:
        result = _ok(client.post(path, headers=H(GD), json=dict(action=action, revision=2)))
    page, token = result["link"].split("#")
    _ok(client.post(url, headers=H(MGR), json=dict(action="requirements", revision=2,
                                                 items=[dict(key="common.width", value="не более 2400 мм")])))
    assert client.post(page, json={"code":token}).status_code == 409
