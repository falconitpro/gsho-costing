"""Рабочее место судебных споров. ACL дела применяются до выборки материалов."""

from datetime import date, datetime, time
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..core import clock
from ..core.files import FILE_HEADERS
from ..core.roles import Role
from ..models import CourtCase, CourtEntry, CourtRecord, OfficeDoc, User
from ..services import court_economy as ec
from ..services import court_papers as papers
from ..services import court_reports as reports
from ..services import office
from ..services.court_control import access, notice
from ..services.court_register import COSTS, FORMS, MONEY, parse, require
from ..services.deal_service import audit
from .court_cases import DB, Actor, get_case, get_entry, history, require_legal

router = APIRouter(prefix="/api/legal/court-work", tags=["legal"])


def scope(db, user, obj):
    legal = access(obj, user.id, user.roles) == "edit"
    finance = ec.is_finance(db, user, obj) and (
        legal or (obj.card["privacy"] == "Обычный" and user.has(Role.FD))
    )
    if not (legal or finance):
        raise HTTPException(403, "Недостаточно прав")
    return legal, finance


def records(db, obj):
    return db.scalars(
        select(CourtRecord)
        .where(CourtRecord.case_id == obj.id)
        .order_by(CourtRecord.created_at.desc())
    ).all()


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409, "Запись или платёж уже зарегистрированы. Обновите дело"
        )


def log(r, user, action, reason="", before=None):
    r.journal = [
        *(r.journal or []),
        {
            "by": user.id,
            "at": clock.now().isoformat(),
            "action": action,
            "reason": reason,
            "before": before,
        },
    ]
    r.version = (r.version or 0) + 1


def item(db, obj, rid, version):
    r = db.get(CourtRecord, rid)
    if not r or r.case_id != obj.id:
        raise HTTPException(404, "Запись недоступна")
    if r.version != version:
        raise HTTPException(409, "Запись уже менялась. Обновите карточку")
    return r


def control(db, obj, r, user):
    d = r.data
    due = d.get("due")
    event = (
        db.get(CourtEntry, r.control_id, with_for_update=True) if r.control_id else None
    )
    if event and not event.closed and not due:
        raise HTTPException(409, "Сначала закройте контроль на вкладке сроков")
    if not due:
        return
    if event and not event.closed:
        if event.info["day"] != due:
            raise HTTPException(
                409, "Переносите дату на вкладке сроков с указанием основания"
            )
        return
    if event and event.closed and event.info["day"] == due:
        return
    info = {
        "day": due,
        "hour": "17:00",
        "zone": "Europe/Moscow",
        "title": FORMS[r.kind]["label"] + ": " + d["title"],
        "basis": "Карточка: " + FORMS[r.kind]["label"],
        "person": obj.owner,
        "confirmed": True,
        "record": r.id,
    }
    e = CourtEntry(
        case_id=obj.id,
        kind="Срок",
        author=user.id,
        info=info,
        due=datetime.combine(date.fromisoformat(due), time(17), clock.MSK),
    )
    db.add(e)
    db.flush()
    r.control_id = e.id
    notice(db, obj.owner, obj.id, "Добавлен срок в судебном календаре")


