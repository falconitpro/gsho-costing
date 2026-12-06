"""D-299: задачи из писем на tasks@dobrov.pro (этап 3 переноса задачника, согласовано владельцем 06.12.2026).

Цепочка (как в задачнике): ящик iCloud tasks@dobrov.pro пересылает письма на tasks@inbox.dobrov.pro → MX inbox.dobrov.pro →
приёмник CRM (app/mx.py, контейнер mx) → проверки → задача в разделе «Задачи».

Проверки до приёма письма (иначе отказ 550, письмо не сохраняется):
  • получатель — только tasks@dobrov.pro или tasks@inbox.dobrov.pro;
  • отправитель (From) — активный пользователь CRM (или адрес/домен из MX_ALLOWED);
  • подлинность — DKIM домена отправителя, SPF домена отправителя, либо пересылка доверенного сервиса (iCloud, Outlook)
    или своего ящика tasks@dobrov.pro (правила — как в приёмнике задачника mx/server.mjs).
Письмо → задача: автор — отправитель, своя задача (без исполнителей), тема — название, текст — подробности, вложения — файлы.
Повтор (тот же Message-ID) второй задачи не создаёт. Содержимое писем в журнал не пишется.
"""
from __future__ import annotations

import email
import email.policy
import hashlib
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

RCPTS = {"tasks@dobrov.pro", "tasks@inbox.dobrov.pro"}
RELAYS = ("icloud.com", "me.com", "mac.com", "outlook.com", "protection.outlook.com")
RELAY_SENDERS = {"tasks@dobrov.pro"}
LOOP = ("tasks@dobrov.pro", "@inbox.dobrov.pro")
MAX_ATTACH = 20
MAX_BYTES = 30 * 1024 * 1024


def rcpts() -> set[str]:
    extra = {x.strip().lower() for x in os.environ.get("MX_RCPTS", "").split(",") if x.strip()}
    return RCPTS | extra


def dom(addr: str) -> str:
    return (addr or "").lower().rsplit("@", 1)[-1]


def same_org(d: str, f: str) -> bool:
    return bool(d and f) and (d == f or d.endswith("." + f) or f.endswith("." + d))


def is_relay(d: str) -> bool:
    return any(d == r or d.endswith("." + r) for r in RELAYS)


def header_from(raw: bytes) -> str:
    msg = email.message_from_bytes(raw[:65536], policy=email.policy.default)
    v = str(msg.get("From") or "")
    m = re.search(r"<([^>]+)>", v) or re.search(r"([^\s\"<>]+@[^\s\"<>]+)", v)
    return m.group(1).strip().lower() if m else ""


@dataclass
class Auth:
    spf: str = "none"          # pass | fail | softfail | neutral | none | temperror | permerror
    spf_domain: str = ""
    dkim_pass: tuple[str, ...] = ()


def verdict(a: Auth, sender: str, mail_from: str) -> tuple[bool, str]:
    """Решение о подлинности — те же правила, что в приёмнике задачника (DMARC pass ≈ DKIM/SPF совпадает с доменом From)."""
    fd = dom(sender)
    if any(same_org(d, fd) for d in a.dkim_pass):
        return True, "dkim"
    if a.spf == "pass" and same_org(a.spf_domain, fd):
        return True, "spf"
    if a.spf == "pass" and is_relay(a.spf_domain):
        return True, f"relay:{a.spf_domain}"
    if a.spf == "pass" and (mail_from or "").lower() in RELAY_SENDERS:
        return True, f"own-forward:{mail_from.lower()}"
    if any(is_relay(d) for d in a.dkim_pass):
        return True, "relay-dkim"
    return False, f"spf={a.spf}({a.spf_domain}) dkim={'|'.join(a.dkim_pass) or '-'}"


def check_auth(raw: bytes, ip: str, helo: str, mail_from: str) -> Auth:
    """SPF по IP и конверту, DKIM по всем подписям письма. Ошибки DNS — как «нет результата» (письмо не пройдёт)."""
    import dkim
    import spf
    a = Auth()
    try:
        res, _expl = spf.check2(i=ip, s=mail_from or f"postmaster@{helo}", h=helo or "unknown")
        a.spf, a.spf_domain = res, dom(mail_from) if mail_from else (helo or "").lower()
    except Exception:  # noqa: BLE001
        a.spf = "temperror"
    ok = []
    try:
        d = dkim.DKIM(raw)
        n = sum(1 for h, _ in d.headers if h.lower() == b"dkim-signature")
        for i in range(n):
            try:
                if d.verify(idx=i) and d.domain:
                    ok.append(d.domain.decode().lower())
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    a.dkim_pass = tuple(ok)
    return a


