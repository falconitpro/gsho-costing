"""D-217: дневная сводка уведомлений на почту.

D-253 (решение владельца 03.12): сводка включена у всех по умолчанию, уходит в 9:15 по Москве (проверка каждые 5 минут,
окно до 12:00 — позже утренняя сводка уже не отправляется); сотрудник может отключить её сам (колокольчик → «Сводка на почту»).
Содержимое: непрочитанные уведомления «в системе» за 30 дней, которые требуют действия, — сначала срочные.
Сведения в сводку не входят. У ЗГД — раздел «Качество данных» (D-256), он же повод отправить письмо без уведомлений. Нечего сообщить — письмо не отправляется. Повтор в тот же день не отправляет второе письмо
(отметка в prefs.notify.digest_sent). В письме — только тексты уведомлений, как в колокольчике, и ссылки в CRM.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import clock
from ..models import NotificationLog, User
from .notification_kinds import INFO_EVENTS, level

DIGEST_HOUR = 9
DIGEST_MINUTE = 15
DIGEST_UNTIL_HOUR = 12   # позже — не «утренняя» сводка: день пропускается
MAX_ITEMS = 40


def _base_url() -> str:
    from ..core.config import get_settings
    s = get_settings()
    return (s.public_url or (s.cors_origins or [""])[0]).rstrip("/")


def _quality(db: Session, user: User) -> Optional[dict]:
    """D-256: за качество данных отвечает ЗГД (решение владельца 03.12) — в его сводке раздел «Качество данных»."""
    if "gd" not in (user.roles or []):
        return None
    try:
        from ..api.data_quality import summary
        return summary(db)
    except Exception:   # noqa: BLE001 — сводка уходит и без этого раздела
        db.rollback()
        return None


def build(db: Session, user: User) -> Optional[tuple[str, str]]:
    since = datetime.now(timezone.utc) - timedelta(days=30)
    from ..core.task_policy import notice_actor, visible_notices
    q = select(NotificationLog).where(NotificationLog.user_id == user.id, NotificationLog.channel == "app",
                                                    NotificationLog.read_at.is_(None), NotificationLog.at >= since,
                                                    NotificationLog.event.not_in(INFO_EVENTS))
    rows = db.scalars(visible_notices(db, notice_actor(db, user), q).order_by(NotificationLog.at.desc())).all()
    quality = _quality(db, user)
    if not rows and not (quality and quality["issues"]):
        return None
    from ..api.notifications import EVENT_ROUTES, EVENT_TITLES
    urgent = [r for r in rows if level(r.event, r.text) == "urgent"]
    other = [r for r in rows if r not in urgent]
    base = _base_url()

    def li(r: NotificationLog) -> str:
        url = f"/deals/{r.deal_id}" if r.deal_id else (r.link or EVENT_ROUTES.get(r.event) or "")
        when = clock.msk_date(r.at)
        head = f"{when:%d.%m} · {escape(EVENT_TITLES.get(r.event, r.event))}"
        text = escape(r.text)
        return f'<li><span style="color:#5f6670">{head}</span><br>' + (f'<a href="{base}{url}">{text}</a>' if base and url else text) + "</li>"

    parts = [f"<p>{escape(user.display_name)}, в CRM ждут вашего действия: {len(rows)}"
             + (f", из них срочных — {len(urgent)}" if urgent else "") + ".</p>"] if rows else [f"<p>{escape(user.display_name)}, уведомлений, ждущих действия, нет.</p>"]
    if urgent:
        parts.append('<h3 style="color:#b3261e">Срочно</h3><ul>' + "".join(li(r) for r in urgent[:MAX_ITEMS]) + "</ul>")
    if other:
        left = MAX_ITEMS - min(len(urgent), MAX_ITEMS)
        if left > 0:
            parts.append("<h3>Требуют действия</h3><ul>" + "".join(li(r) for r in other[:left]) + "</ul>")
    if len(rows) > MAX_ITEMS:
        parts.append(f"<p>И ещё {len(rows) - MAX_ITEMS} — в колокольчике CRM.</p>")
    if quality and quality["issues"]:
        q_url = f"{base}{quality['url']}" if base else ""
        head = f"Качество данных: замечаний {quality['issues']}" + (f", мешают работе — {quality['bad']}" if quality["bad"] else "")
        parts.append("<h3>" + (f'<a href="{q_url}">{escape(head)}</a>' if q_url else escape(head)) + "</h3><ul>"
                     + "".join(f'<li>{"<b>" if i["severity"] == "bad" else ""}{escape(i["title"])}: {i["count"] if i["count"] is not None else "?"}{"</b>" if i["severity"] == "bad" else ""}'
                               f' <span style="color:#5f6670">· исправляет: {escape(i["owner"])}</span></li>' for i in quality["items"]) + "</ul>")
    if base:
        parts.append(f'<p><a href="{base}/">Открыть CRM</a> · отключить сводку: колокольчик → «Сводка на почту».</p>')
    subject = f"[ГШО] Сводка на {clock.today():%d.%m.%Y}: ждут действия — {len(rows)}" + (f", срочных — {len(urgent)}" if urgent else "") \
        + (f"; качество данных — {quality['issues']}" if quality and quality["issues"] else "")
    return subject, "".join(parts)


def enabled(u: User) -> bool:
    """D-253: по умолчанию включена; выключена только если сотрудник сам снял отметку."""
    return bool(((u.prefs or {}).get("notify") or {}).get("digest", True))


def send_all(db: Session, now: Optional[datetime] = None) -> int:
    """Каждые 5 минут (jobs.run_frequent); письма уходят с 9:15 МСК, один раз в день, не позже 12:00."""
    now = now or clock.now()
    if (now.hour, now.minute) < (DIGEST_HOUR, DIGEST_MINUTE) or now.hour >= DIGEST_UNTIL_HOUR:
        return 0
    today = now.date().isoformat()
    from .. import adapters
    from ..adapters.mail import OutgoingMail
    sent = 0
    for u in db.scalars(select(User).where(User.is_active.is_(True))).all():
        n = dict(((u.prefs or {}).get("notify") or {}))
        if not enabled(u) or n.get("digest_sent") == today or not u.email:
            continue
        msg = build(db, u)
        if msg:
            try:
                adapters.mail().send(OutgoingMail(to=[u.email], subject=msg[0][:200], body_html=msg[1]))
                sent += 1
            except Exception:   # почта недоступна — попробуем в следующем цикле
                continue
        n["digest_sent"] = today
        u.prefs = {**(u.prefs or {}), "notify": n}
    return sent
