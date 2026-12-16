from tests.test_api_flow import H, MGR, CD, LOG, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def test_inline_edit_and_bulk_release(client):  # noqa: F811
    api, url, _, _ = fixture(client)
    pid = url.split("/")[-1]
    key = "common.width"

    def grid(n, code=200, user=MGR, **data):
        body = [dict(pid=pid, revision=n, edits=[dict(key=key, **data)])]
        r = client.post(api + "/batch/grid", json=body, headers=H(user))
        assert r.status_code == code, r.text

    def row():
        rows = _ok(client.get(api, headers=H(MGR)))["positions"][0]["data"]["rows"]
        return next(x for x in rows if x["key"] == key)

    def accept(n, code):
        body = [dict(pid=pid, revision=n, keys=[key])]
        r = client.post(api + "/batch/accept", headers=H(MGR), json=body)
        assert r.status_code == code, r.text

    # The deal itself is not visible to logistics. No revision must be created.
    grid(2, 404, LOG, factory="2000")
    grid(2, 422, confirm="phone")
    grid(2, 422, factory="уточняется", confirm="phone")
    grid(2, factory="2600")
    assert not row()["answer"]["confirmed"]
    grid(2, 409, confirm="phone")
    grid(3, confirm="phone")
    x = row()
    assert x["answer"]["checked_via"] == "Телефон"
    assert x["state"] == "diff" and not x["offer"]
    accept(4, 409)
    grid(4, factory="2400", proposal="2300", confirm="message")
    x = row()
    assert x["previous"]["value"] == "2600" and x["state"] == "match"
    assert x["proposal_draft"]["value"] == "2300" and not x["batch_match"]
    accept(5, 409)
    grid(5, proposal="")
    assert row()["batch_match"]
    accept(6, 200)
    assert row()["offer"] and row()["contract"]
    grid(7, 409, factory="2100")


def test_review_blocks_bulk_but_does_not_change_answers(client):  # noqa: F811
    from app.db import SessionLocal
    from app.services import tech_pilot_queue as pilot
    from app.models import Position
    api, url, _, _ = fixture(client)
    pid=url.split("/")[-1]
    key="common.width"
    h=H(MGR)
    _ok(client.post(api+"/batch/grid",headers=h,json=[dict(pid=pid,revision=2,
        edits=[dict(key=key,factory="2400",confirm="message")])]))
    def current_row():
        pos=_ok(client.get(api,headers=h))["positions"][0]
        assert pos["revision"]==3
        return next(r for r in pos["data"]["rows"] if r["key"]==key)
    before=current_row()
    assert before["batch_match"]
    with SessionLocal() as db:
        job=db.get(pilot.Job,pid)
        job.result={"base":pilot.tc.fingerprint(db.get(Position,pid)),
                    "items":[dict(key=key,semantic="Выводы ИИ различаются.",value="2400")]}
        job.state="done"
        db.commit()
    assert not current_row()["batch_match"]
    response=client.post(api+"/batch/accept",headers=h,json=[dict(pid=pid,revision=3,keys=[key])])
    assert response.status_code==409
    assert current_row()["answer"]==before["answer"]


def test_inline_proposal_never_becomes_answer(client):  # noqa: F811
    api, url, _, _ = fixture(client)
    pid = url.split("/")[-1]
    key = "common.width"
    body = [dict(pid=pid, revision=2, edits=[dict(key=key, proposal="2200")])]
    _ok(client.post(api + "/batch/grid", json=body, headers=H(MGR)))
    cmd = dict(
        action="decision",
        revision=3,
        keys=[key],
        kind="director",
        final="2200",
        terms=True,
    )
    assert client.post(url, json=cmd, headers=H(MGR)).status_code == 403
    _ok(client.post(url, json=cmd, headers=H(CD)))
    rows = _ok(client.get(api, headers=H(CD)))["positions"][0]["data"]["rows"]
    r = next(r for r in rows if r["key"] == key)
    assert not r.get("proposal_draft") and not r.get("answer")
    assert r["offer"] and not r["contract"]
