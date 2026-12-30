"""Канцелярия (D-128): журналы, номера, сроки, видимость, связь со сделками.

Номер: <код юр. лица>-<журнал>-<год>-<порядковый>, например РФ-ВХ-2026-0001, КГ-ИСХ-2026-0003, РФ-ПР-ОД-2026-0012.
Исходящее получает номер при регистрации до подписи либо одновременно с ней. Номер не меняется и не
пропускается: отменённый документ остаётся в журнале с отметкой «отменён».
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser
from ..core.roles import Role
from ..core.workflow import add_business_days
from ..models import Client, Deal, FeedEntry, LegalEntity, OfficeCounter, OfficeDoc, OfficeRoute, OfficeSigner, User
from ..core.clock import today as msk_today

KINDS = {"in": "Входящее письмо", "out": "Исходящее письмо", "order": "Приказ", "directive": "Распоряжение",
         "memo": "Служебная записка", "internal": "Внутренний документ"}
ORDER_CATEGORIES = {"od": "по основной деятельности", "hr": "по личному составу", "ah": "по административно-хозяйственным вопросам"}
INTERNAL_CATEGORIES = {"regulation": "положение", "instruction": "инструкция", "act": "акт", "protocol": "протокол", "other": "другое"}
LETTER_TYPES = {"request": "запрос", "claim": "претензия", "complaint": "рекламация", "gov": "запрос госоргана", "notice": "уведомление",
                "other": "прочее"}
# Источник поступления (входящее) / способ отправки (исходящее) — обязательный реквизит регистрации (D-131).
CHANNELS = {"email": "электронная почта", "edo": "ЭДО (Диадок, СБИС…)", "post": "Почта России — простое", "post_reg": "Почта России — заказное / с уведомлением",
            "courier": "курьер / экспресс-доставка", "hand": "нарочно (лично)", "portal": "портал / личный кабинет заказчика",
            "messenger": "мессенджер (WeCom, WhatsApp, Telegram)", "fax": "факс", "phone": "телефонограмма"}
# Какой уточняющий реквизит просим для источника: адрес отправителя, трек-номер, номер в ЭДО и т. п.
CHANNEL_DETAIL = {"email": "адрес e-mail отправителя", "edo": "оператор и № документа в ЭДО", "post": "", "post_reg": "почтовый идентификатор (трек)",
                  "courier": "служба и № накладной", "hand": "кто передал", "portal": "портал / № обращения", "messenger": "мессенджер и отправитель",
                  "fax": "номер факса", "phone": "кто передал, телефон"}
STATUSES = {"draft": "черновик", "review": "на рассмотрении", "approval": "на согласовании", "approved": "согласовано", "registered": "зарегистрировано", "assigned": "назначен исполнитель", "in_work": "в работе",
            "signed": "подписано", "sent": "отправлено", "in_force": "действует", "closed": "закрыто", "cancelled": "отменено",
            "superseded": "заменено"}
SIGN_METHODS = {"manual": "собственноручно", "facsimile": "факсимиле", "eds": "электронная подпись"}
AUTHOR_SIGN = "author"   # D-354: записку подтверждает автор при отправке; в справочнике подписантов этого способа нет
RESOLUTION_KINDS = {"execute": "к исполнению", "info": "к сведению", "file": "в дело"}
# Сроки ответа по умолчанию (решение владельца 21.11.2026), рабочие дни по производственному календарю РФ
DUE_DAYS = {"request": 2, "claim": 5, "complaint": 5}
# D-339: версии документа — номер первой версии + «/N»
VERSIONABLE = ("out", "order", "directive", "memo", "internal")
VERSION_MODES = {"replace": "взамен", "supplement": "дополнение"}
VERSION_FROM = ("registered", "signed", "sent", "in_force", "closed")   # от каких статусов можно выпустить версию
VERSION_PENDING = ("draft", "approval", "approved", "registered")      # версия ещё не подписана
DEFAULT_PREFIX = {"ru": "РФ", "kg": "КГ", "cn": "КН"}
OPEN = ("registered", "review", "assigned", "in_work")


def is_open(doc: OfficeDoc) -> bool:
    return doc.kind != "out" and doc.status in OPEN


def reply_reference(parent: OfficeDoc) -> tuple[str, Optional[date]]:
    """Не смешивать дату регистрации у нас с номером отправителя."""
    if parent.sender_number.strip():
        return parent.sender_number.strip(), parent.sender_date
    return parent.number, parent.reg_date


def journal_of(kind: str, category: str = "") -> str:
    if kind == "in":
        return "ВХ"
    if kind == "out":
        return "ИСХ"
    if kind == "order":
        return {"od": "ПР-ОД", "hr": "ПР-К", "ah": "ПР-АХ"}.get(category, "ПР-ОД")
    if kind == "directive":
        return "РП"
    if kind == "memo":
        return "СЗ"
    return "ВН"


def prefix_of(e: LegalEntity) -> str:
    return (e.doc_prefix or DEFAULT_PREFIX.get(e.code, e.code.upper()))[:8]


def default_due(letter_type: str, start: Optional[date] = None) -> Optional[date]:
    n = DUE_DAYS.get(letter_type)
    return add_business_days(start or msk_today(), n) if n else None


def allocate_number(db: Session, doc: OfficeDoc, on: Optional[date] = None) -> None:
    """Номер под блокировкой строки счётчика (SELECT … FOR UPDATE): два одновременных запроса не получат один номер."""
    if doc.number:
        return
    on = on or msk_today()
    if (doc.version or 1) > 1 and doc.version_of_id:   # D-339: версия — номер первой версии + «/N», счётчик журнала не расходуется
        root = db.get(OfficeDoc, doc.version_of_id)
        if root is None or not root.number:
            raise ValueError("первая версия документа без номера")
        doc.journal, doc.year, doc.seq, doc.reg_date = root.journal, root.year, root.seq, on
        doc.number = f"{root.number}/{doc.version}"
        return
    ent = db.get(LegalEntity, doc.entity_id)
    journal = journal_of(doc.kind, doc.category)
    if doc.doc_type_id:
        from ..models import OfficeDocType
        journal = db.get(OfficeDocType, doc.doc_type_id).journal
    stmt = select(OfficeCounter).where(OfficeCounter.entity_id == doc.entity_id, OfficeCounter.journal == journal, OfficeCounter.year == on.year)
    if db.get_bind().dialect.name == "postgresql":
        # Даже два первых документа года должны дождаться одного и того же счётчика.
        db.execute(insert(OfficeCounter).values(entity_id=doc.entity_id, journal=journal, year=on.year, seq=0)
                   .on_conflict_do_nothing(constraint="uq_office_counter"))
        stmt = stmt.with_for_update()
    c = db.scalars(stmt).first()
    if c is None:
        c = OfficeCounter(entity_id=doc.entity_id, journal=journal, year=on.year, seq=0)
        db.add(c)
        db.flush()
    c.seq += 1
    doc.journal, doc.year, doc.seq, doc.reg_date = journal, on.year, c.seq, on
    doc.number = f"{prefix_of(ent)}-{journal}-{on.year}-{c.seq:04d}"


def version_root_id(doc: OfficeDoc) -> str:
    return doc.version_of_id or doc.id


def version_chain(db: Session, doc: OfficeDoc) -> list[OfficeDoc]:
    root = version_root_id(doc)
    rows = db.scalars(select(OfficeDoc).where((OfficeDoc.id == root) | (OfficeDoc.version_of_id == root))).all()
    return sorted(rows, key=lambda d: d.version or 1)


_GENITIVE = {"out": "исх.", "order": "приказа", "directive": "распоряжения", "memo": "служебной записки", "internal": "документа"}


def version_line(db: Session, doc: OfficeDoc) -> str:
    """«Взамен исх. № … от …» / «В дополнение к исх. № … от …» — для бланка и карточки."""
    if not doc.prev_version_id or doc.version_mode not in VERSION_MODES:
        return ""
    prev = db.get(OfficeDoc, doc.prev_version_id)
    if prev is None or not prev.number:
        return ""
    what = _GENITIVE.get(doc.kind, "документа")
    when = f" от\u00a0{prev.reg_date:%d.%m.%Y}" if prev.reg_date else ""   # дата не отрывается от «от» при переносе
    if doc.version_mode == "replace":
        return f"Взамен {what} №\u00a0{prev.number}{when}"
    return f"В дополнение к {what} №\u00a0{prev.number}{when}"


def hist(doc: OfficeDoc, user_id: Optional[str], action: str, note: str = "") -> None:
    doc.history = [*(doc.history or []), {"at": datetime.now(timezone.utc).isoformat(), "by": user_id, "action": action, "note": note}]


def is_editor(user: CurrentUser, doc: Optional[OfficeDoc] = None) -> bool:
    if doc is not None and doc.pay_restricted:   # D-209: приказ с оплатой труда ведут ЗГД, ФД, бухгалтер по зарплате
        return user.can("hr_payroll", 2)
    if doc is not None and doc.kind == "order" and doc.category == "hr":
        return user.can("office_hr", 2)
    return user.can("office", 2)


def in_route(doc: OfficeDoc, user: CurrentUser) -> bool:
    """Согласующий (сотрудник или по роли) — видит документ, пока он в маршруте и после."""
    roles = {r.value for r in user.roles}
    return any(st.get("user_id") == user.id or (st.get("role") in roles) or st.get("by") == user.id for st in (doc.approval or {}).get("steps", []))


def has_scan(doc: OfficeDoc) -> bool:
    """D-129: у письма есть скан или исходный файл (обязателен: входящее — до назначения исполнителя, исходящее — до отправки)."""
    return any(f.get("kind") in ("scan", "original") for f in (doc.files or []))


def acked_by(doc: OfficeDoc, user_id: str) -> Optional[dict]:
    return next((a for a in doc.acks or [] if a.get("user_id") == user_id), None)


def can_see(user: CurrentUser, doc: OfficeDoc) -> bool:
    if doc.doc_type_id and doc.kind in ("memo", "internal") and not doc.pay_restricted:
        from sqlalchemy.orm import object_session
        db = object_session(doc)
        if (user.id in (doc.created_by, doc.recipient_id, doc.executor_id)
                or user.id in (doc.co_executor_ids or []) or in_route(doc, user)
                or (doc.visibility != "members" and user.id in (doc.viewer_ids or []))
                or (doc.status in ("signed", "in_force", "closed") and acked_by(doc, user.id))):
            return True
        if db and doc.signer_id:
            signer = db.get(OfficeSigner, doc.signer_id)
            if signer and signer.user_id == user.id:
                return True
        if doc.visibility == "secret" or doc.confidential:
            return user.can("work_secret")
        if db and user.can("work_department") and doc.department:
            me = db.get(User, user.id)
            if me and (me.contacts or {}).get("department") == doc.department:
                return True
        return user.can("work_all")
    if doc.pay_restricted and not user.can("hr_payroll"):
        from sqlalchemy.orm import object_session
        from .hr_orders_access import order_employee
        if doc.status not in ("signed", "in_force", "closed") or not acked_by(doc, user.id):
            return False
        db = object_session(doc)
        return bool(db and order_employee(db, doc.id) == user.id)
    if acked_by(doc, user.id) is not None and doc.status in ("signed", "in_force", "closed"):   # D-140: кого ознакомить — видит документ
        return True
    if doc.pay_restricted:   # D-209: оплата труда, премии и другие денежные кадровые документы — только с доступом к оплате труда
        return user.can("hr_payroll")
    if user.id in (doc.viewer_ids or []):   # D-209: выбран при формировании «кто ещё видит»
        return True
    if doc.confidential and not (user.can("office", 2) or user.id in (doc.executor_id, doc.created_by) or user.id in (doc.co_executor_ids or [])
                                 or in_route(doc, user)):
        return False
    if doc.kind == "order" and doc.category == "hr":
        return user.can("office_hr") or user.id in (doc.executor_id, doc.created_by) or in_route(doc, user)
    if user.can("office"):
        return True
    return user.id in (doc.executor_id, doc.created_by, doc.reviewer_id) or user.id in (doc.co_executor_ids or []) or in_route(doc, user)


def is_memo(doc: OfficeDoc) -> bool:
    """D-354: записка из «Внутренних документов» — номер после последней визы. Прежние записки идут старым порядком."""
    return doc.kind == "memo" and bool(doc.doc_type_id)


def status_title(doc: OfficeDoc) -> str:
    if doc.status == "signed" and doc.sign_method == AUTHOR_SIGN:
        return "согласовано, номер присвоен"
    return STATUSES.get(doc.status, doc.status)


def signer_ok(s: OfficeSigner, on: date) -> bool:
    return s.is_active and (s.valid_from is None or s.valid_from <= on) and (s.valid_to is None or s.valid_to >= on)


def post_to_deals(db: Session, doc: OfficeDoc, user_id: Optional[str]) -> None:
    """Письмо по сделке — в ленту каждой связанной сделки (раздел из карточки письма)."""
    if not doc.deal_ids or doc.kind not in ("in", "out"):
        return
    when = doc.reg_date or msk_today()
    title = f"{'Вх.' if doc.kind == 'in' else 'Исх.'} № {doc.number} от {when:%d.%m.%Y}" + (f" — {doc.subject}" if doc.subject else "")
    for did in doc.deal_ids:
        if db.get(Deal, did) is None:
            continue
        db.add(FeedEntry(deal_id=did, kind="office_in" if doc.kind == "in" else "office_out", direction="in" if doc.kind == "in" else "out",
                         section=doc.deal_section or "", subject=title[:512], counterparty=doc.counterparty, body=doc.summary or "",
                         external_id=f"office:{doc.id}", user_id=user_id, at=datetime.now(timezone.utc)))


def _approval_view(db: Session, doc: OfficeDoc, user: CurrentUser, users: dict[str, User]) -> Optional[dict]:
    a = doc.approval or {}
    if not a.get("steps") and not a.get("bypassed"):
        return None
    from ..core.roles import ROLE_TITLES
    ids = {x for st in a.get("steps") or [] for x in (st.get("user_id"), st.get("by")) if x}
    missing = ids - users.keys()
    if missing:
        users.update((u.id, u) for u in db.scalars(select(User).where(User.id.in_(missing))))
    names = {uid: users[uid].display_name for uid in ids if uid in users}
    mine = is_approver(db, doc, user)
    return {"name": a.get("name", ""), "mode": a.get("mode", "seq"), "round": a.get("round", 1), "started_at": a.get("started_at"),
            "my_step": mine["id"] if mine else None, "bypassed": a.get("bypassed"),
            "steps": [{**st, "who": names.get(st.get("user_id") or "", "") or (f"любой: {ROLE_TITLES.get(Role(st['role']), st['role'])}" if st.get("role") else ""),
                       "by_name": names.get(st.get("by") or "", ""), "status_title": STEP_STATUS.get(st["status"], st["status"])}
                      for st in a.get("steps") or []]}


def serialize(db: Session, doc: OfficeDoc, user: CurrentUser, users: Optional[dict[str, User]] = None, full: bool = False,
              *, signers: Optional[dict[str, OfficeSigner]] = None, entities: Optional[dict[str, LegalEntity]] = None) -> dict:
    users = users or {}
    ex = users.get(doc.executor_id or "") or (db.get(User, doc.executor_id) if doc.executor_id else None)
    sg = signers.get(doc.signer_id) if signers is not None else (db.get(OfficeSigner, doc.signer_id) if doc.signer_id else None)
    rv = users.get(doc.reviewer_id) or (db.get(User, doc.reviewer_id) if doc.reviewer_id else None)
    ent = entities.get(doc.entity_id) if entities is not None else db.get(LegalEntity, doc.entity_id)
    today = msk_today()
    out = {
        "id": doc.id, "entity_id": doc.entity_id, "entity": ent.name if ent else "", "entity_prefix": prefix_of(ent) if ent else "",
        "kind": doc.kind, "kind_title": KINDS.get(doc.kind, doc.kind), "category": doc.category, "number": doc.number,
        "reg_date": doc.reg_date.isoformat() if doc.reg_date else None, "status": doc.status, "status_title": status_title(doc),
        "subject": doc.subject, "summary": doc.summary, "letter_type": doc.letter_type, "channel": doc.channel,
        "counterparty": doc.counterparty, "contact": doc.contact, "sender_number": doc.sender_number,
        "sender_date": doc.sender_date.isoformat() if doc.sender_date else None, "due_on": doc.due_on.isoformat() if doc.due_on else None,
        "overdue": bool(doc.due_on and doc.due_on < today and is_open(doc)),
        "ref_number": doc.ref_number, "ref_date": doc.ref_date.isoformat() if doc.ref_date else None,
        "to_position": doc.to_position or "", "to_name": doc.to_name or "", "letter_executor_id": doc.letter_executor_id,
        "signer_planned": bool(doc.signer_id and not doc.signed_on), "signer_valid": bool(sg and signer_ok(sg, today)),
        "urgent": doc.urgent, "confidential": doc.confidential, "needs_reply": doc.needs_reply, "has_scan": has_scan(doc),
        "pay_restricted": doc.pay_restricted, "viewer_ids": doc.viewer_ids or [], "planned_acks": doc.planned_acks or [],
        "pages": doc.pages, "attachments_count": doc.attachments_count, "address": doc.address, "tracking": doc.tracking,
        "delivered_on": doc.delivered_on.isoformat() if doc.delivered_on else None, "note": doc.note,
        "comments_count": len(doc.comments or []),
        "reviewer_id": doc.reviewer_id, "reviewer": rv.display_name if rv else "",
        "is_reviewer": doc.status == "review" and user.id == doc.reviewer_id,
        "executor_id": doc.executor_id, "executor": ex.display_name if ex else "", "co_executor_ids": doc.co_executor_ids or [],
        "deal_ids": doc.deal_ids or [], "deal_section": doc.deal_section, "contract_id": doc.contract_id, "claim_id": doc.claim_id,
        "client_id": doc.client_id, "client": (lambda c: c.name if c else "")(db.get(Client, doc.client_id) if doc.client_id else None),
        "contact_id": doc.contact_id,
        "reply_to_id": doc.reply_to_id, "signer_id": doc.signer_id, "signer": f"{sg.position} {sg.full_name}".strip() if sg else "",
        "signed_on": doc.signed_on.isoformat() if doc.signed_on else None, "sign_method": doc.sign_method,
        "sent_on": doc.sent_on.isoformat() if doc.sent_on else None, "effective_on": doc.effective_on.isoformat() if doc.effective_on else None,
        "closed_on": doc.closed_on.isoformat() if doc.closed_on else None, "close_note": doc.close_note,
        "files": [{k: f.get(k) for k in ("id", "name", "size", "kind", "at", "facsimile")} for f in (doc.files or [])],
        "can_edit": is_editor(user, doc) or (user.id == doc.created_by and doc.status == "draft"),
        "approval": _approval_view(db, doc, user, users),
        "is_executor": user.id == doc.executor_id or user.id in (doc.co_executor_ids or []),
        "acks_total": len(doc.acks or []), "acks_done": sum(1 for a in doc.acks or [] if a.get("acked_at")),
        "my_ack": (lambda a: None if a is None else {"acked_at": a.get("acked_at")})(acked_by(doc, user.id)),
        "version": doc.version or 1, "version_mode": doc.version_mode or "", "version_reason": doc.version_reason or "",
        "prev_version_id": doc.prev_version_id, "superseded_by_id": doc.superseded_by_id,
    }
    if doc.doc_type_id:
        from ..models import OfficeDocType
        t = db.get(OfficeDocType, doc.doc_type_id)
        out.update(doc_type_id=t.id, kind_title=t.name, recipient_id=doc.recipient_id,
                   department=doc.department, visibility=doc.visibility, created_by=doc.created_by,
                   created_at=doc.created_at.isoformat(), stamp=doc.updated_at.isoformat(),
                   amount=str(doc.amount) if doc.amount is not None else None, currency=doc.currency,
                   financial_details=doc.financial_details, revision_no=doc.revision_no,
                   default_route_id=t.default_route_id, auto_route=bool(doc.kind == "memo" and t.auto_route), own=user.id == doc.created_by,
                   can_sign=bool(sg and sg.user_id == user.id))
    if doc.sign_method == AUTHOR_SIGN:
        author = users.get(doc.created_by or "") or (db.get(User, doc.created_by) if doc.created_by else None)
        out["signer"] = author.display_name if author else ""
    if full:
        deals = [db.get(Deal, d) for d in doc.deal_ids or []]
        out["deals"] = [{"id": d.id, "number": d.number} for d in deals if d is not None]
        out["body"] = doc.body
        out["history"] = doc.history or []
        cu = {u.id: u.display_name for u in db.scalars(select(User).where(User.id.in_([c.get("by") for c in doc.comments or [] if c.get("by")]))).all()} if doc.comments else {}
        out["comments"] = [{**c, "author": cu.get(c.get("by"), "")} for c in doc.comments or []]
        ru = {u.id: u.display_name for u in db.scalars(select(User).where(User.id.in_(
            [x for r in doc.resolutions or [] for x in (r.get("by"), r.get("executor_id"), *(r.get("co") or [])) if x]))).all()} if doc.resolutions else {}
        out["resolutions"] = [{**r, "author": ru.get(r.get("by"), ""), "executor": ru.get(r.get("executor_id") or "", ""),
                               "co_names": [ru.get(x, "") for x in r.get("co") or []], "kind_title": RESOLUTION_KINDS.get(r.get("kind"), "")}
                              for r in doc.resolutions or []]
        out["version_line"] = version_line(db, doc)
        chain = version_chain(db, doc) if (doc.version_of_id or doc.version != 1 or doc.superseded_by_id or
                                           db.scalar(select(OfficeDoc.id).where(OfficeDoc.version_of_id == doc.id).limit(1))) else []
        out["versions"] = [{"id": v.id, "version": v.version or 1, "number": v.number, "status": v.status,
                            "status_title": STATUSES.get(v.status, v.status), "mode": v.version_mode or "",
                            "reason": v.version_reason or "", "reg_date": v.reg_date.isoformat() if v.reg_date else None,
                            "subject": v.subject} for v in chain if can_see(user, v)] if len(chain) > 1 else []
        out["can_version"] = (doc.kind in VERSIONABLE and not (doc.kind == "order" and doc.category == "hr") and bool(doc.number)
                              and doc.status in VERSION_FROM and (is_editor(user, doc) or user.id == doc.created_by)
                              and not any(v.id != doc.id and v.status in VERSION_PENDING and (v.version or 1) > 1 and not v.signed_on
                                          for v in chain))
        replies = db.scalars(select(OfficeDoc).where(OfficeDoc.reply_to_id == doc.id)).all()
        out["replies"] = [{"id": r.id, "number": r.number, "reg_date": r.reg_date.isoformat() if r.reg_date else None,
                           "status": r.status, "subject": r.subject} for r in replies if can_see(user, r)]
        parent = db.get(OfficeDoc, doc.reply_to_id) if doc.reply_to_id else None
        out["reply_to"] = ({"id": parent.id, "number": parent.number, "subject": parent.subject,
                            "reg_date": parent.reg_date.isoformat() if parent.reg_date else None}
                           if parent and can_see(user, parent) else None)
        out["contract"], out["claim"] = links_view(db, doc)
        if doc.doc_type_id:
            from . import work_links
            out["links"] = []
            for link in work_links.read(db, doc):
                k = link.object_type
                option = work_links.item(db, user, k, db.get(work_links.MODELS[k], link.object_id))
                if option:
                    out["links"].append(option)
                else:
                    out["hidden_links"] = True
            out["contract"] = out["claim"] = None
            out["deals"] = []
        au = {u.id: u.display_name for u in db.scalars(select(User).where(User.id.in_([a["user_id"] for a in doc.acks or []]))).all()} if doc.acks else {}
        out["acks"] = sorted([{"user_id": a["user_id"], "name": au.get(a["user_id"], ""), "at": a.get("at"), "acked_at": a.get("acked_at"), "document_hash": a.get("document_hash"), "version": a.get("version")} for a in doc.acks or []],
                             key=lambda a: (a["acked_at"] is not None, a["name"]))
    return out


def links_view(db: Session, doc: OfficeDoc) -> tuple[Optional[dict], Optional[dict]]:
    """D-136: договор и претензия юр. блока — номер и наименование (открывать — по правам юр. блока)."""
    from ..models import Contract, ContractClaim
    c = db.get(Contract, doc.contract_id) if doc.contract_id else None
    cl = db.get(ContractClaim, doc.claim_id) if doc.claim_id else None
    return ({"id": c.id, "number": c.number, "title": c.title, "cp_name": c.cp_name} if c else None,
            {"id": cl.id, "number": cl.number or "черновик", "direction": cl.direction, "contract_id": cl.contract_id} if cl else None)



# ---------------------------------------------------------------- согласование (D-129)

APPROVABLE = ("out", "order", "directive", "memo", "internal")
STEP_STATUS = {"waiting": "ожидает очереди", "pending": "на согласовании", "approved": "согласовано", "rejected": "отклонено",
               "skipped": "не потребовалось — подписано ЗГД без согласования"}


def routes_for(db: Session, doc: OfficeDoc) -> list[OfficeRoute]:
    """Типовые схемы, подходящие документу: вид, вид приказа, юр. лицо."""
    out = []
    for r in db.scalars(select(OfficeRoute).where(OfficeRoute.is_active.is_(True)).order_by(OfficeRoute.name)).all():
        if r.kinds and doc.kind not in r.kinds:
            continue
        if r.categories and doc.category not in r.categories:
            continue
        if r.entity_id and r.entity_id != doc.entity_id:
            continue
        out.append(r)
    return out


def approval_required(db: Session, doc: OfficeDoc) -> bool:
    return any(r.required for r in routes_for(db, doc))


def user_has_role(db: Session, user_id: str, role: str) -> bool:
    u = db.get(User, user_id)
    return bool(u and u.is_active and role in (u.roles or []))


def active_steps(doc: OfficeDoc) -> list[dict]:
    return [s for s in (doc.approval or {}).get("steps", []) if s.get("status") == "pending"]


def is_approver(db: Session, doc: OfficeDoc, user: CurrentUser) -> Optional[dict]:
    """Шаг, который этот сотрудник может согласовать сейчас (сам или по роли; ЗГД — за отсутствующего по замещению — нет, только своё)."""
    if doc.status != "approval":
        return None
    if is_memo(doc) and (doc.approval or {}).get("author_confirmed") and user.id == doc.created_by:
        return None   # D-354: автор не визирует свою записку
    for st in active_steps(doc):
        role = st.get("role")
        if st.get("user_id") == user.id or (role and any(r.value == role for r in user.roles)):
            return st
    return None


def start_steps(steps: list[dict], mode: str) -> list[dict]:
    import uuid as _u
    out = []
    for i, st in enumerate(steps):
        out.append({"id": _u.uuid4().hex[:12], "user_id": st.get("user_id") or None, "role": st.get("role") or None,
                    "title": (st.get("title") or "").strip()[:120], "status": "pending" if (mode == "par" or i == 0) else "waiting",
                    "by": None, "comment": "", "at": None})
    return out


def advance(doc: OfficeDoc) -> bool:
    """После решения: в последовательном порядке открыть следующий шаг; True — все согласовали."""
    a = dict(doc.approval or {})
    steps = [dict(x) for x in a.get("steps", [])]
    if all(x["status"] == "approved" for x in steps):
        a["steps"] = steps
        doc.approval = a
        return True
    if not any(x["status"] == "pending" for x in steps):   # D-355: и при одновременном порядке ЗГД ждёт остальных
        nxt = next((x for x in steps if x["status"] == "waiting"), None)
        if nxt:
            nxt["status"] = "pending"
    a["steps"] = steps
    doc.approval = a
    return False


def without_author(db: Session, steps: list[dict], author_id: str) -> list[dict]:
    """D-354: шаги, которые мог бы согласовать только сам автор записки, пропускаются."""
    out = []
    for st in steps:
        if st.get("user_id") == author_id:
            continue
        if st.get("role"):
            people = step_people(db, st)
            if people == [author_id]:
                continue
        out.append(st)
    return out


def step_people(db: Session, st: dict) -> list[str]:
    """Кого уведомить по шагу: сотрудник или все активные с ролью."""
    if st.get("user_id"):
        return [st["user_id"]]
    if st.get("role"):
        return [u.id for u in db.scalars(select(User).where(User.is_active.is_(True))).all() if st["role"] in (u.roles or [])]
    return []
