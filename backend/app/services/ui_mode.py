"""D-219: отключение прежнего вида интерфейса.

Решение владельца 29.11.2026: прежний вид отключается 5 декабря 2026 года. До этой даты он включается переключателем
(D-218), в нём висит предупреждение с датой; с этой даты переключателя нет — у всех только новый вид.
ЗГД или администратор может перенести дату или отключить сразу (Настройки → «Прежний вид»); выбор хранится отметкой
базы `legacy_ui_until` (дата ГГГГ-ММ-ДД). Какой вид у сотрудника, браузер сообщает сам — это видно там же,
чтобы перед отключением знать, кого предупредить. Бизнес-логика и права не меняются.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from sqlalchemy.orm import Session

from ..core import clock
from ..models import AppMarker

KEY = "legacy_ui_until"
DEFAULT_UNTIL = date(2026, 12, 5)


def until(db: Session) -> date:
    m = db.get(AppMarker, KEY)
    if m is not None:
        try:
            return date.fromisoformat(m.value)
        except ValueError:
            pass
    return DEFAULT_UNTIL


def policy(db: Session, today: Optional[date] = None) -> dict:
    u = until(db)
    t = today or clock.today()
    return {"legacy_until": u.isoformat(), "legacy_allowed": t < u, "days_left": max((u - t).days, 0)}


def set_until(db: Session, value: date, app_env: str = "") -> None:
    m = db.get(AppMarker, KEY)
    if m is None:
        db.add(AppMarker(key=KEY, value=value.isoformat(), app_env=app_env))
    else:
        m.value = value.isoformat()
