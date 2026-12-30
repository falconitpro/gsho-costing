"""D-355: согласующие записки по виду, порог визы ЗГД."""

from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from tests.test_api_flow import FD, GD, H, MGR, _ok, client  # noqa: F401
from tests.test_office_bypass import _uid

CD = "cd@example.com"
YES = {"decision": "approve"}


@pytest.fixture
def org(client, monkeypatch):
    """Свои руководитель, роли и схемы: другие тесты общей базы на маршруты не влияют."""
    from app.db import SessionLocal
    from app.models import User
    from app.services import assignments, office

    with SessionLocal() as db:
        head = db.scalar(select(User).where(User.email == "memo-head@example.com"))
        if not head:
            head = User(external_id="memo-head", email="memo-head@example.com", display_name="Руководитель", roles=["observer"])
            db.add(head)
            db.commit()
        hid = head.id
        law = db.scalar(select(User.id).where(User.email == "lawyer@example.com")) or hid
    state = {"head": hid, "roles": {"cd": [_uid(CD)], "fd": [_uid(FD)], "lawyer": [law], "gd": [_uid(GD)]}}
    monkeypatch.setattr(assignments, "members", lambda db: {})
    monkeypatch.setattr(assignments, "heads", lambda db: {"sales": state["head"], "finance": state["head"]})
    monkeypatch.setattr(office, "routes_for", lambda db, doc: [])
    real = office.step_people
    monkeypatch.setattr(
        office, "step_people",
        lambda db, st: real(db, st) if st.get("user_id") else state["roles"].get(st.get("role"), []),
    )
    return state


def memo(client, kind, who=MGR, **values):
    meta = _ok(client.get("/api/office/meta", headers=H(who)))
    data = dict(
        entity_id=next(e["id"] for e in meta["entities"] if e["code"] == "ru"),
        doc_type_id=kind, subject="Записка", body="Текст", recipient_id=_uid(GD), **values,
    )
    return _ok(client.put("/api/office/work/draft/new", headers=H(who), json=data))


def plan(client, doc, who=MGR):
    return _ok(client.get(f"/api/office/docs/{doc['id']}/approval/preview", headers=H(who)))


def keys(steps, org):
    return ["head" if org["head"] and s.get("user_id") == org["head"] else s.get("role") or s.get("user_id") for s in steps]


@pytest.mark.parametrize("kind,rest", [
    ("work-1", []), ("work-16", ["cd", "fd"]), ("work-17", ["cd", "fd", "lawyer"]),
    ("work-18", ["fd"]), ("work-19", ["lawyer", "cd"]),
])
def test_route_by_kind(client, org, kind, rest):
    assert keys(plan(client, memo(client, kind, amount="20000"))["steps"], org) == ["head", *rest]
    p = plan(client, memo(client, kind, amount="20000.01"))
    assert keys(p["steps"], org) == ["head", *rest, "gd"] and p["gd"]
    assert "20 000 ₽" in p["steps"][-1]["title"]


def test_full_cycle_and_frozen_route(client, org):
    d = memo(client, "work-18", amount="25000")
    url = f"/api/office/docs/{d['id']}"
    assert client.get(url + "/approval/preview", headers=H(GD)).status_code == 409
    a = _ok(client.post(url + "/approval", headers=H(MGR), json={"steps": [{"user_id": _uid(CD)}]}))
    assert keys(a["approval"]["steps"], org) == ["head", "fd", _uid(CD), "gd"]
    assert client.post(url + "/approval/decide", headers=H(GD), json=YES).status_code == 403
    for who in ("memo-head@example.com", FD, CD, GD):
        assert not a["number"]
        a = _ok(client.post(url + "/approval/decide", headers=H(who), json=YES))
    assert a["status"] == "signed" and "-СЗ-" in a["number"]


def test_people_not_repeated(client, org):
    org["head"] = _uid(CD)                       # руководитель — КД: второй раз не визирует
    assert keys(plan(client, memo(client, "work-16"))["steps"], org) == ["head", "fd"]
    org["head"] = _uid(GD)                       # руководитель — ЗГД: визирует один раз, последним
    p = plan(client, memo(client, "work-18", amount="30000"))
    assert [s.get("role") or s["user_id"] for s in p["steps"]] == ["fd", _uid(GD)]
    org["head"] = None
    p = plan(client, memo(client, "work-18"))
    assert keys(p["steps"], org) == ["fd"] and "нет руководителя" in p["notes"][0]
    assert keys(plan(client, memo(client, "work-1"))["steps"], org) == ["gd"]


def test_author_is_head_or_approver(client, org):
    org["head"] = _uid(FD)
    p = plan(client, memo(client, "work-18", who=FD), FD)
    assert keys(p["steps"], org) == ["gd"] and len(p["notes"]) == 2


def test_missing_role_blocks(client, org):
    org["roles"]["lawyer"] = []
    d = memo(client, "work-19")
    r = client.get(f"/api/office/docs/{d['id']}/approval/preview", headers=H(MGR))
    assert r.status_code == 422 and "Нет действующего" in r.json()["detail"]


