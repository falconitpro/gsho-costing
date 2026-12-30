"""Проверка карточек и уведомлений CRM. Не выставляет сроки и не принимает документы."""

import re
from datetime import timedelta
from hashlib import sha256

from sqlalchemy import select

from ..core import clock
from ..db import SessionLocal
from ..models import CourtCase, CourtFeed, MailMailbox, MailMessage, User
from . import court_sources as src
from .court_control import access, notice


def key(value):
    return sha256(value.encode()).hexdigest()


def allowed(c):
    return (
        c.card["privacy"] == "Обычный"
        and c.card["category"] != "Трудовой спор"
        and c.card["stage"] != "Архив"
    )


def stop(db, obj):
    for w in db.scalars(
        select(CourtFeed).where(
            CourtFeed.case_id == obj.id,
            CourtFeed.kind == "watch",
            CourtFeed.state == "Включено",
        )
    ):
        w.state = "Остановлено"
        w.next_check = None
        w.revision += 1


def mail(db, w, now):
    boxes = db.scalars(select(MailMailbox).where(MailMailbox.enabled.is_(True))).all()
    if not boxes:
        raise ValueError("В CRM нет подключённой входящей почты")
    since = max(w.created_at, now - timedelta(days=90))
    rows = db.scalars(
        select(MailMessage).where(
            MailMessage.mailbox.in_([m.address for m in boxes]),
            MailMessage.direction == "in",
            MailMessage.at >= since,
            MailMessage.status != "hidden",
            MailMessage.from_addr.ilike("%arbitr.ru"),
        )
    )
    signals = {}
    for msg in rows:
        sender = msg.from_addr.lower().split("@")
        if len(sender) != 2 or not re.fullmatch(
            r"(?:[a-z0-9-]+\.)*arbitr\.ru", sender[1]
        ):
            continue
        numbers = {
            src.norm(m.group())
            for m in src.NUMBER.finditer(msg.subject + " " + msg.preview)
        }
        if w.data["number"] not in numbers:
            continue
        # Тему, адреса, тело, вложения и ссылку на чужую почту в дело не переносим.
        signals[key(msg.internet_message_id or msg.id)] = (
            "Почтовое уведомление по номеру дела · "
            + msg.at.astimezone(clock.MSK).strftime("%d.%m.%Y %H:%M МСК")
            + ". Проверьте оригинал в КАД."
        )
    stale = any(
        not m.last_ok_at or m.last_ok_at < now - timedelta(hours=1) or m.last_error
        for m in boxes
    )
    return signals, (
        "Синхронизация входящей почты неполная. Проверьте КАД" if stale else ""
    )


def scan(wid):
    now = clock.now()
    with SessionLocal() as db:
        w = db.get(CourtFeed, wid)
        if not w or w.kind != "watch" or w.state != "Включено":
            return
        c = db.get(CourtCase, w.case_id)
        if not allowed(c) or src.norm(c.card["number"]) != w.data["number"]:
            w.state = "Остановлено"
            w.next_check = None
            db.commit()
            return
        version = w.revision
        cid = c.id
        url = w.data["url"]
        number = w.data["number"]
        found = {}
        error = ""
        if not url:
            try:
                found, error = mail(db, w, now)
            except ValueError as exc:
                error = str(exc)
    if url:
        try:
            found = {key(url + "|" + line): line for line in src.events(url, number)}
        except ValueError as exc:
            error = str(exc)
    with SessionLocal() as db:
        c = db.get(CourtCase, cid, with_for_update=True)
        w = db.get(CourtFeed, wid, with_for_update=True)
        if (
            not w
            or w.revision != version
            or w.state != "Включено"
            or not allowed(c)
            or src.norm(c.card["number"]) != number
        ):
            return
        exists = set(
            db.scalars(
                select(CourtFeed.origin).where(
                    CourtFeed.case_id == cid,
                    CourtFeed.kind == "signal",
                    CourtFeed.origin.in_(list(found)),
                )
            )
        )
        new = found.keys() - exists
        for origin in sorted(new):
            db.add(
                CourtFeed(
                    case_id=cid,
                    author=w.author,
                    kind="signal",
                    origin=origin,
                    state="На сверке",
                    data={
                        "title": found[origin],
                        "url": url,
                        "number": number,
                        "watch": wid,
                        "initial": not w.data.get("success"),
                    },
                )
            )
        if new or (error and error != w.data.get("error")):
            for uid in {c.owner, c.card["lead"]}:
                u = db.get(User, uid)
                if u and u.is_active and access(c, uid, u.roles) == "edit":
                    notice(
                        db,
                        uid,
                        cid,
                        (
                            "Новые сведения по судебному делу: "
                            + str(len(new))
                            + ". Проверьте источник."
                            if new
                            else "Источник судебного мониторинга недоступен. Проверьте вручную."
                        ),
                        monitor=True,
                    )
        w.data = {
            **w.data,
            "checked": now.isoformat(),
            "error": error,
            "success": w.data.get("success") if error else now.isoformat(),
            "added": len(new),
        }
        w.next_check = now + (timedelta(hours=6) if url else timedelta(minutes=15))
        w.revision += 1
        db.commit()


def tick():
    with SessionLocal() as db:
        ids = db.scalars(
            select(CourtFeed.id)
            .where(
                CourtFeed.kind == "watch",
                CourtFeed.state == "Включено",
                CourtFeed.next_check <= clock.now(),
            )
            .order_by(CourtFeed.next_check)
            .limit(3)
        ).all()
    for wid in ids:
        scan(wid)
