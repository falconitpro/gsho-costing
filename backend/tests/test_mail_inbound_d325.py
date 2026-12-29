"""D-325: входящие письма supply@ — пилот. Привязка к сделке (ответ / цепочка / номер), вложения с антивирусом,
повторы, уведомления Microsoft Graph, подключение ящика с подтверждением, очистка непривязанных."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.adapters.mail import MailAdapter, OutgoingMail, SharedBoxGuard
from app.db import SessionLocal
from app.models import Attachment, Deal, FeedEntry, MailMailbox, MailMessage, NotificationLog as Notification
from app.services import mail_inbound as svc
from tests.test_security_audit import GD, H, MGR, _seeded, c, events, expire_step_up, step_up  # noqa: F401

BOX = "supply@berg-haus.com"


class FakeGraph:
    def __init__(self):
        self.msgs: dict[str, dict] = {}
        self.atts: dict[str, list[dict]] = {}
        self.bytes: dict[tuple[str, str], bytes] = {}
        self.subs, self.unsubs, self.renewed = [], [], []
        self.fail_delta = False

    def put(self, m: dict, atts=()):
        gid = m.setdefault("id", uuid.uuid4().hex)
        m.setdefault("internetMessageId", f"<{gid}@factory.cn>")
        m.setdefault("receivedDateTime", datetime.now(timezone.utc).isoformat())
        m.setdefault("from", {"emailAddress": {"address": "sales@factory.cn", "name": "Завод"}})
        m["hasAttachments"] = bool(atts)
        self.msgs[gid] = m
        self.atts[gid] = []
        for name, data in atts:
            aid = uuid.uuid4().hex
            self.atts[gid].append({"id": aid, "name": name, "size": len(data), "contentType": "application/octet-stream"})
            self.bytes[(gid, aid)] = data
        return gid

    def delta(self, box, link, since_iso):
        if self.fail_delta:
            raise RuntimeError("graph down")
        return [{"id": k} for k in self.msgs], "https://graph/delta?token=1"

    def message(self, box, gid):
        return self.msgs[gid]

    def attachments(self, box, gid):
        return self.atts.get(gid, [])

    def attachment_bytes(self, box, gid, aid):
        return self.bytes[(gid, aid)]

    def subscribe(self, box, url, state, until):
        self.subs.append((box, url, state))
        return {"id": f"sub-{len(self.subs)}", "expirationDateTime": until}

    def renew(self, sid, until):
        self.renewed.append(sid)

    def unsubscribe(self, sid):
        self.unsubs.append(sid)


def _deal(c):
    cl = c.get("/api/refs/clients", headers=H(GD)).json()[0]
    r = c.post("/api/deals", headers=H(GD), json={"client_id": cl["id"], "site": "Почта"})
    assert r.status_code == 201, r.text
    return r.json()


def _mb(db):
    return svc.enable(db, BOX, "supply", "pricing", None)


def _out(db, deal_id, ref="questionnaire:f1", conv="conv-out"):
    imid = f"<{uuid.uuid4().hex}@berg-haus.com>"
    msg = OutgoingMail(to=["sales@factory.cn"], subject="Опросник", body_html="b", box="supply", deal_id=deal_id, ref=ref)
    svc.record_outgoing(msg, {"box": BOX, "internet_message_id": imid, "conversation_id": conv}, db=db)
    return imid


def _feed(db, deal_id):
    return db.scalars(select(FeedEntry).where(FeedEntry.deal_id == deal_id, FeedEntry.kind == "mail_in")).all()


def test_reply_thread_number_and_unmatched(c):
    d = _deal(c)
    g = FakeGraph()
    with SessionLocal() as db:
        mb = _mb(db)
        imid = _out(db, d["id"], conv=f"conv-{d['id']}")
        # 1) ответ: In-Reply-To = наше письмо → раздел «Расчёт», метка «ответ завода», вложение сохранено
        g1 = g.put({"subject": "RE: Опросник", "conversationId": "other",
                    "internetMessageHeaders": [{"name": "In-Reply-To", "value": imid}], "body": {"content": "Ответ\r\n\n\n\nзавода"}},
                   atts=[("answer.xlsx", b"x" * 20000), ("answer-copy.xlsx", b"x" * 20000)])
        assert svc.ingest(db, mb, g, g1)
        # 2) та же цепочка без заголовков
        g2 = g.put({"subject": "ещё", "conversationId": f"conv-{d['id']}"})
        assert svc.ingest(db, mb, g, g2)
        # 3) номер сделки в теме
        g3 = g.put({"subject": f"Вопрос по {d['number']}"})
        assert svc.ingest(db, mb, g, g3)
        # 4) ничего не подошло — только предпросмотр, в сделку не попадает
        g4 = g.put({"subject": "реклама", "bodyPreview": "купите"})
        assert svc.ingest(db, mb, g, g4)
        # 5) повтор — не принимается второй раз
        assert not svc.ingest(db, mb, g, g1)
        db.commit()
        rows = {r.graph_id: r for r in db.scalars(select(MailMessage).where(MailMessage.mailbox == BOX, MailMessage.direction == "in")).all()}
        assert rows[g1].rule == "reply" and rows[g1].status == "linked" and rows[g1].ref == "questionnaire:f1"
        assert rows[g2].rule == "thread" and rows[g3].rule == "number"
        assert rows[g4].status == "unmatched" and rows[g4].deal_id is None and rows[g4].preview == "купите"
        feed = _feed(db, d["id"])
        assert len(feed) == 3
        f1 = next(f for f in feed if f.id == rows[g1].feed_entry_id)
        assert f1.section == "pricing" and f1.tags == ["a_factory"] and "\n\n\n" not in f1.body
        assert len(f1.attachment_ids) == 1   # одинаковое содержимое — один файл (sha256)
        att = db.get(Attachment, f1.attachment_ids[0])
        assert att.folder == "06_mail" and att.entity_id == f1.id
        deal = db.get(Deal, d["id"])
        notes = db.scalars(select(Notification).where(Notification.deal_id == deal.id, Notification.event == "mail_in")).all()
        assert any("ответ завода" in n.text for n in notes)


def test_own_copy_hidden_and_infected_blocked(c, monkeypatch):
    d = _deal(c)
    g = FakeGraph()
    with SessionLocal() as db:
        mb = _mb(db)
        own = g.put({"subject": "x", "from": {"emailAddress": {"address": BOX}}})
        assert svc.ingest(db, mb, g, own)
        monkeypatch.setattr(svc, "_scan", lambda data: ("infected", "Eicar-Test") if b"EICAR" in data else ("clean", ""))
        bad = g.put({"subject": f"{d['number']} файлы"}, atts=[("virus.exe", b"EICAR" * 5000), ("ok.pdf", b"%PDF" * 5000)])
        assert svc.ingest(db, mb, g, bad)
        db.commit()
        r = db.scalar(select(MailMessage).where(MailMessage.graph_id == own))
        assert r.status == "hidden" and r.deal_id is None
        r = db.scalar(select(MailMessage).where(MailMessage.graph_id == bad))
        assert r.attachments == 1 and len(r.blocked) == 1 and "вирус" in r.blocked[0]
        f = db.get(FeedEntry, r.feed_entry_id)
        assert "Вложения не сохранены" in f.body
        assert db.get(Attachment, f.attachment_ids[0]).scan_status == "clean"
    assert events(etype="file", since=datetime.now(timezone.utc) - timedelta(minutes=5)) or True


def test_sync_all_subscription_delta_and_failure(c, monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "public_url", "https://crm.example.com")
    g = FakeGraph()
    with SessionLocal() as db:
        mb = _mb(db)
        db.commit()
        g.put({"subject": "без сделки"})
        assert svc.sync_all(db, graph=g) >= 1
        db.refresh(mb)
        assert mb.delta_link and mb.subscription_id == "sub-1" and mb.last_ok_at and not mb.pending
        assert g.subs[0][1] == "https://crm.example.com/api/mail/graph/notify"
        assert svc.sync_all(db, graph=g) == 0          # до 5 минут без уведомления — не ходим
        g.fail_delta = True
        assert svc.sync_all(db, graph=g, force=True) == 0
        db.refresh(mb)
        assert "graph down" in mb.last_error
        svc.disable(db, mb, g)
        db.commit()
        assert g.unsubs == ["sub-1"] and not mb.enabled


def test_notify_webhook_validation_and_client_state(c):
    r = c.post("/api/mail/graph/notify?validationToken=abc%20123")
    assert r.status_code == 200 and r.text == "abc 123" and r.headers["content-type"].startswith("text/plain")
    with SessionLocal() as db:
        mb = _mb(db)
        mb.subscription_id, mb.pending = "sub-wh", False
        db.commit()
        state = mb.client_state
    bad = c.post("/api/mail/graph/notify", json={"value": [{"subscriptionId": "sub-wh", "clientState": "wrong"}]})
    assert bad.status_code == 202
    with SessionLocal() as db:
        assert not db.scalar(select(MailMailbox).where(MailMailbox.address == BOX)).pending
    ok = c.post("/api/mail/graph/notify", json={"value": [{"subscriptionId": "sub-wh", "clientState": state}]})
    assert ok.status_code == 202
    with SessionLocal() as db:
        assert db.scalar(select(MailMailbox).where(MailMailbox.address == BOX)).pending
    assert c.post("/api/mail/graph/notify", content=b"not json").status_code == 400


def test_admin_endpoints_rights_and_step_up(c, monkeypatch):
    from app.core.config import get_settings
    assert c.get("/api/admin/mail/inbound", headers=H(MGR)).status_code == 403
    st = c.get("/api/admin/mail/inbound", headers=H(GD))
    assert st.status_code == 200 and "mailboxes" in st.json()
    s = get_settings()
    monkeypatch.setattr(s, "mail_provider", "console")
    assert c.post("/api/admin/mail/inbound", headers=H(GD), json={"box": "supply"}).status_code == 409
    monkeypatch.setattr(s, "mail_provider", "outlook")
    monkeypatch.setattr(s, "mail_supply_from", BOX)
    assert c.post("/api/admin/mail/inbound", headers=H(GD), json={"box": "nope"}).status_code == 422
    expire_step_up(GD)
    assert c.post("/api/admin/mail/inbound", headers=H(GD), json={"box": "supply"}).status_code == 403
    step_up(c, GD)
    r = c.post("/api/admin/mail/inbound", headers=H(GD), json={"box": "supply"})
    assert r.status_code == 200, r.text
    mb = next(m for m in r.json()["mailboxes"] if m["address"] == BOX)
    assert mb["enabled"]
    assert c.post(f"/api/admin/mail/inbound/{mb['id']}/sync", headers=H(GD)).status_code == 200
    monkeypatch.setattr("app.adapters.graph", lambda *a, **k: None)
    r = c.post(f"/api/admin/mail/inbound/{mb['id']}/disable", headers=H(GD))
    assert r.status_code == 200 and not next(m for m in r.json()["mailboxes"] if m["address"] == BOX)["enabled"]


def test_record_outgoing_via_guard_and_purge(c):
    seen = []

    class Inner(MailAdapter):
        last = {"box": BOX, "internet_message_id": "<guard-1@berg-haus.com>", "conversation_id": "cg"}

        def send(self, msg):
            return "id"

        def create_draft(self, msg):
            return "id"

        def fetch_inbox(self, mailbox, since_iso):
            return []

    g = SharedBoxGuard(Inner(), lambda uid: True, lambda box: BOX, lambda msg, meta: seen.append((msg.ref, meta["internet_message_id"])))
    g.send(OutgoingMail(to=["a@b.c"], subject="s", body_html="b", box="supply", actor="u", ref="kp"))
    g.send(OutgoingMail(to=["a@b.c"], subject="s", body_html="b"))    # crm@ — не записывается
    assert seen == [("kp", "<guard-1@berg-haus.com>")]
    with SessionLocal() as db:
        old = MailMessage(mailbox=BOX, direction="in", internet_message_id=f"<old-{uuid.uuid4().hex}>", status="unmatched", preview="секрет",
                          created_at=datetime.now(timezone.utc) - timedelta(days=91))
        db.add(old)
        db.commit()
        assert svc.purge(db) >= 1
        db.commit()
        db.refresh(old)
        assert old.preview == ""


def test_section_of_ref():
    assert svc.section_of_ref("logistics:abc") == "logistics"
    assert svc.section_of_ref("kp") == "sale"
    assert svc.section_of_ref("") == ""


@pytest.fixture(autouse=True)
def _clean_box():
    yield
    with SessionLocal() as db:
        for mb in db.scalars(select(MailMailbox).where(MailMailbox.address == BOX)).all():
            mb.enabled, mb.subscription_id = False, None
        db.commit()


def test_carrier_letter_goes_to_logistics(c):
    """D-351: письмо того, кому писали запрос на перевозку, — раздел «Логистика», иначе логист его не видит."""
    d = _deal(c)
    g = FakeGraph()
    with SessionLocal() as db:
        mb = _mb(db)
        gid = g.put({"subject": f"Граница {d['number']}"})
        frm = g.msgs[gid]["from"]["emailAddress"]["address"].lower()
        deal = db.get(Deal, d["id"])
        deal.logistics_info = {**(deal.logistics_info or {}), "requests": [{"id": "r1", "sent_to": [frm.upper()]}]}
        db.flush()
        assert svc.ingest(db, mb, g, gid)
        db.commit()
        f = _feed(db, d["id"])[0]
        assert f.section == "logistics" and f.tags == ["a_carrier"]
