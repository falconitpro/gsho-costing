"""D-324: письма из общих ящиков sales@ и supply@ — только сотрудникам с разрешением администратора."""
import pytest

from app import adapters
from app.adapters.mail import MailAdapter, MailNotAllowed, OutgoingMail, SharedBoxGuard
from tests.test_security_audit import GD, H, _seeded, alerts_for, c, events, expire_step_up, make_user, step_up  # noqa: F401


class _Inner(MailAdapter):
    def __init__(self):
        self.sent = []

    def send(self, msg):
        self.sent.append(msg)
        return "id"

    def create_draft(self, msg):
        return self.send(msg)

    def fetch_inbox(self, mailbox, since_iso):
        return []


def _msg(box, actor=""):
    return OutgoingMail(to=["f@factory.cn"], subject="s", body_html="b", box=box, actor=actor)


def test_guard_blocks_shared_boxes_without_permission():
    inner = _Inner()
    g = SharedBoxGuard(inner, lambda uid: uid == "ok", lambda box: f"{box}@berg-haus.com")
    for box in ("sales", "supply"):
        with pytest.raises(MailNotAllowed, match=f"{box}@berg-haus.com"):
            g.send(_msg(box, "nobody"))
        with pytest.raises(MailNotAllowed):
            g.send(_msg(box))                 # без сотрудника — тоже нельзя
        with pytest.raises(MailNotAllowed):
            g.create_draft(_msg(box, "nobody"))
        assert g.send(_msg(box, "ok")) == "id"
    assert g.send(_msg("")) == "id"           # системные письма из crm@ — без проверки
    assert len(inner.sent) == 3


class _S:
    mail_provider = "outlook"
    smtp_user = smtp_password = ""
    mail_sales_from = "sales@berg-haus.com"
    mail_supply_from = "supply@berg-haus.com"


def test_outlook_mail_is_guarded():
    m = adapters.mail(_S())
    assert isinstance(m, SharedBoxGuard)
    with pytest.raises(MailNotAllowed, match="supply@berg-haus.com"):
        m.send(_msg("supply", "no-such-user"))


def test_admin_grants_with_step_up_and_alert(c):  # noqa: F811
    from app.db import SessionLocal
    from app.models import User
    uid, _ = make_user(("manager",))
    assert adapters.shared_box_allowed(uid) is False      # по умолчанию разрешения нет
    expire_step_up(GD)
    r = c.patch(f"/api/admin/users/{uid}", headers=H(GD), json={"shared_mail_send": True})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "step_up_required"
    assert adapters.shared_box_allowed(uid) is False
    step_up(c, GD)
    r = c.patch(f"/api/admin/users/{uid}", headers=H(GD), json={"shared_mail_send": True})
    assert r.status_code == 200 and r.json()["shared_mail_send"] is True
    assert adapters.shared_box_allowed(uid) is True
    assert [e.action for e in events(subject=uid, etype="access")] == ["shared_mail_granted"]
    assert alerts_for(uid, "access_change")
    expire_step_up(GD)
    r = c.patch(f"/api/admin/users/{uid}", headers=H(GD), json={"shared_mail_send": False})   # снять — без подтверждения
    assert r.status_code == 200 and adapters.shared_box_allowed(uid) is False
    with SessionLocal() as db:                            # отключённый сотрудник не пишет, даже с флажком
        u = db.get(User, uid)
        u.shared_mail_send, u.is_active = True, False
        db.commit()
    assert adapters.shared_box_allowed(uid) is False
