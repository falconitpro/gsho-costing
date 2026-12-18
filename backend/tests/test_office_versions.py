"""D-339: версии документов Канцелярии — номер «/N», «взамен» и «дополнение», старые версии остаются в журнале."""
import zipfile  # noqa: F401
from io import BytesIO

import pytest
from docx import Document

from app.db import SessionLocal
from app.models import OfficeRoute
from tests.test_api_flow import client, H, GD, MGR, _ok  # noqa: F401
from tests.test_office import CLERK, _meta


@pytest.fixture(scope="module")
def env(client, _no_required_routes):
    ru = next(e["id"] for e in _meta(client)["entities"] if e["code"] == "ru")
    m = _ok(client.post("/api/office/signers", headers=H(GD), json={
        "entity_id": ru, "full_name": "Версиев Олег Петрович", "position": "Генеральный директор", "basis": "Устав"}), 201)
    sid = next(s["id"] for s in m["signers"] if s["full_name"] == "Версиев Олег Петрович")
    return {"ru": ru, "sid": sid}


@pytest.fixture(scope="module")
def _no_required_routes(client):
    """Обязательные схемы согласования из других тестов не должны мешать: проверяется версия, а не маршрут."""
    with SessionLocal() as db:
        ids = [r.id for r in db.query(OfficeRoute).filter(OfficeRoute.required.is_(True), OfficeRoute.is_active.is_(True))]
        for r in db.query(OfficeRoute).filter(OfficeRoute.id.in_(ids)):
            r.is_active = False
        db.commit()
    yield
    with SessionLocal() as db:
        for r in db.query(OfficeRoute).filter(OfficeRoute.id.in_(ids)):
            r.is_active = True
        db.commit()


def _doc(client, env, kind="out", **extra):
    body = {"entity_id": env["ru"], "kind": kind, "subject": f"Документ {kind}", "body": "Уважаемый Иван Иванович!\nТекст.\nС уважением,",
            "counterparty": "АО «Версия»", "signer_id": env["sid"], **extra}
    return _ok(client.post("/api/office/docs", headers=H(CLERK), json=body), 201)


def _sign(client, did, env):
    return _ok(client.post(f"/api/office/docs/{did}/sign", headers=H(CLERK), json={"signer_id": env["sid"], "method": "manual"}))


def _ver(client, did, mode="replace", reason="исправлен срок поставки", who=CLERK):
    return client.post(f"/api/office/docs/{did}/version", headers=H(who), json={"mode": mode, "reason": reason})


def _get(client, did):
    return _ok(client.get(f"/api/office/docs/{did}", headers=H(CLERK)))


def _paras(raw):
    d = Document(BytesIO(raw))
    return [p.text for p in d.paragraphs] + [p.text for t in d.tables for r in t.rows for c in r.cells for p in c.paragraphs]


def test_out_replace_keeps_number_and_supersedes_old(client, env):
    v1 = _sign(client, _doc(client, env)["id"], env)
    num = v1["number"]
    assert v1["can_version"] and v1["version"] == 1
    assert _ver(client, v1["id"], reason="  ").status_code == 422
    assert _ver(client, v1["id"], who=MGR).status_code in (403, 404)
    v2 = _ok(_ver(client, v1["id"]), 201)
    assert v2["status"] == "draft" and v2["number"] == "" and v2["version"] == 2 and v2["version_mode"] == "replace"
    assert v2["subject"] == v1["subject"] and v2["body"] == v1["body"] and v2["signer_id"] == env["sid"]
    # пока версия готовится — вторую не начать; старая действует
    assert _ver(client, v1["id"]).status_code == 409
    assert _get(client, v1["id"])["status"] == "signed" and not _get(client, v1["id"])["can_version"]
    # бланк проекта версии — «Взамен исх. № … от …»
    parts = _paras(client.get(f"/api/office/docs/{v2['id']}/letter.docx", headers=H(CLERK)).content)
    assert any(p.replace("\u00a0", " ").startswith(f"Взамен исх. № {num} от ") for p in parts)
    # подписание: номер «/2», старая — «заменено»
    s2 = _sign(client, v2["id"], env)
    assert s2["number"] == f"{num}/2" and s2["status"] == "signed"
    old = _get(client, v1["id"])
    assert old["status"] == "superseded" and old["status_title"] == "заменено" and old["superseded_by_id"] == v2["id"]
    assert [v["number"] for v in old["versions"]] == [num, f"{num}/2"]
    # старая версия не меняется и не действует
    assert client.patch(f"/api/office/docs/{v1['id']}", headers=H(CLERK), json={"subject": "Новая тема"}).status_code == 409
    assert client.post(f"/api/office/docs/{v1['id']}/action", headers=H(CLERK), json={"action": "cancel", "note": "x"}).status_code == 409
    assert _ver(client, v1["id"]).status_code == 409
    _ok(client.patch(f"/api/office/docs/{v1['id']}", headers=H(CLERK), json={"note": "оригинал в архиве"}))
    # оба в журнале, поиск по номеру находит обе версии; счётчик журнала не израсходован
    found = _ok(client.get("/api/office/docs", headers=H(CLERK), params={"q": num}))["items"]
    assert {d["number"] for d in found} >= {num, f"{num}/2"}
    nxt = _sign(client, _doc(client, env)["id"], env)
    assert int(nxt["number"].rsplit("-", 1)[1]) == int(num.rsplit("-", 1)[1]) + 1


