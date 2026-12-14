"""D-257: паспорт машины — две гарантии, «светофор», лента событий (с отменой), права на ввод по ролям."""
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


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:600])
    return r.json()


def test_warranty_math():
    from app.models import ClientMachine
    from app.services.fleet_passport import add_months, warranties
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    today = date(2026, 12, 4)
    m = ClientMachine(delivered_on=date(2026, 1, 10), commissioned_on=date(2026, 3, 1), warranty_basis="delivery", warranty_months=12,
                      warranty_hours=None, fw_same=True, fw_basis="delivery", fw_months=12)
    w = warranties(m, None, today)
    assert w["client"]["until"] == date(2027, 1, 10) and w["client"]["state"] == "active" and w["factory"]["same"]
    m.warranty_basis = "commissioning"
    assert warranties(m, None, today)["client"]["until"] == date(2027, 3, 1)
    m.warranty_hours = 2000.0                                               # моточасы — что наступит раньше
    assert warranties(m, 2100.0, today)["client"]["state"] == "expired"
    assert warranties(m, 1900.0, today)["client"]["state"] == "soon"
    m.fw_same, m.fw_basis, m.fw_months, m.fw_hours = False, "delivery", 6, None   # гарантия завода отличается
    f = warranties(m, 100.0, today)["factory"]
    assert f["until"] == date(2026, 7, 10) and f["state"] == "expired" and not f["same"]
    m.warranty_until = date(2028, 1, 1)                                     # дата вручную главнее расчёта
    assert warranties(m, 100.0, today)["client"]["until"] == date(2028, 1, 1)
    m2 = ClientMachine(warranty_basis="delivery", warranty_months=12, fw_same=True)
    assert warranties(m2, None, today)["client"]["state"] == "unknown"


def test_fleet_entry_by_roles_and_passport(client):
    cl = _ok(client.get("/api/refs/clients", headers=H(GD)))[0]
    body = {"client_id": cl["id"], "other_manufacturer": "XCMG", "other_model": f"XDE90-{T}", "serial": f"SN-{T}",
            "delivered_on": (date.today() - timedelta(days=300)).isoformat(), "warranty_basis": "delivery", "warranty_months": 12, "warranty_hours": 3000,
            "fw_same": False, "fw_basis": "delivery", "fw_months": 18}
    for who in ("logist@example.com", "office@example.com", "engineer@example.com", "manager@example.com"):
        r = client.post("/api/parts/fleet/machines", headers=H(who), json={**body, "serial": f"SN-{T}-{who[:4]}"})
        assert r.status_code == 201, (who, r.status_code, r.text[:300])
    m = _ok(client.post("/api/parts/fleet/machines", headers=H(GD), json=body), 201)
    assert m["warranty"]["client"]["state"] in ("active", "soon") and m["warranty"]["factory"]["months"] == 18
    assert client.post("/api/parts/fleet/machines", headers=H("lawyer@example.com"), json=body).status_code == 403

    # лента: письмо заводу задним числом с файлом, ТО; будущая дата — нельзя
    r = client.post(f"/api/fleet/machines/{m['id']}/events", headers=H("engineer@example.com"),
                    data={"on": (date.today() - timedelta(days=200)).isoformat(), "kind": "letter", "party": "factory", "title": "Течь гидроцилиндра",
                          "text": "Отправили фото на завод"}, files=[("files", ("photo.jpg", b"jpgdata", "image/jpeg"))])
    eid = _ok(r, 201)["id"]
    _ok(client.post(f"/api/fleet/machines/{m['id']}/events", headers=H("manager@example.com"),
                    data={"on": (date.today() - timedelta(days=100)).isoformat(), "kind": "maintenance", "title": "ТО-500", "hours": "510"}), 201)
    assert client.post(f"/api/fleet/machines/{m['id']}/events", headers=H(GD),
                       data={"on": (date.today() + timedelta(days=2)).isoformat(), "kind": "note", "title": "x"}).status_code == 422
    p = _ok(client.get(f"/api/fleet/machines/{m['id']}/passport", headers=H("office@example.com")))
    kinds = [x["kind"] for x in p["timeline"]]
    assert kinds[-1] == "delivery" and "letter" in kinds and "maintenance" in kinds
    letter = next(x for x in p["timeline"] if x.get("id") == eid)
    assert letter["party_title"] == "с заводом" and letter["files"][0]["name"] == "photo.jpg"
    assert client.get(f"/api/fleet/events/{eid}/files/0", headers=H("engineer@example.com")).content == b"jpgdata"

    # отмена: не автор и не руководитель — нельзя; автор — можно, запись остаётся зачёркнутой
    assert client.post(f"/api/fleet/events/{eid}/void", headers=H("manager@example.com"), json={"reason": "ошибка"}).status_code == 403
    _ok(client.post(f"/api/fleet/events/{eid}/void", headers=H("engineer@example.com"), json={"reason": "не та машина"}))
    p = _ok(client.get(f"/api/fleet/machines/{m['id']}/passport", headers=H(GD)))
    v = next(x for x in p["timeline"] if x.get("id") == eid)
    assert v["voided"] and v["void_reason"] == "не та машина"

    ov = _ok(client.get(f"/api/fleet/overview?q=SN-{T}", headers=H(GD)))
    assert ov["counts"]["total"] == 5 and all(i["light"]["tone"] in ("red", "yellow", "green") for i in ov["items"])
    assert ov["counts"]["on_warranty"] == 5


