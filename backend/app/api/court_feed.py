"""Судебный мониторинг и практика. Внешняя находка не является фактом по делу."""

import re
from datetime import date, datetime, time, timedelta
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from ..core import clock
from ..models import CourtCase, CourtEntry, CourtFeed
from ..services import court_ai
from ..services import court_sources as src
from ..services import court_watch as watch
from ..services.court_control import access, notice
from ..services.court_register import require
from .court_cases import DB, Actor, get_case, history, require_legal

router = APIRouter(prefix="/api/legal/court-feed", tags=["legal"])
RATINGS = ["Не оценено", "В нашу пользу", "Против нас", "Смешанная", "Не относится"]
MODES = {
    "Сопоставить": "Сравни правовые позиции, совпадающие и отличающиеся факты, применимость и ограничения.",
    "Опровергнуть": "Найди контраргументы, неблагоприятную практику и отличия. Не выдавай единичный пример за общий подход.",
    "Подготовить доводы": "Подготовь доводы для процессуального документа, затем критику от лица оппонента и перечень недостающих доказательств.",
}


def read(c, user):
    if access(c, user.id, user.roles) != "edit":
        raise HTTPException(403, "Только для юристов дела")
    return c


def public(c):
    if not watch.allowed(c):
        raise HTTPException(
            403,
            "Внешние запросы доступны только в активном обычном деле, кроме трудовых споров",
        )


def row(db, c, rid, kind):
    r = db.get(CourtFeed, rid)
    if not r or r.case_id != c.id or r.kind != kind:
        raise HTTPException(404, "Запись не найдена")
    return r


def pack(r):
    return dict(
        id=r.id,
        kind=r.kind,
        state=r.state,
        revision=r.revision,
        at=r.created_at,
        next=r.next_check,
        **{k: v for k, v in r.data.items() if k != "text"},
    )


def save(db, c, user, r, action):
    db.add(r)
    db.flush()
    history(c, user, action, feed=r.id)
    db.commit()
    return pack(r)


@router.get("/inbox/all")
def inbox(db: DB, user: Actor):
    require_legal(user)
    result = []
    for r, c in db.execute(
        select(CourtFeed, CourtCase)
        .join(CourtCase)
        .where(CourtFeed.state.in_(("На сверке", "Включено")))
        .order_by(CourtFeed.created_at.desc())
    ):
        if access(c, user.id, user.roles) != "edit" or (
            r.kind == "watch" and not r.data.get("error")
        ):
            continue
        result.append(dict(cid=c.id, owner=c.owner, **pack(r)))
    return result


@router.get("/{cid}")
def info(cid: str, db: DB, user: Actor):
    c = read(get_case(db, user, cid), user)
    rows = db.scalars(
        select(CourtFeed)
        .where(CourtFeed.case_id == cid)
        .order_by(CourtFeed.created_at.desc())
    )
    return {
        "external": watch.allowed(c),
        "rows": [pack(r) for r in rows],
        "topics": src.TOPICS,
        "ratings": RATINGS,
        "groups": src.GROUPS,
        "modes": list(MODES),
    }


class Subscription(BaseModel):
    action: Literal["start", "stop", "check"]
    url: str = Field(default="", max_length=650)
    id: str = ""
    consent: bool = False


@router.post("/{cid}/watch")
def subscribe(cid: str, body: Subscription, db: DB, user: Actor):
    c = get_case(db, user, cid, True)
    if body.action == "stop":
        w = row(db, c, body.id, "watch")
        w.state = "Остановлено"
        w.next_check = None
        w.revision += 1
        return save(db, c, user, w, "Остановлен мониторинг")
    public(c)
    number = src.norm(c.card["number"])
    require(src.NUMBER.fullmatch(number), "Проверьте номер дела в карточке")
    if body.action == "start":
        require(body.consent, "Подтвердите подписку")
        try:
            url = src.canonical(body.url) if body.url else ""
        except ValueError:
            raise HTTPException(
                422,
                "Укажите прямую ссылку на КАД, карточку суда sudrf.ru или акт СудАкт",
            )
        origin = watch.key(number + "|" + url)
        records = db.scalars(
            select(CourtFeed).where(CourtFeed.case_id == cid, CourtFeed.kind == "watch")
        ).all()
        w = next((r for r in records if r.origin == origin), None)
        require(not w or w.state != "Включено", "Подписка уже есть")
        require(
            sum(r.state == "Включено" for r in records) < 5,
            "Не более пяти активных источников на дело",
        )
        if not w:
            w = CourtFeed(
                case_id=cid,
                author=user.id,
                kind="watch",
                origin=origin,
                data={
                    "url": url,
                    "number": number,
                    "title": "Карточка источника"
                    if url
                    else "Уведомления из почты CRM",
                },
            )
        else:
            w.revision += 1
        w.state = "Включено"
    else:
        w = row(db, c, body.id, "watch")
        require(
            w.state == "Включено" and w.data["number"] == number,
            "Подписка отключена или номер изменён",
        )
        require(
            not w.data.get("checked")
            or datetime.fromisoformat(w.data["checked"])
            < clock.now() - timedelta(minutes=2),
            "Повторная проверка через две минуты",
        )
    w.next_check = clock.now() + timedelta(minutes=2)
    save(db, c, user, w, "Запрошена проверка источника")
    wid = w.id
    db.rollback()
    watch.scan(wid)
    return {"id": wid}


