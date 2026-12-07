"""D-299: задачи из писем на tasks@dobrov.pro — проверки отправителя и подлинности, письмо → задача, повтор, SMTP-приёмник."""
from __future__ import annotations

import os
import smtplib
import socket
import tempfile
import time
from email.message import EmailMessage

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.services import task_mail as tm  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

MGR = "manager@example.com"


def _mail(sender: str, subject: str, mid: str, attach: bytes | None = None) -> bytes:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = f"Менеджер <{sender}>", "tasks@dobrov.pro", subject, mid
    m.set_content("Подготовить расчёт для клиента.\nСрок — пятница.")
    if attach:
        m.add_attachment(attach, maintype="application", subtype="pdf", filename="счёт.pdf")
    return m.as_bytes()


def test_verdict_rules():
    A = tm.Auth
    assert tm.verdict(A(dkim_pass=("berg-haus.com",)), "a@berg-haus.com", "x@y.ru") == (True, "dkim")
    assert tm.verdict(A(spf="pass", spf_domain="mail.berg-haus.com"), "a@berg-haus.com", "b@mail.berg-haus.com")[1] == "spf"
    assert tm.verdict(A(spf="pass", spf_domain="icloud.com"), "a@berg-haus.com", "tasks@icloud.com")[0]
    assert tm.verdict(A(spf="pass", spf_domain="dobrov.pro"), "a@berg-haus.com", "tasks@dobrov.pro")[1].startswith("own-forward")
    assert not tm.verdict(A(spf="pass", spf_domain="evil.ru"), "a@berg-haus.com", "x@evil.ru")[0]
    assert not tm.verdict(A(spf="fail", spf_domain="berg-haus.com", dkim_pass=("evil.ru",)), "a@berg-haus.com", "a@berg-haus.com")[0]
    assert tm.sender_allowed("A@Berg-Haus.com", {"a@berg-haus.com"}) and not tm.sender_allowed("tasks@dobrov.pro", {"tasks@dobrov.pro"})
    assert tm.sender_allowed("x@partner.ru", {"@partner.ru"}) and not tm.sender_allowed("x@other.ru", {"@partner.ru"})


def test_ingest_creates_task_once_and_rejects_strangers():
    seed()
    mid = f"<t-{time.time()}@berg-haus.com>"
    with SessionLocal() as db:
        r = tm.ingest(db, _mail(MGR, "Fwd: Расчёт для клиента", mid, attach=b"%PDF-1.4 test"), "dkim")
        assert r["status"] == "created" and r["attachments"] == 1
        assert tm.ingest(db, _mail(MGR, "Fwd: Расчёт для клиента", mid), "dkim")["status"] == "duplicate"
        assert tm.ingest(db, _mail("stranger@evil.ru", "Спам", f"<s-{time.time()}@x>"), "dkim")["status"] == "rejected"
        assert MGR in tm.allowed_senders(db)
    with TestClient(app) as c:
        items = c.get("/api/work-tasks", headers={"X-Dev-User": MGR}).json()["items"]
        t = next(x for x in items if x["id"] == r["task_id"])
        assert t["title"] == "Расчёт для клиента" and t["kind"] == "own" and "Подготовить расчёт" in t["details"] and t["files"] == 1
        d = c.get(f"/api/work-tasks/{t['id']}", headers={"X-Dev-User": MGR}).json()
        assert any("tasks@dobrov.pro" in x["body"] for x in d["comment_list"])
        assert c.get(f"/api/work-tasks/{t['id']}", headers={"X-Dev-User": "evgeniy@dobrov.pro"}).status_code == 404   # своя задача менеджера


def test_smtp_receiver_end_to_end(monkeypatch, tmp_path):
    """Настоящий SMTP: чужой получатель — 550, чужой отправитель — 550, свой (127.0.0.1, MX_TRUST_LOCAL) — задача."""
    seed()
    from aiosmtpd.controller import Controller

    from app import mx
    monkeypatch.setenv("MX_TRUST_LOCAL", "1")
    monkeypatch.setattr(mx, "SPOOL", str(tmp_path))
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    ctl = Controller(mx.Handler(), hostname="127.0.0.1", port=port, decode_data=False)
    ctl.start()
    try:
        with smtplib.SMTP("127.0.0.1", port, timeout=10) as c:
            with pytest.raises(smtplib.SMTPRecipientsRefused):
                c.sendmail("x@y.ru", ["other@dobrov.pro"], b"Subject: x\r\n\r\nx")
        with smtplib.SMTP("127.0.0.1", port, timeout=10) as c:
            with pytest.raises(smtplib.SMTPDataError) as e:
                c.sendmail("x@evil.ru", ["tasks@dobrov.pro"], _mail("x@evil.ru", "Спам", "<spam@x>"))
            assert e.value.smtp_code == 550
        mid = f"<smtp-{time.time()}@berg-haus.com>"
        with smtplib.SMTP("127.0.0.1", port, timeout=10) as c:
            c.sendmail(MGR, ["tasks@inbox.dobrov.pro"], _mail(MGR, "Задача по SMTP", mid))
        for _ in range(50):
            with SessionLocal() as db:
                from sqlalchemy import select

                from app.models import WorkTaskInbound
                row = db.scalars(select(WorkTaskInbound).where(WorkTaskInbound.message_id == mid)).first()
            if row and row.task_id:
                break
            time.sleep(0.2)
        assert row is not None and row.status == "created" and row.task_id and row.reason == "local"
        assert not list(tmp_path.glob("*.eml"))      # очередь очищена после создания задачи
    finally:
        ctl.stop()


def test_smtp_temporary_failure_is_451(monkeypatch, tmp_path):
    """Очередь недоступна (права, диск) — 451: iCloud повторит доставку, письмо не возвращается отправителю."""
    seed()
    from aiosmtpd.controller import Controller

    from app import mx
    monkeypatch.setenv("MX_TRUST_LOCAL", "1")
    monkeypatch.setattr(mx, "SPOOL", str(tmp_path / "spool"))

    def denied(*a, **k):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(mx.os, "makedirs", denied)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    ctl = Controller(mx.Handler(), hostname="127.0.0.1", port=port, decode_data=False)
    ctl.start()
    try:
        with smtplib.SMTP("127.0.0.1", port, timeout=10) as c:
            with pytest.raises(smtplib.SMTPDataError) as e:
                c.sendmail(MGR, ["tasks@dobrov.pro"], _mail(MGR, "Временная ошибка", f"<tmp-{time.time()}@berg-haus.com>"))
            assert e.value.smtp_code == 451
    finally:
        ctl.stop()


def test_tls_context_missing_or_unreadable_is_none(monkeypatch, tmp_path):
    from app import mx
    monkeypatch.setenv("MX_TLS_CERT", str(tmp_path / "nope.pem"))
    monkeypatch.setenv("MX_TLS_KEY", str(tmp_path / "nope.key"))
    assert mx.tls_context() is None
    (tmp_path / "bad.pem").write_text("x")
    (tmp_path / "bad.key").write_text("x")
    monkeypatch.setenv("MX_TLS_CERT", str(tmp_path / "bad.pem"))
    monkeypatch.setenv("MX_TLS_KEY", str(tmp_path / "bad.key"))
    assert mx.tls_context() is None
