"""Сроки ответа завода для пульта ЗГД и реестра гарантийных претензий."""
from datetime import date
from typing import Iterable, Optional


def answer_bucket(status: str, due: Optional[date], today: date) -> Optional[str]:
    if status != "sent":
        return None
    if due is None:
        return "undated"
    if due < today:
        return "overdue"
    return "today" if due == today else "upcoming"


def answer_summary(rows: Iterable[tuple[str, Optional[date]]], today: date) -> dict:
    counts = dict(overdue=0, today=0, upcoming=0, undated=0)
    oldest = None
    for status, due in rows:
        bucket = answer_bucket(status, due, today)
        if bucket:
            counts[bucket] += 1
        if bucket == "overdue" and due and (oldest is None or due < oldest):
            oldest = due
    return {**counts, "total": sum(counts.values()), "as_of": today.isoformat(),
            "max_days_late": (today - oldest).days if oldest else 0}
