"""Почта: уведомления и КП (исходящие), чтение общего ящика (входящие)."""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

log = logging.getLogger("mail")


@dataclass
class OutgoingMail:
    to: list[str]
    subject: str
    body_html: str
    attachments: list[str] = field(default_factory=list)   # локальные пути
    sender: str = ""                                        # от имени менеджера (Graph: Mail.Send as user)
    cc: list[str] = field(default_factory=list)             # D-188: копия отдельно от «Кому»


@dataclass
class IncomingMail:
    external_id: str
    sender: str
    subject: str
    body: str
    received_at: str
    attachments: list[tuple[str, bytes]] = field(default_factory=list)


class MailAdapter(ABC):
    @abstractmethod
    def send(self, msg: OutgoingMail) -> str:
        """Отправляет письмо, возвращает внешний идентификатор."""

    @abstractmethod
    def create_draft(self, msg: OutgoingMail) -> str:
        """Создаёт черновик (менеджер отправляет из Outlook сам); возвращает ссылку на черновик."""

    @abstractmethod
    def fetch_inbox(self, mailbox: str, since_iso: str) -> list[IncomingMail]: ...


class ConsoleMail(MailAdapter):
    sent: list[OutgoingMail] = []

    def send(self, msg: OutgoingMail) -> str:
        log.info("MAIL → %s (копия %s): %s", msg.to, msg.cc, msg.subject)
        self.sent.append(msg)
        return f"console-{len(self.sent)}"

    def create_draft(self, msg: OutgoingMail) -> str:
        log.info("MAIL DRAFT → %s: %s", msg.to, msg.subject)
        return "console-draft"

    def fetch_inbox(self, mailbox: str, since_iso: str) -> list[IncomingMail]:
        return []


class OutlookGraphMail(MailAdapter):
    """Microsoft Graph (Microsoft 365), D-319: отправка и черновики. Токен приложения (client credentials), право Mail.Send.

    Отправитель: ящик сотрудника, если его домен в MAIL_SEND_AS_DOMAINS (письмо ложится в его «Отправленные»), иначе MAIL_FROM;
    ответ — на адрес сотрудника. Вложения до 3 МБ — в теле запроса, крупнее — через сессию загрузки (до 150 МБ).
    Входящие (fetch_inbox) — отдельным этапом по плану почты."""

    BASE = "https://graph.microsoft.com/v1.0"
    INLINE_LIMIT = 3 * 1024 * 1024
    _cache: dict[str, tuple[str, float]] = {}

    def __init__(self, s, http=None):
        self.s = s
        self._http = http   # для тестов: httpx.Client с MockTransport

    def _client(self):
        import httpx
        return self._http or httpx.Client(timeout=60)

    def _token(self) -> str:
        import time
        cid = self.s.graph_client_id or getattr(self.s, "oidc_client_id", "")
        sec = self.s.graph_client_secret or getattr(self.s, "oidc_client_secret", "")
        if not (self.s.graph_tenant_id and cid and sec):
            raise RuntimeError("Почта Microsoft 365 не настроена: задайте GRAPH_TENANT_ID, GRAPH_CLIENT_ID и GRAPH_CLIENT_SECRET на сервере")
        key = f"{self.s.graph_tenant_id}:{cid}"
        tok = self._cache.get(key)
        if tok and tok[1] > time.time() + 60:
            return tok[0]
        r = self._client().post(f"https://login.microsoftonline.com/{self.s.graph_tenant_id}/oauth2/v2.0/token", data={
            "grant_type": "client_credentials", "client_id": cid, "client_secret": sec, "scope": "https://graph.microsoft.com/.default"})
        if r.status_code >= 400:
            raise RuntimeError(f"Microsoft 365 не выдал доступ (код {r.status_code}): проверьте приложение и секрет")
        j = r.json()
        self._cache[key] = (j["access_token"], time.time() + int(j.get("expires_in") or 3600))
        return j["access_token"]

    def mailbox(self, sender: str) -> str:
        """Ящик, из которого уходит письмо."""
        doms = [d.strip().lower() for d in (self.s.mail_send_as_domains or "").split(",") if d.strip()]
        if sender and "@" in sender and sender.rsplit("@", 1)[1].lower() in doms:
            return sender
        box = self.s.mail_from or self.s.mail_shared_mailbox
        if not box or box.endswith("@example.com"):
            raise RuntimeError("Почта Microsoft 365 не настроена: задайте MAIL_FROM (ящик отправителя) на сервере")
        return box

    @staticmethod
    def _rcpt(addrs: list[str]) -> list[dict]:
        return [{"emailAddress": {"address": a}} for a in addrs if a]

    def _message(self, msg: OutgoingMail, box: str) -> dict:
        m: dict = {"subject": msg.subject, "body": {"contentType": "HTML", "content": msg.body_html},
                   "toRecipients": self._rcpt(msg.to), "ccRecipients": self._rcpt(msg.cc)}
        if msg.sender and msg.sender.lower() != box.lower():
            m["replyTo"] = self._rcpt([msg.sender])
        return m

    def _check(self, r, what: str):
        if r.status_code >= 400:
            try:
                err = r.json().get("error", {})
                detail = f"{err.get('code', '')}: {err.get('message', '')}"[:300]
            except Exception:
                detail = r.text[:300]
            raise RuntimeError(f"Microsoft 365: не удалось {what} (код {r.status_code}) — {detail}")
        return r

    def _draft(self, msg: OutgoingMail) -> tuple[str, dict]:
        import base64
        import mimetypes
        import os
        box = self.mailbox(msg.sender)
        h = {"Authorization": f"Bearer {self._token()}"}
        c = self._client()
        r = self._check(c.post(f"{self.BASE}/users/{box}/messages", headers=h, json=self._message(msg, box)), "создать письмо")
        d = r.json()
        for path in msg.attachments:
            name = os.path.basename(path)
            size = os.path.getsize(path)
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            if size <= self.INLINE_LIMIT:
                with open(path, "rb") as f:
                    body = {"@odata.type": "#microsoft.graph.fileAttachment", "name": name, "contentType": ctype,
                            "contentBytes": base64.b64encode(f.read()).decode()}
                self._check(c.post(f"{self.BASE}/users/{box}/messages/{d['id']}/attachments", headers=h, json=body), f"приложить «{name}»")
                continue
            r = self._check(c.post(f"{self.BASE}/users/{box}/messages/{d['id']}/attachments/createUploadSession", headers=h,
                                   json={"AttachmentItem": {"attachmentType": "file", "name": name, "size": size, "contentType": ctype}}),
                            f"приложить «{name}»")
            url = r.json()["uploadUrl"]
            chunk = 4 * 1024 * 1024 - (4 * 1024 * 1024) % (320 * 1024)
            with open(path, "rb") as f:
                pos = 0
                while pos < size:
                    part = f.read(chunk)
                    self._check(c.put(url, content=part, headers={"Content-Length": str(len(part)),
                                                                   "Content-Range": f"bytes {pos}-{pos + len(part) - 1}/{size}"}), f"загрузить «{name}»")
                    pos += len(part)
        return box, d

    def send(self, msg: OutgoingMail) -> str:
        box, d = self._draft(msg)
        h = {"Authorization": f"Bearer {self._token()}"}
        self._check(self._client().post(f"{self.BASE}/users/{box}/messages/{d['id']}/send", headers=h), "отправить письмо")
        return d.get("internetMessageId") or d["id"]

    def create_draft(self, msg: OutgoingMail) -> str:
        _, d = self._draft(msg)
        return d.get("webLink") or d["id"]

    def fetch_inbox(self, mailbox: str, since_iso: str) -> list[IncomingMail]:   # pragma: no cover
        # входящие — отдельным этапом (план почты): подписка Graph на ящик, разбор писем и привязка к сделкам
        return []


