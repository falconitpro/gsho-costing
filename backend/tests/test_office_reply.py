"""Ответ на входящее: подготовка исполнителем, регистрация и подписание."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier

import pytest

from tests.test_api_flow import client, GD, H, LAW, MGR, _ok  # noqa: F401
from tests.test_office import CLERK, _meta

DOCS = "/api/office/docs"


def post(client, path, code=200, who=CLERK, **body):
    return _ok(client.post(DOCS + path, headers=H(who), json=body), code)


def signer(client, entity, name, **fields):
    meta = _ok(client.post("/api/office/signers", headers=H(GD),
                           json=dict(entity_id=entity, full_name=name, position="Директор", **fields)), 201)
    return next(s["id"] for s in meta["signers"] if s["full_name"] == name)


@pytest.fixture(scope="module")
def entities(client):
    return {e["code"]: e["id"] for e in _meta(client)["entities"]}


def test_reply_from_employee(client, entities):
    entity = entities["cn"]
    sid = signer(client, entity, "Иванов Иван Иванович")
    signer(client, entity, "Предыдущий директор", is_active=False)
    mgr = next(u["id"] for u in _meta(client)["users"] if u["name"].startswith("Бочаров"))
    parent = post(client, "", 201, entity_id=entity, kind="in", channel="email", subject="Re: Ответ на: Запрос",
                  counterparty="Частное лицо", contact="Иван Петров", address="test@example.org", confidential=True,
                  executor_id=mgr, sender_number="СК-25", sender_date="2025-12-15")
    src = "/" + parent["id"]
    url = DOCS + src + "/reply-draft"
    assert client.get(url, headers=H(LAW)).status_code == 404
    draft = _ok(client.get(url, headers=H(MGR)))
    assert draft["subject"] == "Запрос" and draft["signer_id"] == sid
    assert draft["ref_line"] == "На № СК-25 от 15.12.2025"
    assert not draft["parent_closed"] and draft["existing_replies"] == draft["warnings"] == []
    answer = post(client, "", 201, MGR, entity_id=entity, kind="out", signer_id=sid, reply_to_id=parent["id"], subject=draft["subject"])
    assert answer["signer_planned"] and answer["signer_valid"] and answer["signer"] == "Директор Иванов Иван Иванович"
    assert answer["ref_number"] == "СК-25" and answer["ref_date"] == "2025-12-15"
    assert answer["reply_to"]["reg_date"] == parent["reg_date"]
    assert _ok(client.get(DOCS + src, headers=H(CLERK)))["replies"][0]["reg_date"] is None
    for key in ("contact", "address", "counterparty", "confidential"):
        assert parent[key] == draft[key] == answer[key]
    path = "/" + answer["id"]
    edits = dict(subject="Уточнение", body="Ответ", counterparty="ООО Тест", contact="Сидоров", address="Москва",
                 ref_number="А-15", ref_date="2025-11-01")
    changed = _ok(client.patch(DOCS + path, headers=H(MGR), json=edits))
    assert all(changed[k] == v for k, v in edits.items())
    post(client, path + "/register", 403, MGR)
    post(client, path + "/sign", 403, MGR)

    def listed(kind, did):
        rows = _ok(client.get(DOCS, headers=H(CLERK), params={"kind": kind}))["items"]
        return next(d for d in rows if d["id"] == did)

    assert listed("in", parent["id"])["reply_numbers"] == ["черновик"]
    assert listed("out", answer["id"])["reply_to_number"] == parent["number"]
    before = _ok(client.get("/api/office/control", headers=H(CLERK)))["total"]
    registered = post(client, path + "/register")
    assert registered["status"] == "registered" and not registered["signed_on"] and registered["number"]
    assert registered["history"][-1]["action"] == "registered"
    assert _ok(client.get(DOCS + src, headers=H(CLERK)))["replies"][0]["reg_date"] == registered["reg_date"]
    assert listed("in", parent["id"])["reply_numbers"] == [registered["number"]]
    assert _ok(client.get("/api/office/control", headers=H(CLERK)))["total"] == before
    post(client, path + "/action", 409, action="close")
    post(client, path + "/action", 409, action="sent")
    post(client, path + "/register", 409)
    signed = post(client, path + "/sign")
    assert signed["number"] == registered["number"] and not signed["signer_planned"]
    assert signed["status"] == "signed" and signed["reg_date"] == registered["reg_date"]
    post(client, path + "/sign", 409)
    assert client.patch(DOCS + path, headers=H(CLERK), json={"signer_id": None}).status_code == 409
    assert "+ скан" in post(client, path + "/action", 409, action="sent", channel="email")["detail"]
    _ok(client.post(DOCS + path + "/files", headers=H(MGR), files={"file": ("scan.pdf", b"%PDF-1.4")}, data={"kind": "scan"}), 201)
    post(client, path + "/action", who=MGR, action="sent", channel="email")
    again = _ok(client.get(url, headers=H(MGR)))
    assert again["parent_closed"] and len(again["warnings"]) == 2
    assert again["existing_replies"][0]["number"] == signed["number"]


def test_reply_rules(client, entities):
    entity = entities["ru"]
    incoming = dict(kind="in", channel="email", subject="Вопрос", entity_id=entity)
    parent = post(client, "", 201, **incoming)
    src = "/" + parent["id"]
    reply = dict(kind="out", subject="Письмо", entity_id=entity, reply_to_id=parent["id"])
    assert client.get(DOCS + src + "/reply-draft", headers=H(LAW)).status_code == 403
    draft = _ok(client.get(DOCS + src + "/reply-draft", headers=H(CLERK)))
    assert draft["ref_line"] == f"На № {parent['number']} от {date.fromisoformat(parent['reg_date']):%d.%m.%Y}"
    post(client, "", 422, **{**reply, "entity_id": entities["kg"]})
    post(client, "", 422, **{**reply, "kind": "memo"})
    post(client, src + "/register", 409)
    out = post(client, "", 201, **reply)
    assert out["ref_number"] == parent["number"] and out["ref_date"] == parent["reg_date"]
    post(client, "", 422, **{**reply, "reply_to_id": out["id"]})
    assert "уже есть проект ответа —" in post(client, "", 409, **reply)["detail"]
    extra = post(client, "", 201, allow_extra_reply=True, **reply)
    for d in (out, extra):
        post(client, "/" + d["id"] + "/action", action="cancel", note="Дубль")
    _ok(client.post(DOCS + src + "/files", headers=H(CLERK), files={"file": ("in.pdf", b"%PDF-1.4")}, data={"kind": "original"}), 201)
    post(client, src + "/action", action="close", note="Обсудили")
    assert "закрыто" in post(client, "", 409, **reply)["detail"]
    post(client, "", 201, allow_extra_reply=True, **reply)
    post(client, src + "/action", action="cancel", note="Ошибка")
    assert "отменено" in post(client, "", 422, allow_extra_reply=True, **reply)["detail"]
    no_date = post(client, "", 201, **incoming, sender_number="А-1")
    assert _ok(client.get(f"{DOCS}/{no_date['id']}/reply-draft", headers=H(CLERK)))["ref_line"] == "На № А-1"
    assert "обязательное поле" in post(client, "", 422)["detail"]


def test_dates_and_authority(client, entities, monkeypatch):
    from app.api import office
    from app.services import office as svc
    today = date(2026, 7, 20)
    monkeypatch.setattr(office, "msk_today", lambda: today)
    monkeypatch.setattr(svc, "msk_today", lambda: today)
    entity = entities["ru"]
    valid = signer(client, entity, "Руководитель Пётр")
    recent = signer(client, entity, "Новый директор", valid_from=today.isoformat())
    old = signer(client, entity, "Бывший директор", valid_to=(today - timedelta(days=1)).isoformat())
    foreign = signer(client, entities["kg"], "Другое юрлицо")
    parent = post(client, "", 201, kind="in", entity_id=entity, subject="Вопрос", channel="post", received_on="2026-07-15")
    reply = dict(kind="out", entity_id=entity, subject="Письмо", reply_to_id=parent["id"])
    for sid in (old, foreign, "missing"):
        post(client, "", 422, signer_id=sid, **reply)
    path = "/" + post(client, "", 201, **reply)["id"]

    def change(value, code=200):
        return _ok(client.patch(DOCS + path, headers=H(CLERK), json={"signer_id": value}), code)

    change(foreign, 422)
    change(old, 422)
    change(valid)
    assert not change("")["signer_id"]
    assert "Выберите подписанта" in post(client, path + "/register", 422)["detail"]
    change(recent)
    assert "полномочия" in post(client, path + "/register", 422, on="2026-07-16")["detail"].lower()
    change(valid)
    for when, reason in (("2025-12-31", "прошлым годом"), ("2026-07-21", "в будущем"), ("2026-07-14", "раньше входящего")):
        assert reason in post(client, path + "/register", 422, on=when)["detail"]
        assert reason in post(client, path + "/sign", 422, signed_on=when)["detail"]
    assert "Подписание прошлым годом" in post(client, path + "/sign", 422, signed_on="2025-12-31")["detail"]
    assert "не может быть подписан раньше входящего" in post(client, path + "/sign", 422, signed_on="2026-07-14")["detail"]
    registered = post(client, path + "/register", on="2026-07-16")
    assert registered["reg_date"] == "2026-07-16"
    change(None, 409)
    change(recent)
    post(client, path + "/sign", 422, signed_on="2026-07-15")
    post(client, path + "/sign", 422, signed_on="2026-07-18")
    post(client, path + "/sign", 422, signer_id=foreign)
    assert post(client, path + "/sign", signer_id=valid)["number"] == registered["number"]


def test_approval_and_cancel(client, entities):
    entity = entities["ru"]
    sid = signer(client, entity, "Визирующий Алексей")
    route = dict(name="Проверка регистрации", required=True, kinds=["out"], categories=["test"], steps=[{"role": "lawyer"}])
    _ok(client.post("/api/office/routes", headers=H(GD), json=route), 201)
    path = "/" + post(client, "", 201, kind="out", category="test", subject="Проект", entity_id=entity, signer_id=sid)["id"]
    post(client, path + "/register", 409)
    post(client, path + "/approval", steps=route["steps"])
    post(client, path + "/register", 409)
    for status in ("approval", "approved"):
        for data in ({"signer_id": None}, {"contact": "Другой"}, {"ref_number": "№5"}):
            assert client.patch(DOCS + path, headers=H(CLERK), json=data).status_code == 409
        if status == "approval":
            post(client, path + "/approval/decide", who=LAW, decision="approve")
    number = post(client, path + "/register")["number"]
    cancelled = post(client, path + "/action", action="cancel", note="Не отправляем")
    assert cancelled["status"] == "cancelled" and cancelled["number"] == number
    post(client, path + "/sign", 409)


def test_author_edit_on_approval_explains_recall(client, entities):
    entity = entities["ru"]
    sid = signer(client, entity, "Подписант автора")
    mgr = next(u["id"] for u in _meta(client)["users"] if u["name"].startswith("Бочаров"))
    parent = post(client, "", 201, entity_id=entity, kind="in", channel="email", subject="Запрос автору", executor_id=mgr)
    path = "/" + post(client, "", 201, who=MGR, kind="out", subject="Проект автора", entity_id=entity, signer_id=sid,
                      reply_to_id=parent["id"])["id"]
    post(client, path + "/approval", who=MGR, steps=[{"role": "lawyer"}])
    r = client.patch(DOCS + path, headers=H(MGR), json={"signer_id": None})
    assert r.status_code == 409 and "отзовите" in r.json()["detail"]
    r = client.patch(DOCS + path, headers=H(MGR), json={"contact": "Другой"})
    assert r.status_code == 409 and "отзовите" in r.json()["detail"]
    assert client.patch(DOCS + path, headers=H(LAW), json={"contact": "Другой"}).status_code == 403


def test_concurrent_registration(client, entities):
    entity = entities["kg"]
    sid = signer(client, entity, "Подписант параллельных писем")
    paths = ["/" + post(client, "", 201, kind="out", subject=f"Документ {i}", entity_id=entity, signer_id=sid)["id"]
             + "/register" for i in range(2)]
    barrier = Barrier(3)

    def register(path):
        barrier.wait(timeout=10)
        return client.post(DOCS + path, headers=H(CLERK), json={})

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(register, [*paths, paths[0]]))
    assert sorted(r.status_code for r in results) == [200, 200, 409]
    numbers = sorted(int(r.json()["number"].split("-")[-1]) for r in results if r.status_code == 200)
    assert numbers[1] == numbers[0] + 1


def test_numbered_hr_draft_still_signs(client, entities):
    entity = entities["ru"]
    sid = signer(client, entity, "Кадровый подписант")
    doc = post(client, "", 201, entity_id=entity, kind="order", category="hr", subject="Кадровый приказ")
    registered = _ok(client.post(f"/api/hr/orders/{doc['id']}/number", headers=H(CLERK)))
    assert registered["status"] == "draft" and registered["number"]
    signed = post(client, f"/{doc['id']}/sign", signer_id=sid)
    assert signed["status"] == "signed" and signed["number"] == registered["number"]