def test_confirm_responsible_completeness_flags(client):
    from app.db import SessionLocal
    from app.models import Factory, User, WarrantyClaim
    from sqlalchemy import select
    cl = _ok(client.get("/api/refs/clients", headers=H(GD)))[0]
    with SessionLocal() as db:
        srv = db.scalar(select(User).where(User.email == "service@example.com"))
        sid = srv.id
    m = _ok(client.post("/api/parts/fleet/machines", headers=H(GD), json={"client_id": cl["id"], "other_manufacturer": "SANY", "other_model": f"SKT90-{T}",
                                                                          "serial": f"CF-{T}", "site": "Карьер"}), 201)
    assert m["warranty"]["client"]["confirmed"] is False and m["completeness"]["level"] == "incomplete"
    assert "дата поставки" in m["completeness"]["missing"] and "ответственный" not in m["completeness"]["missing"]   # D-328
    flags = _ok(client.get(f"/api/fleet/overview?q=CF-{T}&flag=no_responsible", headers=H(GD)))
    assert [i["id"] for i in flags["items"]] == [m["id"]] and flags["counts"]["unconfirmed"] == 1

    # ответственный, статус, дата поставки — базовая карточка готова
    body = {"client_id": cl["id"], "other_manufacturer": "SANY", "other_model": f"SKT90-{T}", "serial": f"CF-{T}", "site": "Карьер",
            "delivered_on": "2026-03-01", "responsible_id": sid, "op_status": "working", "data_source": "contract"}
    m = _ok(client.put(f"/api/parts/fleet/machines/{m['id']}", headers=H(GD), json=body))
    assert m["responsible_name"] and m["op_status_title"] == "Работает" and m["completeness"]["level"] == "base"
    assert client.put(f"/api/parts/fleet/machines/{m['id']}", headers=H(GD), json={**body, "op_status": "broken"}).status_code == 422

    # сверка гарантии: без основания — нельзя; с основанием — да, и событие в ленте
    assert client.post(f"/api/fleet/machines/{m['id']}/warranty-confirm", headers=H(GD), json={"confirmed": True}).status_code == 422
    _ok(client.post(f"/api/fleet/machines/{m['id']}/warranty-confirm", headers=H("office@example.com"), json={"confirmed": True, "doc": "Договор № 12/26, п. 7.1"}))
    p = _ok(client.get(f"/api/fleet/machines/{m['id']}/passport", headers=H(GD)))
    assert p["warranty"]["client"]["confirmed"] and p["warranty"]["client"]["doc"].startswith("Договор")
    assert any(e["kind"] == "warranty_ok" for e in p["timeline"])
    # смена условий гарантии снимает отметку; правка, не трогающая условия, — не снимает
    m = _ok(client.put(f"/api/parts/fleet/machines/{m['id']}", headers=H(GD), json={**body, "op_status": "idle"}))
    assert m["warranty"]["client"]["confirmed"] is True
    m = _ok(client.put(f"/api/parts/fleet/machines/{m['id']}", headers=H(GD), json={**body, "warranty_months": 24}))
    assert m["warranty"]["client"]["confirmed"] is False

    # поиск по номеру претензии заводу
    with SessionLocal() as db:
        f = Factory(name=f"Завод {T}", country="CN")
        db.add(f)
        db.flush()
        db.add(WarrantyClaim(number=f"WC-{T}", supplier_id=f.id, client_id=cl["id"], machine_id=m["id"], description="течь"))
        db.commit()
    hit = _ok(client.get(f"/api/fleet/overview?q=WC-{T}", headers=H(GD)))
    assert [i["id"] for i in hit["items"]] == [m["id"]] and hit["items"][0]["open_cases"] >= 1
    meta = _ok(client.get("/api/fleet/meta", headers=H("engineer@example.com")))
    assert "repair" in meta["op_statuses"] and "import" in meta["data_sources"] and meta["users"]


def test_warranty_specialist_role(client):
    from app.core.workflow import DealStatus
    from app.db import SessionLocal
    from app.models import Deal
    WS = "warranty@example.com"
    me = _ok(client.get("/api/auth/me", headers=H(WS)))
    assert [r["code"] for r in me["roles"]] == ["warranty"]
    perms = me.get("perms") or {}
    assert perms.get("client_fleet") == 2 and perms.get("service_orders") == 1
    for g in ("cost", "price", "finance_section", "client_price_history", "factory_price_history"):
        assert not perms.get(g), g
    cl = _ok(client.get("/api/refs/clients", headers=H(WS)))[0]
    m = _ok(client.post("/api/parts/fleet/machines", headers=H(WS), json={"client_id": cl["id"], "other_manufacturer": "Shantui", "other_model": f"W-{T}"}), 201)
    _ok(client.post(f"/api/fleet/machines/{m['id']}/events", headers=H(WS), data={"on": date.today().isoformat(), "kind": "warranty", "party": "factory",
                                                                                   "title": "Запрос заводу по течи"}), 201)
    assert client.get("/api/parts/claims", headers=H(WS)).status_code == 200      # претензии заводу
    # сделки: поставленные — видит, черновик — нет
    d1 = client.post("/api/deals", headers=H("manager@example.com"), json={"client_id": cl["id"], "site": f"WS-{T}"}).json()["id"]
    assert client.get(f"/api/deals/{d1}", headers=H(WS)).status_code in (403, 404)
    with SessionLocal() as db:
        db.get(Deal, d1).status = DealStatus.EXECUTION
        db.commit()
    assert client.get(f"/api/deals/{d1}", headers=H(WS)).status_code == 200
