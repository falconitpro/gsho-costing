"""D-299: приёмник писем tasks@dobrov.pro → раздел «Задачи». Отдельный контейнер mx (профиль compose «mx»), SMTP :25.

Запуск: python -m app.mx. Порт — MX_PORT (25), имя — MX_HOST (inbox.dobrov.pro).
STARTTLS — если есть сертификат: MX_TLS_CERT/MX_TLS_KEY или сертификат Caddy для MX_HOST (том caddy_data, только чтение).
Проверки и создание задачи — services/task_mail.py. Принятое письмо сначала кладётся в очередь (MX_SPOOL), затем
превращается в задачу; если база недоступна — повтор каждые 2 минуты, через 5 суток письмо откладывается (.failed).
В журнал пишутся адрес отправителя и решение, но не содержимое писем.
"""
from __future__ import annotations

import asyncio
import glob
import logging
import os
import secrets
import ssl
import time
from typing import Optional

from aiosmtpd.controller import Controller
from aiosmtpd.smtp import SMTP, Envelope, Session

from .services import task_mail

log = logging.getLogger("mx")
HOST = os.environ.get("MX_HOST", "inbox.dobrov.pro")
SPOOL = os.environ.get("MX_SPOOL", "/app/data/mx-spool")
MAX = int(os.environ.get("MX_MAX_SIZE", str(30 * 1024 * 1024)))


def tls_context() -> Optional[ssl.SSLContext]:
    """Сертификат копирует entrypoint.sh (от root) в /app/data/mx-tls. Нет сертификата или не читается — приём без TLS."""
    cert, key = os.environ.get("MX_TLS_CERT", ""), os.environ.get("MX_TLS_KEY", "")
    if not (cert and key and os.path.isfile(cert) and os.path.isfile(key)):
        return None
    try:
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(cert, key)
        return ctx
    except (OSError, ssl.SSLError) as e:
        log.warning("TLS certificate not usable, receiving without TLS: %s", type(e).__name__)
        return None


class Handler:
    def __init__(self) -> None:
        self._allowed: set[str] = set()
        self._at = 0.0

    def allowed(self) -> set[str]:
        if time.time() - self._at > 300:
            from .db import SessionLocal
            try:
                with SessionLocal() as db:
                    self._allowed, self._at = task_mail.allowed_senders(db), time.time()
            except Exception as e:  # noqa: BLE001
                log.warning("senders refresh failed: %s", type(e).__name__)
        return self._allowed

    async def handle_RCPT(self, server: SMTP, session: Session, envelope: Envelope, address: str, rcpt_options: list) -> str:
        if address.lower() not in task_mail.rcpts():
            return "550 5.1.1 No such user here"
        if len(envelope.rcpt_tos) >= 5:
            return "452 4.5.3 Too many recipients"
        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server: SMTP, session: Session, envelope: Envelope) -> str:
        try:
            return await self._data(session, envelope)
        except Exception as e:  # noqa: BLE001 — любая непредвиденная ошибка: 451, отправитель повторит, письмо не возвращается
            log.error("data handler failed: %s", type(e).__name__)
            return "451 4.3.0 Temporary local problem, try again later"

    async def _data(self, session: Session, envelope: Envelope) -> str:
        raw: bytes = envelope.original_content or envelope.content or b""
        if len(raw) > MAX:
            return "552 5.3.4 Message too big"
        ip = (session.peer or ("", 0))[0]
        mail_from = envelope.mail_from or ""
        sender = task_mail.header_from(raw)
        if not task_mail.sender_allowed(sender, self.allowed()):
            log.info("reject sender ip=%s from=%s header=%s", ip, mail_from, sender)
            return "550 5.7.1 Sender not allowed"
        auth = await asyncio.to_thread(task_mail.check_auth, raw, ip, session.host_name or "", mail_from)
        ok, why = task_mail.verdict(auth, sender, mail_from)
        if not ok:
            if os.environ.get("MX_TRUST_LOCAL") == "1" and ip in ("127.0.0.1", "::1"):   # только для проверки на самом сервере
                why = "local"
            else:
                log.info("reject auth ip=%s from=%s header=%s %s", ip, mail_from, sender, why)
                return "550 5.7.1 Message failed SPF/DKIM checks"
        name = f"{int(time.time() * 1000)}-{secrets.token_hex(5)}"
        path = os.path.join(SPOOL, name + ".eml")
        try:
            os.makedirs(SPOOL, exist_ok=True)
            with open(path + ".tmp", "wb") as fh:
                fh.write(raw)
            with open(path + ".why", "w", encoding="utf-8") as fh:
                fh.write(why or "local")
            os.replace(path + ".tmp", path)
        except OSError as e:
            # временная ошибка (диск, права) — 451: отправитель повторит доставку позже, письмо не теряется и не возвращается
            log.error("spool write failed: %s", type(e).__name__)
            return "451 4.3.0 Temporary local problem, try again later"
        log.info("accepted %s ip=%s header=%s %s size=%d", name, ip, sender, why or "local", len(raw))
        asyncio.get_running_loop().run_in_executor(None, deliver, path)
        return f"250 2.0.0 Queued as {name}"


def deliver(path: str) -> bool:
    from .db import SessionLocal
    try:
        raw = open(path, "rb").read()
        why = open(path + ".why", encoding="utf-8").read() if os.path.exists(path + ".why") else ""
        with SessionLocal() as db:
            r = task_mail.ingest(db, raw, why)
        for p in (path, path + ".why"):
            if os.path.exists(p):
                os.remove(p)
        log.info("delivered %s %s", os.path.basename(path), {k: v for k, v in r.items() if k in ("status", "seq", "attachments", "reason")})
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("deliver failed, will retry %s: %s", os.path.basename(path), type(e).__name__)
        return False


def flush() -> None:
    if not os.path.isdir(SPOOL):
        return
    for f in sorted(glob.glob(os.path.join(SPOOL, "*.eml"))):
        if time.time() - os.path.getmtime(f) > 5 * 86400:
            os.replace(f, f + ".failed")
            log.warning("gave up %s", os.path.basename(f))
            continue
        deliver(f)


class MxSMTP(SMTP):
    """D-308: входящему MX авторизация не нужна — AUTH не объявляется в EHLO и не принимается (без LOGIN/PLAIN)."""

    async def push(self, status: str) -> None:
        if status.startswith("250-AUTH"):
            return
        await super().push(status)

    async def smtp_AUTH(self, arg: str) -> None:
        await super().push("502 5.5.1 AUTH not supported")


class MxController(Controller):
    def factory(self):
        return MxSMTP(self.handler, **self.SMTP_kwargs)


# D-308: механизмы входа убраны и из журнала запуска («Available AUTH mechanisms»)
SERVER_KWARGS = {"auth_require_tls": True, "auth_exclude_mechanism": ["LOGIN", "PLAIN"]}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s mx %(levelname)s %(message)s")
    ctx = tls_context()
    port = int(os.environ.get("MX_PORT", "25"))
    ctl = MxController(Handler(), hostname="0.0.0.0", port=port, server_hostname=HOST, ident="CRM tasks mail receiver",
                     tls_context=ctx, require_starttls=False, data_size_limit=MAX, decode_data=False, enable_SMTPUTF8=True,
                     server_kwargs=dict(SERVER_KWARGS))
    ctl.start()
    log.info("listening %s:%d %s", HOST, port, "with STARTTLS" if ctx else "without TLS")
    try:
        while True:
            flush()
            time.sleep(120)
    finally:
        ctl.stop()


if __name__ == "__main__":
    main()
