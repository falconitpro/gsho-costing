"""Процессуальные документы: проверка, снимок согласованной редакции, выдача DOCX."""

from datetime import date
from io import BytesIO

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from sqlalchemy import select

from ..core import clock
from ..models import CourtEntry, LegalEntity, OfficeDoc, PowerOfAttorney
from . import legal_poa, office
from .court_register import require


def powers(db, user, obj):
    if (
        not (user.can("legal_profiles") or user.can("legal_docs"))
        or not obj.card["entity"]
    ):
        return []
    return [
        {
            "id": p.id,
            "name": f"{p.number} · {p.attorney.get('full_name', '')} · до {p.valid_to or 'не указано'} · {p.status}",
            "scope": "; ".join(str(x.get("text", "")) for x in p.powers or []),
        }
        for p in db.scalars(
            select(PowerOfAttorney).where(
                PowerOfAttorney.entity_id == obj.card["entity"]
            )
        )
    ]


def issues(db, obj, d):
    problems = []
    if not obj.card["entity"]:
        problems.append("Не выбрана компания группы")
    if not d["checked"]:
        problems.append("Не подтверждена комплектность")
    if not d["files"] and d["title"] in (
        "Исковое заявление",
        "Встречный иск",
        "Апелляционная жалоба",
        "Кассационная жалоба",
    ):
        problems.append("Не приложены документы")
    if d["poa"]:
        p = db.get(PowerOfAttorney, d["poa"])
        on = max(
            clock.today(), date.fromisoformat(d["due"]) if d["due"] else clock.today()
        )
        if (
            not p
            or p.entity_id != obj.card["entity"]
            or p.status != "active"
            or not p.issued_on
            or p.issued_on > clock.today()
            or not p.valid_to
            or p.valid_to < on
            or p.revoked_at
        ):
            problems.append("Доверенность не действует на дату проверки или подачи")
        elif (
            p.attorney.get("full_name")
            and p.attorney["full_name"].strip().casefold()
            != d["signer"].strip().casefold()
        ):
            problems.append("ФИО представителя не совпадает с подписантом")
    for fid in d["files"]:
        e = db.get(CourtEntry, fid)
        if (
            not e
            or e.case_id != obj.id
            or e.kind != "Документ"
            or e.info.get("private")
        ):
            problems.append("Недоступно приложение")
    if any(
        mark in d[k]
        for k in ("facts", "request", "parties", "signer", "authority")
        for mark in ("___", "[указать]", "[заполнить]")
    ):
        problems.append("Остались незаполненные поля")
    return problems


def snapshot(db, obj, d):
    entity = db.get(LegalEntity, obj.card["entity"]) if obj.card["entity"] else None
    names = []
    for fid in d["files"]:
        info = db.get(CourtEntry, fid).info
        names.append(f"{info['title']} ({info['name']}, версия {info['version']})")
    p = db.get(PowerOfAttorney, d["poa"]) if d["poa"] else None
    return {
        "entity": entity.name if entity else "",
        "number": obj.card["number"],
        "attachments": names,
        "power": f"Доверенность № {p.number} от {p.issued_on}" if p else "",
    }


def blocks(d, snap):
    return [
        d["addressee"],
        snap["entity"],
        d["parties"],
        "Дело № " + snap["number"] if snap["number"] else "",
        d["title"],
        d["facts"],
        "Условия соглашения"
        if d["title"] == "Мировое соглашение"
        else "Просительная часть",
        d["request"],
        "Приложения" if snap["attachments"] else "",
        *[f"{i}. {name}" for i, name in enumerate(snap["attachments"], 1)],
        d["authority"],
        snap["power"],
        "Подпись __________________     " + d["signer"],
        "Дата __________________",
    ]


def word(db, obj, r):
    doc = Document()
    legal_poa._setup(doc)
    approved = r.state in ("Согласовано", "В документообороте")
    if not approved:
        doc.sections[0].header.paragraphs[0].text = "ПРОЕКТ · НЕ СОГЛАСОВАНО"
    snap = r.data.get("snapshot") or snapshot(db, obj, r.data)
    for i, line in enumerate(blocks(r.data, snap)):
        if not line:
            continue
        p = doc.add_paragraph()
        p.add_run(line).bold = i in (4, 6, 8)
        if i < 4:
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        if i == 4:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def handoff(db, user, obj, r):
    require(
        user.can("office", 2)
        and obj.card["privacy"] == "Обычный"
        and obj.card["category"] != "Трудовой спор",
        "Нужны права на создание исходящих и обычный уровень доступа",
    )
    require(
        not r.office_id and r.state == "Согласовано", "Нужна согласованная редакция"
    )
    require(
        not issues(db, obj, r.data), "Повторно проверьте полномочия и комплектность"
    )
    snap = r.data["snapshot"]
    require(
        snapshot(db, obj, r.data) == snap,
        "После согласования изменились реквизиты. Подготовьте новую редакцию",
    )
    doc = OfficeDoc(
        entity_id=obj.card["entity"],
        kind="out",
        journal=office.journal_of("out"),
        status="draft",
        created_by=user.id,
        subject=r.data["title"] + " " + snap["number"][:150],
        counterparty=r.data["addressee"][:255],
        body="\n\n".join(x for x in blocks(r.data, snap) if x),
        confidential=True,
        needs_reply=False,
        attachments_count=len(r.data["files"]),
        note="Сверить с согласованной редакцией и приложить оригиналы из судебного досье. Отправка не выполнена.",
    )
    db.add(doc)
    db.flush()
    office.hist(doc, user.id, "draft", "Передано из судебного досье без приложений")
    r.office_id = doc.id
    r.state = "В документообороте"