def test_supplement_keeps_old_in_force(client, env):
    v1 = _sign(client, _doc(client, env)["id"], env)
    v2 = _ok(_ver(client, v1["id"], "supplement", "добавлен график отгрузки"), 201)
    parts = _paras(client.get(f"/api/office/docs/{v2['id']}/letter.docx", headers=H(CLERK)).content)
    assert any(p.replace("\u00a0", " ").startswith(f"В дополнение к исх. № {v1['number']}") for p in parts)
    s2 = _sign(client, v2["id"], env)
    assert s2["number"] == f"{v1['number']}/2"
    assert _get(client, v1["id"])["status"] == "signed"
    # третья версия — следующий номер в цепочке
    v3 = _ok(_ver(client, v2["id"], "replace", "уточнена цена"), 201)
    assert v3["version"] == 3
    assert _sign(client, v3["id"], env)["number"] == f"{v1['number']}/3"
    assert _get(client, v2["id"])["status"] == "superseded" and _get(client, v1["id"])["status"] == "signed"


def test_orders_memo_internal_versions_and_rules(client, env):
    for kind, cat in (("order", "od"), ("directive", ""), ("memo", ""), ("internal", "regulation")):
        d1 = _sign(client, _doc(client, env, kind, category=cat)["id"], env)
        d2 = _ok(_ver(client, d1["id"]), 201)
        assert d2["kind"] == kind and d2["category"] == cat
        s2 = _sign(client, d2["id"], env)
        assert s2["number"] == f"{d1['number']}/2", kind
        assert _get(client, d1["id"])["status"] == "superseded"
        assert s2["version_line"].startswith("Взамен ")
    # входящее — без версий; черновик без номера — нельзя
    inc = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": env["ru"], "kind": "in", "letter_type": "notice",
                                                                    "channel": "email", "subject": "Входящее"}), 201)
    assert _ver(client, inc["id"]).status_code == 422
    assert _ver(client, _doc(client, env)["id"]).status_code == 409
    # кадровый приказ — через «Персонал»
    hr = _ok(client.post("/api/office/docs", headers=H(GD), json={"entity_id": env["ru"], "kind": "order", "category": "hr",
                                                                 "subject": "О приёме", "signer_id": env["sid"]}), 201)
    hr = _ok(client.post(f"/api/office/docs/{hr['id']}/sign", headers=H(GD), json={"signer_id": env["sid"], "method": "manual"}))
    r = _ver(client, hr["id"], who=GD)
    assert r.status_code == 409 and "Персонал" in r.text


def test_delete_version_draft_leaves_old(client, env):
    d1 = _sign(client, _doc(client, env, "memo")["id"], env)
    d2 = _ok(_ver(client, d1["id"]), 201)
    _ok(client.delete(f"/api/office/docs/{d2['id']}", headers=H(CLERK)))
    old = _get(client, d1["id"])
    assert old["status"] == "signed" and old["can_version"]
    assert any(h["action"] == "version_draft_deleted" for h in old["history"])
    d3 = _ok(_ver(client, d1["id"], "supplement", "повторно"), 201)
    assert d3["version"] == 2
    assert _sign(client, d3["id"], env)["number"] == f"{d1['number']}/2"
