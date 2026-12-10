"""Срок задачи и поручения с временем (решение владельца 10.12.2026).

Время — ЧЧ:ММ по Москве; не указано — 17:00 (конец рабочего дня). Просрочка — по дате и времени:
задача со сроком «сегодня 17:00» просрочена с 17:00, а не с полуночи. Задачи по сделкам (визы, этапы) — по дате, как раньше.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timezone
from typing import Optional

from fastapi import HTTPException

from ..core.clock import MSK, now as msk_now

DEFAULT_TIME = "17:00"
_RX = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def norm_time(v: Optional[str]) -> str:
    """'9:5' не принимается; '9:05' → '09:05'; пусто → '' (значит 17:00). Неверное — 422."""
    v = (v or "").strip()
    if not v:
        return ""
    m = _RX.match(v)
    if not m:
        raise HTTPException(422, "Время — в формате ЧЧ:ММ")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def effective(t: Optional[str]) -> str:
    return t or DEFAULT_TIME


def deadline(d: Optional[date], t: Optional[str]) -> Optional[datetime]:
    if d is None:
        return None
    h, m = effective(t).split(":")
    return datetime.combine(d, time(int(h), int(m)), tzinfo=MSK)


def now_utc() -> datetime:
    return msk_now().astimezone(timezone.utc)


def is_overdue(d: Optional[date], t: Optional[str], now: Optional[datetime] = None) -> bool:
    dl = deadline(d, t)
    return dl is not None and (now or now_utc()) >= dl


def label(d: Optional[date], t: Optional[str]) -> str:
    """«12.12.2026 17:00» — для текстов уведомлений."""
    return f"{d:%d.%m.%Y} {effective(t)}" if d else ""
