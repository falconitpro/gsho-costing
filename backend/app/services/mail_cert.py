"""D-323: срок сертификата приложения Microsoft 365 (почта CRM).

Раз в сутки: за 30, 7 и 1 день до окончания и после окончания — уведомление администраторам и ЗГД.
Каждая ступень — один раз на сертификат (отметка в app_markers), новый сертификат начинает отсчёт заново.
Сертификат не читается — уведомление сразу: письма через Microsoft 365 не уйдут.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.config import Settings, get_settings
from ..models import AppMarker, User

KEY = "graph_cert_notice"
STAGES = ((1, "d1"), (7, "d7"), (30, "d30"))
HOWTO = "выпустите новый: bash deploy/production/graph-mail-setup.sh --renew"


def stage(days_left: int) -> Optional[str]:
    if days_left < 0:
        return "expired"
    for lim, name in STAGES:
        if days_left <= lim:
            return name
    return None


def check(db: Session, s: Settings | None = None, now: datetime | None = None) -> int:
    from ..adapters.mail import cert_info
    from .deal_service import notify
    s = s or get_settings()
    if s.mail_provider != "outlook":
        return 0
    info = cert_info(s)
    if info is None:
        return 0
    now = now or datetime.now(timezone.utc)
    if info.get("error"):
        key, text = "error", f"Почта Microsoft 365: {info['error']} — письма через Microsoft 365 не уходят; {HOWTO}"
    else:
        dl = (info["not_after"] - now).days
        key = stage(dl)
        if key is None:
            return 0
        till = info["not_after"].strftime("%d.%m.%Y")
        text = (f"Сертификат почты Microsoft 365 истёк {till} — письма через Microsoft 365 не уходят; {HOWTO}" if key == "expired"
                else f"Сертификат почты Microsoft 365 истекает {till} (через {dl} дн.) — {HOWTO}")
    mark = f"{info.get('thumbprint', 'unreadable')[:40]}:{key}"
    row = db.get(AppMarker, KEY)
    if row is not None and row.value == mark:
        return 0
    users = db.scalars(select(User).where(User.is_active.is_(True))).all()
    who = [u for u in users if {"admin", "gd"} & set(u.roles or [])]
    for u in who:
        notify(db, None, u.id, "mail_cert", None, text, "/admin")
    if row is None:
        db.add(AppMarker(key=KEY, value=mark, app_env=s.env))
    else:
        row.value, row.set_at = mark, now
    return len(who)