def allowed_senders(db: Session) -> set[str]:
    from ..models import User
    s = {(u.email or "").lower() for u in db.scalars(select(User).where(User.is_active.is_(True))).all() if u.email}
    s |= {x.strip().lower() for x in os.environ.get("MX_ALLOWED", "").split(",") if x.strip()}
    return s


def sender_allowed(addr: str, allowed: set[str]) -> bool:
    a = (addr or "").lower()
    if not a or any(a == x or (x.startswith("@") and a.endswith(x)) for x in LOOP):
        return False
    return any(a == x or (x.startswith("@") and a.endswith(x)) for x in allowed)


def _text(msg: EmailMessage) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        t = part.get_content()
    except Exception:  # noqa: BLE001
        return ""
    if part.get_content_type() == "text/html":
        t = re.sub(r"(?is)<(script|style).*?</\1>", "", t)
        t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", t)
        t = re.sub(r"<[^>]+>", "", t)
        import html
        t = html.unescape(t)
    return re.sub(r"\n{3,}", "\n\n", t.replace("\r", "")).strip()


def ingest(db: Session, raw: bytes, why: str = "") -> dict:
    """Письмо прошло проверки приёмника → задача. Возвращает {status, task_id?, reason?}."""
    from .. import adapters
    from ..core.files import safe_filename
    from ..models import User, WorkTask, WorkTaskComment, WorkTaskFile, WorkTaskInbound
    from . import work_tasks as svc
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    sender = header_from(raw)
    subject = re.sub(r"\s+", " ", str(msg.get("Subject") or "")).strip()
    mid = str(msg.get("Message-ID") or "").strip()[:500] or "sha256:" + hashlib.sha256(raw).hexdigest()
    if db.scalar(select(func.count(WorkTaskInbound.id)).where(WorkTaskInbound.message_id == mid)):
        return {"status": "duplicate"}
    user = db.scalars(select(User).where(func.lower(User.email) == sender, User.is_active.is_(True))).first()
    log = WorkTaskInbound(message_id=mid, sender=sender[:320], subject=subject[:500])
    db.add(log)
    if user is None:
        log.status, log.reason = "rejected", "отправитель не найден среди пользователей CRM"
        db.commit()
        return {"status": "rejected", "reason": log.reason}
    title = re.sub(r"^\s*((re|fw|fwd|ответ|пересл)\s*:\s*)+", "", subject, flags=re.I).strip() or "Задача из письма"
    body = _text(msg)
    t = WorkTask(seq=svc.next_seq(db), title=title[:500], details=body[:20000], author_id=user.id, assignee_ids=[], watcher_ids=[],
                 priority="medium", status="new")
    db.add(t)
    db.flush()
    db.add(WorkTaskComment(task_id=t.id, author_id=None, author_label="почта", body=f"Задача из письма на tasks@dobrov.pro от {sender}"))
    from ..core.config import get_settings
    cfg = get_settings()
    st = adapters.storage()
    n, skipped = 0, []
    for part in msg.iter_attachments():
        if n >= MAX_ATTACH:
            break
        try:
            data = part.get_content()
        except Exception:  # noqa: BLE001
            continue
        if isinstance(data, str):
            data = data.encode("utf-8")
        if not isinstance(data, (bytes, bytearray)) or not data or len(data) > MAX_BYTES:
            continue
        name = safe_filename(part.get_filename() or "") or f"вложение-{n + 1}"
        scan = "legacy_unscanned"
        if cfg.file_scan == "clamav":   # антивирус включён — проверяем вложение, как загрузку через интерфейс
            import io

            from . import file_scanner
            res = file_scanner.scan_stream(io.BytesIO(data), cfg.clamd_host, cfg.clamd_port, timeout=float(cfg.clamd_timeout))
            if res.status != "clean":
                skipped.append(f"{name} ({'вирус' if res.status == 'infected' else 'не проверено антивирусом'})")
                continue
            scan = "clean"
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, name)
            with open(p, "wb") as fh:
                fh.write(data)
            stored = st.upload(p, f"Задачи/{t.seq}", "06_mail", f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{os.urandom(3).hex()}-{name}")
        finally:
            shutil.rmtree(d, ignore_errors=True)
        db.add(WorkTaskFile(task_id=t.id, file_name=name[:255], storage_path=stored.path, sha256=stored.sha256, size=stored.size,
                            content_type=(part.get_content_type() or "")[:200], scan_status=scan, uploaded_by=user.id))
        n += 1
    if skipped:
        db.add(WorkTaskComment(task_id=t.id, author_id=None, author_label="почта", body="Вложения не приняты: " + ", ".join(skipped)))
    log.task_id, log.reason = t.id, why[:500]
    from .deal_service import audit
    audit(db, user.id, None, "work_task", t.id, "create_from_mail", None, {"seq": t.seq, "attachments": n, "auth": why[:100]})
    db.commit()
    return {"status": "created", "task_id": t.id, "seq": t.seq, "attachments": n}
