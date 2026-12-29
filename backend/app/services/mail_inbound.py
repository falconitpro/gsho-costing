"""D-325 (этап 2 плана почты): входящие письма общих ящиков через Microsoft Graph — пилот на supply@.

Как приходят письма: уведомление Graph (webhook /api/mail/graph/notify) отмечает ящик «есть новое», фоновое задание
(раз в минуту) забирает новые письма delta-запросом; без уведомлений — сверка раз в 5 минут, поэтому письма не теряются
даже при простое CRM. Письма, полученные до подключения ящика, не забираются.

Привязка к сделке (по порядку, срабатывает первое):
  reply  — ответ на письмо, отправленное из CRM (In-Reply-To / References = internetMessageId исходящего);
  thread — та же цепочка Outlook (conversationId), уже привязанная к сделке;
  number — один номер сделки D-ГГГГ-NNNN в теме.
Привязанное письмо — в ленту сделки (раздел по исходящему письму или по ящику: supply@ — «Расчёт и утверждение», запросы
перевозчикам и письма тех, кому писали запрос на перевозку, — «Логистика»), вложения — через антивирус в папку 06_mail сделки (одинаковые файлы не дублируются),
уведомление — тому, кто отправлял письмо из CRM, иначе менеджеру сделки. Ничего не утверждается автоматически.
Не привязано — в CRM только метаданные и предпросмотр (90 дней), письмо остаётся в Outlook; разбор — этап 3.
В журналы приложения текст писем и вложения не попадают.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import shutil
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

log = logging.getLogger("gsho.mail")

POLL_EVERY = timedelta(minutes=5)
SUB_LIFETIME = timedelta(days=6)          # Graph: подписка на письма — не дольше ~7 суток
SUB_RENEW_BEFORE = timedelta(days=1)
KEEP_UNMATCHED = timedelta(days=90)       # решение владельца 11.12.2026
MAX_ATTACH = 30
SKIP_INLINE_IMAGE = 10 * 1024             # картинки подписей
DEAL_NO = re.compile(r"\bD-\d{4}-\d{3,6}\b")
MSG_ID = re.compile(r"<[^<>\s]+>")
REF_SECTION = {"kp": "sale", "logistics": "logistics", "questionnaire": "pricing", "tech_params": "pricing"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(t: Optional[datetime]) -> Optional[datetime]:
    return t if t is None or t.tzinfo else t.replace(tzinfo=timezone.utc)


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_dt(v: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat((v or "").replace("Z", "+00:00"))
    except ValueError:
        return None


# ------------------------------------------------------------------ исходящие

def section_of_ref(ref: str) -> str:
    return REF_SECTION.get((ref or "").split(":", 1)[0], "")


def record_outgoing(msg, meta: dict, db: Optional[Session] = None) -> None:
    """Письмо из sales@/supply@ ушло — запоминаем internetMessageId и цепочку (адаптер почты, отдельная транзакция)."""
    from ..db import SessionLocal
    from ..models import Deal, MailMessage
    own = db is None
    db = db or SessionLocal()
    try:
        box, imid = (meta.get("box") or "").lower(), meta.get("internet_message_id") or ""
        if not imid or db.scalar(select(MailMessage.id).where(MailMessage.mailbox == box, MailMessage.internet_message_id == imid)):
            return
        deal_id = msg.deal_id if msg.deal_id and db.get(Deal, msg.deal_id) is not None else None
        db.add(MailMessage(mailbox=box, direction="out", internet_message_id=imid[:500], conversation_id=(meta.get("conversation_id") or "")[:500],
                           to_addrs=[*(msg.to or []), *(msg.cc or [])][:50], subject=(msg.subject or "")[:500], at=_now(),
                           web_link=meta.get("web_link") or "", deal_id=deal_id, ref=(msg.ref or "")[:120], section=section_of_ref(msg.ref),
                           actor_id=msg.actor or None, status="sent"))
        db.commit()
    finally:
        if own:
            db.close()


# ------------------------------------------------------------------ ящики

def enable(db: Session, address: str, box: str, section: str, user_id: str):
    from ..models import MailMailbox
    address = address.strip().lower()
    mb = db.scalar(select(MailMailbox).where(MailMailbox.address == address))
    if mb is None:
        mb = MailMailbox(address=address)
        db.add(mb)
    if not mb.enabled or mb.id is None or not mb.client_state:
        mb.since, mb.delta_link = _now(), None   # письма до подключения не забираем
    mb.box, mb.section, mb.enabled, mb.enabled_by = box, section, True, user_id
    mb.client_state = mb.client_state or secrets.token_hex(24)
    mb.pending, mb.last_error = True, ""
    db.flush()
    return mb


def disable(db: Session, mb, graph=None) -> None:
    mb.enabled, mb.pending = False, False
    if mb.subscription_id and graph is not None:
        try:
            graph.unsubscribe(mb.subscription_id)
        except Exception as e:   # noqa: BLE001
            log.warning("подписка не отменена: %s", type(e).__name__)
    mb.subscription_id, mb.subscription_until = None, None


def mark_notified(db: Session, notifications: list[dict]) -> int:
    """Уведомления Graph: проверка clientState, ящик — «есть новое». Возвращает число принятых."""
    from ..models import MailMailbox
    n = 0
    for x in notifications or []:
        sid = str(x.get("subscriptionId") or "")
        mb = db.scalar(select(MailMailbox).where(MailMailbox.subscription_id == sid, MailMailbox.enabled.is_(True))) if sid else None
        if mb is None or not hmac.compare_digest(str(x.get("clientState") or ""), mb.client_state or "-"):
            continue
        if x.get("lifecycleEvent") in ("subscriptionRemoved", "reauthorizationRequired"):
            mb.subscription_until = None   # пересоздать / продлить на ближайшем тике
        mb.pending = True
        n += 1
    db.commit()
    return n


def _notify_url() -> str:
    from ..core.config import get_settings
    base = (get_settings().public_url or "").rstrip("/")
    return f"{base}/api/mail/graph/notify" if base.startswith("https://") else ""


def _subscription(db: Session, mb, g) -> None:
    url = _notify_url()
    if not url:
        return   # без публичного HTTPS-адреса — только сверка раз в 5 минут
    until = _aware(mb.subscription_until)
    if mb.subscription_id and until and until - _now() > SUB_RENEW_BEFORE:
        return
    new_until = _iso(_now() + SUB_LIFETIME)
    if mb.subscription_id and until:
        try:
            g.renew(mb.subscription_id, new_until)
            mb.subscription_until = _parse_dt(new_until)
            return
        except Exception:   # noqa: BLE001 — подписка пропала: создаём заново
            pass
    j = g.subscribe(mb.address, url, mb.client_state, new_until)
    mb.subscription_id, mb.subscription_until = j.get("id"), _parse_dt(j.get("expirationDateTime") or new_until)


# ------------------------------------------------------------------ синхронизация

def sync_all(db: Session, graph=None, force: bool = False) -> int:
    """Фоновое задание (раз в минуту): ящики с уведомлением — сразу, остальные — раз в 5 минут. Возвращает число новых писем."""
    from .. import adapters
    from ..models import MailMailbox
    boxes = db.scalars(select(MailMailbox).where(MailMailbox.enabled.is_(True))).all()
    if not boxes:
        return 0
    g = graph or adapters.graph()
    if g is None:
        return 0
    total = 0
    for mb in boxes:
        last = _aware(mb.last_sync_at)
        if not (force or mb.pending or last is None or _now() - last >= POLL_EVERY):
            continue
        mb.last_sync_at, mb.pending = _now(), False
        try:
            _subscription(db, mb, g)
        except Exception as e:   # noqa: BLE001 — без подписки письма всё равно забираются сверкой
            mb.last_error = f"подписка: {e}"[:500]
        try:
            items, link = g.delta(mb.address, mb.delta_link, _iso(_aware(mb.since) or _now()))
            for it in items:
                if ingest(db, mb, g, it["id"]):
                    total += 1
                db.commit()   # письмо за письмом: сбой на одном не отменяет уже принятые
            mb.delta_link = link or mb.delta_link
            mb.last_ok_at = _now()
            if not (mb.last_error or "").startswith("подписка"):
                mb.last_error = ""
        except Exception as e:   # noqa: BLE001
            db.rollback()
            mb.last_sync_at, mb.last_error = _now(), str(e)[:500]
            log.warning("почта %s: сбой синхронизации (%s)", mb.address, type(e).__name__)
        db.commit()
    return total


def _addr(x: dict) -> tuple[str, str]:
    e = (x or {}).get("emailAddress") or {}
    return (e.get("address") or "").strip().lower(), (e.get("name") or "").strip()


def _headers(m: dict) -> list[str]:
    ids: list[str] = []
    for h in m.get("internetMessageHeaders") or []:
        if (h.get("name") or "").lower() in ("in-reply-to", "references"):
            ids += MSG_ID.findall(h.get("value") or "")
    return list(dict.fromkeys(ids))


def match(db: Session, m: dict):
    """(сделка, исходное письмо CRM или None, правило) — или (None, None, '')."""
    from ..models import Deal, MailMessage
    ids = _headers(m)
    if ids:
        parent = db.scalars(select(MailMessage).where(MailMessage.internet_message_id.in_(ids), MailMessage.deal_id.is_not(None))
                            .order_by(MailMessage.created_at.desc())).first()
        if parent is not None:
            return db.get(Deal, parent.deal_id), parent, "reply"
    conv = m.get("conversationId") or ""
    if conv:
        prev = db.scalars(select(MailMessage).where(MailMessage.conversation_id == conv, MailMessage.deal_id.is_not(None))
                          .order_by(MailMessage.created_at.desc())).first()
        if prev is not None:
            return db.get(Deal, prev.deal_id), prev, "thread"
    nums = set(DEAL_NO.findall(m.get("subject") or ""))
    if len(nums) == 1:
        d = db.scalar(select(Deal).where(Deal.number == nums.pop()))
        if d is not None:
            return d, None, "number"
    return None, None, ""


def _scan(data: bytes) -> tuple[str, str]:
    """(clean | infected | error | off, сигнатура или код ошибки)."""
    import io

    from ..core.config import get_settings
    from . import file_scanner
    s = get_settings()
    if s.file_scan != "clamav":
        return "off", ""
    res = file_scanner.scan_stream(io.BytesIO(data), s.clamd_host, s.clamd_port, timeout=float(s.clamd_timeout))
    return res.status, res.signature or res.error_code or ""


def _store(db: Session, deal, name: str, data: bytes, scan: str):
    from .. import adapters
    from ..core.files import safe_filename
    from ..models import Attachment
    from .deal_service import ensure_folders
    sha = hashlib.sha256(data).hexdigest()
    same = db.scalars(select(Attachment).where(Attachment.deal_id == deal.id, Attachment.sha256 == sha)).first()
    if same is not None:
        return same
    name = safe_filename(name, "file")
    d = tempfile.mkdtemp()
    try:
        path = os.path.join(d, name)
        with open(path, "wb") as f:
            f.write(data)
        ensure_folders(db, deal)
        stem, ext = os.path.splitext(name)
        stored = adapters.storage().upload(path, deal.storage_folder, "06_mail", f"{stem} [{_now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}]{ext}")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    att = Attachment(deal_id=deal.id, folder="06_mail", entity="message", file_name=name[:255], storage_path=stored.path, storage_url=stored.url,
                     sha256=stored.sha256 or sha, size=stored.size, comment="вложение письма",
                     scan_status="clean" if scan == "clean" else "legacy_unscanned", scanned_at=_now() if scan == "clean" else None)
    db.add(att)
    db.flush()
    return att


def _attachments(db: Session, mb, g, gid: str, deal) -> tuple[list[str], list[str]]:
    from ..core.files import LIMIT_DOCUMENT
    from . import security_events as sev
    ids, blocked = [], []
    for a in g.attachments(mb.address, gid)[:MAX_ATTACH]:
        name, size = a.get("name") or "вложение", int(a.get("size") or 0)
        if (a.get("isInline") and size < 200 * 1024) or ((a.get("contentType") or "").startswith("image/") and size < SKIP_INLINE_IMAGE):
            continue   # картинки подписи
        if size > LIMIT_DOCUMENT:
            blocked.append(f"{name} (больше {LIMIT_DOCUMENT // (1024 * 1024)} МБ — откройте письмо в Outlook)")
            continue
        data = g.attachment_bytes(mb.address, gid, a["id"])
        status, info = _scan(data)
        ext = os.path.splitext(name)[1].lower().lstrip(".")[:16]
        if status == "infected":
            blocked.append(f"{name} (вирус — файл не сохранён)")
            sev.record(db, "file", "infected", result="denied", entity_type="mail", entity_id=gid[:36], fmt=ext, byte_size=len(data),
                       deal_id=deal.id, meta={"route": f"mail:{mb.box}", "threat": info, "sha256_prefix": hashlib.sha256(data).hexdigest()[:16]})
            continue
        if status == "error":
            blocked.append(f"{name} (антивирус не ответил — откройте письмо в Outlook)")
            sev.record(db, "file", "scan_error", result="error", entity_type="mail", entity_id=gid[:36], fmt=ext, byte_size=len(data),
                       deal_id=deal.id, meta={"route": f"mail:{mb.box}", "error": info})
            continue
        ids.append(_store(db, deal, name, data, status).id)
    return list(dict.fromkeys(ids)), blocked


def _is_carrier(db: Session, deal, addr: str) -> bool:
    """Отправителю писали запрос на перевозку: по этой сделке (в том числе вручную) или из CRM по любой."""
    from ..models import MailMessage
    asked = {str(x).strip().lower() for r in ((deal.logistics_info or {}).get("requests") or []) for x in (r.get("sent_to") or [])}
    if addr in asked:
        return True
    rows = db.scalars(select(MailMessage.to_addrs).where(MailMessage.direction == "out", MailMessage.ref.like("logistics:%"))).all()
    return any(addr == str(x).strip().lower() for r in rows for x in (r or []))


def ingest(db: Session, mb, g, gid: str) -> bool:
    """Одно письмо «Входящих». True — новое (записано), False — уже было или своё."""
    from ..models import FeedEntry, MailMessage
    from .deal_service import audit, notify
    m = g.message(mb.address, gid)
    imid = (m.get("internetMessageId") or f"graph:{gid}")[:500]
    if db.scalar(select(MailMessage.id).where(MailMessage.mailbox == mb.address, MailMessage.internet_message_id == imid)):
        return False
    frm, frm_name = _addr(m.get("from") or {})
    at = _parse_dt(m.get("receivedDateTime") or "") or _now()
    row = MailMessage(mailbox=mb.address, direction="in", internet_message_id=imid, conversation_id=(m.get("conversationId") or "")[:500],
                      graph_id=gid[:500], from_addr=frm[:320], to_addrs=[_addr(x)[0] for x in (m.get("toRecipients") or []) + (m.get("ccRecipients") or [])][:50],
                      subject=(m.get("subject") or "")[:500], at=at, web_link=m.get("webLink") or "", status="unmatched")
    db.add(row)
    if frm == mb.address:
        row.status = "hidden"   # своё письмо (копия себе)
        db.flush()
        return True
    deal, parent, rule = match(db, m)
    if deal is None or deal.deleted_at is not None:
        row.preview = (m.get("bodyPreview") or "")[:500]
        db.flush()
        return True
    section = (parent.section if parent is not None and parent.section else "") or mb.section
    ref = parent.ref if parent is not None else ""
    carrier = not ref and _is_carrier(db, deal, frm)
    if carrier:
        section = "logistics"      # раздел ящика («Расчёт») логисту закрыт, а письмо перевозчика — ему (D-351)
    att_ids, blocked = _attachments(db, mb, g, gid, deal) if m.get("hasAttachments") else ([], [])
    body = ((m.get("body") or {}).get("content") or m.get("bodyPreview") or "").replace("\r", "")
    body = re.sub(r"\n{3,}", "\n\n", body).strip()[:20000]
    if blocked:
        body += "\n\nВложения не сохранены: " + "; ".join(blocked)
    tags = ["a_factory"] if ref.split(":", 1)[0] in ("questionnaire", "tech_params") else ["a_carrier"] if carrier else []
    e = FeedEntry(deal_id=deal.id, kind="mail_in", direction="in", section=section, counterparty=(f"{frm_name} <{frm}>" if frm_name else frm)[:255],
                  subject=row.subject, body=body, attachment_ids=att_ids, external_id=imid[:255], at=at, tags=tags)
    db.add(e)
    db.flush()
    from ..models import Attachment
    for aid in att_ids:
        a = db.get(Attachment, aid)
        if a is not None and a.entity_id is None:
            a.entity_id = e.id
    row.deal_id, row.rule, row.status, row.section, row.ref = deal.id, rule, "linked", section, ref
    row.feed_entry_id, row.attachments, row.blocked = e.id, len(att_ids), blocked
    who = (parent.actor_id if parent is not None and parent.actor_id else None) or deal.manager_id
    what = "ответ завода — проверьте" if "a_factory" in tags else "письмо"
    if who:
        notify(db, deal, who, "mail_in", None, f"{deal.number}: {what} от {frm_name or frm} — «{row.subject[:120]}»", f"/deals/{deal.id}")
    audit(db, None, deal.id, "mail", row.id, "mail_in_linked", after={"mailbox": mb.address, "rule": rule, "attachments": len(att_ids),
                                                                      "blocked": len(blocked)})
    db.flush()
    return True


# ------------------------------------------------------------------ хранение и состояние

def purge(db: Session) -> int:
    """Непривязанные письма старше 90 дней — только метаданные (без предпросмотра)."""
    from ..models import MailMessage
    rows = db.scalars(select(MailMessage).where(MailMessage.direction == "in", MailMessage.status == "unmatched", MailMessage.preview != "",
                                                MailMessage.created_at < _now() - KEEP_UNMATCHED)).all()
    for r in rows:
        r.preview = ""
    return len(rows)


def status(db: Session) -> dict:
    from ..models import Deal, MailMailbox, MailMessage
    day = _now() - timedelta(days=1)
    out = []
    for mb in db.scalars(select(MailMailbox).order_by(MailMailbox.address)).all():
        def cnt(*w):
            return db.scalar(select(func.count(MailMessage.id)).where(MailMessage.mailbox == mb.address, MailMessage.direction == "in", *w)) or 0
        total, linked = cnt(), cnt(MailMessage.status == "linked")
        out.append({"id": mb.id, "address": mb.address, "box": mb.box, "section": mb.section, "enabled": mb.enabled,
                    "since": mb.since.isoformat() if mb.since else None, "last_ok_at": mb.last_ok_at.isoformat() if mb.last_ok_at else None,
                    "last_sync_at": mb.last_sync_at.isoformat() if mb.last_sync_at else None, "last_error": mb.last_error,
                    "subscription_until": mb.subscription_until.isoformat() if mb.subscription_until else None,
                    "webhook": bool(_notify_url()), "received": total, "linked": linked, "unmatched": cnt(MailMessage.status == "unmatched"),
                    "received_24h": cnt(MailMessage.created_at >= day), "linked_pct": round(100 * linked / total) if total else None})
    recent = db.scalars(select(MailMessage).where(MailMessage.direction == "in", MailMessage.status.in_(("linked", "unmatched")))
                        .order_by(MailMessage.created_at.desc()).limit(30)).all()
    nums = dict(db.execute(select(Deal.id, Deal.number).where(Deal.id.in_({r.deal_id for r in recent if r.deal_id}))).all()) if recent else {}
    return {"mailboxes": out, "recent": [{"id": r.id, "mailbox": r.mailbox, "from": r.from_addr, "subject": r.subject, "at": r.at.isoformat() if r.at else None,
                                          "status": r.status, "rule": r.rule, "deal_id": r.deal_id, "deal_number": nums.get(r.deal_id), "web_link": r.web_link,
                                          "attachments": r.attachments, "blocked": r.blocked} for r in recent]}
