"""D-319: отправка опросника заводу письмом (Microsoft 365) и адаптер Microsoft Graph."""
import json
import os
import tempfile

import httpx

from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401


def test_questionnaire_send(client):  # noqa: F811
    from app.adapters.mail import ConsoleMail
    from app.db import SessionLocal
    from app.models import Factory, FactoryOffer, FeedEntry
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "рудник"}), 201)
    base = f"/api/deals/{deal['id']}/client-requests"
    types = _ok(client.get(base, headers=H(MGR)))["machine_types"][:2]
    r = _ok(client.post(f"{base}/manual", headers=H(CD)), 201)
    for t in types:
        _ok(client.post(f"{base}/{r['id']}/items", headers=H(CD), json={"client_text": t, "machine_type": t, "qty": 1,
                                                                        "requirements": [{"name": "Масса", "value": "до 30 т", "required": True}]}), 201)
    _ok(client.post(f"{base}/{r['id']}/submit", headers=H(CD)))
    fac = next(f for f in _ok(client.get("/api/refs/factories", headers=H(MGR))) if f["approval_status"] == "approved")
    url = f"/api/deals/{deal['id']}/questionnaire"
    with SessionLocal() as db:
        db.get(Factory, fac["id"]).contacts = [{"name": "Li", "email": "li@factory.cn", "roles": ["rfq"]}, {"name": "Wang", "email": "wang@factory.cn"}]
        db.commit()
    rc = _ok(client.get(f"{url}/recipients?factory_id={fac['id']}", headers=H(MGR)))
    assert rc["to"] == ["li@factory.cn"] and rc["mail_live"]
    n0 = len(ConsoleMail.sent)
    res = _ok(client.post(f"{url}/send", headers=H(MGR), json={"factory_id": fac["id"], "cc": ["boss@berg-haus.com"], "note": "Срочно"}))
    assert res["sent"] and res["files"] == 2 and res["to"] == ["li@factory.cn"]
    m = ConsoleMail.sent[n0]
    assert m.to == ["li@factory.cn"] and m.cc == ["boss@berg-haus.com"] and len(m.attachments) == 2 and "Срочно" in m.body_html
    with SessionLocal() as db:
        offers = db.query(FactoryOffer).filter(FactoryOffer.deal_id == deal["id"], FactoryOffer.factory_id == fac["id"]).all()
        assert len(offers) == 2 and all(o.request_sent_at and o.status == "requested" for o in offers)
        assert db.query(FeedEntry).filter(FeedEntry.deal_id == deal["id"], FeedEntry.kind == "mail_out").count() == 1
    w = _ok(client.get(f"/api/deals/{deal['id']}/waiting", headers=H(MGR)))
    assert "завод" in json.dumps(w, ensure_ascii=False)
    # повторная отправка не плодит ответы-кандидаты
    _ok(client.post(f"{url}/send", headers=H(MGR), json={"factory_id": fac["id"]}))
    with SessionLocal() as db:
        assert db.query(FactoryOffer).filter(FactoryOffer.deal_id == deal["id"], FactoryOffer.factory_id == fac["id"]).count() == 2
        db.get(Factory, fac["id"]).contacts = []
        db.commit()
    assert client.post(f"{url}/send", headers=H(MGR), json={"factory_id": fac["id"]}).status_code == 422   # нет адреса


class _S:
    graph_tenant_id = "t"
    graph_client_id = "c"
    graph_client_secret = "s"
    mail_from = "sales@berg-haus.com"
    mail_shared_mailbox = ""
    mail_send_as_domains = "berg-haus.com"


def test_graph_adapter():
    from app.adapters.mail import OutgoingMail, OutlookGraphMail
    calls = []

    def handler(req: httpx.Request):
        calls.append((req.method, str(req.url), req.content))
        u = str(req.url)
        if "oauth2" in u:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if u.endswith("/messages"):
            return httpx.Response(201, json={"id": "m1", "internetMessageId": "<m1@x>", "webLink": "https://outlook/m1"})
        if u.endswith("/createUploadSession"):
            return httpx.Response(201, json={"uploadUrl": "https://upload/x"})
        if u.startswith("https://upload"):
            return httpx.Response(200, json={})
        if u.endswith("/send"):
            return httpx.Response(202)
        return httpx.Response(201, json={})

    OutlookGraphMail._cache.clear()
    a = OutlookGraphMail(_S(), http=httpx.Client(transport=httpx.MockTransport(handler)))
    d = tempfile.mkdtemp()
    small, big = os.path.join(d, "a.xlsx"), os.path.join(d, "b.pdf")
    open(small, "wb").write(b"x" * 100)
    open(big, "wb").write(b"y" * (OutlookGraphMail.INLINE_LIMIT + 10))
    mid = a.send(OutgoingMail(to=["li@factory.cn"], cc=["c@x.ru"], subject="S", body_html="<p>b</p>", attachments=[small, big], sender="ivan@berg-haus.com"))
    assert mid == "<m1@x>"
    urls = [c[1] for c in calls]
    assert any("/users/ivan@berg-haus.com/messages" in u for u in urls)            # ящик сотрудника разрешённого домена
    assert any(u.endswith("/attachments") for u in urls) and any("createUploadSession" in u for u in urls)
    assert urls[-1].endswith("/messages/m1/send")
    body = json.loads(next(c[2] for c in calls if c[1].endswith("/messages")))
    assert body["toRecipients"][0]["emailAddress"]["address"] == "li@factory.cn" and "replyTo" not in body
    calls.clear()
    a.send(OutgoingMail(to=["x@y.cn"], subject="S", body_html="b", sender="ext@gmail.com"))
    assert any("/users/sales@berg-haus.com/messages" in c[1] for c in calls)           # чужой домен — общий ящик, ответ — сотруднику
    body = json.loads(next(c[2] for c in calls if c[1].endswith("/messages")))
    assert body["replyTo"][0]["emailAddress"]["address"] == "ext@gmail.com"
    assert sum(1 for c in calls if "oauth2" in c[1]) == 0                               # токен из кэша
    assert a.create_draft(OutgoingMail(to=["x@y.cn"], subject="S", body_html="b")) == "https://outlook/m1"
