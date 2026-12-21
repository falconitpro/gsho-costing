"""D-342: участники сделки — доступ сотрудника к конкретной сделке (просмотр или полный, как у менеджера)."""
from datetime import timedelta

from sqlalchemy import select

from tests.test_api_flow import CD, FD, MGR, H, client, _ok  # noqa: F401
from app.core.clock import today as msk_today
from app.db import SessionLocal
from app.models import AuditLog, DealParticipant, NotificationLog, User

ENG = "engineer@example.com"          # роль без доступа к сделкам продаж
MGR2 = "manager2-d342@example.com"    # второй менеджер — чужая сделка


def _user_id(email: str) -> str:
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.email == email))


def _mgr2() -> str:
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == MGR2))
        if u is None:
            u = User(external_id=MGR2, email=MGR2, display_name="Второй менеджер D-342", roles=["manager"])
            db.add(u)
            db.commit()
        return u.id


def _draft(client) -> str:
    clients = _ok(client.get("/api/refs/clients", headers=H(MGR)))
    return _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": clients[0]["id"], "site": "Участок D-342"}), 201)["id"]


def test_view_then_full_then_revoke(client):
    did = _draft(client)
    base = f"/api/deals/{did}"
    eng = _user_id(ENG)
    # без доступа сделка закрыта
    assert client.get(base, headers=H(ENG)).status_code == 404
    assert all(d["id"] != did for d in _ok(client.get("/api/deals", headers=H(ENG))))
    # выдают только КД и ЗГД
    for who in (MGR, FD, ENG):
        assert client.post(base + "/participants", headers=H(who), json={"user_id": eng, "level": "view"}).status_code == 403
    lst = _ok(client.get(base + "/participants", headers=H(CD)))
    assert lst["can_manage"] and any(c["id"] == eng for c in lst["candidates"])
    assert all(c["id"] != lst["manager_id"] for c in lst["candidates"])
    # просмотр: сделка видна, в списке есть, правка — нет
    res = _ok(client.post(base + "/participants", headers=H(CD), json={"user_id": eng, "level": "view", "comment": "сопровождение"}), 201)
    pid = res["items"][0]["id"]
    assert res["items"][0]["level"] == "view" and res["items"][0]["state"] == "active"
    d = _ok(client.get(base, headers=H(ENG)))
    assert d["my_access"] == "view" and d["i_manage"] is False
    assert any(x["id"] == did for x in _ok(client.get("/api/deals", headers=H(ENG))))
    assert client.patch(base, headers=H(ENG), json={"site": "Правка"}).status_code == 403
    mine = _ok(client.get(base + "/participants", headers=H(ENG)))
    assert mine["my_access"] == "view" and not mine["can_manage"] and "candidates" not in mine
    # повторная выдача — 409; менеджеру сделки и в прошлое — 422
    assert client.post(base + "/participants", headers=H(CD), json={"user_id": eng, "level": "full"}).status_code == 409
    assert client.post(base + "/participants", headers=H(CD), json={"user_id": lst["manager_id"], "level": "full"}).status_code == 422
    past = (msk_today() - timedelta(days=1)).isoformat()
    assert client.patch(f"{base}/participants/{pid}", headers=H(CD), json={"valid_to": past}).status_code == 422
    # полный доступ: работает как менеджер сделки
    res = _ok(client.patch(f"{base}/participants/{pid}", headers=H(CD), json={"level": "full"}))
    assert res["items"][0]["level"] == "full"
    d = _ok(client.get(base, headers=H(ENG)))
    assert d["my_access"] == "full" and d["i_manage"] is True
    _ok(client.patch(base, headers=H(ENG), json={"site": "Участок D-342, правка участника"}))
    assert _ok(client.get(base, headers=H(CD)))["site"] == "Участок D-342, правка участника"
    # снятие: сделка снова закрыта, запись — в истории
    res = _ok(client.request("DELETE", f"{base}/participants/{pid}", headers=H(CD), json={"reason": "работа завершена"}))
    assert not res["items"] and res["history"][0]["revoke_reason"] == "работа завершена"
    assert client.get(base, headers=H(ENG)).status_code == 404
    assert client.request("DELETE", f"{base}/participants/{pid}", headers=H(CD)).status_code == 409
    with SessionLocal() as db:
        acts = [a.action for a in db.scalars(select(AuditLog).where(AuditLog.entity == "deal_participant", AuditLog.entity_id == pid)).all()]
        assert acts.count("grant") == 1 and "change" in acts and "revoke" in acts
        texts = [n.text for n in db.scalars(select(NotificationLog).where(NotificationLog.user_id == eng, NotificationLog.deal_id == did)).all()]
        assert any("открыт доступ" in t for t in texts) and any("снят" in t for t in texts)


def test_other_manager_full_access_and_expiry(client):
    did = _draft(client)
    base = f"/api/deals/{did}"
    m2 = _mgr2()
    assert client.get(base, headers=H(MGR2)).status_code == 404
    assert client.patch(base, headers=H(MGR2), json={"site": "x"}).status_code == 404
    until = (msk_today() + timedelta(days=5)).isoformat()
    res = _ok(client.post(base + "/participants", headers=H(CD), json={"user_id": m2, "level": "full", "valid_to": until}), 201)
    pid = res["items"][0]["id"]
    _ok(client.patch(base, headers=H(MGR2), json={"site": "Правка второго менеджера"}))
    # срок истёк — доступ пропадает без отдельного действия
    with SessionLocal() as db:
        db.get(DealParticipant, pid).valid_to = msk_today() - timedelta(days=1)
        db.commit()
    assert client.get(base, headers=H(MGR2)).status_code == 404
    lst = _ok(client.get(base + "/participants", headers=H(CD)))
    assert lst["items"][0]["state"] == "expired"
    # продление тем же участником
    _ok(client.patch(f"{base}/participants/{pid}", headers=H(CD), json={"clear_valid_to": True}))
    assert _ok(client.get(base, headers=H(MGR2)))["my_access"] == "full"


def test_offboarding_revokes_deal_access(client):
    from app.api.deal_participants import revoke_all_for_user
    did = _draft(client)
    m2 = _mgr2()
    _ok(client.post(f"/api/deals/{did}/participants", headers=H(CD), json={"user_id": m2, "level": "view"}), 201)
    with SessionLocal() as db:
        from app.services.offboarding import preview
        assert preview(db, db.get(User, m2))["deal_access"] >= 1
        assert revoke_all_for_user(db, m2, None, "тест") >= 1
        db.commit()
    assert client.get(f"/api/deals/{did}", headers=H(MGR2)).status_code == 404
