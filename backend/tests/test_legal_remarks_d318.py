"""D-318 (этап 5в): замечания юриста с ответственными; параллельный старт работ после подтверждения позиций; сводка «кто что ждёт»."""
from tests.test_api_flow import CD, H, LAW, LOG, MGR, _ok, client  # noqa: F401


def _deal(client):  # noqa: F811
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    return _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "рудник"}), 201)


def test_parallel_start_and_waiting(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import FeedEntry, Task
    deal = _deal(client)
    base = f"/api/deals/{deal['id']}/client-requests"
    t = _ok(client.get(base, headers=H(MGR)))["machine_types"][0]
    r = _ok(client.post(f"{base}/manual", headers=H(CD)), 201)
    _ok(client.post(f"{base}/{r['id']}/items", headers=H(CD), json={"client_text": t, "machine_type": t, "qty": 1, "requirements": []}), 201)
    r = _ok(client.post(f"{base}/{r['id']}/submit", headers=H(CD)))
    assert r["status"] == "confirmed" and set(r["result"]["started"]) >= {"менеджер", "логист", "сервис"}
    with SessionLocal() as db:
        blocks = {x.block for x in db.query(Task).filter(Task.deal_id == deal["id"], Task.done_at.is_(None)).all()}
        assert {"questionnaire", "parallel:logistics", "parallel:service"} <= blocks
        assert db.query(FeedEntry).filter(FeedEntry.deal_id == deal["id"], FeedEntry.subject == "Параллельный старт работ").count() == 1
    # повторное подтверждение (новая версия) не дублирует открытые задачи
    r2 = _ok(client.post(f"{base}/manual", headers=H(CD)), 201)
    _ok(client.post(f"{base}/{r2['id']}/items", headers=H(CD), json={"client_text": t, "machine_type": t, "qty": 1, "requirements": []}), 201)
    r2 = _ok(client.post(f"{base}/{r2['id']}/submit", headers=H(CD)))
    assert r2["result"]["started"] == []
    with SessionLocal() as db:
        assert db.query(Task).filter(Task.deal_id == deal["id"], Task.block == "parallel:logistics").count() == 1

    w = _ok(client.get(f"/api/deals/{deal['id']}/waiting", headers=H(MGR)))
    roles = {g["role"] for g in w["groups"]}
    assert {"логист", "сервис", "менеджер"} <= roles and w["total"] >= 3
    tabs = {i["tab"] for g in w["groups"] for i in g["items"]}
    assert {"logistics", "service", "offers"} <= tabs


def test_legal_remarks_flow(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import Deal, LegalPackage, Task
    deal = _deal(client)
    rb = f"/api/deals/{deal['id']}/legal-remarks"
    d = _ok(client.get(rb, headers=H(LAW)))
    assert d["items"] == [] and d["can_edit"] and d["package"] is None
    assert client.post(rb, headers=H(MGR), json={"text": "x"}).status_code == 403            # вносит юрист
    assert client.post(rb, headers=H(LAW), json={"text": "  "}).status_code == 422
    assert client.post(rb, headers=H(LAW), json={"text": "x", "owner_role": "observer"}).status_code == 422

    d = _ok(client.post(rb, headers=H(LAW), json={"text": "Неустойка 0,5 % в день без ограничения", "clause": "8.2", "severity": "critical",
                                                 "owner_role": "manager", "proposal": "0,1 % в день, не более 10 %"}), 201)
    rem = d["items"][0]
    assert rem["no"] == 1 and rem["owner_role_title"] == "менеджер" and rem["status"] == "open" and rem["due"]
    with SessionLocal() as db:
        t = db.query(Task).filter(Task.block == f"legal_remark:{rem['id']}", Task.done_at.is_(None)).one()
        assert t.role == "manager" and t.assignee_id == db.get(Deal, deal["id"]).manager_id and "критичное" in t.title
        assert db.get(Deal, deal["id"]).legal_review["status"] == "remarks"
    # критичное открытое замечание — предупреждение в окне отправки КП (не блокировка)
    dv = _ok(client.get(f"/api/deals/{deal['id']}/deviations", headers=H(MGR)))
    assert any("Критичные замечания юриста" in x for x in dv["warnings"])

    # менеджер видит своё замечание и отвечает; юрист получает задачу проверить ответ
    m = _ok(client.get(rb, headers=H(MGR)))
    assert m["items"][0]["can_answer"] and not m["can_edit"]
    assert client.post(f"{rb}/{rem['id']}/answer", headers=H(MGR), json={"text": ""}).status_code == 422
    d = _ok(client.post(f"{rb}/{rem['id']}/answer", headers=H(MGR), json={"text": "Клиент согласен на 0,1 %, письмо от 10.12"}))
    assert d["items"][0]["status"] == "answered"
    with SessionLocal() as db:
        assert db.query(Task).filter(Task.block == f"legal_remark:{rem['id']}", Task.done_at.is_(None)).count() == 0
        assert db.query(Task).filter(Task.block == f"legal_remark_check:{rem['id']}", Task.done_at.is_(None)).count() == 1
    assert client.post(f"{rb}/{rem['id']}/close", headers=H(MGR), json={"text": "ок"}).status_code == 403
    assert client.post(f"{rb}/{rem['id']}/close", headers=H(LAW), json={"text": ""}).status_code == 422
    d = _ok(client.post(f"{rb}/{rem['id']}/close", headers=H(LAW), json={"text": "принято клиентом"}))
    assert d["items"][0]["status"] == "closed" and d["counts"]["critical_open"] == 0
    with SessionLocal() as db:
        assert db.query(Task).filter(Task.block.like(f"legal_remark%{rem['id']}"), Task.done_at.is_(None)).count() == 0
    dv = _ok(client.get(f"/api/deals/{deal['id']}/deviations", headers=H(MGR)))
    assert not any("Критичные замечания юриста" in x for x in dv["warnings"])

    # перенос из протокола разногласий: ответственный по разделу, без дублей
    with SessionLocal() as db:
        db.add(LegalPackage(deal_id=deal["id"], kind="sale", counterparty_kind="client", counterparty_id=db.get(Deal, deal["id"]).client_id, version_no=1, status="draft", language="ru",
                            snapshot={"findings": [
                                {"rule": "delivery_term", "group": "delivery", "severity": "major", "clause": "4.1", "comment": "Срок поставки 60 дней нереален"},
                                {"rule": "advance_refund", "group": "advance", "severity": "critical", "clause": "3.5", "comment": "Возврат аванса в 3 дня"},
                                {"rule": "law", "group": "law", "severity": "minor", "clause": "11", "comment": "Арбитраж по месту клиента"}]}))
        db.commit()
    d = _ok(client.post(f"{rb}/import", headers=H(LAW)))
    assert d["result"]["added"] == 3
    own = {x["clause"]: x["owner_role"] for x in d["items"]}
    assert own == {"8.2": "manager", "4.1": "logistician", "3.5": "fd", "11": "lawyer"}
    d = _ok(client.post(f"{rb}/import", headers=H(LAW)))
    assert d["result"]["added"] == 0 and d["result"]["skipped"] == 3
    logi = next(x for x in d["items"] if x["clause"] == "4.1")
    assert not next(x for x in _ok(client.get(rb, headers=H(MGR)))["items"] if x["clause"] == "4.1")["can_answer"]

    # смена ответственного — задача переходит
    d = _ok(client.patch(f"{rb}/{logi['id']}", headers=H(LAW), json={"owner_role": "cd"}))
    with SessionLocal() as db:
        open_t = db.query(Task).filter(Task.block == f"legal_remark:{logi['id']}", Task.done_at.is_(None)).all()
        assert len(open_t) == 1 and open_t[0].role == "cd"
    # сводка «кто что ждёт»: замечания у КД и ФД, задачи ведут на вкладку «Документы»
    w = _ok(client.get(f"/api/deals/{deal['id']}/waiting", headers=H(MGR)))
    remark_items = [i for g in w["groups"] for i in g["items"] if "замечание юриста" in i["title"]]
    assert len(remark_items) == 2 and all(i["tab"] == "documents" for i in remark_items)
    # вернуть закрытое в работу
    d = _ok(client.post(f"{rb}/{rem['id']}/reopen", headers=H(LAW)))
    assert next(x for x in d["items"] if x["id"] == rem["id"])["status"] == "open"
