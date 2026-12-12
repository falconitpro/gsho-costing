"""Почта: уведомления и КП (исходящие), чтение общего ящика (входящие)."""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

log = logging.getLogger("mail")


@dataclass
class OutgoingMail:
    to: list[str]
    subject: str
    body_html: str
    attachments: list[str] = field(default_factory=list)   # локальные пути
    sender: str = ""                                        # от имени менеджера (Graph: Mail.Send as user)
    cc: list[str] = field(default_factory=list)             # D-188: копия отдельно от «Кому»
    box: str = ""                                           # D-323: "" — системное (MAIL_FROM), sales — клиентам, supply — заводам и перевозчикам
    actor: str = ""                                         # D-324: id сотрудника, по чьему действию письмо уходит из sales@/supply@
    deal_id: str = ""                                       # D-325: сделка письма — ответ на него ляжет в её ленту
    ref: str = ""                                           # D-325: questionnaire:<завод> | kp | logistics:<запрос> | tech_params:<позиция>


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
        cert = bool(getattr(self.s, "graph_cert_key", ""))
        sec = "" if cert else (self.s.graph_client_secret or getattr(self.s, "oidc_client_secret", ""))
        if not (self.s.graph_tenant_id and cid and (cert or sec)):
            raise RuntimeError("Почта Microsoft 365 не настроена: задайте GRAPH_TENANT_ID, GRAPH_CLIENT_ID и сертификат (GRAPH_CERT_KEY, GRAPH_CERT_FILE) на сервере")
        key = f"{self.s.graph_tenant_id}:{cid}"
        tok = self._cache.get(key)
        if tok and tok[1] > time.time() + 60:
            return tok[0]
        url = f"https://login.microsoftonline.com/{self.s.graph_tenant_id}/oauth2/v2.0/token"
        data = {"grant_type": "client_credentials", "client_id": cid, "scope": "https://graph.microsoft.com/.default"}
        if cert:   # D-323: подписанное утверждение вместо секрета (client assertion, RFC 7523)
            data.update(client_assertion_type="urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                        client_assertion=client_assertion(self.s.graph_cert_key, self.s.graph_cert_file, cid, url))
        else:
            data["client_secret"] = sec
        r = self._client().post(url, data=data)
        if r.status_code >= 400:
            raise RuntimeError(f"Microsoft 365 не выдал доступ (код {r.status_code}): проверьте приложение и секрет")
        j = r.json()
        self._cache[key] = (j["access_token"], time.time() + int(j.get("expires_in") or 3600))
        return j["access_token"]

    def mailbox(self, sender: str, purpose: str = "") -> str:
        """Ящик, из которого уходит письмо: ящик сотрудника (домен в MAIL_SEND_AS_DOMAINS), иначе ящик назначения
        (sales — MAIL_SALES_FROM, supply — MAIL_SUPPLY_FROM), иначе системный MAIL_FROM."""
        doms = [d.strip().lower() for d in (self.s.mail_send_as_domains or "").split(",") if d.strip()]
        if sender and "@" in sender and sender.rsplit("@", 1)[1].lower() in doms:
            return sender
        by_purpose = {"sales": getattr(self.s, "mail_sales_from", ""), "supply": getattr(self.s, "mail_supply_from", "")}.get(purpose, "")
        box = by_purpose or self.s.mail_from or self.s.mail_shared_mailbox
        if not box or box.endswith("@example.com"):
            raise RuntimeError("Почта Microsoft 365 не настроена: задайте MAIL_FROM (ящик отправителя) на сервере")
        return box

    @staticmethod
    def _rcpt(addrs: list[str]) -> list[dict]:
        return [{"emailAddress": {"address": a}} for a in addrs if a]

    def _message(self, msg: OutgoingMail, box: str) -> dict:
        m: dict = {"subject": msg.subject, "body": {"contentType": "HTML", "content": msg.body_html},
                   "toRecipients": self._rcpt(msg.to), "ccRecipients": self._rcpt(msg.cc)}
        if 'src="cid:letterhead@berg-haus.com"' in msg.body_html:
            import base64
            from ..services.letterhead import logo
            m["attachments"] = [{"@odata.type": "#microsoft.graph.fileAttachment", "name": "berg-haus.png",
                                 "contentType": "image/png", "isInline": True, "contentId": "letterhead@berg-haus.com",
                                 "contentBytes": base64.b64encode(logo()).decode()}]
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
        box = self.mailbox(msg.sender, msg.box)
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
        self.last = {"box": box, "internet_message_id": d.get("internetMessageId") or "", "conversation_id": d.get("conversationId") or "",
                     "web_link": d.get("webLink") or ""}   # D-325: по ним распознаются ответы на письмо
        return d.get("internetMessageId") or d["id"]

    def create_draft(self, msg: OutgoingMail) -> str:
        _, d = self._draft(msg)
        return d.get("webLink") or d["id"]

    def fetch_inbox(self, mailbox: str, since_iso: str) -> list[IncomingMail]:   # pragma: no cover
        return []   # D-325: входящие — через delta()/message() (services/mail_inbound.py)

    # ---------------- D-325: входящие (Mail.ReadWrite на область CRM-Mailboxes)
    MSG_FIELDS = ("id,internetMessageId,conversationId,subject,from,toRecipients,ccRecipients,receivedDateTime,bodyPreview,body,"
                  "hasAttachments,webLink,internetMessageHeaders")

    def _get(self, url: str, what: str, headers: Optional[dict] = None):
        h = {"Authorization": f"Bearer {self._token()}", **(headers or {})}
        return self._check(self._client().get(url, headers=h), what)

    def delta(self, box: str, link: Optional[str], since_iso: str) -> tuple[list[dict], str]:
        """Новые письма «Входящих» с прошлого раза: (письма [{id, receivedDateTime}], новый deltaLink). Первый вызов — с since_iso."""
        url = link or (f"{self.BASE}/users/{box}/mailFolders/inbox/messages/delta?changeType=created"
                       f"&$select=id,receivedDateTime&$filter=receivedDateTime+ge+{since_iso}")
        items: list[dict] = []
        for _ in range(50):   # до 50 страниц за раз; остальное — на следующем тике
            j = self._get(url, "прочитать новые письма", {"Prefer": "odata.maxpagesize=50"}).json()
            items += [m for m in j.get("value", []) if "@removed" not in m]
            if j.get("@odata.deltaLink"):
                return items, j["@odata.deltaLink"]
            url = j.get("@odata.nextLink") or ""
            if not url:
                break
        return items, url or (link or "")

    def message(self, box: str, mid: str) -> dict:
        return self._get(f"{self.BASE}/users/{box}/messages/{mid}?$select={self.MSG_FIELDS}", "прочитать письмо",
                         {"Prefer": 'outlook.body-content-type="text"'}).json()

    def attachments(self, box: str, mid: str) -> list[dict]:
        j = self._get(f"{self.BASE}/users/{box}/messages/{mid}/attachments?$select=id,name,size,isInline,contentType", "прочитать вложения").json()
        return [a for a in j.get("value", []) if a.get("@odata.type", "#microsoft.graph.fileAttachment") == "#microsoft.graph.fileAttachment"]

    def attachment_bytes(self, box: str, mid: str, aid: str) -> bytes:
        return self._get(f"{self.BASE}/users/{box}/messages/{mid}/attachments/{aid}/$value", "скачать вложение").content

    def subscribe(self, box: str, notify_url: str, client_state: str, until_iso: str) -> dict:
        h = {"Authorization": f"Bearer {self._token()}"}
        body = {"changeType": "created", "notificationUrl": notify_url, "lifecycleNotificationUrl": notify_url,
                "resource": f"users/{box}/mailFolders('Inbox')/messages", "expirationDateTime": until_iso, "clientState": client_state}
        return self._check(self._client().post(f"{self.BASE}/subscriptions", headers=h, json=body), "подписаться на письма").json()

    def renew(self, sub_id: str, until_iso: str) -> dict:
        h = {"Authorization": f"Bearer {self._token()}"}
        return self._check(self._client().patch(f"{self.BASE}/subscriptions/{sub_id}", headers=h, json={"expirationDateTime": until_iso}),
                           "продлить подписку").json()

    def unsubscribe(self, sub_id: str) -> None:
        h = {"Authorization": f"Bearer {self._token()}"}
        r = self._client().delete(f"{self.BASE}/subscriptions/{sub_id}", headers=h)
        if r.status_code not in (204, 404):
            self._check(r, "отменить подписку")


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
        if 'src="cid:letterhead@berg-haus.com"' in msg.body_html:
            from ..services.letterhead import logo
            m.get_payload()[-1].add_related(logo(), maintype="image", subtype="png", cid="<letterhead@berg-haus.com>", disposition="inline")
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


# ------------------------------------------------------------------ D-323: сертификат приложения и запасной канал

def _b64url(b: bytes) -> str:
    import base64
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def load_cert(cert_path: str):
    from cryptography import x509
    with open(cert_path, "rb") as f:
        return x509.load_pem_x509_certificate(f.read())


def cert_info(s) -> dict | None:
    """Сертификат приложения Microsoft 365: срок и отпечаток (для проверки окружения и напоминаний). Не задан — None."""
    path = getattr(s, "graph_cert_file", "")
    if not path:
        return None
    import hashlib
    from cryptography.hazmat.primitives.serialization import Encoding
    try:
        c = load_cert(path)
    except Exception as e:   # noqa: BLE001
        return {"error": f"не удалось прочитать сертификат {path}: {type(e).__name__}"}
    der = c.public_bytes(Encoding.DER)
    return {"not_after": c.not_valid_after_utc, "thumbprint": hashlib.sha1(der).hexdigest().upper(), "subject": c.subject.rfc4514_string()}


def client_assertion(key_path: str, cert_path: str, client_id: str, audience: str) -> str:
    """Подписанное утверждение клиента для Entra ID (private_key_jwt): PS256, в заголовке x5t#S256 — SHA-256 отпечаток сертификата."""
    import hashlib
    import time
    import uuid
    import jwt
    from cryptography.hazmat.primitives.serialization import Encoding
    der = load_cert(cert_path).public_bytes(Encoding.DER)
    with open(key_path, "rb") as f:
        key = f.read()
    now = int(time.time())
    claims = {"aud": audience, "iss": client_id, "sub": client_id, "jti": str(uuid.uuid4()), "nbf": now - 60, "iat": now, "exp": now + 600}
    return jwt.encode(claims, key, algorithm="PS256", headers={"typ": "JWT", "x5t#S256": _b64url(hashlib.sha256(der).digest())})


class FailoverMail(MailAdapter):
    """Основной канал Microsoft 365; системные письма (без ящика назначения: ссылки «Задать пароль», уведомления)
    при отказе уходят через SMTP. Письма клиентам и заводам через SMTP не дублируются — ошибка видна сотруднику."""

    def __init__(self, primary: MailAdapter, backup: MailAdapter):
        self.primary, self.backup = primary, backup

    @property
    def last(self):
        return getattr(self.primary, "last", None)

    def send(self, msg: OutgoingMail) -> str:
        try:
            return self.primary.send(msg)
        except Exception as e:
            if msg.box:
                raise
            log.warning("Microsoft 365 не отправил системное письмо (%s) — отправка через SMTP", type(e).__name__)
            return self.backup.send(msg)

    def create_draft(self, msg: OutgoingMail) -> str:
        return self.primary.create_draft(msg)

    def fetch_inbox(self, mailbox: str, since_iso: str) -> list[IncomingMail]:
        return self.primary.fetch_inbox(mailbox, since_iso)


SHARED_BOXES = ("sales", "supply")


class MailNotAllowed(PermissionError):
    """D-324: у сотрудника нет разрешения отправлять письма из общего ящика sales@/supply@."""


class SharedBoxGuard(MailAdapter):
    """D-324: письма из общих ящиков sales@ и supply@ — только сотрудникам с разрешением администратора
    (флажок «Письма из sales@/supply@» в карточке). Без разрешения письмо не уходит ни через Microsoft 365, ни через SMTP.
    allowed(actor_id) -> bool; системные письма (без ящика) не проверяются."""

    def __init__(self, inner: MailAdapter, allowed, addr=None, record=None):
        self.inner, self.allowed, self.addr, self.record = inner, allowed, addr or (lambda box: f"{box}@"), record

    def _check(self, msg: OutgoingMail):
        if msg.box in SHARED_BOXES and not (msg.actor and self.allowed(msg.actor)):
            raise MailNotAllowed(f"отправка из {self.addr(msg.box)} пока разрешена только сотрудникам с разрешением администратора — "
                                 "выгрузите файл и отправьте из своей почты")

    def send(self, msg: OutgoingMail) -> str:
        self._check(msg)
        out = self.inner.send(msg)
        meta = getattr(self.inner, "last", None)
        if self.record and msg.box and meta and meta.get("internet_message_id"):
            try:   # D-325: исходящее из sales@/supply@ — для распознавания ответов; сбой записи не отменяет отправку
                self.record(msg, meta)
            except Exception as e:   # noqa: BLE001
                log.warning("не записано исходящее письмо: %s", type(e).__name__)
        return out

    def create_draft(self, msg: OutgoingMail) -> str:
        self._check(msg)
        return self.inner.create_draft(msg)

    def fetch_inbox(self, mailbox: str, since_iso: str) -> list[IncomingMail]:
        return self.inner.fetch_inbox(mailbox, since_iso)
