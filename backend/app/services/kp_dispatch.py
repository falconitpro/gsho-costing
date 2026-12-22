"""Адресаты и снимок отправки КП (D-188; решение владельца «Единый справочник контактов» v1.0, раздел 3).

* адресаты — только контакты клиента из единого справочника (до завершения перехода — и прежний список карточки клиента);
* ничего не отмечается заранее, «Кому» и «Копия» — раздельно, адрес — конкретный из адресов контакта;
* каждый адрес проверяется на сервере: формат, повтор, принадлежность контактам клиента;
* снимок отправки неизменяем; повтор с тем же ключом новой записи не создаёт."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Deal, KpDispatch, KpDispatchRecipient

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def candidates(db: Session, deal: Deal) -> list[dict]:
    """Контакты клиента сделки с адресами — для выбора; без отметок «выбрано»."""
    from ..api.client_contacts import CONTACT_ROLES, client_contacts, emails_of
    out = []
    if deal.client_id:
        for c, link in client_contacts(db, deal.client_id):
            ems = emails_of(c)
            if ems:
                out.append({"contact_id": c.id, "link_id": link.id, "name": c.full_name, "position": c.position, "roles": link.roles or [],
                            "roles_titles": [CONTACT_ROLES.get(r, r) for r in (link.roles or [])], "is_primary": link.is_primary,
                            "emails": ems, "phone": c.work_phone or c.mobile_phone, "source": "справочник"})
    # D-281 (этап 5, решение владельца 05.12): перенос завершён — адресаты КП только из справочника; прежний список карточки только для чтения
    return out


def resolve(db: Session, deal: Deal, to: list[str], cc: Optional[list[str]] = None) -> list[dict]:
    """Проверка адресатов: хотя бы один «Кому», корректные, без повторов, только из контактов клиента."""
    cand = candidates(db, deal)
    by_email = {e: c for c in cand for e in c["emails"]}
    items, seen, bad, foreign = [], set(), [], []
    for kind, lst in (("to", to or []), ("cc", cc or [])):
        for raw in lst:
            em = (raw or "").strip().lower()
            if not em:
                continue
            if not EMAIL.match(em):
                bad.append(em)
                continue
            if em in seen:
                raise HTTPException(422, f"Адрес указан дважды: {em}")
            seen.add(em)
            c = by_email.get(em)
            if c is None:
                foreign.append(em)
                continue
            items.append({"kind": kind, "email": em, "contact_id": c["contact_id"], "link_id": c["link_id"], "name": c["name"], "position": c["position"],
                          "roles_titles": c["roles_titles"], "source": c["source"]})
    if bad:
        raise HTTPException(422, "Адреса с ошибкой: " + ", ".join(bad))
    if foreign:
        raise HTTPException(422, {"message": "Адресов нет среди контактов клиента — добавьте контакт в карточке клиента: " + ", ".join(foreign),
                                  "unknown": foreign})
    if not any(i["kind"] == "to" for i in items):
        raise HTTPException(422, "Выберите хотя бы одного адресата в поле «Кому»")
    return items


def record(db: Session, deal: Deal, items: list[dict], method: str, user_id: str, subject: str = "", message_id: str = "",
           version_id: Optional[str] = None, revision_no: Optional[int] = None, key: str = "", request_hash: Optional[str] = None) -> KpDispatch:
    """Неизменяемый снимок отправки; повтор с тем же ключом возвращает прежний снимок."""
    key = (key or "").strip()[:64] or uuid.uuid4().hex
    ex = db.scalars(select(KpDispatch).where(KpDispatch.dispatch_key == key)).first()
    if ex:
        return ex
    d = KpDispatch(deal_id=deal.id, version_id=version_id, revision_no=revision_no, method=method, sent_by=user_id, subject=subject[:1000],
                   message_id=message_id or "", dispatch_key=key, request_hash=request_hash)
    db.add(d)
    db.flush()
    for i, it in enumerate(items):
        db.add(KpDispatchRecipient(dispatch_id=d.id, kind=it["kind"], position=i, contact_id=it.get("contact_id"), link_id=it.get("link_id"),
                                   display_name=it.get("name", "")[:255], job_title=it.get("position", "")[:255], email=it["email"]))
    return d


def fingerprint(body, *, step_id=None) -> str:
    fields = body.model_dump(mode="json", exclude={"dispatch_key"})
    if step_id:
        fields["step_id"] = step_id
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def existing(db: Session, key: str) -> Optional[KpDispatch]:
    key = (key or "").strip()
    if len(key) > 64:
        raise HTTPException(422, "Ключ отправки длиннее 64 символов")
    if key:
        # Один ключ на обе таблицы и оба способа отправки, включая разные сделки.
        from sqlalchemy import func
        db.execute(select(func.pg_advisory_xact_lock(138, func.hashtext(key))))
    return db.scalars(select(KpDispatch).where(KpDispatch.dispatch_key == key)).first() if key else None


def history(db: Session, deal_id: str) -> list[dict]:
    from ..models import User
    rows = db.scalars(select(KpDispatch).where(KpDispatch.deal_id == deal_id).order_by(KpDispatch.sent_at.desc())).all()
    names = dict(db.execute(select(User.id, User.display_name).where(User.id.in_({r.sent_by for r in rows if r.sent_by}))).all()) if rows else {}
    out = []
    for d in rows:
        rc = db.scalars(select(KpDispatchRecipient).where(KpDispatchRecipient.dispatch_id == d.id).order_by(KpDispatchRecipient.position)).all()
        out.append({"id": d.id, "sent_at": d.sent_at, "method": d.method, "sent_by": names.get(d.sent_by, ""), "subject": d.subject, "message_id": d.message_id,
                    "revision_no": d.revision_no, "recipients": [{"kind": r.kind, "name": r.display_name, "position": r.job_title, "email": r.email} for r in rc]})
    return out


def lock_send(db: Session, deal_id: str, user):
    """Сначала сериализуем ручную и почтовую отправки, затем перепроверяем доступ."""
    from ..api.common import can_see_deal
    deal = db.get(Deal, deal_id, with_for_update=True, populate_existing=True)
    if not deal or not can_see_deal(user, deal):
        raise HTTPException(404, "Сделка не найдена")
    if deal.archived_at:
        raise HTTPException(409, "Архивная сделка доступна только для просмотра")
    user.enter_deal(deal.id)
    return deal


def check_pending(db: Session, deal_id: str, key: str):
    from ..models import KpSendPending
    if db.get(KpSendPending, deal_id):
        raise HTTPException(409, "Результат предыдущей отправки КП требует сверки с почтой. Обратитесь к КД или ЗГД.")
    if key and db.scalar(select(KpSendPending.deal_id).where(KpSendPending.dispatch_key == key.strip())):
        raise HTTPException(409, "Ключ отправки уже используется")


def reserve_send(db: Session, **snapshot):
    """Отдельная запись до вызова почты. Потеря ответа не разрешает повторное письмо."""
    from sqlalchemy.exc import IntegrityError
    from ..models import KpSendPending
    with Session(bind=db.get_bind()) as journal:
        journal.add(KpSendPending(**snapshot))
        try:
            journal.commit()
        except IntegrityError:
            raise HTTPException(409, "Это КП уже отправляется или ожидает сверки")
    return db.get(KpSendPending, snapshot["deal_id"], populate_existing=True)


def send_once(db, deal, user, ver, last, key, request_hash, digest, items, mail, *, step_id=None):
    """Фиксируем попытку до обращения к почте для всех путей отправки КП."""
    from .. import adapters
    from ..adapters.mail import MailNotAllowed
    from .deal_service import audit
    pending = reserve_send(db, step_id=step_id, deal_id=deal.id, dispatch_key=key, request_hash=request_hash, actor_id=user.id, version_id=ver.id,
                              revision_no=last.no if last else 0, file_hash=digest, recipients=items, subject=mail.subject)
    try:
        msg_id = adapters.mail().send(mail)
    except MailNotAllowed as e:
        db.delete(pending)
        audit(db, user.id, deal.id, "kp", ver.id, "kp_send_denied")
        db.commit()
        raise HTTPException(403, f"Письмо не отправлено: {e}")
    except Exception as e:
        audit(db, user.id, deal.id, "kp", ver.id, "kp_send_uncertain", comment=type(e).__name__)
        db.commit()
        raise HTTPException(502, "Результат отправки неизвестен. КД или ЗГД должен сверить отправку с почтой.")
    db.delete(pending)
    return msg_id
