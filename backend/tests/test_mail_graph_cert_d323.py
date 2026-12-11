"""D-323: почта Microsoft 365 — вход по сертификату, ящики по назначению, запасной SMTP, срок сертификата."""
import datetime as dt
import os
import tempfile
from urllib.parse import parse_qs

import httpx
import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from tests.test_api_flow import client  # noqa: F401


def _cert(days: int = 365):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CRM Berg-Haus Mail")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=days)).sign(key, hashes.SHA256()))
    d = tempfile.mkdtemp()
    kp, cp = os.path.join(d, "k.pem"), os.path.join(d, "c.pem")
    open(kp, "wb").write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    open(cp, "wb").write(cert.public_bytes(serialization.Encoding.PEM))
    return kp, cp, key


class _S:
    graph_tenant_id = "fcfdc861-d877-4ac3-9b31-220394cd8264"
    graph_client_id = "5575acf7-2968-4662-bcc0-c8ab3fcbcf20"
    graph_client_secret = "должен-не-использоваться"
    oidc_client_id = ""
    oidc_client_secret = ""
    mail_from = "crm@berg-haus.com"
    mail_sales_from = "sales@berg-haus.com"
    mail_supply_from = "supply@berg-haus.com"
    mail_shared_mailbox = ""
    mail_send_as_domains = ""
    mail_provider = "outlook"
    env = "test"

    def __init__(self, key="", cert=""):
        self.graph_cert_key, self.graph_cert_file = key, cert


def _graph(calls):
    def handler(req: httpx.Request):
        calls.append((req.method, str(req.url), req.content))
        u = str(req.url)
        if "oauth2" in u:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if u.endswith("/messages"):
            return httpx.Response(201, json={"id": "m1", "internetMessageId": "<m1@x>", "webLink": "https://outlook/m1"})
        return httpx.Response(202)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_certificate_login_and_boxes():
    from app.adapters.mail import OutgoingMail, OutlookGraphMail, cert_info
    kp, cp, key = _cert()
    s = _S(kp, cp)
    calls: list = []
    OutlookGraphMail._cache.clear()
    a = OutlookGraphMail(s, http=_graph(calls))
    # системное письмо — из crm@, сотрудник berg-haus.com без MAIL_SEND_AS_DOMAINS — тоже из общего ящика, ответ — ему
    a.send(OutgoingMail(to=["x@client.ru"], subject="Сброс пароля", body_html="b"))
    tok = parse_qs(calls[0][2].decode())
    assert "client_secret" not in tok                                                     # секрет при сертификате не уходит
    assert tok["client_assertion_type"] == ["urn:ietf:params:oauth:client-assertion-type:jwt-bearer"]
    aud = f"https://login.microsoftonline.com/{s.graph_tenant_id}/oauth2/v2.0/token"
    assert calls[0][1] == aud
    assertion = tok["client_assertion"][0]
    hdr = jwt.get_unverified_header(assertion)
    assert hdr["alg"] == "PS256" and hdr["typ"] == "JWT" and "x5t#S256" in hdr
    claims = jwt.decode(assertion, key.public_key(), algorithms=["PS256"], audience=aud)   # подпись ключом сертификата
    assert claims["iss"] == claims["sub"] == s.graph_client_id and claims["exp"] - claims["iat"] <= 600 and claims["jti"]
    assert any("/users/crm@berg-haus.com/messages" in c[1] for c in calls)
    calls.clear()
    a.send(OutgoingMail(to=["buyer@client.ru"], subject="КП", body_html="b", sender="ivan@berg-haus.com", box="sales"))
    assert any("/users/sales@berg-haus.com/messages" in c[1] for c in calls)
    calls.clear()
    a.send(OutgoingMail(to=["li@factory.cn"], subject="Опросник", body_html="b", sender="ivan@berg-haus.com", box="supply"))
    assert any("/users/supply@berg-haus.com/messages" in c[1] for c in calls)
    assert a.mailbox("", "unknown") == "crm@berg-haus.com"
    info = cert_info(s)
    assert len(info["thumbprint"]) == 40 and info["not_after"] > dt.datetime.now(dt.timezone.utc)
    assert cert_info(_S()) is None
    assert "error" in cert_info(_S(kp, "/нет/такого/файла.pem"))


def test_secret_still_works_without_certificate():
    from app.adapters.mail import OutgoingMail, OutlookGraphMail
    calls: list = []
    OutlookGraphMail._cache.clear()
    OutlookGraphMail(_S(), http=_graph(calls)).send(OutgoingMail(to=["x@y.ru"], subject="S", body_html="b"))
    assert parse_qs(calls[0][2].decode())["client_secret"] == ["должен-не-использоваться"]