def serialize(db, user, obj, r, legal, finance):
    d = dict(r.data)
    result = {
        "id": r.id,
        "kind": r.kind,
        "version": r.version,
        "state": r.state,
        "at": r.updated_at,
        "data": d,
    }
    if legal:
        journal = r.journal
        if not finance and r.kind == "payment":
            journal = [
                {
                    **j,
                    "before": {
                        k: v for k, v in j["before"].items() if k != "transaction"
                    }
                    if j.get("before")
                    else None,
                }
                for j in journal
            ]
        result.update(journal=journal, author=r.author, control=r.control_id)
    else:
        for k in ("files", "note", "against", "basis"):
            d.pop(k, None)
    if not finance:
        d.pop("transaction", None)
    if r.kind == "paper":
        result["issues"] = papers.issues(db, obj, d)
        letter = db.get(OfficeDoc, r.office_id) if r.office_id else None
        if letter and office.can_see(user, letter):
            result["office"] = {
                "id": letter.id,
                "number": letter.number,
                "status": office.status_title(letter),
                "sent": letter.sent_on,
                "delivered": letter.delivered_on,
                "tracking": letter.tracking,
            }
    if r.kind == "payment":
        result["counted"] = ec.paid(db, obj, r)
    if r.kind == "scenario":
        result["estimate"] = ec.scenario(d)
    if r.control_id:
        e = db.get(CourtEntry, r.control_id)
        result.update(
            current_due=e.info["day"], done=e.closed, progress=e.info.get("status", "")
        )
        d["due"] = e.info["day"]
    if r.kind == "installment":
        payment = db.get(CourtRecord, d["paid"]) if d["paid"] else None
        result["paid"] = bool(payment and ec.paid(db, obj, payment))
    return result


@router.get("/report/portfolio")
def portfolio(db: DB, user: Actor):
    require_legal(user)
    return reports.portfolio(db, user)


@router.get("/report/calendar")
def calendar(db: DB, user: Actor, deal: str = ""):
    from ..services.finance.access import require_read

    require_read(user)
    if not user.has(Role.FD, Role.GD):
        return []
    return reports.calendar(db, user, deal)


@router.get("/{cid}")
def workspace(cid: str, db: DB, user: Actor):
    obj = get_case(db, user, cid)
    legal, finance = scope(db, user, obj)
    rows = records(db, obj)
    visible = [r for r in rows if legal or FORMS[r.kind]["section"] == MONEY]
    active = [r for r in visible if r.state != "Отменено"]
    forms = {k: v for k, v in FORMS.items() if legal or v["section"] == MONEY}
    return {
        "legal": legal,
        "finance": finance,
        "fd": finance and user.has(Role.FD),
        "gd": user.has(Role.GD),
        "handoff": legal
        and user.can("office", 2)
        and obj.card["privacy"] == "Обычный"
        and obj.card["category"] != "Трудовой спор",
        "ai": legal
        and obj.card["privacy"] == "Обычный"
        and obj.card["category"] != "Трудовой спор",
        "currency": obj.card["currency"],
        "forms": forms,
        "rows": [serialize(db, user, obj, r, legal, finance) for r in visible],
        "transactions": ec.candidates(db, user, obj) if finance else [],
        "powers": papers.powers(db, user, obj) if legal else [],
        "totals": ec.totals(db, obj, active),
        "distribution": ec.distribution(active),
        "obligations": ec.contract_context(db, user, obj) if finance else [],
        "alerts": reports.alerts(db, obj, active) if legal else [],
    }


class Write(BaseModel):
    id: UUID
    kind: str
    version: int = 0
    data: dict
    confirmed: bool = False


