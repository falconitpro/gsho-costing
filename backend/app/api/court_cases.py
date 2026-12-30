"""СД-1–4. Изолированное досье; краткий доступ не открывает содержимое."""

from datetime import date, datetime, time
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ..calc.calendar import DEFAULT_CALENDAR
from ..core import clock
from ..core.auth import CurrentUser, get_current_user
from ..core.files import FILE_HEADERS, safe_filename
from ..core.roles import Role
from ..db import get_db
from ..models import (
    Contract,
    ContractClaim,
    CourtCase,
    CourtEntry,
    CourtRecord,
    LegalEntity,
    User,
    WorkTask,
)
from ..services import legal_contracts as contracts, legal_claims, work_tasks, court_ai
from ..services.court_control import access, notice
from ..services.deal_service import audit

router = APIRouter(prefix="/api/legal/courts", tags=["legal"])
DB = Annotated[Session, Depends(get_db)]
Actor = Annotated[CurrentUser, Depends(get_current_user)]


class Input(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True, str_max_length=4000, extra="forbid"
    )


class Card(Input):
    revision: int = 0
    subject: str = Field(min_length=1, max_length=400)
    opponent: str = Field(min_length=1, max_length=300)
    owner: str
    lead: str = ""
    team: list[str] = []
    readers: list[str] = []
    privacy: Literal["Обычный", "Ограниченный", "Конфиденциальный", "Особый"] = (
        "Ограниченный"
    )
    category: str = "Иное"
    side: str = "Истец"
    stage: str = "Подготовка"
    risk: Literal["Не оценён", "Низкий", "Средний", "Высокий"] = "Не оценён"
    number: str = ""
    court: str = ""
    judge: str = ""
    amount: str = Field(default="", pattern=r"^(?:[0-9]{1,16}(?:[.][0-9]{1,2})?)?$")
    currency: str = Field(default="RUB", pattern="^[A-Z]{3}$")
    entity: str = ""
    contract: str = ""
    claim: str = ""
    parent: str = ""
    summary: str = ""
    next_action: str = ""


def require_legal(user):
    if not user.has(Role.LAWYER, Role.GD):
        raise HTTPException(403, "Требуются полномочия юриста или ЗГД")


def get_case(db, user, cid, write=False):
    obj = db.get(CourtCase, cid, with_for_update=write)
    if not obj or not access(obj, user.id, user.roles):
        raise HTTPException(404, "Дело недоступно")
    if write and access(obj, user.id, user.roles) != "edit":
        raise HTTPException(403, "Только обзор")
    return obj


def entries(db, cid):
    return db.scalars(
        select(CourtEntry)
        .where(CourtEntry.case_id == cid)
        .order_by(CourtEntry.created_at)
    ).all()


def history(obj, user, action, **detail):
    obj.history = [
        *obj.history,
        dict(at=clock.now().isoformat(), actor=user.id, action=action, **detail),
    ]


def brief(obj, level):
    card = obj.card
    fields = "subject opponent side stage category risk court number entity".split()
    return dict(
        id=obj.id,
        code=f"СД-{obj.seq:05d}",
        level=level,
        owner=obj.owner,
        **{k: card[k] for k in fields},
    )


@router.get("")
def registry(db: DB, user: Actor):
    edit = user.has(Role.LAWYER, Role.GD)
    result = []
    ids = []
    for obj in db.scalars(select(CourtCase).order_by(CourtCase.seq.desc())):
        level = access(obj, user.id, user.roles)
        if not level:
            continue
        item = brief(obj, level)
        item["linked"] = bool(obj.card["parent"])
        if level == "edit":
            ids.append(obj.id)
            item.update(
                {
                    k: obj.card[k]
                    for k in ("amount", "currency", "claim", "contract", "next_action")
                }
            )
        elif user.has(Role.FD, Role.CD) and obj.card["privacy"] == "Обычный":
            item.update(amount=obj.card["amount"], currency=obj.card["currency"])
        result.append(item)
    calendar = [
        dict(
            cid=e.case_id,
            id=e.id,
            kind=e.kind,
            title=e.info["title"],
            person=e.info["person"],
            due=e.due,
            zone=e.info["zone"],
            late=e.due < clock.now(),
        )
        for e in db.scalars(
            select(CourtEntry)
            .where(
                CourtEntry.case_id.in_(ids),
                CourtEntry.closed.is_(False),
                CourtEntry.due.is_not(None),
            )
            .order_by(CourtEntry.due)
        )
    ]
    people = (
        [
            dict(
                id=u.id,
                name=u.display_name,
                legal=bool(set(u.roles) & {"gd", "lawyer"}),
            )
            for u in db.scalars(
                select(User).where(User.is_active.is_(True)).order_by(User.display_name)
            )
        ]
        if edit
        else []
    )
    entities = (
        [dict(id=x.id, name=x.name) for x in db.scalars(select(LegalEntity))]
        if edit
        else []
    )
    return dict(
        items=result,
        calendar=calendar,
        people=people,
        entities=entities,
        edit=edit,
        me=user.id,
    )


