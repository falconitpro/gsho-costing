from tests.test_api_flow import client, _ok, H, MGR, GD, FD


def draft(client, **values):
    meta = _ok(client.get("/api/office/meta", headers=H(MGR)))
    data = dict(
        entity_id=next(e["id"] for e in meta["entities"] if e["code"] == "ru"),
        doc_type_id="work-1",
    )
    data.update(values)
    return _ok(client.put("/api/office/work/draft/new", headers=H(MGR), json=data))


def test_draft_access(client):
    assert len(_ok(client.get("/api/office/work/types", headers=H(MGR)))) >= 15
    d = draft(client, amount="350000.21", visibility="secret")
    url = "/api/office/docs/" + d["id"]
    assert client.get(url, headers=H(FD)).status_code == 404
    assert client.get(url, headers=H("office@example.com")).status_code == 404
    assert _ok(client.get(url, headers=H(GD)))["amount"] == "350000.21"
    data = dict(
        entity_id=d["entity_id"], doc_type_id="work-1", stamp=d["stamp"], subject="Тема"
    )
    edit = "/api/office/work/draft/" + d["id"]
    assert _ok(client.put(edit, headers=H(MGR), json=data))["subject"] == "Тема"
    assert client.put(edit, headers=H(MGR), json=data).status_code == 409
    doc = _ok(
        client.post(
            url + "/files", headers=H(MGR), files={"file": ("note.txt", b"test")}
        ),
        201,
    )
    file = "/files/" + doc["files"][0]["id"]
    assert client.get(url + file, headers=H(FD)).status_code == 404
    assert not _ok(client.delete(edit + file, headers=H(MGR)))["files"]


def test_disabled_type_existing_draft(client):
    from uuid import uuid4

    path = "/api/office/work/"
    code = uuid4().hex[:12].upper()
    spec = dict(
        code=code, name=code, group_name="Тест", base_kind="internal", journal="ВН"
    )
    rows = _ok(client.put(path + "types/new", headers=H(GD), json=spec))
    tid = next(x["id"] for x in rows if x["code"] == code)
    d = draft(client, doc_type_id=tid)
    _ok(
        client.put(
            path + "types/" + tid, headers=H(GD), json=dict(spec, is_active=False)
        )
    )
    assert tid not in {x["id"] for x in _ok(client.get(path + "types", headers=H(MGR)))}
    lookup = path + "types?draft_id=" + d["id"]
    assert tid in {x["id"] for x in _ok(client.get(lookup, headers=H(MGR)))}
    assert client.get(lookup, headers=H(FD)).status_code == 404
    data = dict(
        entity_id=d["entity_id"], doc_type_id=tid, stamp=d["stamp"], subject="Правка"
    )
    assert client.put(path + "draft/new", headers=H(MGR), json=data).status_code == 422
    assert (
        _ok(client.put(path + "draft/" + d["id"], headers=H(MGR), json=data))["subject"]
        == "Правка"
    )


def test_work_links(client):
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(
        client.post(
            "/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "Север"}
        ),
        201,
    )
    base = "/api/office/work/lookup"
    data = _ok(
        client.get(base, params={"kind": "deal", "oid": deal["id"]}, headers=H(MGR))
    )
    assert data["links"][1]["id"] == cl["id"]
    d = draft(client, links=data["links"] * 2)
    assert (
        len(d["links"]) == 2
        and d["client_id"] == cl["id"]
        and d["deal_ids"] == [deal["id"]]
    )
    for ref in data["links"]:
        params = {"obj": ref["kind"] + ":" + ref["id"]}
        rows = _ok(
            client.get("/api/office/work/register", params=params, headers=H(MGR))
        )
        assert d["id"] in [r["id"] for r in rows["items"]]
        other = _ok(
            client.get("/api/office/work/register", params=params, headers=H(FD))
        )
        assert d["id"] not in [r["id"] for r in other["items"]]
    c = _ok(
        client.post(
            "/api/legal/contracts",
            headers=H(GD),
            json={
                "kind": "logistics",
                "own_entity_id": d["entity_id"],
                "cp_name": "Тестовый перевозчик",
                "subject": "Доставка",
                "amount": 1000,
                "currency": "rub",
            },
        ),
        201,
    )
    result = _ok(
        client.get(base, params={"kind": "contract", "oid": c["id"]}, headers=H(GD))
    )
    assert result["links"][0]["entity"] == d["entity_id"]
    assert (
        client.get(
            base, params={"kind": "contract", "oid": c["id"]}, headers=H(MGR)
        ).status_code
        == 404
    )