@router.post("/{cid}/save")
def save(cid: str, body: Write, db: DB, user: Actor):
    obj = db.get(CourtCase, cid, with_for_update=True)
    if not obj or not access(obj, user.id, user.roles):
        raise HTTPException(404, "Дело недоступно")
    legal, finance = scope(db, user, obj)
    kind = body.kind
    if not legal and not (
        finance and kind == "payment" and body.data.get("transaction")
    ):
        raise HTTPException(403, "Только юрист или ЗГД")
    require(obj.card["stage"] != "Архив" or kind == "lesson", "Дело в архиве")
    d = parse(kind, body.data)
    rid = str(body.id)
    if body.version:
        r = item(db, obj, rid, body.version)
        require(
            r.kind == kind
            and r.state in ("Действует", "Проект", "Доработка", "На проверке"),
            "Изменение недоступно",
        )
        require(legal or r.author == user.id, "Платёж другого сотрудника")
        require(not r.transaction_id, "Для исправления отмените связь с операцией")
        old = r.data
    else:
        if db.get(CourtRecord, rid):
            raise HTTPException(409, "Запись уже добавлена")
        r = CourtRecord(
            id=rid, case_id=cid, author=user.id, kind=kind, version=0, journal=[]
        )
        old = None
    rows = [x for x in records(db, obj) if x.state != "Отменено" and x.id != rid]
    for key in ("files", "against"):
        for fid in d.get(key, []):
            require(legal, "Нет доступа к материалам")
            doc = get_entry(db, obj, fid, user, "Документ")
            require(
                not doc.info["private"],
                "Закрытый файл нельзя распространять в команде дела",
            )
    require(
        not set(d.get("files", [])) & set(d.get("against", [])),
        "Одно приложение указано с обеих сторон",
    )
    if d.get("due"):
        require(
            body.confirmed and obj.card["stage"] != "Архив",
            "Подтвердите дату контроля в активном деле",
        )
    if d.get("parent"):
        parent_kind = next(
            f["type"] for f in FORMS[kind]["fields"] if f["key"] == "parent"
        )
        require(
            any(x.id == d["parent"] and x.kind == parent_kind for x in rows),
            "Проверьте связанную запись",
        )
    r.state = "Действует"
    if kind == "proof":
        require(
            d["strength"] != "Подтверждено" or d["files"],
            "Для подтверждения приложите доказательство",
        )
    elif kind == "meeting":
        require(d["day"] or d["due"], "Укажите дату собрания или дату контроля")
        if d["day"] and not d["due"]:
            require(body.confirmed, "Подтвердите дату собрания для календаря")
            d["due"] = d["day"]
    elif kind == "paper":
        if d["poa"]:
            require(
                any(p["id"] == d["poa"] for p in papers.powers(db, user, obj)),
                "Проверьте доверенность и компанию",
            )
        r.state = "Проект"
    elif kind == "money":
        if d["title"] in COSTS:
            require(d["direction"] == "С нас", "Расходы указываются с нашей стороны")
        d["total"], d["formula"] = ec.charge(d)
    elif kind == "scenario":
        ec.scenario(d)
        require(
            not any(
                x.kind == kind
                and x.data["title"] == d["title"]
                and x.data["direction"] == d["direction"]
                for x in rows
            ),
            "Такой сценарий уже есть. Измените его или отмените",
        )
        r.state = "На проверке"
    elif kind == "payment":
        ec.bind(db, user, obj, d, r)
        require(
            not any(
                x.kind == "payment"
                and x.data["day"] == d["day"]
                and x.data["direction"] == d["direction"]
                and ec.num(x.data["amount"]) == ec.num(d["amount"])
                and (not r.transaction_id or not x.transaction_id)
                for x in rows
            ),
            "Есть аналогичный платёж за ту же дату, сверьте его до привязки",
        )
        r.state = "Подтверждено" if r.transaction_id else "На проверке"
    elif kind == "award":
        require(
            ec.num(d["amount"]) > 0 and d["files"],
            "Приложите судебный акт и укажите положительную сумму",
        )
        require(
            not any(
                x.kind == kind
                and x.data["title"] == d["title"]
                and x.data["direction"] == d["direction"]
                for x in rows
            ),
            "Акт по этому требованию уже учтён",
        )
    elif kind == "writ":
        dates = [d[k] for k in ("requested", "received", "filed") if d[k]]
        require(dates == sorted(dates), "Проверьте порядок дат листа")
        if d["state"].startswith("Предъявлен"):
            require(d["filed"] and d["bailiff"], "Укажите дату и место предъявления")
    elif kind == "installment" and d["paid"]:
        payment = next(
            (x for x in rows if x.kind == "payment" and x.id == d["paid"]), None
        )
        writ = next(x for x in rows if x.id == d["parent"])
        require(
            payment
            and ec.paid(db, obj, payment)
            and payment.data["direction"] == writ.data["direction"]
            and ec.num(payment.data["amount"]) == ec.num(d["amount"]),
            "Выберите подтверждённый платёж на эту сумму и в том же направлении",
        )
        require(
            not any(x.data.get("paid") == d["paid"] for x in rows),
            "Этот платёж уже связан с графиком",
        )
    elif kind == "creditor":
        require(
            ec.num(d["paid_amount"]) <= ec.num(d["amount"]),
            "Распределение больше требования",
        )
    elif kind == "estate":
        require(
            ec.num(d["deduction"]) <= ec.num(d["amount"]), "Удержано больше стоимости"
        )
    elif kind == "dispute" and d["related"]:
        require(d["related"] != cid, "Выберите другое дело")
        get_case(db, user, d["related"])
    r.data = d
    log(r, user, "Редакция" if old else "Создание", before=old)
    db.add(r)
    control(db, obj, r, user)
    history(obj, user, FORMS[kind]["label"] + ": " + r.state, record=r.id)
    if r.state == "На проверке" and obj.card["privacy"] == "Обычный":
        for u in db.scalars(select(User).where(User.is_active.is_(True))):
            if "fd" in u.roles and access(obj, u.id, u.roles):
                notice(db, u.id, cid, "Судебный расчёт ожидает проверки ФД")
    commit(db)
    return {"id": r.id, "version": r.version}


