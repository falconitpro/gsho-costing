"""Судебные сроки независимы от переносов в общей задаче."""

from datetime import timedelta
from zoneinfo import ZoneInfo
from sqlalchemy import select
from ..core import clock
from ..models import CourtCase, CourtEntry, NotificationLog, User


def access(case, uid, roles):
    card = case.card
    legal = bool({"gd", "lawyer"} & set(roles))
    if legal and (
        uid in (case.owner, card["lead"])
        or uid in card["team"]
        or (card["privacy"] != "Особый" and "gd" in roles)
        or card["privacy"] == "Обычный"
    ):
        return "edit"
    if card["privacy"] == "Обычный" and {"fd", "cd"} & set(roles):
        return "brief"
    if uid in card["readers"] and card["privacy"] not in ("Особый", "Конфиденциальный"):
        return "brief"
    return ""


def notice(db, uid, cid, message, *, monitor=False):
    # Не пересылаем материалы в каналы заместителей, почту или мессенджеры.
    db.add(
        NotificationLog(
            user_id=uid,
            channel="app",
            event="court",
            status="sent",
            popup=True,
            text=message,
            link=f"/legal?tab=courts&case={cid}" + ("&monitor=1" if monitor else "") if cid else "/tasks",
        )
    )


def remind(db, now=None):
    now = now or clock.now()
    rows = db.scalars(
        select(CourtEntry)
        .where(CourtEntry.closed.is_(False), CourtEntry.due <= now + timedelta(days=31))
        .with_for_update(skip_locked=True)
    ).all()
    if not rows:
        return
    users = {u.id: u for u in db.scalars(select(User).where(User.is_active.is_(True)))}
    for row in rows:
        case = db.get(CourtCase, row.case_id)
        zone = ZoneInfo(row.info["zone"])
        days = (row.due.astimezone(zone).date() - now.astimezone(zone).date()).days
        step = (
            -1
            if now > row.due
            else next((n for n in (0, 1, 3, 7, 14, 30) if days <= n), None)
        )
        if step is None:
            continue
        targets = {row.info["person"]}
        if step <= 3:
            targets.update([case.owner, case.card["lead"]])
        if step < 0:
            targets.update(u.id for u in users.values() if "gd" in u.roles)
        for uid in targets:
            key = f"{step}:{uid}"
            if (
                uid not in users
                or key in row.sent
                or not access(case, uid, users[uid].roles)
            ):
                continue
            label = (
                "Срок пропущен"
                if step < 0
                else ("Срок сегодня" if not days else f"До срока: {days} дн.")
            )
            notice(db, uid, case.id, f"{label}. Проверьте календарь судебных дел.")
            row.sent = [*row.sent, key]
