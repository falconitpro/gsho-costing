"""Аналитика только по доступному портфелю. Сводка для модели без идентификаторов."""

import json
from collections import Counter, defaultdict
from datetime import timedelta

from sqlalchemy import select

from ..core import clock
from ..models import (
    Contract,
    ContractClaim,
    CourtCase,
    CourtEntry,
    CourtRecord,
    NotificationLog,
    User,
)
from . import court_ai, legal_contracts
from . import court_economy as ec
from .court_control import access
from .court_register import require
from .finance import obligations

MODES = {
    "Наш юрист": "Построй основную и альтернативную стратегию, матрицу бремени доказывания, найди пробелы и противоречия, предложи поручения.",
    "Юрист оппонента": "Атакуй нашу позицию, перечисли сильнейшие возражения и контрдоказательства.",
    "Судья": "Проведи репетицию заседания: нейтральные вопросы, критичные факты и возможные ответы обеих сторон.",
    "Руководитель": "Сравни риски, стоимость, сроки и переговоры. Какие решения требуются?",
    "Подготовить документ": "Подготовь проект по указанному виду: реквизиты, обоснование, просительная часть, опись. Пропуски обозначь [указать].",
    "Критическая проверка": "Как независимый рецензент проверь выбранный проект, доводы, приложения, полномочия и уязвимости. Не считай проект доказательством.",
    "Бездействие пристава": "Составь хронологию исполнения, периоды без движения, основания для проверки и проект жалобы.",
    "Компания": "Оцени риски компании при банкротстве, требования управляющего и защиту третьего лица.",
    "Руководители": "Отдельно разбери риск субсидиарной ответственности руководителей и способы защиты.",
    "Связанные лица": "Проверь цепочку сделок, взаимосвязь лиц, риск оспаривания и доказательства рыночности.",
    "Уроки дела": "Определи первопричину и предложи изменения договора и процесса, только как предложения.",
}


@court_ai.safe
def analyze(db, user, obj, body, docs, chosen):
    require(
        body.mode in MODES and (docs or chosen or body.question.strip()),
        "Укажите задачу или выберите материалы",
    )
    if body.mode == "Критическая проверка":
        require(
            docs or any(r.kind == "paper" for r in chosen), "Выберите проект или файл"
        )
    sources = {}
    partial = False
    for i, r in enumerate(chosen, 1):
        data = {
            k: v
            for k, v in r.data.items()
            if k
            not in (
                "transaction",
                "files",
                "against",
                "poa",
                "parent",
                "related",
                "paid",
                "reviewers",
                "submitted",
                "snapshot",
            )
        }
        value = json.dumps(data, ensure_ascii=False)
        size = 40000 // len(chosen)
        sources[f"З{i} v{r.version}"] = value[:size]
        partial |= len(value) > size
    for i, d in enumerate(docs, 1):
        value, limited = court_ai.extract(db, user, d.info["name"], d.original)
        size = 32000 // len(docs)
        sources[f"Д{i} v{d.info['version']}"] = value[:size]
        partial |= limited or len(value) > size
    if body.question:
        sources["Задание юриста"] = body.question
    result = court_ai.call(db, user, sources, "legal_review", MODES[body.mode])
    result.update(
        partial=partial,
        materials=[
            {"id": r.id, "version": r.version, "title": r.data["title"]} for r in chosen
        ]
        + [
            {"id": d.id, "version": d.info["version"], "title": d.info["title"]}
            for d in docs
        ],
    )
    return result


def alerts(db, obj, rows):
    out = []
    for r in rows:
        d = r.data
        if r.kind == "proof" and (d["strength"] != "Подтверждено" or d["against"]):
            out.append("Пробел или противоречие: " + d["title"])
        if (
            r.kind == "payment"
            and r.state == "Подтверждено"
            and not ec.paid(db, obj, r)
        ):
            out.append("Сверьте банковский факт: " + d["title"])
        if r.kind == "writ" and d["state"].startswith("Предъявлен"):
            last = max(
                [d["filed"]]
                + [
                    a.data["day"]
                    for a in rows
                    if a.kind == "action" and a.data["parent"] == r.id
                ]
            )
            if last < (clock.today() - timedelta(days=30)).isoformat():
                out.append("Более 30 дней без записи о движении: " + d["title"])
        if r.kind == "writ" and d["state"] == "Возвращён" and not d["due"]:
            out.append("Проверьте срок повторного предъявления: " + d["title"])
        if r.kind == "paper" and r.office_id:
            from ..models import OfficeDoc

            doc = db.get(OfficeDoc, r.office_id)
            if doc and doc.sent_on and not doc.delivered_on:
                out.append("Сверьте подтверждение получения: " + d["title"])
    return out


def calendar(db, user, deal=""):
    out = []
    for r, c in db.execute(
        select(CourtRecord, CourtCase)
        .join(CourtCase)
        .where(CourtRecord.kind == "scenario", CourtRecord.state == "Подтверждено")
    ):
        d = r.data
        if (
            c.card["parent"]
            or c.card["stage"] == "Архив"
            or not access(c, user.id, user.roles)
            or not ec.is_finance(db, user, c)
        ):
            continue
        if deal and not any(
            o["deal"] == deal for o in ec.contract_context(db, user, c)
        ):
            continue
        out.append(
            dict(
                cid=c.id,
                number=c.card["number"],
                currency=c.card["currency"],
                day=d["day"],
                direction=d["direction"],
                title=d["title"],
                **ec.scenario(d),
            )
        )
    return sorted(out, key=lambda x: x["day"])