class Review(BaseModel):
    action: Literal["Событие", "Срок", "Заседание", "Отклонить"]
    note: str = Field(min_length=1, max_length=1500)
    day: date | None = None
    hour: str = Field(default="17:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    confirmed: bool = False


@router.post("/{cid}/signals/{rid}")
def review(cid: str, rid: str, body: Review, db: DB, user: Actor):
    c = get_case(db, user, cid, True)
    r = row(db, c, rid, "signal")
    if r.state != "На сверке":
        raise HTTPException(409, "Сведения уже рассмотрены")
    require(body.note.strip(), "Укажите основание")
    if body.action != "Отклонить":
        require(
            body.confirmed
            and c.card["stage"] != "Архив"
            and src.norm(c.card["number"]) == r.data["number"],
            "Сверьте номер и подтвердите событие в действующем деле",
        )
        require(body.day, "Укажите проверенную дату")
        due = None
        info = {
            "title": body.note.strip()[:450],
            "note": r.data["title"] + "\n" + r.data["url"],
            "day": body.day.isoformat(),
            "source": r.id,
            "basis": body.note.strip(),
            "confirmed": True,
        }
        if body.action != "Событие":
            due = datetime.combine(body.day, time.fromisoformat(body.hour), clock.MSK)
            info.update(hour=body.hour, zone="Europe/Moscow", person=c.owner)
            notice(
                db, c.owner, c.id, "Сверенное событие добавлено в судебный календарь"
            )
        event = CourtEntry(
            case_id=cid, author=user.id, kind=body.action, info=info, due=due
        )
        db.add(event)
        db.flush()
        r.data = {**r.data, "event": event.id}
    r.state = "Отклонено" if body.action == "Отклонить" else "Сверено"
    r.revision += 1
    r.data = {**r.data, "review": body.note, "reviewer": user.id, "action": body.action}
    return save(db, c, user, r, "Мониторинг: " + body.action)


class Search(BaseModel):
    q: str = Field(default="", max_length=240)
    group: str = "arbitral"
    topic: str = ""
    page: int = Field(default=1, ge=1, le=50)
    start: date | None = None
    end: date | None = None
    rating: str = ""
    external: bool = False
    consent: bool = False


def terms(text):
    return {
        x[:7]
        for x in re.findall(r"[\w]{3,}", text.lower())
        if x not in {"дело", "суда", "суд", "для", "что", "как", "при", "или", "это"}
    }


@router.post("/{cid}/search")
def search(cid: str, body: Search, db: DB, user: Actor):
    c = read(get_case(db, user, cid), user)
    require(body.group in src.GROUPS, "Выберите вид суда")
    require(not (body.start and body.end and body.end < body.start), "Проверьте даты")
    if body.external:
        public(c)
        require(body.consent, "Подтвердите запрос к источнику")
        try:
            return src.index(body.topic, body.page)
        except ValueError as exc:
            raise HTTPException(502, str(exc))
    group = body.group
    params = {group + "-txt": body.q}
    for k, v in (("date_from", body.start), ("date_to", body.end)):
        if v:
            params[group + "-" + k] = v.strftime("%d.%m.%Y")
    external = (
        src.SUD + "/" + group + "/doc/?" + urlencode(params) + "#searchResult"
        if watch.allowed(c)
        else ""
    )
    tokens = terms(body.q or (c.card["category"] + " " + c.card["subject"]))
    result = []
    for r, case in db.execute(
        select(CourtFeed, CourtCase)
        .join(CourtCase)
        .where(CourtFeed.kind == "act", CourtFeed.state != "Скрыто")
        .order_by(CourtFeed.created_at.desc())
    ):
        if access(case, user.id, user.roles) != "edit" or (
            case.id != cid
            and any(
                obj.card["privacy"] != "Обычный"
                or obj.card["category"] == "Трудовой спор"
                for obj in (case, c)
            )
        ):
            continue
        d = r.data
        if body.rating and r.state != body.rating:
            continue
        if body.start and (not d.get("day") or d["day"] < body.start.isoformat()):
            continue
        if body.end and (not d.get("day") or d["day"] > body.end.isoformat()):
            continue
        match = tokens & terms(
            " ".join(
                d.get(k, "")
                for k in ("title", "text", "note", "number", "tags", "court")
            )
        )
        if body.q.strip() and not match and body.q.lower() not in str(d).lower():
            continue
        result.append(dict(cid=case.id, score=len(match), **pack(r)))
    return {"items": sorted(result, key=lambda x: -x["score"])[:80], "url": external}


class Import(BaseModel):
    url: str = Field(max_length=650)
    consent: bool = False


@router.post("/{cid}/preview")
def preview(cid: str, body: Import, db: DB, user: Actor):
    public(read(get_case(db, user, cid), user))
    require(body.consent, "Подтвердите загрузку")
    try:
        return src.decision(body.url)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


class Act(BaseModel):
    court: str = Field(default="", max_length=400)
    url: str = Field(max_length=650)
    title: str = Field(min_length=1, max_length=400)
    number: str = Field(default="", max_length=100)
    text: str = Field(min_length=30, max_length=120000)
    day: date | None = None
    tags: str = Field(default="", max_length=500)
    note: str = Field(default="", max_length=4000)
    rating: str = "Не оценено"
    confirmed: bool = False
    partial: bool = False


@router.post("/{cid}/acts")
def add_act(cid: str, body: Act, db: DB, user: Actor):
    c = get_case(db, user, cid, True)
    require(
        body.confirmed
        and body.rating in RATINGS
        and len(body.text.strip()) >= 30
        and body.title.strip(),
        "Сверьте текст и источник",
    )
    try:
        url = src.canonical(body.url)
    except ValueError:
        raise HTTPException(
            422, "Поддерживаются ссылки на СудАкт, КАД и карточки sudrf.ru"
        )
    origin = watch.key(
        url if url.startswith(src.SUD + "/") else url + "|" + body.title.strip()
    )
    require(
        not db.scalar(
            select(CourtFeed.id).where(
                CourtFeed.case_id == cid,
                CourtFeed.kind == "act",
                CourtFeed.origin == origin,
            )
        ),
        "Акт уже в подборке, в том числе среди скрытых",
    )
    data = body.model_dump(mode="json", exclude={"rating", "confirmed", "url", "day"})
    data.update(
        url=url,
        day=body.day.isoformat() if body.day else "",
        checked=clock.now().isoformat(),
    )
    r = CourtFeed(
        case_id=cid,
        kind="act",
        author=user.id,
        state=body.rating,
        origin=origin,
        data=data,
    )
    return save(db, c, user, r, "Добавлен акт в судебную практику")


@router.get("/{cid}/acts/{rid}")
def full(cid: str, rid: str, db: DB, user: Actor):
    c = read(get_case(db, user, cid), user)
    r = row(db, c, rid, "act")
    return {**pack(r), "text": r.data["text"]}


class Mark(BaseModel):
    revision: int
    rating: str
    note: str = Field(max_length=4000)


@router.post("/{cid}/acts/{rid}")
def mark(cid: str, rid: str, body: Mark, db: DB, user: Actor):
    c = get_case(db, user, cid, True)
    r = row(db, c, rid, "act")
    if r.revision != body.revision:
        raise HTTPException(409, "Оценка изменилась, обновите дело")
    require(body.rating in RATINGS + ["Скрыто"], "Проверьте оценку")
    history(
        c,
        user,
        "Предыдущая оценка практики",
        feed=r.id,
        rating=r.state,
        note=r.data["note"],
    )
    r.revision += 1
    r.data = {**r.data, "note": body.note}
    r.state = body.rating
    return save(db, c, user, r, "Оценка практики: " + body.rating)


class Compare(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=5)
    mode: str
    question: str = Field(min_length=3, max_length=2500)
    consent: bool = False


@court_ai.safe
def advise(db, user, acts, body):
    sources = {}
    partial = False
    size = 48000 // len(acts)
    for i, r in enumerate(acts, 1):
        value = r.data["text"]
        partial |= bool(r.data["partial"] or len(value) > size)
        sources[f"А{i}"] = (
            value
            if len(value) <= size
            else value[: size // 2] + "\n[Пропуск]\n" + value[-size // 2 :]
        )
    result = court_ai.call(
        db,
        user,
        sources,
        "legal_review",
        MODES[body.mode]
        + " Не считай акты действующими без проверки последующих инстанций. Не придумывай проценты. Используй метки А1, А2 и т.д. Описание позиции пользователя (не доказательство): "
        + body.question,
    )
    result["quotes"] = [
        q
        for q in result["quotes"]
        if q["quote"] in acts[int(q["source"][1:]) - 1].data["text"]
    ]
    result.update(
        partial=partial,
        acts=[
            {"title": r.data["title"], "url": r.data["url"], "id": r.id} for r in acts
        ],
    )
    return result


@router.post("/{cid}/compare")
def compare(cid: str, body: Compare, db: DB, user: Actor):
    c = read(get_case(db, user, cid), user)
    public(c)
    require(
        body.consent and body.mode in MODES and len(set(body.ids)) == len(body.ids),
        "Подтвердите выбор актов и передачу обезличенных данных",
    )
    acts = [row(db, c, rid, "act") for rid in body.ids]
    require(all(r.state != "Скрыто" for r in acts), "Есть скрытые акты")
    result = advise(db, user, acts, body)
    db.add(
        CourtEntry(
            case_id=cid,
            kind="ИИ",
            author=user.id,
            info={
                "title": "Практика: " + body.mode,
                "mode": "Практика",
                "note": result["answer"],
                "sources": [],
                "result": result,
            },
        )
    )
    db.commit()
    return result