def test_work_revision_cycle(client):
    from tests.test_office_bypass import _uid
    import shutil
    from app.db import SessionLocal
    from app.models import OfficeRoute
    from sqlalchemy import select

    target = _uid(FD)
    d = draft(client, subject="Сервис", body="Первая редакция", amount="110.50")
    url = "/api/office/docs/" + d["id"]
    edit = "/api/office/work/draft/" + d["id"]
    with SessionLocal() as db:
        routes = list(
            db.scalars(
                select(OfficeRoute).where(
                    OfficeRoute.required.is_(True), OfficeRoute.is_active.is_(True)
                )
            )
        )
        route = next(
            (
                r
                for r in routes
                if (not r.kinds or "memo" in r.kinds)
                and not r.categories
                and (not r.entity_id or r.entity_id == d["entity_id"])
            ),
            None,
        )
        assert route is None, "Нужна чистая тестовая организация"
    start = {"steps": [{"user_id": target}], "mode": "seq"}
    assert client.post(url + "/approval", json=start, headers=H(MGR)).status_code == 422
    data = {
        k: d[k]
        for k in ("entity_id", "doc_type_id", "subject", "body", "stamp", "amount")
    }
    data.update(recipient_id=target)
    _ok(client.put(edit, json=data, headers=H(MGR)))
    doc = _ok(
        client.post(
            url + "/files", headers=H(MGR), files={"file": ("cost.txt", b"old")}
        ),
        201,
    )
    fid = doc["files"][0]["id"]
    a = _ok(client.post(url + "/approval", json=start, headers=H(MGR)))
    assert a["revision_no"] == 1 and a["status"] == "approval"
    assert (
        client.post(
            url + "/files", headers=H(MGR), files={"file": ("other.txt", b"new")}
        ).status_code
        == 409
    )
    assert client.put(edit, json=data, headers=H(MGR)).status_code == 409
    assert (
        client.get(url + "/revisions", headers=H("office@example.com")).status_code
        == 404
    )
    _ok(
        client.post(
            url + "/approval/decide",
            headers=H(FD),
            json={"decision": "reject", "comment": "Уточните сумму"},
        )
    )
    r = _ok(client.delete(edit + "/files/" + fid, headers=H(MGR)))
    data.update(stamp=r["stamp"], amount="100.23", body="Вторая редакция")
    _ok(client.put(edit, json=data, headers=H(MGR)))
    _ok(client.post(url + "/approval", json=start, headers=H(MGR)))
    result = _ok(
        client.post(
            url + "/approval/decide", headers=H(FD), json={"decision": "approve"}
        )
    )
    assert result["status"] == "signed" and "-СЗ-" in result["number"]
    assert result["sign_method"] == "author" and result["signer_id"] is None
    rev = _ok(client.get(url + "/revisions", headers=H(FD)))
    assert [r["amount"] for r in rev] == ["100.23", "110.50"]
    assert (
        client.get(url + "/revisions/1/files/" + fid, headers=H(FD)).content == b"old"
    )
    assert (
        client.get(
            url + "/revisions/1/files/" + fid, headers=H("office@example.com")
        ).status_code
        == 404
    )
    assert (
        client.get(url + "/work.pdf", headers=H("office@example.com")).status_code
        == 404
    )
    if shutil.which("soffice"):
        import pymupdf

        raw = client.get(url + "/work.pdf", headers=H(GD))
        assert raw.status_code == 200 and raw.content.startswith(b"%PDF")
        with pymupdf.open(stream=raw.content, filetype="pdf") as pdf:
            text = " ".join(p.get_text() for p in pdf)
            assert "Вторая редакция" in text and "Уточните сумму" in text
            assert "Подтверждено автором" in text and "не подписан" not in text
    version = _ok(
        client.post(
            url + "/version",
            headers=H(MGR),
            json={"mode": "replace", "reason": "Уточнение"},
        ),
        201,
    )
    assert (
        version["doc_type_id"] == d["doc_type_id"] and version["recipient_id"] == target
    )
    assert version["revision_no"] == 0 and version["status"] == "draft"


def test_memo_number_after_last_visa(client):
    from tests.test_office_bypass import _uid

    fd, gd, mgr = _uid(FD), _uid(GD), _uid(MGR)
    d = draft(client, subject="Записка", body="Текст", recipient_id=gd)
    url = "/api/office/docs/" + d["id"]
    # без согласования номера нет, чужую записку отправить нельзя, самому себе — тоже
    assert client.post(url + "/sign", json={}, headers=H(MGR)).status_code == 409
    one = {"steps": [{"user_id": fd}]}
    assert client.post(url + "/approval", json=one, headers=H(GD)).status_code in (403, 404)
    own = {"steps": [{"user_id": mgr}]}
    assert client.post(url + "/approval", json=own, headers=H(MGR)).status_code == 422
    route = {"steps": [{"user_id": mgr}, {"user_id": fd}, {"user_id": gd}]}
    a = _ok(client.post(url + "/approval", json=route, headers=H(MGR)))
    assert [s["user_id"] for s in a["approval"]["steps"]] == [fd, gd]
    assert a["approval"]["my_step"] is None and not a["number"]
    a = _ok(client.post(url + "/approval/decide", headers=H(FD), json={"decision": "approve"}))
    assert a["status"] == "approval" and not a["number"]
    a = _ok(client.post(url + "/approval/decide", headers=H(GD), json={"decision": "approve"}))
    assert a["number"] and a["reg_date"] and a["status_title"] == "согласовано, номер присвоен"
    assert a["signer"]
    second = client.post(url + "/approval/decide", headers=H(GD), json={"decision": "approve"})
    assert second.status_code == 403
    assert client.delete(url, headers=H(MGR)).status_code == 409