@router.get("/sources")
def sources(db: DB, user: Actor):
    require_legal(user)
    rows = {
        c.id: dict(
            id=c.id,
            number=c.number,
            opponent=contracts.cp_display(db, c),
            entity=c.own_entity_id or "",
            subject=c.subject[:400],
            currency=c.currency,
        )
        for c in db.scalars(select(Contract))
        if contracts.can_see(db, user, c)
    }
    claims = [
        dict(
            id=c.id,
            contract=c.contract_id,
            number=c.number,
            side="Истец" if c.direction == "outgoing" else "Ответчик",
            amount=str(legal_claims.totals(c)["total"]),
            currency=c.currency,
            subject=legal_claims.subject(c),
        )
        for c in db.scalars(select(ContractClaim))
        if c.contract_id in rows
    ]
    return dict(contracts=list(rows.values()), claims=claims)


@router.post("")
def save(body: Card, db: DB, user: Actor, cid: str = ""):
    require_legal(user)
    obj = get_case(db, user, cid, True) if cid else None
    if obj and body.revision != obj.revision:
        raise HTTPException(409, "Карточку уже изменили. Откройте заново")
    data = body.model_dump(exclude={"revision", "owner"})
    data["lead"] = body.lead or body.owner
    legal_ids = {body.owner, data["lead"], *body.team}
    if not user.has(Role.GD) and not obj and user.id not in legal_ids:
        raise HTTPException(422, "Включите себя в команду дела")
    for uid in legal_ids | set(body.readers):
        u = db.get(User, uid)
        if (
            not u
            or not u.is_active
            or (uid in legal_ids and not {"gd", "lawyer"} & set(u.roles))
        ):
            raise HTTPException(422, "Проверьте состав команды и полномочия")
    if body.privacy in ("Особый", "Конфиденциальный") and body.readers:
        raise HTTPException(422, "Закрытое дело не допускает обзорного доступа")
    if body.privacy == "Особый" and user.id not in legal_ids:
        raise HTTPException(422, "Добавьте себя в команду особого дела")
    if obj and user.id not in (obj.owner, obj.card["lead"]) and not user.has(Role.GD):
        if body.owner != obj.owner or any(
            data[k] != obj.card[k] for k in ("team", "readers", "lead", "privacy")
        ):
            raise HTTPException(
                403, "Менять доступ может ответственный, руководитель или ЗГД"
            )
    if body.claim:
        claim = db.get(ContractClaim, body.claim)
        if not claim or claim.contract_id != body.contract:
            raise HTTPException(422, "Претензия не относится к договору")
    if body.contract:
        c = db.get(Contract, body.contract)
        if (
            not c
            or not contracts.can_see(db, user, c)
            or (c.own_entity_id and c.own_entity_id != body.entity)
        ):
            raise HTTPException(422, "Проверьте договор и компанию")
    if body.entity and not db.get(LegalEntity, body.entity):
        raise HTTPException(422, "Выберите компанию группы")
    if body.parent:
        p = get_case(db, user, body.parent)
        if (
            p.id == cid
            or p.card["parent"]
            or (
                cid
                and any(x.card["parent"] == cid for x in db.scalars(select(CourtCase)))
            )
        ):
            raise HTTPException(422, "Выберите головное дело без родителя")
    if (
        not obj
        or body.number != obj.card["number"]
        or body.entity != obj.card["entity"]
    ):
        db.execute(text("SELECT pg_advisory_xact_lock(151004)"))
        if body.number and any(
            x.id != cid
            and x.card["number"].casefold() == body.number.casefold()
            and x.card["entity"] == body.entity
            and access(x, user.id, user.roles)
            for x in db.scalars(select(CourtCase))
        ):
            raise HTTPException(409, "Номер уже зарегистрирован для этой компании")
    if obj:
        if any(data[k] != obj.card[k] for k in ("number","privacy","category","entity")) or body.stage=="Архив":
            from ..services.court_watch import stop
            stop(db,obj)
        if any(data[k] != obj.card[k] for k in ("entity", "currency", "contract", "opponent", "parent")) and db.scalar(
            select(CourtRecord.id).where(CourtRecord.case_id == cid, CourtRecord.state != "Отменено",
                CourtRecord.kind.in_(("money","award","scenario","payment","paper","writ","estate","creditor","installment")))
        ):
            raise HTTPException(409, "Есть документы или расчёты. Смена компании, валюты, оппонента, основного дела или договора недоступна")
        for e in entries(db, cid):
            if (
                e.due
                and not e.closed
                and (body.stage == "Архив" or e.info["person"] not in legal_ids)
            ):
                raise HTTPException(
                    409, "Сначала закройте или переназначьте открытые сроки"
                )
        history(
            obj, user, "Изменена карточка", previous={**obj.card, "owner": obj.owner}
        )
        obj.revision += 1
        obj.owner = body.owner
        obj.card = data
    else:
        obj = CourtCase(
            seq=(db.scalar(select(func.max(CourtCase.seq))) or 0) + 1,
            owner=body.owner,
            card=data,
            history=[],
        )
        db.add(obj)
        db.flush()
        history(obj, user, "Зарегистрировано дело")
    db.commit()
    return {"id": obj.id}


