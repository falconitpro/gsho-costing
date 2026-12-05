"""D-293: документы компаний группы — учредительные, регистрационные, лицензии, дилерские сертификаты, свидетельства — с историей.

Решение владельца 05.12: «В карточку юрлиц группы компаний добавь возможность подгрузить сканы учредительных документов,
сохранять историю, дилерские сертификаты и свидетельства и другие нужные документы».

- Видят: ЗГД, ФД, КД, юрист, бухгалтер, делопроизводитель, администратор (документы компании, не персональные данные).
- Загружают и заменяют: ЗГД, КД, юрист, делопроизводитель, администратор.
- «Новая редакция» заменяет документ: прежний остаётся в истории (статус «заменён»), открывается и скачивается.
  Убрать документ — статус «убран», файл в хранилище остаётся (журнал действий).
- Срок действия: за 30 дней до окончания — уведомление ответственным (фоновое задание), отметка «истекает» на экране.
"""
from __future__ import annotations

import os
import tempfile
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from .. import adapters
from ..core.auth import CurrentUser, get_current_user
from ..core.clock import today as msk_today
from ..core.files import file_response, safe_filename
from ..core.roles import Role
from ..db import get_db
from ..models import EntityDocument, LegalEntity, User
from ..services.deal_service import audit

router = APIRouter(prefix="/api/entities", tags=["entity-docs"])

KINDS = {"charter": "Устав и учредительные документы", "registration": "Свидетельство о регистрации, выписка из реестра", "tax": "Постановка на налоговый учёт",
         "decision": "Решения и протоколы (назначение руководителя и др.)", "license": "Лицензии и разрешения", "dealer": "Дилерские сертификаты и соглашения",
         "certificate": "Сертификаты и свидетельства", "bank": "Банковские документы (карточка, реквизиты)", "power": "Доверенности компании", "other": "Прочие документы"}
VIEW_ROLES = (Role.GD, Role.FD, Role.CD, Role.LAWYER, Role.ACCOUNTANT, Role.CLERK, Role.ADMIN)
EDIT_ROLES = (Role.GD, Role.CD, Role.LAWYER, Role.CLERK, Role.ADMIN)
MAX_BYTES = 25 * 1024 * 1024