def test_currency(client, org):
    from app.core.clock import today
    from app.db import SessionLocal
    from app.models import FxRate

    d = memo(client, "work-18", amount="100", currency="XTS")
    assert "нет курса" in plan(client, d)["steps"][-1]["title"]
    with SessionLocal() as db:
        db.add(FxRate(on=today() - timedelta(days=1), currency="XTS", rate=200.0, source="cbr"))
        db.commit()
    try:
        assert not plan(client, d)["gd"]         # ровно 20 000
        assert plan(client, memo(client, "work-18", amount="100.01", currency="XTS"))["gd"]
    finally:
        with SessionLocal() as db:
            db.execute(delete(FxRate).where(FxRate.currency == "XTS"))
            db.commit()


def test_manual_kind_parallel_gd_last(client, org):
    d = memo(client, "work-2", amount="50000")
    url = f"/api/office/docs/{d['id']}"
    assert client.post(url + "/approval", headers=H(MGR), json={}).status_code == 422
    body = {"mode": "par", "steps": [{"role": "fd"}, {"role": "cd"}]}
    a = _ok(client.post(url + "/approval", headers=H(MGR), json=body))
    assert [s["status"] for s in a["approval"]["steps"]] == ["pending", "pending", "waiting"]
    _ok(client.post(url + "/approval/decide", headers=H(CD), json=YES))
    a = _ok(client.post(url + "/approval/decide", headers=H(FD), json=YES))
    assert [s["status"] for s in a["approval"]["steps"]] == ["approved", "approved", "pending"]
    assert _ok(client.post(url + "/approval/decide", headers=H(GD), json=YES))["number"]


def test_required_scheme_adds_steps(client, org, monkeypatch):
    from app.models import OfficeRoute
    from app.services import office

    row = OfficeRoute(id="memo-required", name="Обязательная", required=True, is_active=True, steps=[{"role": "lawyer", "title": ""}])
    monkeypatch.setattr(office, "routes_for", lambda db, doc: [row])
    d = memo(client, "work-18", amount="5")
    assert keys(plan(client, d)["steps"], org) == ["head", "fd", "lawyer"]
    a = _ok(client.post(f"/api/office/docs/{d['id']}/approval", headers=H(MGR), json={}))
    assert keys(a["approval"]["steps"], org) == ["head", "fd", "lawyer"]


def test_required_fields(client, org):
    d = memo(client, "work-17")
    r = client.post(f"/api/office/docs/{d['id']}/approval", headers=H(MGR), json={})
    assert r.status_code == 422 and "новый срок" in r.json()["detail"] and "договор" in r.json()["detail"]
    r = client.post(f"/api/office/docs/{memo(client, 'work-16')['id']}/approval", headers=H(MGR), json={})
    assert r.status_code == 422 and "сделка или договор" in r.json()["detail"]


def test_type_and_threshold_editing(client, org):
    path = "/api/office/work/types"
    t = next(x for x in _ok(client.get(path, headers=H(GD))) if x["id"] == "work-18")
    spec = {k: v for k, v in t.items() if k != "id"}
    url = path + "/work-18"
    assert client.put(url, headers=H(MGR), json=spec).status_code == 403
    d = memo(client, "work-18")
    sent = _ok(client.post(f"/api/office/docs/{memo(client, 'work-18', amount='5')['id']}/approval", headers=H(MGR), json={}))
    try:
        for bad in ({"head": False, "steps": []}, {"head": True, "steps": [{}]}, {"head": True, "steps": [{"role": "нет"}]}):
            assert client.put(url, headers=H(GD), json={**spec, "auto_route": bad}).status_code == 422
        _ok(client.put(url, headers=H(GD), json={**spec, "auto_route": {"head": False, "steps": [{"role": "cd"}]}}))
        assert keys(plan(client, d)["steps"], org) == ["cd"]
        same = _ok(client.get(f"/api/office/docs/{sent['id']}", headers=H(MGR)))
        assert keys(same["approval"]["steps"], org) == ["head", "fd"]
        old_page = {k: v for k, v in spec.items() if k != "auto_route"}
        rows = _ok(client.put(url, headers=H(GD), json=old_page))
        assert next(x for x in rows if x["id"] == "work-18")["auto_route"]["steps"][0]["role"] == "cd"
        _ok(client.put(url, headers=H(GD), json={**spec, "auto_route": None}))
        assert plan(client, d)["auto"] is False
    finally:
        _ok(client.put(url, headers=H(GD), json=spec))


def test_threshold_setting(client, org):
    from app.db import SessionLocal
    from app.services import memo_route, settings_service

    d = memo(client, "work-18", amount="10")
    with SessionLocal() as db:
        assert memo_route.threshold(db) == 20000
    old = settings_service.get
    try:
        settings_service.get = lambda db, key: 0 if key == "memo_gd_threshold" else old(db, key)
        assert plan(client, d)["gd"]
    finally:
        settings_service.get = old
