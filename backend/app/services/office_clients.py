"""D-336: привязка писем канцелярии к клиенту и контакты из писем.

Входящее и исходящее привязываются к карточке клиента: ответ — к клиенту входящего, иначе по ИНН из текста письма
(с контрольной суммой), иначе по названию без организационно-правовой формы (только однозначное совпадение).
Привязку можно сменить или снять вручную.

Контакт из письма («ФИО, должность» и e-mail из адреса) заводится у клиента автоматически, даже если есть только
фамилия и должность. Тот же человек у этого клиента (по почте или фамилии с совместимыми инициалами) не дублируется:
письмо ссылается на него, пустые должность и почта дополняются. Если почта уже есть у человека другого клиента —
он привязывается к этому клиенту, а не заводится заново. Когда в настройках включено обязательное согласие на
обработку ПДн, контакт автоматически не заводится.
"""
from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Client, ClientContact, ClientContactHistory, ClientContactLink, OfficeDoc
from . import office_ai
from .deal_service import audit

INN_RE = re.compile(r"(?<!\d)(\d{12}|\d{10})(?!\d)")
EMAIL_RE = re.compile(r"[^@\s,;<>()]+@[^@\s,;<>()]+\.[^@\s,;<>()]+")
_WORD = re.compile(r"^[A-ZА-ЯЁ][a-zа-яё'’\-]*\.?(?:[A-ZА-ЯЁ]\.?)*$")


def inns_in_text(*texts: str) -> list[str]:
    flat = re.sub(r"[\s\u00a0]", "", " ".join(t or "" for t in texts))
    flat = re.sub(r"(?<=\d)[\-‑](?=\d)", "", flat)
    return list(dict.fromkeys(x for x in INN_RE.findall(flat) if office_ai.inn_ok(x)))


def match(db: Session, doc: OfficeDoc, inn: str = "") -> tuple[Optional[Client], str]:
    for x in ([inn] if inn else []) + inns_in_text(doc.body, doc.summary, doc.counterparty, doc.address):
        c, how = office_ai.match_client(db, x, "")
        if c is not None:
            return c, how
    return office_ai.match_client(db, "", doc.counterparty)


def link(db: Session, doc: OfficeDoc, user_id: Optional[str], inn: str = "") -> bool:
    """Привязать письмо к клиенту, если привязки ещё нет. True — привязали."""
    from .office import hist
    if doc.client_id or doc.kind not in ("in", "out"):
        return False
    parent = db.get(OfficeDoc, doc.reply_to_id) if doc.reply_to_id else None
    if parent is not None and parent.client_id:
        client, how = db.get(Client, parent.client_id), "reply"
    else:
        client, how = match(db, doc, inn)
    if client is None:
        return False
    doc.client_id = client.id
    hist(doc, user_id, "client_linked", f"{client.name} ({ {'inn': 'по ИНН', 'name': 'по названию', 'reply': 'по входящему'}.get(how, how) })")
    return True


def looks_like_person(s: str) -> bool:
    words = s.replace(".", ". ").split()
    return 1 <= len(words) <= 5 and all(_WORD.match(w) for w in words) and any(len(w.strip(".")) >= 2 for w in words)


def split_contact(contact: str) -> tuple[str, str]:
    """«Петров С.А., главный механик» → (ФИО, должность). Пустое ФИО — не похоже на человека."""
    s = " ".join((contact or "").split()).strip(" ,;")
    if not s or "@" in s or re.search(r"\d", s):
        return "", ""
    head, _, tail = s.partition(",")
    head, tail = head.strip(), tail.strip()
    if looks_like_person(head):
        return head[:255], tail[:255]
    if tail and looks_like_person(tail):
        return tail[:255], head[:255]
    return "", ""


def _person_key(name: str) -> tuple[str, str]:
    """(фамилия, инициалы): «Петров Сергей Александрович» и «Петров С.А.» → ('петров', 'са'); «С.А. Петров» — тоже."""
    words = [w for w in re.split(r"[\s.]+", name.lower().replace("ё", "е")) if w]
    if not words:
        return "", ""
    full = [w for w in words if len(w) > 1]
    if not full:
        return "", ""
    surname = full[0] if len(words[0]) > 1 else full[-1]
    rest = [w for w in words if w != surname]
    return surname, "".join(w[0] for w in rest)


def same_person(a: str, b: str) -> bool:
    (sa, ia), (sb, ib) = _person_key(a), _person_key(b)
    return bool(sa) and sa == sb and (not ia or not ib or ia.startswith(ib) or ib.startswith(ia))


def _email(doc: OfficeDoc) -> str:
    m = EMAIL_RE.search(doc.address or "")
    return m.group(0).strip(".").lower()[:255] if m else ""


def ensure_contact(db: Session, doc: OfficeDoc, user_id: Optional[str]) -> Optional[ClientContact]:
    """Контакт из письма — в контакты клиента (создать или найти того же человека). Письмо ссылается на контакт."""
    from ..api.client_contacts import _consent_required, client_contacts, emails_of
    from .office import hist
    if not doc.client_id:
        return None
    name, position = split_contact(doc.contact)
    if not name or _consent_required(db):
        return None
    email = _email(doc)
    found = None
    for o, _ in client_contacts(db, doc.client_id, include_archived=True):
        if (email and email in emails_of(o)) or same_person(o.full_name, name):
            found = o
            break
    if found is None and email:   # тот же человек у другого клиента — привязать, а не заводить второго
        for o in db.scalars(select(ClientContact).where(ClientContact.anonymized_at.is_(None))).all():
            if email in emails_of(o):
                ln = ClientContactLink(contact_id=o.id, client_id=doc.client_id, roles=[], created_by=user_id,
                                       comment=f"Из письма {doc.number or 'канцелярии'}")
                db.add(ln)
                db.flush()
                audit(db, user_id, None, "client_contact", o.id, "link", None, {"client_id": doc.client_id, "source": "office", "doc_id": doc.id})
                found = o
                break
    if found is not None:
        taken = email and any(email in emails_of(o) for o, _ in client_contacts(db, doc.client_id, include_archived=True) if o.id != found.id)
        for field, value in (("position", position), ("work_email", "" if taken else email)):
            if value and not getattr(found, field) and not (field == "work_email" and value in emails_of(found)):
                db.add(ClientContactHistory(contact_id=found.id, user_id=user_id, field=field, old_value="", new_value=value))
                setattr(found, field, value)
        if doc.contact_id != found.id:
            doc.contact_id = found.id
            hist(doc, user_id, "contact_linked", found.full_name)
        return found
    c = ClientContact(created_by=user_id, client_id=doc.client_id, full_name=name, position=position, work_email=email, roles=[],
                      comment=f"Из письма {doc.number or 'канцелярии'}" + (f" от {doc.reg_date.strftime('%d.%m.%Y')}" if doc.reg_date else ""))
    db.add(c)
    db.flush()
    db.add(ClientContactLink(contact_id=c.id, client_id=doc.client_id, roles=[], created_by=user_id))
    audit(db, user_id, None, "client_contact", c.id, "create", None, {"client_id": doc.client_id, "source": "office", "doc_id": doc.id})
    doc.contact_id = c.id
    hist(doc, user_id, "contact_created", name)
    return c


def sync(db: Session, doc: OfficeDoc, user_id: Optional[str], inn: str = "") -> None:
    link(db, doc, user_id, inn)
    ensure_contact(db, doc, user_id)