class Step(BaseModel):
    version: int
    action: str
    reason: str = Field(default="", max_length=2000)
    confirm: bool = False


@router.post("/{cid}/{rid}/step")
def step(cid: str, rid: str, body: Step, db: DB, user: Actor):
    obj = db.get(CourtCase, cid, with_for_update=True)
    if not obj or not access(obj, user.id, user.roles):
        raise HTTPException(404, "Дело недоступно")
    legal, finance = scope(db, user, obj)
    action = body.action
    if not legal and not (finance and action in ("confirm", "return", "cancel")):
        raise HTTPException(403, "Только для команды дела")
    r = item(db, obj, rid, body.version)
    if not legal and r.kind not in ("scenario", "payment"):
        raise HTTPException(403, "Нет доступа")
    reason = body.reason.strip()
    require(r.state != "Отменено", "Запись отменена")
    if action == "cancel":
        require(
            reason and r.state not in ("В документообороте", "На согласовании"),
            "Нужно основание. Переданный документ отменяется отдельно",
        )
        if r.kind in ("payment", "scenario") and r.state == "Подтверждено":
            require(finance, "Подтверждённую запись отменяет финансовый руководитель")
        require(
            not any(
                x.state != "Отменено"
                and r.id in (x.data.get("parent"), x.data.get("paid"))
                for x in records(db, obj)
            ),
            "Сначала снимите зависимые связи",
        )
        if r.control_id:
            require(
                db.get(CourtEntry, r.control_id).closed,
                "Закройте связанный срок с основанием",
            )
        r.state = "Отменено"
        r.transaction_id = None
    elif action in ("confirm", "return"):
        require(
            finance
            and user.has(Role.FD)
            and r.kind in ("scenario", "payment")
            and r.state == "На проверке",
            "Нужна проверка ФД",
        )
        require(reason, "Укажите основание решения")
        r.state = "Подтверждено" if action == "confirm" else "Доработка"
        notice(db, obj.owner, cid, "ФД рассмотрел судебный расчёт")
    else:
        require(legal and r.kind == "paper", "Нужен процессуальный документ")
        if action == "submit":
            require(r.state in ("Проект", "Доработка"), "Документ уже направлен")
            problems = papers.issues(db, obj, r.data)
            require(not problems, "; ".join(problems))
            targets = [
                u.id
                for u in db.scalars(select(User).where(User.is_active.is_(True)))
                if "gd" in u.roles
                and u.id != user.id
                and access(obj, u.id, u.roles) == "edit"
            ]
            if user.has(Role.GD):
                targets = [
                    uid
                    for uid in {obj.owner, obj.card["lead"], *obj.card["team"]}
                    if uid != user.id
                    and db.get(User, uid).is_active
                    and "lawyer" in db.get(User, uid).roles
                ]
            require(
                targets,
                "Нужен другой согласующий: ЗГД или назначенный юрист для проекта ЗГД",
            )
            r.data = {
                **r.data,
                "snapshot": papers.snapshot(db, obj, r.data),
                "reviewers": targets,
                "submitted": user.id,
            }
            r.state = "На согласовании"
            for uid in targets:
                notice(db, uid, cid, "Требуется согласование судебного документа")
        elif action in ("approve", "reject"):
            require(
                r.state == "На согласовании"
                and user.id in r.data["reviewers"]
                and user.id != r.data["submitted"],
                "Согласование доступно назначенному проверяющему",
            )
            require(reason, "Запишите решение")
            if action == "approve":
                require(
                    not papers.issues(db, obj, r.data)
                    and papers.snapshot(db, obj, r.data) == r.data["snapshot"],
                    "Изменились реквизиты или полномочия. Верните документ",
                )
                r.state = "Согласовано"
            else:
                r.state = "Доработка"
            notice(db, obj.owner, cid, "Рассмотрен процессуальный документ")
        elif action == "withdraw":
            require(
                r.state == "На согласовании"
                and (user.id == r.data["submitted"] or user.has(Role.GD)),
                "Нет права отзыва",
            )
            r.state = "Доработка"
        elif action == "office":
            require(body.confirm, "Подтвердите передачу текста в документооборот")
            papers.handoff(db, user, obj, r)
        else:
            raise HTTPException(422, "Неизвестное действие")
    log(r, user, r.state, reason)
    history(obj, user, FORMS[r.kind]["label"] + ": " + r.state, record=r.id)
    commit(db)
    return {"state": r.state, "version": r.version}


