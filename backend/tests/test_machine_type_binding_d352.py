"""D-352: тип машины только из каталога — сквозной для сделки, не зависит от ТЗ, файла завода и ИИ; новые типы и смену после начала утверждает ЗГД."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from tests.test_api_flow import CD, H, LOG, MGR, _ok, client  # noqa: F401
from tests.test_rfq_import import FILLED, OPTION_NAMES, ZIP

from app.db import SessionLocal
from app.models import AuditLog, ClientRequest, ClientRequestItem, Deal, MachineType, Position, Task, User
from app.services import client_request as cr, machine_binding as mb
from app.services.rfq_template import fill_rfq_template

GD = "evgeniy@dobrov.pro"
LHD, TRUCK = "ПДМ", "Шахтный самосвал"


@pytest.fixture()
def deal(client):
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    return _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "Рудник D-352"}), 201)


def _types(client):
    return {t["name"]: t for t in _ok(client.get("/api/refs/machine-types", headers=H(MGR)))}


def _add(client, deal, **kw):
    return client.post(f"/api/deals/{deal['id']}/positions", headers=H(MGR), json={"machine_type": LHD, "qty": 1, **kw})


def _pos(pid):
    with SessionLocal() as db:
        p = db.get(Position, pid)
        return p.machine_type, p.machine_type_id, p.client_type_text


def _propose(client, deal=None, pid=None, name=None, who=MGR, **kw):
    sec = _ok(client.get("/api/refs/machine-sections", headers=H(MGR)))[0]["id"]
    return client.post("/api/machine-type-requests", headers=H(who), json={"name": name or f"Ъ{uuid.uuid4().hex}", "section_id": sec, "purpose": "уборка просыпей", "justification": "нет в каталоге",
                                                                         "deal_id": deal and deal["id"], "position_id": pid, "confirm_new": True, **kw})


def _start(did):
    from app.models import DealStatus
    with SessionLocal() as db:
        db.get(Deal, did).status = DealStatus.SERVICE_CALC
        db.commit()


def test_type_is_required_and_only_from_catalog(client, deal):
    assert _add(client, deal, machine_type="").status_code == 422
    assert _add(client, deal, machine_type="Машина из ТЗ").status_code == 422
    p = _ok(_add(client, deal, machine_type=" пдм "), 201)
    assert p["machine_type"] == LHD and p["machine_type_id"] == _types(client)[LHD]["id"]
    r = client.patch(f"/api/deals/{deal['id']}/positions/{p['id']}", headers=H(MGR), json={"machine_type": "Из ТЗ"})
    assert r.status_code == 422 and _pos(p["id"])[0] == LHD


def test_contradicting_files_do_not_change_types_in_multi_position_deal(client, deal, tmp_path):
    """Две машины разных типов; таблица, опросник, файл RFQ и вторая версия ТЗ называют их иначе — типы остаются выбранными."""
    a = _ok(_add(client, deal), 201)["id"]
    b = _ok(_add(client, deal, machine_type=TRUCK), 201)["id"]
    # строка 1.1 таблицы и поле 1.1 опросника
    url = f"/api/deals/{deal['id']}/positions/{a}/tech-params"
    rows = _ok(client.get(url, headers=H(MGR)))["rows"]
    rows = [{**x, "value_ru": TRUCK} if x.get("code") == "1.1" else x for x in rows]
    if not any(x.get("code") == "1.1" for x in rows):
        rows.append({"code": "1.1", "name_ru": "Тип техники", "unit": "", "value_ru": TRUCK})
    _ok(client.put(url, headers=H(MGR), json=rows))
    assert _pos(a)[0] == LHD
    assert all(x["value_ru"] == LHD for x in _ok(client.get(url, headers=H(MGR)))["rows"] if x.get("code") == "1.1")
    _ok(client.patch(f"/api/deals/{deal['id']}/positions/{a}", headers=H(MGR), json={"tech_params": {"1.1": {"code": "1.1", "name": "Тип", "value": TRUCK, "unit": ""}}}))
    with SessionLocal() as db:
        assert db.get(Position, a).tech_params["1.1"]["value"] == LHD
    # файл RFQ называет самосвалом то, что менеджер выбрал как ПДМ
    rfq = fill_rfq_template(str(tmp_path / "rfq.xlsx"), {**FILLED, "1.1": "Самосвал из ТЗ клиента", "1.2": "RFQ-" + uuid.uuid4().hex[:6]}, ZIP, option_names=OPTION_NAMES)
    with open(rfq, "rb") as f:
        r = _ok(client.post(f"/api/deals/{deal['id']}/rfq/import", headers=H(MGR), files={"file": ("rfq.xlsx", f)}, data={"machine_type_id": _types(client)[LHD]["id"], "price_comment": "тест"}), 201)
    c = r["position"]["id"]
    assert _pos(c)[0] == LHD and _pos(c)[2] == "Самосвал из ТЗ клиента"
    # без выбора и без точного совпадения тип пуст и позиция дальше не идёт
    with open(rfq, "rb") as f:
        r = _ok(client.post(f"/api/deals/{deal['id']}/rfq/import", headers=H(MGR), files={"file": ("rfq.xlsx", f)}, data={"price_comment": "тест"}), 201)
    assert r["position"]["machine_type"] == "" and r["position"]["client_type_text"] == "Самосвал из ТЗ клиента"
    s = client.post(f"/api/deals/{deal['id']}/send-to-calc", headers=H(MGR), json={"force": True})
    assert s.status_code == 409 and "выберите тип" in s.text
    # новая версия ТЗ: у позиций a и b названия поменялись местами
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == MGR))
        d = db.get(Deal, deal["id"])
        req = ClientRequest(deal_id=d.id, version=1, status="draft", created_by=u.id)
        db.add(req)
        db.flush()
        for n, (pid, said, t) in enumerate(((a, "самосвал 30 т", TRUCK), (b, "погрузочно-доставочная машина", LHD)), 1):
            db.add(ClientRequestItem(request_id=req.id, no=n, client_text=said, machine_type=t, qty=n + 1, position_id=pid, requirements=[], source={}, flags=[]))
        db.flush()
        db.refresh(req)
        cr.apply_to_positions(db, d, req, u.id)
        db.commit()
    assert _pos(a)[::2] == (LHD, "самосвал 30 т") and _pos(b)[::2] == (TRUCK, "погрузочно-доставочная машина")


def test_new_type_blocks_until_gd_decides(client, deal):
    p = _ok(_add(client, deal), 201)["id"]
    r = _ok(_propose(client, deal, p), 201)
    assert r["status"] == "pending" and _pos(p)[0] == r["name"]
    card = _ok(client.get(f"/api/deals/{deal['id']}", headers=H(MGR)))
    assert "ждёт решения ЗГД" in next(x for x in card["positions"] if x["id"] == p)["type_block"]
    s = client.post(f"/api/deals/{deal['id']}/send-to-calc", headers=H(MGR), json={"force": True})
    assert s.status_code == 409 and "ждёт решения ЗГД" in s.text
    for who in (MGR, CD, LOG):
        assert client.post(f"/api/machine-type-requests/{r['id']}/approve", headers=H(who), json={}).status_code == 403
    assert client.post(f"/api/machine-type-requests/{r['id']}/return", headers=H(GD), json={}).status_code == 422      # комментарий обязателен
    _ok(client.post(f"/api/machine-type-requests/{r['id']}/return", headers=H(GD), json={"comment": "уточните название"}))
    fixed = r["name"] + " Б"
    _ok(client.put(f"/api/machine-type-requests/{r['id']}", headers=H(MGR), json={"name": fixed, "section_id": r["section_id"], "purpose": "уборка", "justification": "нет аналога"}))
    assert _pos(p)[0] == fixed
    _ok(client.post(f"/api/machine-type-requests/{r['id']}/approve", headers=H(GD), json={"name": fixed + "В"}))
    t = _types(client)[fixed + "В"]
    assert t["status"] == "approved" and t["code"] and _pos(p)[:2] == (t["name"], t["id"])
    s = client.post(f"/api/deals/{deal['id']}/send-to-calc", headers=H(MGR), json={"force": True})
    assert "типа" not in s.text.lower() and "ждёт решения" not in s.text
    with SessionLocal() as db:
        assert not db.scalar(select(Task.id).where(Task.block == f"machine_type:{r['id']}", Task.done_at.is_(None)))


def test_replace_and_reject(client, deal):
    a, b = (_ok(_add(client, deal), 201)["id"] for _ in range(2))
    ra, rb = _ok(_propose(client, deal, a), 201), _ok(_propose(client, deal, b), 201)
    _ok(client.post(f"/api/machine-type-requests/{ra['id']}/replace", headers=H(GD), json={"machine_type_id": _types(client)[TRUCK]["id"]}))
    assert _pos(a)[0] == TRUCK
    assert client.post(f"/api/machine-type-requests/{rb['id']}/reject", headers=H(GD), json={}).status_code == 422
    _ok(client.post(f"/api/machine-type-requests/{rb['id']}/reject", headers=H(GD), json={"comment": "это ПДМ"}))
    assert _pos(b)[:2] == ("", None) and rb["name"] not in _types(client)
    with SessionLocal() as db:
        assert mb.block(db.get(Position, b))


def test_similar_name_needs_confirmation_and_exact_is_refused(client, deal):
    base = f"Ъ{uuid.uuid4().hex}"
    _ok(_propose(client, deal, name=base, who=GD), 201)
    near = _propose(client, deal, name=base + "x", confirm_new=False)
    assert near.status_code == 409 and near.json()["detail"]["similar"][0]["name"] == base
    assert _propose(client, deal, name=base.upper()).status_code == 409
    assert _propose(client, deal, purpose=" ").status_code == 422


def test_change_after_start_goes_through_gd(client, deal):
    p = _ok(_add(client, deal), 201)["id"]
    url, truck = f"/api/deals/{deal['id']}/positions/{p}/machine-type", _types(client)[TRUCK]["id"]
    assert _ok(client.post(url, headers=H(MGR), json={"machine_type_id": truck}))["request"] is None and _pos(p)[0] == TRUCK
    _start(deal["id"])
    lhd = _types(client)[LHD]["id"]
    r = client.post(url, headers=H(MGR), json={"machine_type_id": lhd})
    assert r.status_code == 409 and r.json()["detail"]["needs_reason"]
    assert client.post(url, headers=H(LOG), json={"machine_type_id": lhd, "reason": "клиент уточнил"}).status_code == 403
    req = _ok(client.post(url, headers=H(MGR), json={"machine_type_id": lhd, "reason": "клиент уточнил письмом"}))["request"]
    assert req["status"] == "pending" and _pos(p)[0] == TRUCK
    _ok(client.post(f"/api/machine-type-requests/{req['id']}/approve", headers=H(GD), json={}))
    assert _pos(p)[0] == LHD
    with SessionLocal() as db:      # история: кто просил, кто решил, основание
        log = db.scalars(select(AuditLog).where(AuditLog.entity_id == p, AuditLog.action == "machine_type").order_by(AuditLog.at.desc())).first()
        ids = {e: db.scalar(select(User.id).where(User.email == e)) for e in (MGR, GD)}
        assert log.user_id == ids[GD] and log.after["requested_by"] == ids[MGR] and "письмом" in (log.comment or "")


def test_legacy_positions_are_reported_not_changed(client, deal):
    with SessionLocal() as db:
        p = Position(deal_id=deal["id"], machine_type="Прежний тип вручную", model="СТ-1", unit_price=0, type_from_catalog=False)
        db.add(p)
        db.commit()
        pid = p.id
        before = db.scalar(select(MachineType.id).where(MachineType.name == "Прежний тип вручную"))
    row = next(x for x in _ok(client.get("/api/machine-type-requests/legacy-deals", headers=H(MGR))) if x["position_id"] == pid)
    assert row["issue"] == "нет в каталоге"
    _ok(client.patch(f"/api/deals/{deal['id']}/positions/{pid}", headers=H(MGR), json={"machine_type": "Прежний тип вручную", "qty": 2}))
    assert _pos(pid) == ("Прежний тип вручную", None, "") and before is None
    with SessionLocal() as db:
        assert not mb.block(db.get(Position, pid))