def _viewer(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.has(*VIEW_ROLES):
        raise HTTPException(403, "Документы компаний группы видят ЗГД, ФД, КД, юрист, бухгалтер, делопроизводитель и администратор")
    return user


def _editor(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.has(*EDIT_ROLES):
        raise HTTPException(403, "Загружают ЗГД, КД, юрист, делопроизводитель и администратор")
    return user


def _dto(db: Session, d: EntityDocument, today: date) -> dict:
    u = db.get(User, d.uploaded_by) if d.uploaded_by else None
    exp = None
    if d.valid_until and d.status == "current":
        exp = "expired" if d.valid_until < today else ("soon" if d.valid_until <= today + timedelta(days=30) else None)
    return {"id": d.id, "entity_id": d.entity_id, "kind": d.kind, "kind_title": KINDS.get(d.kind, d.kind), "title": d.title, "number": d.number, "issuer": d.issuer,
            "issued_on": d.issued_on.isoformat() if d.issued_on else None, "valid_until": d.valid_until.isoformat() if d.valid_until else None,
            "status": d.status, "status_title": {"current": "действует", "replaced": "заменён новой редакцией", "removed": "убран"}[d.status], "prev_id": d.prev_id,
            "file_name": d.file_name, "size": d.size, "comment": d.comment, "uploaded_by": u.display_name if u else "",
            "uploaded_at": d.uploaded_at.isoformat() if d.uploaded_at else None, "expiry": exp, "url": f"/api/entities/documents/{d.id}/file"}


@router.get("/{entity_id}/documents")
def list_docs(entity_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_viewer)):
    if db.get(LegalEntity, entity_id) is None:
        raise HTTPException(404, "Компания не найдена")
    t = msk_today()
    docs = db.scalars(select(EntityDocument).where(EntityDocument.entity_id == entity_id).order_by(EntityDocument.kind, EntityDocument.uploaded_at.desc())).all()
    return {"items": [_dto(db, d, t) for d in docs], "kinds": KINDS, "can_edit": user.has(*EDIT_ROLES)}


def _date(v: str) -> Optional[date]:
    v = (v or "").strip()
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise HTTPException(422, f"Дата «{v}» — в формате ГГГГ-ММ-ДД")


@router.post("/{entity_id}/documents", status_code=201)
def upload(entity_id: str, file: UploadFile = File(...), kind: str = Form("other"), title: str = Form(""), number: str = Form(""), issuer: str = Form(""),
           issued_on: str = Form(""), valid_until: str = Form(""), comment: str = Form(""), replaces_id: str = Form(""),
           db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    e = db.get(LegalEntity, entity_id)
    if e is None:
        raise HTTPException(404, "Компания не найдена")
    if kind not in KINDS:
        raise HTTPException(422, "Вид документа: " + ", ".join(KINDS.values()))
    prev = None
    if replaces_id:
        prev = db.get(EntityDocument, replaces_id)
        if prev is None or prev.entity_id != entity_id or prev.status != "current":
            raise HTTPException(409, "Заменить можно только действующий документ этой компании")
    i_on, v_to = _date(issued_on), _date(valid_until)
    if i_on and v_to and v_to < i_on:
        raise HTTPException(422, "Срок действия раньше даты выдачи")
    name = safe_filename(file.filename, "document").replace("/", "-")
    fd, path = tempfile.mkstemp()
    with os.fdopen(fd, "wb") as f:
        data = file.file.read(MAX_BYTES + 1)
        f.write(data)
    try:
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "Файл больше 25 МБ")
        if not data:
            raise HTTPException(422, "Пустой файл")
        stored = adapters.storage().upload(path, f"Компании группы/{e.code}/Документы", "07_fact", f"{kind} {name}")
    finally:
        os.unlink(path)
    d = EntityDocument(entity_id=entity_id, kind=kind, title=title.strip()[:255] or KINDS[kind], number=number.strip()[:128], issuer=issuer.strip()[:255],
                       issued_on=i_on, valid_until=v_to, prev_id=prev.id if prev else None, file_name=name, storage_path=stored.path, size=len(data),
                       comment=comment.strip(), uploaded_by=user.id)
    db.add(d)
    if prev is not None:
        prev.status = "replaced"
    db.flush()
    audit(db, user.id, None, "entity_document", d.id, "replace" if prev else "upload", {"prev": prev.id} if prev else None,
          {"entity": e.code, "kind": kind, "file": name, "valid_until": valid_until})
    db.commit()
    return _dto(db, d, msk_today())


@router.get("/documents/{doc_id}/file")
def download(doc_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_viewer)):
    d = db.get(EntityDocument, doc_id)
    if d is None:
        raise HTTPException(404)
    fd, path = tempfile.mkstemp(suffix=os.path.splitext(d.file_name)[1])
    os.close(fd)
    adapters.storage().download(d.storage_path, path)
    return file_response(path, d.file_name, background=BackgroundTask(os.unlink, path))


@router.delete("/documents/{doc_id}")
def remove(doc_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """Убрать документ (ошибочная загрузка): статус «убран», файл в хранилище и запись в истории остаются."""
    d = db.get(EntityDocument, doc_id)
    if d is None:
        raise HTTPException(404)
    if d.status != "current":
        raise HTTPException(409, "Документ уже не действует")
    d.status = "removed"
    if d.prev_id:
        prev = db.get(EntityDocument, d.prev_id)
        if prev is not None and prev.status == "replaced":
            prev.status = "current"   # ошибочная новая редакция — прежняя снова действует
    audit(db, user.id, None, "entity_document", d.id, "remove", None, None)
    db.commit()
    return {"ok": True}


def expiry_watch(db: Session, today: Optional[date] = None) -> int:
    """Фоновое задание: за 30 дней до окончания срока — одно уведомление редакторам (ЗГД, КД, юрист, делопроизводитель)."""
    from ..services.deal_service import notify
    today = today or msk_today()
    n = 0
    editors = [u for u in db.scalars(select(User).where(User.is_active.is_(True))).all() if set(u.roles or []) & {r.value for r in EDIT_ROLES if r != Role.ADMIN}]
    for d in db.scalars(select(EntityDocument).where(EntityDocument.status == "current", EntityDocument.valid_until.is_not(None),
                                                      EntityDocument.valid_until <= today + timedelta(days=30), EntityDocument.expiry_notified_on.is_(None))).all():
        e = db.get(LegalEntity, d.entity_id)
        when = "истёк" if d.valid_until < today else f"истекает {d.valid_until:%d.%m.%Y}"
        for u in editors:
            notify(db, None, u.id, "system", None, f"{e.name if e else 'Компания группы'}: «{d.title}» {when} — загрузите новую редакцию.", link="/catalog?s=entities")
        d.expiry_notified_on = today
        n += 1
    return n
