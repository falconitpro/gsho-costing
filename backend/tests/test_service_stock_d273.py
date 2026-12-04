"""D-273 (правила владельца 04.12): согласованная смета → резерв запчастей под наряд (нехватка — уведомление); закрытие →
списание (факт или из сметы), выгрузка в 1С; выручка в «Финансах» по договору; себестоимость — запчасти + часы × ставка ФОТ."""
import uuid

from tests.test_api_flow import client, _ok, H, SVC  # noqa: F401
from tests.test_service_core import _assign_with_permits, _ev, _order
from tests.test_service_estimates_i3 import _cd_part


def _stock(part_id: str, qty: float) -> str:
    from app.db import SessionLocal
    from app.models import Warehouse
    from app.services.parts_stock import add_stock
    with SessionLocal() as db:
        w = Warehouse(name=f"Склад сервиса {uuid.uuid4().hex[:5]}")
        db.add(w)
        db.flush()
        add_stock(db, part_id=part_id, warehouse_id=w.id, qty=qty, kind="adjust", doc_number="ввод остатка", user_id=None)
        db.commit()
        return w.id


def test_reserve_writeoff_revenue_cost(client):
    from app.db import SessionLocal
    from app.models import FinanceObligation, NotificationLog, PartStock, PartStockMove, User
    _, wo = _order(client)
    wo = _assign_with_permits(client, wo)
    wo = _ok(_ev(client, wo, "start"))["order"]
    a, b = _cd_part(client, 1000), _cd_part(client, 500)
    wh = _stock(a["id"], 5)                                       # второй запчасти на складе нет
    est = _ok(client.post(f"/api/service/orders/{wo['id']}/estimates", headers=H(SVC), json={}), 201)
    lines = [{"kind": "part", "part_id": a["id"], "qty": 3, "price": 1000}, {"kind": "part", "part_id": b["id"], "qty": 2, "price": 500}]
    _ok(client.put(f"/api/service/estimates/{est['id']}", headers=H(SVC), json={"currency": "RUB", "vat_pct": 22, "lines": lines}))
    _ok(client.post(f"/api/service/estimates/{est['id']}/send", headers=H(SVC), json={"channel": "email"}))
    _ok(client.post(f"/api/service/estimates/{est['id']}/decide", headers=H(SVC), json={"decision": "approved", "client_name": "Петров", "basis": "письмо"}))

    st = _ok(client.get(f"/api/service/orders/{wo['id']}/stock", headers=H(SVC)))
    got = {x["part_id"]: x for x in st["items"]}
    assert got[a["id"]]["reserved"] == 3 and got[b["id"]]["reserved"] == 0        # резерв — сколько есть
    with SessionLocal() as db:
        s = db.query(PartStock).filter(PartStock.part_id == a["id"], PartStock.warehouse_id == wh).one()
        assert s.reserved == 3                                    # свободный остаток уменьшился
        head = db.query(User).filter(User.email == SVC).one()
        assert db.query(NotificationLog).filter(NotificationLog.user_id == head.id, NotificationLog.text.like(f"Наряд {wo['number']}: не хватает%")).count() >= 1

    # факт: использовано 2 из 3
    line_a = got[a["id"]]["line_id"]
    assert client.put(f"/api/service/orders/{wo['id']}/parts-used", headers=H(SVC), json={"used": {"zzz": 1}}).status_code == 422
    st = _ok(client.put(f"/api/service/orders/{wo['id']}/parts-used", headers=H(SVC), json={"used": {line_a: 2, got[b['id']]['line_id']: 0}}))
    assert next(x for x in st["items"] if x["part_id"] == a["id"])["use"] == 2

    wo = _ok(client.get(f"/api/service/orders/{wo['id']}", headers=H(SVC)))
    for item in wo["checklist"]:
        wo = _ok(_ev(client, wo, "checklist", payload={"item_id": item["id"], "done": True}))["order"]
    wo = _ok(_ev(client, wo, "close", payload={"signed_by_name": "Петров"}))["order"]
    assert wo["status"] == "closed"
    with SessionLocal() as db:
        s = db.query(PartStock).filter(PartStock.part_id == a["id"], PartStock.warehouse_id == wh).one()
        assert s.qty == 3 and s.reserved == 0                     # списано 2, резерв снят
        mv = db.query(PartStockMove).filter(PartStockMove.kind == "service", PartStockMove.doc_number == wo["number"]).all()
        assert [(m.qty, m.onec_status) for m in mv] == [(-2, "pending")]
        ob = db.query(FinanceObligation).filter(FinanceObligation.source_type == "service_order", FinanceObligation.source_id == wo["id"]).one()
        assert ob.direction == "in" and ob.is_active and float(ob.amount) == round((3 * 1000 + 2 * 500) * 1.22, 2) and ob.legal_due_on
    st = _ok(client.get(f"/api/service/orders/{wo['id']}/stock", headers=H(SVC)))
    assert st["revenue"]["active"] and st["cost"]["parts"]["RUB"] == 2 * 1 and not st["can_edit"]   # закупочная цена 1 ₽ × 2


def test_goodwill_no_revenue_and_cancel_releases(client):
    from app.db import SessionLocal
    from app.models import FinanceObligation, PartStock
    req = _ok(client.post("/api/service/requests", headers=H(SVC), json={"client_id": _ok(client.get("/api/refs/clients", headers=H(SVC)))[0]["id"],
                                                                         "description": "Осмотр за счёт компании"}), 201)
    wo = _ok(client.post("/api/service/orders", headers=H(SVC), json={"request_id": req["id"], "billing": "goodwill"}), 201)
    p = _cd_part(client, 700)
    wh = _stock(p["id"], 4)
    est = _ok(client.post(f"/api/service/orders/{wo['id']}/estimates", headers=H(SVC), json={}), 201)
    _ok(client.put(f"/api/service/estimates/{est['id']}", headers=H(SVC), json={"currency": "RUB", "vat_pct": 22, "lines": [{"kind": "part", "part_id": p["id"], "qty": 4, "price": 0}]}))
    _ok(client.post(f"/api/service/estimates/{est['id']}/send", headers=H(SVC), json={"channel": "paper"}))
    _ok(client.post(f"/api/service/estimates/{est['id']}/decide", headers=H(SVC), json={"decision": "approved", "client_name": "ЗГД", "basis": "решение"}))
    with SessionLocal() as db:
        assert db.query(PartStock).filter(PartStock.part_id == p["id"], PartStock.warehouse_id == wh).one().reserved == 4
    r = _ok(_ev(client, wo, "cancel", who=SVC, payload={"reason": "клиент отказался"}))
    assert r["order"]["status"] == "cancelled"
    with SessionLocal() as db:
        assert db.query(PartStock).filter(PartStock.part_id == p["id"], PartStock.warehouse_id == wh).one().reserved == 0   # отмена снимает резерв
        assert db.query(FinanceObligation).filter(FinanceObligation.source_type == "service_order", FinanceObligation.source_id == wo["id"]).count() == 0