def test_author_deletes_unsent_memo(client):
    d = draft(client, subject="Лишняя")
    url = "/api/office/docs/" + d["id"]
    assert client.delete(url, headers=H(FD)).status_code == 404
    _ok(client.delete(url, headers=H(MGR)))
    assert client.get(url, headers=H(MGR)).status_code == 404


def test_other_types_keep_signing_order(client):
    from tests.test_office_bypass import _uid

    d = draft(client, doc_type_id="work-15", subject="Заключение", body="Текст")
    url = "/api/office/docs/" + d["id"]
    route = {"steps": [{"user_id": _uid(FD)}]}
    _ok(client.post(url + "/approval", json=route, headers=H(MGR)))
    a = _ok(client.post(url + "/approval/decide", headers=H(FD), json={"decision": "approve"}))
    assert a["status"] == "approved" and not a["number"]


def test_memo_role_step_resend_and_version(client, monkeypatch):
    from app.services import office as svc
    from tests.test_office_bypass import _uid

    # автор — единственный ФД (другие тесты могли завести второго): шаг по его роли пропускается
    people = svc.step_people
    monkeypatch.setattr(svc, "step_people", lambda db, st: [_uid(FD)] if st.get("role") == "fd" else people(db, st))
    meta = _ok(client.get("/api/office/meta", headers=H(FD)))
    entity = next(e["id"] for e in meta["entities"] if e["code"] == "ru")
    data = dict(entity_id=entity, doc_type_id="work-1", subject="От ФД", body="Текст", recipient_id=_uid(GD))
    d = _ok(client.put("/api/office/work/draft/new", headers=H(FD), json=data))
    url = "/api/office/docs/" + d["id"]
    only = client.post(url + "/approval", json={"steps": [{"role": "fd"}]}, headers=H(FD))
    assert only.status_code == 422
    route = {"steps": [{"role": "fd"}, {"role": "gd"}]}
    approve, reject = {"decision": "approve"}, {"decision": "reject", "comment": "Поправьте"}
    a = _ok(client.post(url + "/approval", json=route, headers=H(FD)))
    assert [s.get("role") for s in a["approval"]["steps"]] == ["gd"]
    a = _ok(client.post(url + "/approval/decide", json=reject, headers=H(GD)))
    assert a["status"] == "draft" and not a["number"]
    assert client.delete(url, headers=H(FD)).status_code == 409   # редакция уже отправлялась
    _ok(client.post(url + "/approval", json=route, headers=H(FD)))
    first = _ok(client.post(url + "/approval/decide", json=approve, headers=H(GD)))
    assert first["status"] == "signed" and "-СЗ-" in first["number"]
    v = _ok(client.post(url + "/version", json={"mode": "replace", "reason": "Новая сумма"}, headers=H(FD)), 201)
    vurl = "/api/office/docs/" + v["id"]
    _ok(client.post(vurl + "/approval", json=route, headers=H(FD)))
    second = _ok(client.post(vurl + "/approval/decide", json=approve, headers=H(GD)))
    assert second["number"] == first["number"] + "/2" and second["status"] == "signed"
    assert _ok(client.get(url, headers=H(FD)))["status"] == "superseded"


def test_memo_bypass_by_gd(client):
    import shutil

    from tests.test_office_bypass import _uid

    d = draft(client, subject="Срочная", body="Текст", recipient_id=_uid(GD))
    url = "/api/office/docs/" + d["id"]
    _ok(client.post(url + "/approval", json={"steps": [{"user_id": _uid(FD)}]}, headers=H(MGR)))
    signer = _ok(client.post("/api/office/signers", headers=H(GD), json={
        "entity_id": d["entity_id"], "full_name": "Добров Е.", "position": "ЗГД"}), 201)
    sid = next(s["id"] for s in signer["signers"] if s["full_name"] == "Добров Е.")
    a = _ok(client.post(url + "/sign", headers=H(GD), json={"signer_id": sid, "method": "manual", "bypass": True}))
    assert a["status"] == "signed" and a["sign_method"] == "manual" and a["number"]
    if shutil.which("soffice"):   # в CI конвертера нет
        assert client.get(url + "/work.pdf", headers=H(MGR)).status_code == 200
