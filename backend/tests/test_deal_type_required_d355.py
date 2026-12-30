"""D-355: сделка ГШО создаётся только с действующим типом каталога или с типом, заявка на который сейчас у ЗГД; архивный раздел не предлагается и не принимается."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401
from tests.test_machine_type_binding_d352 import GD, LHD, _add, _pos, _propose, _types, deal  # noqa: F401

from app.db import SessionLocal
from app.models import AuditLog, Deal, EquipmentModel, MachineSection, MachineType, Position, Task
from app.services import machine_binding as mb


def _create(client, tid=None, who=MGR, **kw):
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    return client.post("/api/deals", headers=H(who), json={"client_id": cl["id"], "site": "Рудник D-355", "machine_type_id": tid, **kw})


def _count():
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(Deal))


def _refused(client, text, *a, **kw):
    n = _count()
    r = _create(client, *a, **kw)
    assert r.status_code == 422 and text in r.text, r.text
    assert _count() == n      # сделка не заведена


def _deal_type(did):
    with SessionLocal() as db:
        return db.get(Deal, did).machine_type_id


@pytest.fixture()
def old_section():
    """Раздел «АРХИВ» с утверждённым типом — как в рабочей базе."""
    n = uuid.uuid4().hex
    with SessionLocal() as db:
        s = MachineSection(code="А" + n[:5], name=f"АРХИВ {n[:6]}", sort=999)
        db.add(s)
        db.flush()
        t = MachineType(name=f"Ы{n}", section_id=s.id, status="approved")
        db.add(t)
        db.commit()
        out = {"sid": s.id, "tid": t.id, "name": t.name}
    yield out
    with SessionLocal() as db:      # раздел не остаётся другим тестам
        db.get(MachineType, out["tid"]).section_id = None
        db.flush()
        db.delete(db.get(MachineSection, out["sid"]))
        db.commit()


def test_empty_type_is_refused(client):
    for v in (None, "", "  "):
        _refused(client, "Выберите тип техники из каталога", v)


def test_free_text_and_unknown_type_are_refused(client):
    _refused(client, "Выберите тип техники из каталога", None, machine_type="Машина из ТЗ")
    _refused(client, "Такого типа нет в каталоге", "Машина из ТЗ")
    _refused(client, "Такого типа нет в каталоге", str(uuid.uuid4()))
    with SessionLocal() as db:
        t = MachineType(name=f"Ы{uuid.uuid4().hex}", status="approved")      # тип без раздела — не из каталога
        db.add(t)
        db.commit()
        tid = t.id
    n = _count()
    assert _create(client, tid).status_code == 422 and _count() == n


def test_valid_type_is_kept_in_deal(client):
    tid = _types(client)[LHD]["id"]
    d = _ok(_create(client, tid), 201)
    assert _deal_type(d["id"]) == tid
    assert _ok(client.get(f"/api/deals/{d['id']}", headers=H(MGR)))["start_type"] == {"name": LHD, "pending": False, "archived": False}
    with SessionLocal() as db:
        a = db.scalar(select(AuditLog).where(AuditLog.entity_id == d["id"], AuditLog.action == "create"))
        assert a.after["machine_type"] == LHD and a.after["machine_type_id"] == tid
    _ok(_add(client, d), 201)
    assert "start_type" not in _ok(client.get(f"/api/deals/{d['id']}", headers=H(MGR)))


def test_archived_type_is_refused(client):
    r = _ok(_propose(client, who=GD), 201)
    _ok(client.post(f"/api/refs/machine-types/{r['type_id']}/archive", headers=H(GD), json={}))
    _refused(client, "в архиве", r["type_id"])
    _ok(client.post(f"/api/refs/machine-types/{r['type_id']}/restore", headers=H(GD), json={}))
    _ok(_create(client, r["type_id"]), 201)


def test_archive_section_is_hidden_and_refused_everywhere(client, deal, old_section):
    tid, name, sid = old_section["tid"], old_section["name"], old_section["sid"]
    assert _types(client)[name]["archived"] and not _types(client)[LHD]["archived"]
    secs = {s["id"]: s["archived"] for s in _ok(client.get("/api/refs/machine-sections", headers=H(MGR)))}
    assert secs.pop(sid) and not any(secs.values())
    with SessionLocal() as db:
        assert name not in mb.names(db, pending=True) and mb.by_name(db, name) is None
        assert not mb.archive_section(MachineSection(name="Архивные машины и архиваторы")) and mb.archive_section(MachineSection(name="Архив"))
    _refused(client, "в архиве", tid)
    for kw in ({"machine_type": name}, {"machine_type": "", "machine_type_id": tid}):
        x = _add(client, deal, **kw)
        assert x.status_code == 422 and "в архиве" in x.text
    x = client.post("/api/machine-type-requests", headers=H(MGR), json={"name": f"Ъ{uuid.uuid4().hex}", "section_id": sid, "purpose": "п", "justification": "о", "confirm_new": True})
    assert x.status_code == 422 and "архивный раздел" in x.text
    r = _ok(_propose(client), 201)
    assert client.post(f"/api/machine-type-requests/{r['id']}/approve", headers=H(GD), json={"section_id": sid}).status_code == 422
    assert client.post(f"/api/machine-type-requests/{r['id']}/replace", headers=H(GD), json={"machine_type_id": tid, "comment": "х"}).status_code == 422


def test_old_deal_with_archive_section_type_is_unchanged(client, deal, old_section):
    """Тип попал в архивный раздел после того, как его выбрали: сделка остаётся рабочей."""
    p = _ok(_add(client, deal), 201)["id"]
    with SessionLocal() as db:
        lhd = db.scalar(select(MachineType).where(MachineType.name == LHD))
        t = MachineType(name=f"Ы{uuid.uuid4().hex}", section_id=lhd.section_id, status="approved")
        db.add(t)
        db.commit()
        tid, name = t.id, t.name
    _ok(client.patch(f"/api/deals/{deal['id']}/positions/{p}", headers=H(MGR), json={"machine_type_id": tid, "machine_type": name}))
    with SessionLocal() as db:
        db.get(MachineType, tid).section_id = old_section["sid"]
        db.commit()
    try:
        _ok(client.patch(f"/api/deals/{deal['id']}/positions/{p}", headers=H(MGR), json={"machine_type_id": tid, "machine_type": name, "qty": 4}))
        assert _pos(p)[:2] == (name, tid)
        with SessionLocal() as db:
            assert mb.block(db.get(Position, p)) == ""
    finally:
        with SessionLocal() as db:
            db.get(MachineType, tid).section_id = lhd.section_id
            db.commit()


def test_gd_request_is_linked_and_position_waits(client):
    r = _ok(_propose(client), 201)
    d = _ok(_create(client, r["type_id"]), 201)
    assert _deal_type(d["id"]) == r["type_id"]
    assert _ok(client.get(f"/api/deals/{d['id']}", headers=H(MGR)))["start_type"] == {"name": r["name"], "pending": True, "archived": False}
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Task).where(Task.block == f"machine_type:{r['id']}", Task.done_at.is_(None), Task.deal_id == d["id"])) == 1
        a = db.scalar(select(AuditLog).where(AuditLog.entity_id == d["id"], AuditLog.action == "create"))
        assert a.after["machine_type_request_id"] == r["id"]
        from app.models import MachineTypeRequest
        assert db.get(MachineTypeRequest, r["id"]).deal_id == d["id"]
    p = _ok(_add(client, d, machine_type=r["name"]), 201)["id"]
    s = client.post(f"/api/deals/{d['id']}/send-to-calc", headers=H(MGR), json={"force": True})
    assert s.status_code == 409 and "ждёт решения ЗГД" in s.text
    _ok(client.post(f"/api/machine-type-requests/{r['id']}/approve", headers=H(GD), json={}))
    s = client.post(f"/api/deals/{d['id']}/send-to-calc", headers=H(MGR), json={"force": True})
    assert "ждёт решения" not in s.text and _pos(p)[1] == r["type_id"]
    # вторая сделка с тем же типом — обычная, без заявки
    _ok(_create(client, r["type_id"]), 201)


def test_returned_request_does_not_open_a_deal(client):
    r = _ok(_propose(client), 201)
    _ok(client.post(f"/api/machine-type-requests/{r['id']}/return", headers=H(GD), json={"comment": "уточните"}))
    _refused(client, "на доработке", r["type_id"])
    with SessionLocal() as db:
        t = MachineType(name=f"Ы{uuid.uuid4().hex}", section_id=r["section_id"], status="pending")      # «на утверждении», но заявки нет
        db.add(t)
        db.commit()
        tid = t.id
    _refused(client, "не оформлена", tid)


def test_replace_and_reject_update_the_deal(client):
    lhd = _types(client)[LHD]["id"]
    r = _ok(_propose(client), 201)
    d = _ok(_create(client, r["type_id"]), 201)["id"]
    _ok(client.post(f"/api/machine-type-requests/{r['id']}/replace", headers=H(GD), json={"machine_type_id": lhd, "comment": "это ПДМ"}))
    assert _deal_type(d) == lhd
    r = _ok(_propose(client), 201)
    d = _ok(_create(client, r["type_id"]), 201)["id"]
    _ok(client.post(f"/api/machine-type-requests/{r['id']}/reject", headers=H(GD), json={"comment": "не продаём"}))
    assert _deal_type(d) is None and "start_type" not in _ok(client.get(f"/api/deals/{d}", headers=H(MGR)))


def test_foreign_request_is_not_taken_over(client):
    """Чужая заявка: сделку завести можно, но заявка остаётся за своим автором."""
    from app.models import MachineTypeRequest
    r = _ok(_propose(client), 201)
    d = _ok(_create(client, r["type_id"], who=CD), 201)["id"]
    assert _deal_type(d) == r["type_id"]
    with SessionLocal() as db:
        assert db.get(MachineTypeRequest, r["id"]).deal_id is None


def test_deal_from_catalog_model_needs_valid_type(client, old_section):
    from app.models import Factory, EquipmentExecution
    n = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        f = db.scalars(select(Factory)).first()
        m = EquipmentModel(factory_id=f.id, model=f"M{n}", machine_type=old_section["name"], machine_type_id=old_section["tid"])
        db.add(m)
        db.flush()
        e = EquipmentExecution(model_id=m.id, name=f"E{n}", status="approved")
        db.add(e)
        db.commit()
        eid = e.id
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]["id"]
    url, before = f"/api/catalog/executions/{eid}/create-deal", _count()
    assert client.post(url, headers=H(MGR), json={"client_id": cl}).status_code == 422
    assert client.post(url, headers=H(MGR), json={"client_id": cl, "machine_type_id": old_section["tid"]}).status_code == 422
    assert _count() == before
    lhd = _types(client)[LHD]["id"]
    d = _ok(client.post(url, headers=H(MGR), json={"client_id": cl, "machine_type_id": lhd}), 201)
    assert _deal_type(d["id"]) == lhd and d["positions"][0]["machine_type_id"] == lhd