@router.get("/{cid}/{rid}/word")
def word(cid: str, rid: str, db: DB, user: Actor):
    obj = get_case(db, user, cid)
    r = db.get(CourtRecord, rid)
    if (
        access(obj, user.id, user.roles) != "edit"
        or not r
        or r.case_id != cid
        or r.kind != "paper"
        or r.state == "Отменено"
    ):
        raise HTTPException(404, "Документ недоступен")
    raw = papers.word(db, obj, r)
    audit(db, user.id, None, "court_paper", rid, "download")
    db.commit()
    return Response(
        raw,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            **FILE_HEADERS,
            "Content-Disposition": f'attachment; filename="SD-{obj.seq}-v{r.version}.docx"',
        },
    )


class Analysis(BaseModel):
    mode: str
    question: str = Field(default="", max_length=3000)
    files: list[str] = Field(default=[], max_length=6)
    selected: list[str] = Field(default=[], max_length=20)
    consent: bool = False


@router.post("/{cid}/analysis")
def analysis(cid: str, body: Analysis, db: DB, user: Actor):
    require_legal(user)
    if cid == "portfolio":
        require(
            body.consent and body.mode == "Недельная сводка",
            "Подтвердите анализ обезличенных итогов",
        )
        result = reports.weekly_ai(db, user)
        audit(db, user.id, None, "court_ai", "portfolio", "weekly")
    else:
        obj = get_case(db, user, cid, True)
        require(
            body.consent
            and obj.card["privacy"] == "Обычный"
            and obj.card["category"] != "Трудовой спор",
            "ИИ закрыт для этого дела",
        )
        docs = [
            get_entry(db, obj, k, user, "Документ") for k in dict.fromkeys(body.files)
        ]
        require(not any(x.info["private"] for x in docs), "Закрытые файлы недопустимы")
        chosen = [
            x
            for x in records(db, obj)
            if x.id in body.selected and x.state != "Отменено"
        ]
        require(
            len(chosen) == len(set(body.selected)), "Перепроверьте выбранные материалы"
        )
        result = reports.analyze(db, user, obj, body, docs, chosen)
        db.add(
            CourtEntry(
                kind="ИИ",
                author=user.id,
                case_id=cid,
                info={
                    "title": body.mode,
                    "note": result["answer"],
                    "mode": body.mode,
                    "result": result,
                    "sources": body.files,
                },
            )
        )
    db.commit()
    return result
