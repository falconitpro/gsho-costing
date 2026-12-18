"""D-340: ЗГД подписывает без согласования — даже если согласующие ещё не ответили; причина необязательна."""
import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import NotificationLog, OfficeRoute, User
from tests.test_api_flow import client, H, GD, MGR, FD, _ok  # noqa: F401
from tests.test_office import CLERK, _meta


def _uid(email):
    with SessionLocal() as db:
        return db.scalar(select(User.id).where(User.email == email))


@pytest.fixture(scope="module")
def env(client):
    ents = _meta(client)["entities"]
    ent = next(e["id"] for e in ents if e["code"] == "kg")   # отдельное юр. лицо — обязательная схема не мешает другим тестам
    m = _ok(client.post("/api/office/signers", headers=H(GD), json={
        "entity_id": ent, "full_name": "Обходов Илья Сергеевич", "position": "Директор", "basis": "Устав"}), 201)
    sid = next(s["id"] for s in m["signers"] if s["full_name"] == "Обходов Илья Сергеевич")
    m = _ok(client.post("/api/office/routes", headers=H(GD), json={
        "name": "Тест обхода", "kinds": ["out", "memo"], "entity_id": ent, "mode": "seq", "required": True,
        "steps": [{"user_id": _uid(MGR), "title": "Менеджер"}, {"user_id": _uid(FD), "title": "Финансовый директор"}]}), 201)
    rid = next(r["id"] for r in m["routes"] if r["name"] == "Тест обхода")
    yield {"ent": ent, "sid": sid, "rid": rid}
    with SessionLocal() as db:
        db.get(OfficeRoute, rid).is_active = False
        db.commit()


def _doc(client, env, kind="out"):
    return _ok(client.post("/api/office/docs", headers=H(CLERK), json={
        "entity_id": env["ent"], "kind": kind, "subject": f"Срочно {kind}", "body": "Текст", "counterparty": "ОсОО «Тест»",
        "signer_id": env["sid"]}), 201)


def _sign(client, did, env, who=GD, **kw):
    return client.post(f"/api/office/docs/{did}/sign", headers=H(who), json={"signer_id": env["sid"], "method": "manual", **kw})


def test_gd_signs_while_approval_in_progress(client, env):
    d = _doc(client, env)
    _ok(client.post(f"/api/office/docs/{d['id']}/approval", headers=H(CLERK), json={"route_id": env["rid"]}))
    _ok(client.post(f"/api/office/docs/{d['id']}/approval/decide", headers=H(MGR), json={"decision": "approve", "comment": "ок"}))
    # обычная подпись — ждёт согласования; обход — только ЗГД
    assert _sign(client, d["id"], env, who=CLERK).status_code == 409
    assert _sign(client, d["id"], env, who=CLERK, bypass=True).status_code == 403
    assert _meta(client, GD)["can_bypass"] and not _meta(client, CLERK)["can_bypass"]
    x = _ok(_sign(client, d["id"], env, bypass=True))
    assert x["status"] == "signed" and x["number"]
    steps = x["approval"]["steps"]
    assert steps[0]["status"] == "approved" and steps[0]["comment"] == "ок"        # полученное согласование сохранено
    assert steps[1]["status"] == "skipped" and "без согласования" in steps[1]["status_title"]
    assert x["approval"]["bypassed"]["skipped"] == 1 and x["approval"]["bypassed"]["reason"] == ""
    assert any(h["action"] == "approval_bypassed" for h in x["history"])
    with SessionLocal() as db:   # ФД, которого просили согласовать, узнаёт, что решение не нужно
        n = db.scalars(select(NotificationLog).where(NotificationLog.user_id == _uid(FD), NotificationLog.event == "office_approval_result")).all()
        assert any("без согласования" in i.text for i in n)
    # после подписи согласующий решение принять не может
    assert client.post(f"/api/office/docs/{d['id']}/approval/decide", headers=H(FD), json={"decision": "approve"}).status_code == 403


def test_gd_signs_draft_with_required_route_and_reason(client, env):
    d = _doc(client, env, "memo")
    assert _sign(client, d["id"], env, who=CLERK).status_code == 409
    x = _ok(_sign(client, d["id"], env, bypass=True, bypass_reason="срочно, обсудили устно"))
    assert x["status"] == "signed" and x["approval"]["bypassed"]["reason"] == "срочно, обсудили устно"
    assert x["approval"]["steps"] == []


def test_bypass_not_for_hr_orders(client, env):
    ru = next(e["id"] for e in _meta(client)["entities"] if e["code"] == "ru")
    m = _ok(client.post("/api/office/signers", headers=H(GD), json={"entity_id": ru, "full_name": "Кадров Иван", "position": "ГД", "basis": "Устав"}), 201)
    sid = next(s["id"] for s in m["signers"] if s["full_name"] == "Кадров Иван")
    hr = _ok(client.post("/api/office/docs", headers=H(GD), json={"entity_id": ru, "kind": "order", "category": "hr", "subject": "О приёме"}), 201)
    r = client.post(f"/api/office/docs/{hr['id']}/sign", headers=H(GD), json={"signer_id": sid, "method": "manual", "bypass": True})
    assert r.status_code == 409 and "Персонал" in r.text
