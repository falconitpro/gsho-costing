"""D-353: архив типов — тип не предлагается и не принимается, прежние сделки не меняются."""
from __future__ import annotations

import uuid

from sqlalchemy import select

from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401
from tests.test_machine_type_binding_d352 import GD, _add, _pos, _propose, _start, _types, deal  # noqa: F401

from app.db import SessionLocal
from app.models import AuditLog, ClientRequest, ClientRequestItem, Position
from app.services import machine_binding as mb


def _new(client):
    return _ok(_propose(client, who=GD), 201)


def _act(client, tid, what="archive", who=GD):
    return client.post(f"/api/refs/machine-types/{tid}/{what}", headers=H(who), json={})


def test_only_gd_archives_and_restores(client):
    r = _new(client)
    assert _act(client, r["type_id"], who=MGR).status_code == 403 and _act(client, r["type_id"], who=CD).status_code == 403
    assert _ok(_act(client, r["type_id"]))["status"] == "archived"
    assert _act(client, r["type_id"]).status_code == 409
    assert _ok(_act(client, r["type_id"], "restore"))["status"] == "approved"
    assert _act(client, r["type_id"], "restore").status_code == 409
    with SessionLocal() as db:
        assert {"archive", "restore"} <= set(db.scalars(select(AuditLog.action).where(AuditLog.entity_id == r["type_id"])))


def test_archived_type_is_kept_in_deal_but_not_offered(client, deal):
    r = _new(client)
    name, tid = r["name"], r["type_id"]
    p = _ok(_add(client, deal, machine_type=name), 201)["id"]
    _ok(_act(client, tid))
    assert _pos(p)[:2] == (name, tid)
    with SessionLocal() as db:
        assert mb.block(db.get(Position, p)) == "" and name not in mb.names(db, pending=True) and mb.by_name(db, name, pending=True) is None
    # правка позиции с прежним типом работает, новый выбор архивного — нет
    _ok(client.patch(f"/api/deals/{deal['id']}/positions/{p}", headers=H(MGR), json={"machine_type": name, "qty": 3}))
    assert _pos(p)[0] == name
    for kw in ({"machine_type": name}, {"machine_type": "", "machine_type_id": tid}):
        x = _add(client, deal, **kw)
        assert x.status_code == 422 and "архиве" in x.text
    other = _ok(_add(client, deal), 201)["id"]
    assert client.post(f"/api/deals/{deal['id']}/positions/{other}/machine-type", headers=H(MGR), json={"machine_type_id": tid}).status_code == 422
    # тот же тип заново не предложить; среди похожих его нет
    x = _propose(client, name=name)
    assert x.status_code == 409 and "архиве" in x.text
    assert all(s["id"] != tid for s in _ok(client.get("/api/machine-type-requests/similar", headers=H(MGR), params={"name": name})))
    # вернули — снова доступен
    _ok(_act(client, tid, "restore"))
    _ok(_add(client, deal, machine_type=name), 201)


def test_copy_with_archived_type_needs_choice(client, deal):
    r = _new(client)
    p = _ok(_add(client, deal, machine_type=r["name"]), 201)["id"]
    _ok(_act(client, r["type_id"]))
    with SessionLocal() as db:
        src = db.get(Position, p)
        c = Position(deal_id=src.deal_id, machine_type=src.machine_type, machine_type_id=src.machine_type_id, model="", qty=1, unit_price=0)
        db.add(c)
        db.commit()
        assert (c.machine_type, c.machine_type_id, c.client_type_text) == ("", None, r["name"]) and mb.block(c)
    assert _pos(p)[0] == r["name"]


def test_open_request_blocks_archive_and_draft_items_wait_for_choice(client, deal):
    pend = _ok(_propose(client), 201)
    assert _act(client, pend["type_id"]).status_code == 409
    r = _new(client)
    p = _ok(_add(client, deal), 201)["id"]
    with SessionLocal() as db:
        q = ClientRequest(deal_id=deal["id"], version=1, status="draft")
        db.add(q)
        db.flush()
        it = ClientRequestItem(request_id=q.id, no=1, machine_type=r["name"])
        db.add(it)
        db.commit()
        iid = it.id
    _start(deal["id"])
    ch = _ok(client.post(f"/api/deals/{deal['id']}/positions/{p}/machine-type", headers=H(MGR), json={"machine_type_id": r["type_id"], "reason": "уточнил клиент"}))["request"]
    assert _act(client, r["type_id"]).status_code == 409
    _ok(client.post(f"/api/machine-type-requests/{ch['id']}/reject", headers=H(GD), json={"comment": "не нужен"}))
    _ok(_act(client, r["type_id"]))
    with SessionLocal() as db:
        it = db.get(ClientRequestItem, iid)
        assert it.machine_type == "" and it.flags


def test_catalog_model_and_sections(client):
    r = _new(client)
    _ok(_act(client, r["type_id"]))
    x = client.post("/api/catalog/equipment", headers=H(GD), json={"factory_name": "Завод " + uuid.uuid4().hex[:6], "machine_type": r["name"], "model": "M-353"})
    assert x.status_code in (400, 409, 422) and "архиве" in x.text
    code = "Я" + str(uuid.uuid4().int)[:6]
    s = _ok(client.post("/api/refs/machine-sections", headers=H(GD), json={"code": code, "name": code}), 201)["id"]
    _ok(client.patch(f"/api/refs/machine-types/{r['type_id']}", headers=H(GD), json={"section_id": s}))
    assert next(x for x in _ok(client.get("/api/refs/machine-sections", headers=H(MGR))) if x["id"] == s)["types"] == 0
    assert client.delete(f"/api/refs/machine-sections/{s}", headers=H(GD)).status_code == 409
    back = next(t["section_id"] for t in _types(client).values() if t["section_id"] and t["section_id"] != s)
    _ok(client.patch(f"/api/refs/machine-types/{r['type_id']}", headers=H(GD), json={"section_id": back}))
    assert client.delete(f"/api/refs/machine-sections/{s}", headers=H(CD)).status_code == 403
    assert client.delete(f"/api/refs/machine-sections/{s}", headers=H(GD)).status_code == 204
