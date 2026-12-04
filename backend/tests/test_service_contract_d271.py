"""D-271 (решения владельца 27.11): сервисные работы — только по договору из юридического реестра.
Ставка нормо-часа и сроки реакции — из договора; без договора — только гарантия и «за счёт компании»; просрочка — уведомление."""
import uuid
from datetime import datetime, timedelta, timezone

from tests.test_api_flow import client, _ok, H, SVC  # noqa: F401
from tests.test_client_sites import _clients
from tests.test_service_core import service_contract

LAW, ENG = "lawyer@example.com", "engineer@example.com"


def test_contract_required_rates_and_terms(client):
    cl, other = _clients(client, 2)
    # договор: две ставки и категория срока реакции — вносит юрист (ЗГД, КД) в карточке договора
    cid = service_contract(cl["id"], rates=())
    assert client.put(f"/api/legal/contracts/{cid}/service-terms", headers=H(SVC), json={}).status_code == 404   # реестр договоров сервису не открывается
    bad = client.put(f"/api/legal/contracts/{cid}/service-terms", headers=H(LAW), json={"rates": [{"title": "Нормо-час"}]})
    assert bad.status_code == 422 and "стоимость" in bad.json()["detail"]
    terms = _ok(client.put(f"/api/legal/contracts/{cid}/service-terms", headers=H(LAW), json={
        "rates": [{"code": "day", "title": "Дневная смена", "rate": 3800}, {"code": "night", "title": "Ночь и выходные", "rate": 5200, "vat_pct": 0}],
        "sla": [{"code": "A", "title": "Машина стоит", "reaction_hours": 2, "arrival_hours": 24, "calendar": "24x7"}]}))["service_terms"]
    assert [r["rate"] for r in terms["rates"]] == [3800, 5200] and terms["sla"][0]["reaction_hours"] == 2
    expired = service_contract(cl["id"], valid_to=(datetime.now(timezone.utc) - timedelta(days=3)).date())
    lst = _ok(client.get(f"/api/service/contracts?client_id={cl['id']}", headers=H(SVC)))["items"]
    assert cid in [x["id"] for x in lst] and expired not in [x["id"] for x in lst]          # истёкший договор не предлагается

    # обращение с договором и категорией срока реакции из него
    req = _ok(client.post("/api/service/requests", headers=H(SVC), json={"client_id": cl["id"], "description": "Течь гидравлики", "machine_down": True,
                                                                         "contract_id": cid, "contract_sla_code": "A"}), 201)
    assert req["contract"]["id"] == cid and req["deadlines"]["sla"]["source"] == "contract" and req["deadlines"]["reaction_due"]
    assert client.post("/api/service/requests", headers=H(SVC), json={"client_id": cl["id"], "description": "x", "contract_id": expired}).status_code == 422

    # наряд за счёт клиента без договора — нельзя; по гарантии и за счёт компании — можно
    r2 = _ok(client.post("/api/service/requests", headers=H(SVC), json={"client_id": other["id"], "description": "Осмотр"}), 201)
    no = client.post("/api/service/orders", headers=H(SVC), json={"request_id": r2["id"]})
    assert no.status_code == 422 and "только по договору" in no.json()["detail"]
    assert client.post("/api/service/orders", headers=H(SVC), json={"request_id": r2["id"], "contract_id": cid}).status_code == 422   # договор другого клиента
    gw = _ok(client.post("/api/service/orders", headers=H(SVC), json={"request_id": r2["id"], "billing": "goodwill"}), 201)
    assert gw["billing"] == "goodwill" and gw["contract"] is None
    ev = client.post(f"/api/service/orders/{gw['id']}/events", headers=H(SVC), json={"id": str(uuid.uuid4()), "kind": "billing", "base_version": gw["version"],
                                                                                    "payload": {"billing": "client"}}).json()
    assert ev["event"]["result"] == "rejected" and "договор" in ev["event"]["reason"]

    # наряд по обращению: договор берётся из обращения; ставок две — нужно выбрать
    assert "ставк" in client.post("/api/service/orders", headers=H(SVC), json={"request_id": req["id"], "rate_code": "zzz"}).json()["detail"]
    wo = _ok(client.post("/api/service/orders", headers=H(SVC), json={"request_id": req["id"], "rate_code": "night"}), 201)
    assert wo["contract"]["id"] == cid and wo["rate"]["rate"] == 5200
    est = _ok(client.post(f"/api/service/orders/{wo['id']}/estimates", headers=H(SVC), json={}), 201)
    assert est["hour_rate"] == 5200 and est["vat_pct"] == 0                                  # ставка и НДС — из договора
    # смена ставки в наряде
    wo2 = _ok(client.put(f"/api/service/orders/{wo['id']}/contract", headers=H(SVC), json={"contract_id": cid, "rate_code": "day"}))
    assert wo2["rate"]["rate"] == 3800
    assert client.put(f"/api/service/orders/{wo['id']}/contract", headers=H(SVC), json={"contract_id": None}).status_code == 422


def test_sla_business_hours_and_overdue_notice(client):
    from app.core.clock import MSK
    from app.db import SessionLocal
    from app.models import NotificationLog, ServiceRequest, User
    from app.services import service_contracts as scs
    # рабочие часы: пятница 17:00 + 3 ч → понедельник 11:00
    fri = datetime(2026, 12, 4, 17, 0, tzinfo=MSK)
    assert scs.add_hours(fri, 3, "business") == datetime(2026, 12, 7, 11, 0, tzinfo=MSK)
    assert scs.add_hours(fri, 3, "24x7") == datetime(2026, 12, 4, 20, 0, tzinfo=MSK)
    cl = _clients(client, 1)[0]
    cid = service_contract(cl["id"], sla=({"code": "B", "title": "Срочно", "reaction_hours": 1, "arrival_hours": 4, "restore_hours": None, "calendar": "24x7"},))
    req = _ok(client.post("/api/service/requests", headers=H(SVC), json={"client_id": cl["id"], "description": "Стоит", "contract_id": cid,
                                                                         "contract_sla_code": "B"}), 201)
    with SessionLocal() as db:
        r = db.get(ServiceRequest, req["id"])
        r.received_at = datetime.now(timezone.utc) - timedelta(hours=5)
        db.commit()
        assert scs.check_overdue(db) >= 2                       # реакция и выезд просрочены
        db.commit()
        assert sorted(db.get(ServiceRequest, req["id"]).sla_notified) == ["arrival", "reaction"]
        n_before = db.query(NotificationLog).filter(NotificationLog.text.like(f"Обращение {req['number']}:%")).count()
        scs.check_overdue(db)                                   # повтор — без новых уведомлений
        db.commit()
        assert db.query(NotificationLog).filter(NotificationLog.text.like(f"Обращение {req['number']}:%")).count() == n_before > 0
        head = db.query(User).filter(User.email == SVC).one()
        assert db.query(NotificationLog).filter(NotificationLog.user_id == head.id, NotificationLog.text.like(f"Обращение {req['number']}: просрочен срок реакции%")).count() >= 1