class YandexSmtpMail(MailAdapter):
    """SMTP (Яндекс 360 или любой почтовый сервер): исходящие письма с вложениями. Черновиков в SMTP нет."""

    def __init__(self, s):
        self.s = s

    def send(self, msg: OutgoingMail) -> str:
        import mimetypes
        import os
        import smtplib
        import ssl
        from email.message import EmailMessage
        from email.utils import make_msgid
        if not self.s.smtp_user or not self.s.smtp_password:
            raise RuntimeError("Почта не настроена: задайте SMTP_USER и SMTP_PASSWORD на сервере")
        m = EmailMessage()
        m["From"] = self.s.smtp_from or self.s.smtp_user
        m["To"] = ", ".join(a for a in msg.to if a)
        if msg.cc:
            m["Cc"] = ", ".join(a for a in msg.cc if a)
        m["Subject"] = msg.subject
        if msg.sender and msg.sender != m["From"]:
            m["Reply-To"] = msg.sender
        mid = make_msgid()
        m["Message-ID"] = mid
        m.set_content("Письмо в формате HTML.")
        m.add_alternative(msg.body_html, subtype="html")
        for path in msg.attachments:
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
            main, sub = ctype.split("/", 1)
            with open(path, "rb") as f:
                m.add_attachment(f.read(), maintype=main, subtype=sub, filename=os.path.basename(path))
        ctx = ssl.create_default_context()
        if self.s.smtp_port == 465:
            with smtplib.SMTP_SSL(self.s.smtp_host, self.s.smtp_port, context=ctx, timeout=30) as smtp:
                smtp.login(self.s.smtp_user, self.s.smtp_password)
                smtp.send_message(m)
        else:
            with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=30) as smtp:
                smtp.starttls(context=ctx)
                smtp.login(self.s.smtp_user, self.s.smtp_password)
                smtp.send_message(m)
        return mid

    def create_draft(self, msg: OutgoingMail) -> str:
        return ""   # в SMTP черновиков нет — письмо отправляется кнопкой «Отправить клиенту»

    def fetch_inbox(self, mailbox: str, since_iso: str) -> list[IncomingMail]:   # pragma: no cover
        return []