def portfolio(db, user):
    now = clock.now()
    cases = {
        c.id: c
        for c in db.scalars(select(CourtCase))
        if access(c, user.id, user.roles) == "edit"
    }
    rows = defaultdict(list)
    for r in db.scalars(
        select(CourtRecord).where(
            CourtRecord.case_id.in_(cases.keys()), CourtRecord.state != "Отменено"
        )
    ):
        rows[r.case_id].append(r)
    load = Counter()
    opponents = Counter()
    causes = Counter()
    signals = []
    lessons = []
    figures = defaultdict(Counter)
    stats = Counter()
    for e in db.scalars(
        select(CourtEntry).where(
            CourtEntry.case_id.in_(cases.keys()),
            CourtEntry.due.is_not(None),
            CourtEntry.closed.is_(False),
        )
    ):
        if e.due <= now + timedelta(days=7):
            label = "Просрочено" if e.due < now else "На 7 дней"
            stats[label] += 1
            signals.append(
                {
                    "id": e.case_id,
                    "text": label + ": " + e.info["title"] + " · " + e.info["day"],
                }
            )
    for cid, c in cases.items():
        data = c.card
        if c.updated_at >= now - timedelta(days=7):
            stats["Изменены за неделю"] += 1
        if data["stage"] != "Архив":
            stats["В работе"] += 1
            load[c.owner] += 1
            if data["risk"] == "Высокий":
                stats["Высокий риск"] += 1
                signals.append({"id": cid, "text": "Высокий риск: " + data["opponent"]})
            signals.extend({"id": cid, "text": t} for t in alerts(db, c, rows[cid]))
        for r in rows[cid]:
            if r.kind == "lesson":
                causes[r.data["cause"]] += 1
                lessons.append(
                    dict(
                        id=cid,
                        **{
                            k: r.data[k]
                            for k in ("cause", "title", "outcome", "prevent")
                        },
                    )
                )
        if data["parent"]:
            continue
        opponents[data["opponent"].strip().casefold()] += 1
        for side, tot in ec.totals(db, c, rows[cid]).items():
            figures[side + " · " + data["currency"]].update(
                {k: ec.num(v) for k, v in tot.items()}
            )
    for claim in db.scalars(
        select(ContractClaim).where(
            ContractClaim.answer_due < clock.today(),
            ContractClaim.answer_on.is_(None),
            ContractClaim.status.in_(("sent", "received")),
        )
    ):
        contract = db.get(Contract, claim.contract_id)
        if contract and legal_contracts.can_see(db, user, contract):
            signals.append(
                {
                    "text": f"Нет ответа в срок: претензия {claim.number}, договор {contract.number}",
                    "claim": claim.id,
                }
            )
    if ec.can_read(user):
        debts = obligations.query(
            db,
            ec.Visibility(db, user),
            obligations.ObligationFilter(
                as_of=clock.today(), status="open", limit=None
            ),
        )
        for d in debts["items"]:
            if (d["days_overdue"] or 0) > 0 and ec.num(d["remaining"]) > 0:
                signals.append(
                    {
                        "text": f"Просрочка {d['days_overdue']} дн. · {d['counterparty']['name']} · {d['remaining']} {d['currency']}"
                    }
                )
    return {
        "load": load,
        "opponents": {k: v for k, v in opponents.most_common() if v > 1},
        "causes": causes,
        "signals": signals,
        "lessons": lessons,
        "stats": stats,
        "figures": {
            k: {a: ec.money(b) for a, b in v.items()} for k, v in figures.items()
        },
    }


@court_ai.safe
def weekly_ai(db, user):
    data = portfolio(db, user)
    summary = {k: data[k] for k in ("stats", "causes")}
    summary["Повторные оппоненты"] = len(data["opponents"])
    summary["Нагрузка без имён"] = sorted(data["load"].values())
    return court_ai.call(
        db,
        user,
        {"Показатели": json.dumps(summary, ensure_ascii=False)},
        "legal_review",
        "Недельный доклад ЗГД: состояние портфеля, неделя изменений, ближайшие 7 дней, перекос нагрузки, причины и решения. Не придумывай динамику.",
    )


def weekly_notice(db, now=None):
    now = now or clock.now()
    if now.weekday() != 0 or now.hour < 9:
        return
    for u in db.scalars(select(User).where(User.is_active.is_(True))):
        if "gd" not in u.roles and "lawyer" not in u.roles:
            continue
        if db.scalar(
            select(NotificationLog.id).where(
                NotificationLog.user_id == u.id,
                NotificationLog.event == "court_week",
                NotificationLog.at
                >= now.replace(hour=0, minute=0, second=0, microsecond=0),
            )
        ):
            continue
        if not db.scalar(
            select(User.id).where(User.id == u.id).with_for_update(skip_locked=True)
        ):
            continue
        if db.scalar(
            select(NotificationLog.id).where(
                NotificationLog.user_id == u.id,
                NotificationLog.event == "court_week",
                NotificationLog.at
                >= now.replace(hour=0, minute=0, second=0, microsecond=0),
            )
        ):
            continue
        count = sum(
            1
            for c in db.scalars(select(CourtCase))
            if access(c, u.id, u.roles) == "edit"
            and c.card["stage"] != "Архив"
            and ("gd" in u.roles or u.id == c.card["lead"])
        )
        if count:
            db.add(
                NotificationLog(
                    user_id=u.id,
                    channel="app",
                    event="court_week",
                    at=now,
                    status="sent",
                    popup=True,
                    text=f"Судебные дела в работе под вашим руководством: {count}. Проверьте недельную сводку.",
                    link="/legal?tab=courts&report=1",
                )
            )