def test_failover_only_for_system_mail():
    from app.adapters.mail import FailoverMail, MailAdapter, OutgoingMail

    class Bad(MailAdapter):
        def send(self, msg): raise RuntimeError("Microsoft 365 недоступен")
        def create_draft(self, msg): raise RuntimeError("x")
        def fetch_inbox(self, mailbox, since_iso): return []

    class Smtp(MailAdapter):
        sent: list = []
        def send(self, msg): self.sent.append(msg); return "smtp-1"
        def create_draft(self, msg): return ""
        def fetch_inbox(self, mailbox, since_iso): return []

    f = FailoverMail(Bad(), Smtp())
    assert f.send(OutgoingMail(to=["u@x.ru"], subject="Смена пароля", body_html="b")) == "smtp-1"
    try:
        f.send(OutgoingMail(to=["c@client.ru"], subject="КП", body_html="b", box="sales"))
        raise AssertionError("письмо клиенту не должно молча уходить через SMTP")
    except RuntimeError as e:
        assert "Microsoft 365" in str(e)
    assert len(Smtp.sent) == 1


def test_adapter_choice(monkeypatch):
    import dataclasses
    from app import adapters
    from app.adapters.mail import FailoverMail, OutlookGraphMail
    from app.core.config import get_settings
    s = dataclasses.replace(get_settings(), mail_provider="outlook", smtp_user="", smtp_password="")
    assert isinstance(adapters.mail(s).inner, OutlookGraphMail)   # D-324: под охраной общих ящиков
    s = dataclasses.replace(s, smtp_user="u@icloud.com", smtp_password="p")
    assert isinstance(adapters.mail(s).inner, FailoverMail)


def test_config_problems_accept_certificate():
    import dataclasses
    from app.core.config import get_settings
    from app.core.environment import config_problems
    base = dataclasses.replace(get_settings(), mail_provider="outlook", graph_tenant_id="t", graph_client_id="c", graph_client_secret="",
                               oidc_client_secret="", mail_from="crm@berg-haus.com", env="production")
    msg = lambda s: " ".join(p for p in config_problems(s) if "MAIL_PROVIDER=outlook" in p)   # noqa: E731
    assert "GRAPH_CERT_KEY или GRAPH_CLIENT_SECRET" in msg(base)
    assert "GRAPH_CERT_FILE" in msg(dataclasses.replace(base, graph_cert_key="/app/secrets/k"))
    assert msg(dataclasses.replace(base, graph_cert_key="/app/secrets/k", graph_cert_file="/app/secrets/c")) == ""


def test_cert_expiry_notice(client):  # noqa: F811
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import AppMarker, NotificationLog, User
    from app.services import mail_cert
    assert mail_cert.stage(40) is None and mail_cert.stage(30) == "d30" and mail_cert.stage(7) == "d7"
    assert mail_cert.stage(0) == "d1" and mail_cert.stage(-1) == "expired"
    kp, cp, _ = _cert(days=20)
    s = _S(kp, cp)
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == "gd-cert@example.com")) is None:
            db.add(User(external_id="gd-cert", email="gd-cert@example.com", display_name="ЗГД", roles=["gd"], notify_channels=["app"], is_active=True))
        m = db.get(AppMarker, mail_cert.KEY)
        if m is not None:
            db.delete(m)
        db.commit()
        n = mail_cert.check(db, s)
        db.commit()
        assert n >= 1
        gd = db.scalar(select(User).where(User.email == "gd-cert@example.com"))
        rows = db.scalars(select(NotificationLog).where(NotificationLog.user_id == gd.id, NotificationLog.event == "mail_cert",
                                                        NotificationLog.channel == "app")).all()
        assert len(rows) == 1 and "истекает" in rows[0].text and "--renew" in rows[0].text
        for r in rows:   # прочитал — повторно та же ступень не приходит
            r.read_at, r.status = dt.datetime.now(dt.timezone.utc), "read"
        db.commit()
        assert mail_cert.check(db, s) == 0
        later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=15)   # следующая ступень — за 7 дней
        assert mail_cert.check(db, s, now=later) >= 1
        db.commit()
        s.mail_provider = "smtp"
        assert mail_cert.check(db, s, now=later + dt.timedelta(days=10)) == 0   # почта не через Microsoft 365 — молчим
