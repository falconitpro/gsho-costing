"""D-355: кто согласует записку — руководитель автора, согласующие вида и ЗГД последним при сумме выше порога."""

from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from ..core.clock import today as msk_today
from ..core.roles import ROLE_TITLES, Role
from ..models import FxRate, OfficeDocType, User
from . import assignments, office, settings_service

HEAD_TITLE = "руководитель автора"


def threshold(db) -> Decimal:
    value = settings_service.get(db, "memo_gd_threshold")
    try:
        return Decimal(str(value))
    except ArithmeticError:
        return Decimal(settings_service.DEFAULTS["memo_gd_threshold"])


def money(value) -> str:
    return f"{value:,.2f}".replace(",", " ").removesuffix(".00").replace(".", ",") + " ₽"


def gd_reason(db, doc) -> str:
    """Почему нужна виза ЗГД; пусто — не нужна. Нет курса валюты — нужна: сравнить с порогом нельзя."""
    if not doc.amount:
        return ""
    amount = Decimal(doc.amount)
    if doc.currency != "RUB":
        rate = db.scalar(
            select(FxRate.rate)
            .where(FxRate.currency == doc.currency, FxRate.source == "cbr", FxRate.on <= msk_today())
            .order_by(FxRate.on.desc())
            .limit(1)
        )
        if not rate:
            return f"нет курса ЦБ для {doc.currency}"
        amount *= Decimal(str(rate))
    limit = threshold(db)
    return f"сумма больше {money(limit)}" if amount > limit else ""


def head_of(db, author) -> tuple[str | None, str]:
    """Руководитель направления автора; None и причина, если шага не будет."""
    direction = assignments.direction_of(author, assignments.members(db))
    if not direction:
        return None, "Автор не закреплён за направлением: шаг руководителя пропущен"
    uid = assignments.heads(db).get(direction)
    if uid == author.id:
        return None, "Автор сам руководит направлением: шаг руководителя пропущен"
    head = db.get(User, uid) if uid else None
    if not head or not head.is_active:
        title = assignments.DIRECTION_TITLES[direction]
        return None, f"У направления «{title}» нет руководителя: шаг пропущен"
    return head.id, ""


def once(db, steps) -> list[dict]:
    """Один человек дважды не визирует."""
    out = []
    for step in steps:
        people = set(office.step_people(db, step))
        if any(
            (old.get("user_id") in people)
            or (old.get("role") and old.get("role") == step.get("role"))
            or (old.get("role") and set(office.step_people(db, old)) == people)
            for old in out
        ):
            continue
        out.append(step)
    return out


def gd_last(db, steps, author_id, reason) -> list[dict]:
    """ЗГД визирует последним. Если он уже назван в маршруте поимённо, его шаг переносится в конец."""
    people = set(office.step_people(db, {"role": "gd"}))
    if not people:
        raise HTTPException(422, "Нет действующего ЗГД: записку некому согласовать")
    people.discard(author_id)
    if not people:
        return steps          # автор сам единственный ЗГД
    named = next((s["user_id"] for s in steps if s.get("user_id") in people), None)
    only = {named} if named else people if len(people) == 1 else set()
    rest = [
        s for s in steps
        if s.get("role") != "gd" and not (only and set(office.step_people(db, s)) - {author_id} == only)
    ]
    return [*rest, {"user_id": named, "role": None if named else "gd", "title": reason}]


def build(db, doc, chosen, scheme=()) -> dict:
    """Итоговый маршрут. chosen — кого добавил автор, scheme — шаги обязательной типовой схемы."""
    author = db.get(User, doc.created_by)
    kind = db.get(OfficeDocType, doc.doc_type_id)
    auto, notes, steps = kind.auto_route, [], []
    if auto:
        if auto.get("head"):
            uid, note = head_of(db, author)
            if uid:
                steps.append({"user_id": uid, "title": HEAD_TITLE})
            else:
                notes.append(note)
        steps += auto.get("steps") or []
    steps = [*steps, *scheme, *chosen]
    total = len(steps)
    steps = office.without_author(db, steps, author.id)
    if len(steps) != total:
        notes.append("Автор свою записку не визирует: его шаг пропущен")
    for step in steps:
        if not office.step_people(db, step):
            raise HTTPException(
                422, f"Нет действующего сотрудника с ролью «{ROLE_TITLES[Role(step['role'])]}». Обратитесь к ЗГД"
            )
    steps = once(db, steps)
    reason = gd_reason(db, doc)
    if auto and not steps and not reason:
        reason = "других согласующих нет"
    if reason:
        steps = gd_last(db, steps, author.id, reason)
    return {"auto": bool(auto), "name": kind.name, "steps": steps, "notes": notes, "gd": bool(reason and any(s.get("title") == reason for s in steps[-1:]))}


def preview(db, doc, scheme=()) -> dict:
    out = build(db, doc, [], scheme)
    for step in out["steps"]:
        person = db.get(User, step["user_id"]) if step.get("user_id") else None
        step["who"] = person.display_name if person else ROLE_TITLES[Role(step["role"])]
    return out