@router.get("/{cid}")
def detail(cid: str, db: DB, user: Actor):
    obj = get_case(db, user, cid)
    level = access(obj, user.id, user.roles)
    if level != "edit":
        from ..services.court_economy import is_finance
        return dict(**brief(obj, level), financial=user.has(Role.FD) and obj.card["privacy"] == "Обычный" and is_finance(db,user,obj))
    rows = []
    for e in entries(db, cid):
        if e.kind == "ИИ" and e.author != user.id:
            continue
        info = dict(e.info)
        info.pop("kind", None)
        if info.get("private") and user.id not in (
            obj.owner,
            obj.card["lead"],
            e.author,
        ):
            continue
        if info.get("task"):
            task = db.get(WorkTask, info["task"])
            info["task_status"] = task.status if task else "нет"
        rows.append(
            dict(
                id=e.id,
                kind=e.kind,
                author=e.author,
                at=e.created_at,
                due=e.due,
                closed=e.closed,
                **info,
            )
        )
    return dict(
        **brief(obj, level),
        card={**obj.card, "owner": obj.owner, "revision": obj.revision},
        history=obj.history,
        entries=rows,
    )


class Event(Input):
    kind: Literal["Участник", "Инстанция", "Событие", "Заседание", "Срок", "Поручение"]
    title: str = Field(min_length=1, max_length=500)
    note: str = ""
    day: date | None = None
    hour: str = Field(default="17:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    zone: str = "Europe/Moscow"
    person: str = ""
    basis: str = ""
    start: date | None = None
    days: int = Field(default=0, ge=0, le=3650)
    calendar: Literal["working", "calendar"] = "calendar"
    confirmed: bool = False
    document: str = ""
    instance: str = ""
    delegate: str = ""
    instruction: str = Field(default="", max_length=400)


@router.get("/dates/preview")
def preview(
    start: date, days: int, calendar: Literal["working", "calendar"], user: Actor
):
    require_legal(user)
    if not 0 <= days <= 3650 or start.year > 9900:
        raise HTTPException(422, "Проверьте период")
    return {"day": DEFAULT_CALENDAR.add(start, days, calendar)}


@router.post("/{cid}/entries")
def add(cid: str, body: Event, db: DB, user: Actor):
    obj = get_case(db, user, cid, True)
    if obj.card["stage"] == "Архив":
        raise HTTPException(409, "Сначала верните дело в работу")
    info = body.model_dump(mode="json", exclude={"kind"})
    due = None
    for key, kind in [(body.document, "Документ"), (body.instance, "Инстанция")]:
        if key:
            get_entry(db, obj, key, user, kind)
    if body.kind in ("Заседание", "Срок", "Поручение"):
        if not body.confirmed or not body.day or not body.basis:
            raise HTTPException(422, "Укажите дату, основание и подтвердите срок")
        if body.person not in [obj.owner, obj.card["lead"], *obj.card["team"]]:
            raise HTTPException(422, "Выберите исполнителя из команды дела")
        try:
            due = datetime.combine(
                body.day, time.fromisoformat(body.hour), ZoneInfo(body.zone)
            )
        except (ValueError, ZoneInfoNotFoundError):
            raise HTTPException(422, "Проверьте часовой пояс")
        if body.start:
            info["calculated"] = preview(body.start, body.days, body.calendar, user)[
                "day"
            ].isoformat()
        if body.kind == "Поручение":
            if (
                not body.instruction
                or not body.delegate
                or obj.card["privacy"] in ("Особый", "Конфиденциальный")
            ):
                raise HTTPException(
                    422,
                    "Общее поручение требует исполнителя и открытого текста; для закрытого дела используйте срок",
                )
            msk = due.astimezone(clock.MSK)
            t = work_tasks.create(
                db,
                user,
                dict(
                    title=body.instruction,
                    assignee_ids=[body.delegate],
                    due_on=msk.date(),
                    due_time=msk.strftime("%H:%M"),
                    priority="high",
                ),
            )
            t.first_due_on = t.due_on = msk.date()
            info.update(task=t.id, seq=t.seq)
            if body.delegate != user.id:
                notice(db, body.delegate, "", "Вам назначена задача №" + str(t.seq))
        notice(db, body.person, cid, "Назначен контроль судебного события")
    e = CourtEntry(case_id=cid, author=user.id, kind=body.kind, info=info, due=due)
    db.add(e)
    db.flush()
    history(obj, user, body.kind, entry=e.id)
    db.commit()
    return {"id": e.id}


def get_entry(db, obj, eid, user, kind=None):
    e = db.get(CourtEntry, eid)
    if (
        not e
        or e.case_id != obj.id
        or (kind and e.kind != kind)
        or (
            e.info.get("private")
            and user.id not in (obj.owner, obj.card["lead"], e.author)
        )
    ):
        raise HTTPException(404, "Запись недоступна")
    return e


class Result(Input):
    status: Literal[
        "Подготовлен",
        "Подписан",
        "Отправлен",
        "Доставлен",
        "Получен судом",
        "Принят судом",
        "Исполнено",
        "Отменено",
    ]
    proof: str = Field(min_length=1)
    document: str = ""


class Revision(Input):
    day: date
    hour: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    person: str
    reason: str = Field(min_length=1)
    confirmed: bool
    previous: datetime


@router.post("/{cid}/entries/{eid}/revise")
def revise(cid: str, eid: str, body: Revision, db: DB, user: Actor):
    obj = get_case(db, user, cid, True)
    e = get_entry(db, obj, eid, user)
    if not body.confirmed or e.closed or not e.due or e.due != body.previous:
        raise HTTPException(409, "Обновите карточку и подтвердите открытый срок")
    if body.person not in [obj.owner, obj.card["lead"], *obj.card["team"]]:
        raise HTTPException(422, "Выберите контролёра из команды дела")
    work_tasks._check_people(db, [body.person])
    due = datetime.combine(
        body.day, time.fromisoformat(body.hour), ZoneInfo(e.info["zone"])
    )
    history(
        obj,
        user,
        "Изменён контроль",
        entry=e.id,
        proof=f"{e.info['day']} {e.info['hour']} → {body.day} {body.hour}: {body.reason}",
        old_person=e.info["person"],
        person=body.person,
    )
    e.info = {
        **e.info,
        "day": body.day.isoformat(),
        "hour": body.hour,
        "person": body.person,
        "basis": body.reason,
    }
    e.due = due
    if e.info.get("record"):
        record = db.get(CourtRecord, e.info["record"], with_for_update=True)
        if record and record.control_id == e.id:
            from .court_workspace import log
            log(record, user, "Перенос контроля", body.reason, record.data)
            record.data = {**record.data, "due": body.day.isoformat()}
    e.sent = []
    notice(db, body.person, cid, "Изменён контроль судебного события")
    db.commit()
    return {"id": e.id}


@router.post("/{cid}/entries/{eid}")
def progress(cid: str, eid: str, body: Result, db: DB, user: Actor):
    obj = get_case(db, user, cid, True)
    e = get_entry(db, obj, eid, user)
    if not e.due or e.closed:
        raise HTTPException(409, "Нет открытого контроля")
    if body.document:
        get_entry(db, obj, body.document, user, "Документ")
    e.closed = body.status in ("Принят судом", "Исполнено", "Отменено")
    e.info = {**e.info, "status": body.status, "proof": body.proof}
    history(obj, user, body.status, entry=e.id, **body.model_dump())
    db.commit()
    return {"closed": e.closed}


def read_upload(file):
    raw = file.file.read(25 * 1024 * 1024 + 1)
    if not raw or len(raw) > 25 * 1024 * 1024:
        raise HTTPException(422, "Нужен непустой файл до 25 МБ")
    return safe_filename(file.filename)[:220], raw


@router.post("/{cid}/files")
def upload(
    cid: str,
    file: UploadFile,
    db: DB,
    user: Actor,
    previous: str = Form(""),
    private: bool = Form(False),
    title: str = Form(""),
):
    obj = get_case(db, user, cid, True)
    name, raw = read_upload(file)
    series = uuid4().hex
    version = 1
    if previous:
        prev = get_entry(db, obj, previous, user, "Документ")
        series = prev.info["series"]
        private = prev.info["private"]
        if (
            private
            and prev.author != user.id
            and user.id not in (obj.owner, obj.card["lead"])
        ):
            raise HTTPException(403, "Недостаточно прав")
        version = 1 + max(
            e.info["version"]
            for e in entries(db, cid)
            if e.info.get("series") == series
        )
    doc = CourtEntry(
        kind="Документ",
        case_id=cid,
        author=user.id,
        original=raw,
        info=dict(
            name=name,
            title=title.strip()[:300] or name,
            private=private,
            series=series,
            version=version,
            size=len(raw),
        ),
    )
    db.add(doc)
    db.flush()
    history(obj, user, "Добавлен документ", entry=doc.id)
    db.commit()
    return {"id": doc.id}


@router.get("/{cid}/files/{eid}")
def download(cid: str, eid: str, db: DB, user: Actor):
    obj = get_case(db, user, cid)
    if access(obj, user.id, user.roles) != "edit":
        raise HTTPException(403, "Только обзор")
    doc = get_entry(db, obj, eid, user, "Документ")
    audit(db, user.id, None, "court_file", doc.id, "download")
    db.commit()
    return Response(
        doc.original,
        media_type="application/octet-stream",
        headers={
            **FILE_HEADERS,
            "Content-Disposition": "attachment; filename*=UTF-8''"
            + quote(doc.info["name"], safe=""),
        },
    )


@router.post("/ai/prefill")
def prefill(file: UploadFile, db: DB, user: Actor, consent: bool = Form(False)):
    require_legal(user)
    if not consent:
        raise HTTPException(
            422, "Подтвердите разрешение на обработку открытого документа"
        )
    result = court_ai.prefill(db, user, *read_upload(file))
    audit(db, user.id, None, "court_ai", "prefill", "prefill")
    db.commit()
    return result


class Question(Input):
    mode: Literal["Юрист", "ЗГД", "ФД", "Вопрос", "Реквизиты"]
    question: str = ""
    files: list[str] = Field(default=[], max_length=8)
    consent: bool = False


@router.post("/{cid}/ai")
def ask(cid: str, body: Question, db: DB, user: Actor):
    obj = get_case(db, user, cid, True)
    if (
        not body.consent
        or obj.card["privacy"] != "Обычный"
        or obj.card["category"] == "Трудовой спор"
    ):
        raise HTTPException(403, "ИИ доступен только для разрешённых обычных дел")
    docs = [
        get_entry(db, obj, eid, user, "Документ") for eid in dict.fromkeys(body.files)
    ]
    if any(d.info["private"] for d in docs):
        raise HTTPException(403, "Закрытый файл нельзя передавать ИИ")
    result = court_ai.answer(db, user, obj, entries(db, cid), docs, body)
    db.add(
        CourtEntry(
            kind="ИИ",
            author=user.id,
            case_id=cid,
            info=dict(
                title=body.question or body.mode,
                note=result["answer"],
                result=result,
                sources=body.files,
                mode=body.mode,
            ),
        )
    )
    db.commit()
    return result
