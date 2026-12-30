"""Фиксация целой редакции под блокировкой документа. Печать не меняет статус."""

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo
from fastapi import HTTPException
from sqlalchemy import select
from ..models import OfficeDocType, OfficeDocRevision, User, LegalEntity, OfficeSigner
from . import office, work_links


def msk_time(value):
    if not value:
        return "время не указано"
    at = datetime.fromisoformat(value).astimezone(ZoneInfo("Europe/Moscow"))
    return at.strftime("%d.%m.%Y %H:%M МСК")


def validate(db, doc):
    t = db.get(OfficeDocType, doc.doc_type_id)
    links = work_links.read(db, doc)
    required = {
        "recipient": (doc.recipient_id, "адресат"),
        "client": (
            doc.client_id
            or doc.counterparty
            or any(x.object_type == "factory" for x in links),
            "контрагент",
        ),
        "contract": (doc.contract_id, "договор"),
        "amount": (doc.amount and doc.amount > 0, "сумма"),
        "deal_or_contract": (doc.contract_id or doc.deal_ids, "сделка или договор"),
        "planned": ((doc.financial_details or {}).get("planned"), "новый срок или плановая дата"),
        "file": (any(f["kind"] == "attachment" for f in doc.files), "приложение"),
    }
    missing = [required[k][1] for k in t.required_fields if not required[k][0]]
    if not doc.body.strip() and not any(
        f["kind"] in ("original", "draft") for f in doc.files
    ):
        missing.append("текст или основной файл")
    if not doc.subject.strip():
        missing.append("тема")
    if missing:
        raise HTTPException(422, "Нужно заполнить: " + ", ".join(missing))


def freeze(db, doc, user, reason):
    validate(db, doc)
    doc.revision_no += 1
    payload = {
        k: getattr(doc, k)
        for k in (
            "entity_id",
            "doc_type_id",
            "department",
            "recipient_id",
            "signer_id",
            "subject",
            "body",
            "created_by",
            "currency",
            "financial_details",
            "files",
            "visibility",
            "urgent",
            "counterparty",
        )
    }
    payload.update(
        amount=str(doc.amount) if doc.amount is not None else None,
        links=[
            dict(kind=x.object_type, id=x.object_id, primary=x.is_primary)
            for x in work_links.read(db, doc)
        ],
    )
    db.add(
        OfficeDocRevision(
            doc_id=doc.id,
            revision_no=doc.revision_no,
            snapshot=payload,
            reason=reason,
            created_by=user.id,
        )
    )
    office.hist(doc, user.id, "revision", f"Редакция {doc.revision_no}: {reason}")


def revisions(db, doc):
    return db.scalars(
        select(OfficeDocRevision)
        .where(OfficeDocRevision.doc_id == doc.id)
        .order_by(OfficeDocRevision.revision_no.desc())
    ).all()


def pdf(db, doc, user):
    from docx import Document
    from docx.shared import Cm, Pt
    from .office_letter import docx_to_pdf

    def name(uid):
        person = db.get(User, uid) if uid else None
        return person.display_name if person else "не указан"

    def clean(value):
        return "".join(c for c in str(value) if c in "\n\t" or ord(c) >= 32)

    data = office.serialize(db, doc, user, full=True)
    out = Document()
    section = out.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin, section.right_margin = Cm(2.5), Cm(2)
    out.styles["Normal"].font.size = Pt(11)
    out.styles["Normal"].font.name = "DejaVu Sans"
    section.header.paragraphs[0].text = clean(db.get(LegalEntity, doc.entity_id).name)
    label = doc.number or "Проект № " + doc.id[:8]
    section.footer.paragraphs[0].text = (
        label + "    •    " + data["status_title"] + "    •    Внутренний документ"
    )
    out.add_heading(clean(data["kind_title"]), 0)
    out.add_paragraph(
        label
        + " от "
        + (doc.reg_date or doc.created_at.date()).strftime("%d.%m.%Y")
        + " · "
        + data["status_title"]
    )
    if doc.confidential:
        out.add_paragraph("Конфиденциально").runs[0].bold = True
    out.add_paragraph(
        clean(
            "От: "
            + name(doc.created_by)
            + "  "
            + doc.department
            + "\nКому: "
            + name(doc.recipient_id)
        )
    )
    out.add_heading(clean(doc.subject or "Без темы"), 1)
    out.add_paragraph(clean(doc.body or "Содержание приведено в основном файле."))
    for link in data["links"]:
        out.add_paragraph(clean(link["label"]))
    if doc.amount is not None:
        out.add_paragraph(f"Сумма: {doc.amount:.2f} {doc.currency}").runs[0].bold = True
    for k, title in {
        "vat": "В том числе НДС",
        "article": "Статья",
        "planned": "Плановая дата",
        "reason": "Обоснование",
    }.items():
        if doc.financial_details.get(k):
            out.add_paragraph(clean(title + ": " + str(doc.financial_details[k])))
    if doc.files:
        out.add_heading("Файлы", 2)
        for f in doc.files:
            out.add_paragraph(clean(f["name"]), style="List Bullet")
    out.add_heading("Лист согласования", 2)
    a = doc.approval or {}
    for group in [*a.get("rounds", []), a]:
        if not group.get("steps"):
            continue
        out.add_paragraph(
            clean(f"Раунд {group.get('round', 1)}: {group.get('name', '')}")
        ).runs[0].bold = True
        for step in group["steps"]:
            person = name(step.get("by") or step.get("user_id"))
            out.add_paragraph(
                clean(
                    " · ".join(
                        filter(
                            None,
                            [
                                person,
                                office.STEP_STATUS.get(step["status"], step["status"]),
                                msk_time(step["at"]) if step.get("at") else "",
                                step.get("comment"),
                            ],
                        )
                    )
                )
            )
    if a.get("bypassed"):
        out.add_paragraph(
            clean("Подписано ЗГД без согласования. " + a["bypassed"].get("reason", ""))
        )
    if doc.sign_method == office.AUTHOR_SIGN:
        confirmed = a.get("author_confirmed") or {}
        out.add_paragraph(
            clean(
                "Подтверждено автором при отправке: "
                + name(confirmed.get("by"))
                + " · "
                + msk_time(confirmed.get("at"))
            )
        )
    elif doc.signed_on:
        out.add_paragraph(
            clean(
                f"Подписано: {db.get(OfficeSigner, doc.signer_id).full_name}, {doc.signed_on:%d.%m.%Y}"
            )
        )
    else:
        out.add_paragraph("Документ не подписан")
    with TemporaryDirectory(prefix="work-print-") as tmp:
        file = Path(tmp) / "document.docx"
        out.save(file)
        return Path(docx_to_pdf(str(file), tmp)).read_bytes()
