"""D-258: гарантийный случай — маршрут из 8 шагов, решение, способ устранения, затраты и плательщик, переписка с адресатами,
претензия заводу из случая, привязка нарядов, закрытие с итогом и повторное открытие."""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import date, timedelta

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import TEST_LOGIN as GD, run as seed  # noqa: E402

H = lambda e: {"X-Dev-User": e}  # noqa: E731
T = uuid.uuid4().hex[:6]
WS = "warranty@example.com"


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:600])
    return r.json()


def test_case_flow(client):
    from app.db import SessionLocal
    from app.models import Factory
    with SessionLocal() as db:
        f = Factory(name=f"XCMG {T}", country="CN")
        db.add(f)
        db.commit()
        fid = f.id
    cl = _ok(client.get("/api/refs/clients", headers=H(GD)))[0]
    m = _ok(client.post("/api/parts/fleet/machines", headers=H(GD), json={"client_id": cl["id"], "other_manufacturer": "XCMG", "other_model": f"XDE-{T}",
                                                                          "serial": f"WC-{T}", "factory_id": fid, "delivered_on": "2026-02-01"}), 201)
    assert client.post(f"/api/fleet/machines/{m['id']}/cases", headers=H(WS), json={}).status_code == 422          # без описания — нельзя
    c = _ok(client.post(f"/api/fleet/machines/{m['id']}/cases", headers=H(WS), json={
        "component": "Гидроцилиндр стрелы", "symptom": "Течь масла по штоку", "found_on": (date.today() - timedelta(days=2)).isoformat(), "hours": 840,
        "contact_name": "Иванов, механик", "conditions": "карьер, −20 °C"}), 201)
    assert c["number"].startswith("ГС-")
    cid = c["id"]
    # открытый случай — красный «светофор»
    p = _ok(client.get(f"/api/fleet/machines/{m['id']}/passport", headers=H(GD)))
    assert p["open_cases"] >= 1 and p["light"]["tone"] == "red"

    # переписка: входящее от клиента, исходящее заводу с адресатами и файлом
    _ok(client.post(f"/api/fleet/machines/{m['id']}/events", headers=H(WS), data={
        "on": date.today().isoformat(), "kind": "letter", "party": "client", "case_id": cid, "direction": "in", "sender": "mech@client.ru",
        "subject": "Течь цилиндра", "text": "Фото во вложении"}, files=[("files", ("leak.jpg", b"img", "image/jpeg"))]), 201)
    _ok(client.post(f"/api/fleet/machines/{m['id']}/events", headers=H(WS), data={
        "on": date.today().isoformat(), "kind": "letter", "party": "factory", "case_id": cid, "direction": "out", "to_addr": "service@xcmg.com",
        "cc_addr": "gd@example.com", "subject": "Warranty claim WC", "text": "Please confirm"}), 201)
    assert client.post(f"/api/fleet/machines/{m['id']}/events", headers=H(WS), data={"on": date.today().isoformat(), "kind": "letter", "direction": "sideways",
                                                                                      "subject": "x"}).status_code == 422

    # претензия заводу из случая → этап «Претензия заводу»
    cl_ = _ok(client.post(f"/api/fleet/cases/{cid}/factory-claim", headers=H(WS), json={}), 201)
    d = _ok(client.get(f"/api/fleet/cases/{cid}", headers=H(GD)))
    assert d["stage"] == "claim" and d["claims"][0]["number"] == cl_["number"] and "Гидроцилиндр" in d["claims"][0]["factory"] + d["component"]
    msgs = d["messages"]
    assert any(x["direction"] == "in" and x["sender"] == "mech@client.ru" and x["files"] for x in msgs)
    assert any(x["direction"] == "out" and x["to_addr"] == "service@xcmg.com" and x["cc_addr"] for x in msgs)

    # маршрут: без решения дальше «рассмотрения» — нельзя; закрыть этапом — нельзя
    _ok(client.post(f"/api/fleet/cases/{cid}/stage", headers=H(WS), json={"stage": "factory", "comment": "отправили 03.12"}))
    assert client.post(f"/api/fleet/cases/{cid}/stage", headers=H(WS), json={"stage": "decision"}).status_code == 422
    assert client.post(f"/api/fleet/cases/{cid}/stage", headers=H(WS), json={"stage": "closed"}).status_code == 422
    assert _ok(client.get("/api/fleet/cases", headers=H(GD)))["items"][0]["factory_waiting_days"] == 0
    _ok(client.put(f"/api/fleet/cases/{cid}", headers=H(WS), json={"decision": "accepted", "decision_note": "завод признал", "factory_ref": "XC-778"}))
    _ok(client.post(f"/api/fleet/cases/{cid}/stage", headers=H(WS), json={"stage": "decision"}))
    assert client.post(f"/api/fleet/cases/{cid}/stage", headers=H(WS), json={"stage": "remedy"}).status_code == 422     # нужен способ устранения
    _ok(client.put(f"/api/fleet/cases/{cid}", headers=H(WS), json={"remedy": "replace", "remedy_note": "завод шлёт цилиндр"}))
    _ok(client.post(f"/api/fleet/cases/{cid}/stage", headers=H(WS), json={"stage": "remedy"}))
    assert client.put(f"/api/fleet/cases/{cid}", headers=H(WS), json={"decision": "maybe"}).status_code == 422

    # затраты и плательщик; снятие строки — с причиной, итоги без неё
    a = _ok(client.post(f"/api/fleet/cases/{cid}/costs", headers=H(WS), json={"kind": "travel", "payer": "berghaus", "amount": 30000, "currency": "rub"}), 201)
    _ok(client.post(f"/api/fleet/cases/{cid}/costs", headers=H(WS), json={"kind": "parts", "payer": "factory", "amount": 1200, "currency": "USD"}), 201)
    assert client.post(f"/api/fleet/cases/{cid}/costs", headers=H(WS), json={"kind": "parts", "payer": "nobody", "amount": 1}).status_code == 422
    _ok(client.post(f"/api/fleet/cases/{cid}/costs/{a['id']}/remove", headers=H(WS), json={"reason": "ошиблись суммой"}))
    d = _ok(client.get(f"/api/fleet/cases/{cid}", headers=H(GD)))
    assert d["costs_total"] == {"factory": {"USD": 1200.0}} and any(x.get("removed") for x in d["costs"])

    # наряд этой машины привязывается к случаю
    from app.models import WorkOrder
    with SessionLocal() as db:
        w = WorkOrder(number=f"ЗН-{T}", client_id=cl["id"], machine_id=m["id"], status="draft", description="замена цилиндра")
        db.add(w)
        db.commit()
        wid = w.id
    _ok(client.post(f"/api/fleet/cases/{cid}/link", headers=H(WS), json={"kind": "order", "id": wid}))
    assert _ok(client.get(f"/api/fleet/cases/{cid}", headers=H(GD)))["orders"][0]["number"] == f"ЗН-{T}"

    # закрытие — только с итогом и основанием; повторное открытие — с причиной
    assert client.post(f"/api/fleet/cases/{cid}/close", headers=H(WS), json={"outcome": "", "close_reason": ""}).status_code == 422
    _ok(client.post(f"/api/fleet/cases/{cid}/close", headers=H(WS), json={"outcome": "Цилиндр заменён", "close_reason": "акт № 5 от клиента", "client_act": True}))
    d = _ok(client.get(f"/api/fleet/cases/{cid}", headers=H(GD)))
    assert d["stage"] == "closed" and d["closed_at"] and d["client_act"]
    assert all(x["id"] != cid for x in _ok(client.get("/api/fleet/cases", headers=H(GD)))["items"])
    assert client.post(f"/api/fleet/cases/{cid}/stage", headers=H(WS), json={"stage": "remedy"}).status_code == 409
    _ok(client.post(f"/api/fleet/cases/{cid}/reopen", headers=H(GD), json={"reason": "течь повторилась"}))
    assert _ok(client.get(f"/api/fleet/cases/{cid}", headers=H(GD)))["stage"] == "remedy"

    # лента машины: этапы случая видны, переписка с адресатами
    tl = _ok(client.get(f"/api/fleet/machines/{m['id']}/passport", headers=H(GD)))["timeline"]
    assert any("закрыт" in x["title"] for x in tl) and any(x.get("to_addr") == "service@xcmg.com" for x in tl)
    # права: юрист случаи не видит и не создаёт
    assert client.get("/api/fleet/cases", headers=H("lawyer@example.com")).status_code == 403
