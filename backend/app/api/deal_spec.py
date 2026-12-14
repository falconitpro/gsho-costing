"""D-239: ИИ читает ТЗ клиента — подсказки при заведении сделки и требования заказчика в таблице позиции. Ничего не сохраняет."""
from __future__ import annotations

import os
import shutil
import tempfile
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import adapters
from ..adapters.llm import LLMNotConfigured, LLMProviderError
from ..core.auth import CurrentUser, get_current_user, require_roles
from ..core.files import safe_filename
from ..core.roles import Role
from ..db import get_db
from ..models import Attachment, MachineType
from ..services import deal_spec as ds
from ..services.deal_service import audit
from .common import get_deal_or_404
from .tech_params import _can_edit

router = APIRouter(prefix="/api/deal-spec", tags=["deal-spec"])


def _run(fn):
    from ..services import ai_gateway as gw
    try:
        return fn()
    except gw.AiBlocked as e:
        raise HTTPException(409, str(e))
    except LLMNotConfigured as e:
        raise HTTPException(409, f"ИИ не подключён: {e}")
    except LLMProviderError as e:
        raise HTTPException(502, f"Модель не ответила: {str(e)[:300]}")
    except ValueError as e:
        raise HTTPException(422, str(e))


async def _save_upload(file: UploadFile, d: str) -> str:
    name = safe_filename(file.filename, "tz").replace("/", "-")[:200] or "tz"
    if not ds.is_spec(name):
        raise HTTPException(422, "ТЗ клиента: PDF, DOC, DOCX, XLSX, CSV, скан или фото")
    path = os.path.join(d, name)
    with open(path, "wb") as fh:
        while chunk := await file.read(1 << 20):
            fh.write(chunk)
    return path


@router.post("/prefill")
async def prefill(file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.MANAGER, Role.CD, Role.GD))):
    """Новая сделка: ИИ читает выбранный файл клиента до создания сделки и предлагает тип техники, количество, объект, регион, срок КП.
    Форма заполняет только пустые поля; сделку создаёт человек."""
    d = tempfile.mkdtemp()
    try:
        path = await _save_upload(file, d)
        text, pages = _run(lambda: ds.read_text(db, user.id, path))
        if len(text.strip()) < 40:
            raise HTTPException(422, "Текст файла не прочитан — заполните поля вручную")
        types = [t.name for t in db.scalars(select(MachineType).where(MachineType.status != "rejected")).all()] \
            if hasattr(MachineType, "status") else [t.name for t in db.scalars(select(MachineType)).all()]
        res = _run(lambda: ds.prefill(db, user.id, text, types))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    audit(db, user.id, None, "deal_spec", "prefill", "prefill", after={"pages": pages, "type": res["machine_type"]})
    db.commit()
    return {**res, "recognized_pages": pages}


@router.get("/deals/{deal_id}/files")
def client_files(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Файлы клиента в сделке, которые ИИ умеет прочитать (ТЗ — первыми)."""
    deal = get_deal_or_404(db, deal_id, user)
    rows = db.scalars(select(Attachment).where(Attachment.deal_id == deal.id, Attachment.entity == "deal_doc")
                      .order_by(Attachment.uploaded_at.desc())).all()
    order = {"client_spec": 0, "tender": 1, "client_other": 2}
    out = [{"id": a.id, "name": a.file_name, "category": a.category} for a in rows
           if ds.is_spec(a.file_name) and a.category in order and "[src:" not in (a.comment or "")]
    return sorted(out, key=lambda x: order.get(x["category"], 9))


@router.post("/deals/{deal_id}/requirements")
async def requirements(deal_id: str, attachment_id: str = Form(""), rows: str = Form("[]"), file: Optional[UploadFile] = File(None),
                       db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Позиция (новая или существующая): ИИ переносит требования заказчика из ТЗ (файл сделки или загруженный сейчас) в строки,
    которые сейчас в форме: rows = [{no, name_ru, unit, customer_requirement_ru}]. Возвращает предложения;
    форму человек проверяет и сохраняет обычной кнопкой (права и проверки — как при ручном вводе)."""
    import json
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    try:
        lst = json.loads(rows or "[]")
    except ValueError:
        raise HTTPException(422, "Строки формы не прочитаны")
    lst = [{"no": int(r.get("no") or i), "name_ru": str(r.get("name_ru") or "")[:200], "unit": str(r.get("unit") or "")[:40],
            "customer_requirement_ru": str(r.get("customer_requirement_ru") or "")[:500]}
           for i, r in enumerate(lst[:400], 1) if isinstance(r, dict)]
    if not any(r["name_ru"].strip() for r in lst):
        raise HTTPException(422, "В форме нет строк параметров — выберите тип техники")
    d = tempfile.mkdtemp()
    try:
        if file is not None and file.filename:
            path, fname = await _save_upload(file, d), file.filename
        else:
            att = db.get(Attachment, attachment_id) if attachment_id else None
            if att is None or att.deal_id != deal.id or not ds.is_spec(att.file_name):
                raise HTTPException(422, "Выберите файл клиента (ТЗ) или загрузите его")
            path, fname = os.path.join(d, safe_filename(att.file_name, "tz")), att.file_name
            adapters.storage().download(att.storage_path, path)
        text, pages = _run(lambda: ds.read_text(db, user.id, path))
        if len(text.strip()) < 40:
            raise HTTPException(422, "Текст ТЗ не прочитан")
        res = _run(lambda: ds.requirements(db, user.id, text, lst))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    audit(db, user.id, deal.id, "deal_spec", deal.id, "requirements",
          after={"file": fname, "pages": pages, "proposals": len(res["proposals"]), "extra": len(res["extra"])})
    db.commit()
    return {**res, "file": fname, "recognized_pages": pages}


@router.get("/deals/{deal_id}/factory-files")
def factory_files(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Файлы сделки, которые ИИ может прочитать как ответ завода (любой категории)."""
    deal = get_deal_or_404(db, deal_id, user)
    rows = db.scalars(select(Attachment).where(Attachment.deal_id == deal.id).order_by(Attachment.uploaded_at.desc())).all()
    return [{"id": a.id, "name": a.file_name, "category": a.category} for a in rows if ds.is_spec(a.file_name)][:100]


@router.post("/deals/{deal_id}/factory-check")
async def factory_check(deal_id: str, attachment_id: str = Form(""), rows: str = Form("[]"), file: Optional[UploadFile] = File(None),
                        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Черновик ИИ: сверка ответа завода с требованиями клиента в строках формы rows = [{no, name_ru, unit, requirement}].
    Ничего не сохраняет — человек отмечает строки, переносит их в форму и сохраняет обычной кнопкой."""
    import json
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    try:
        lst = json.loads(rows or "[]")
    except ValueError:
        raise HTTPException(422, "Строки формы не прочитаны")
    lst = [{"no": int(r.get("no") or i), "name_ru": str(r.get("name_ru") or "")[:200], "unit": str(r.get("unit") or "")[:40],
            "requirement": str(r.get("requirement") or "")[:500]} for i, r in enumerate(lst[:400], 1) if isinstance(r, dict)]
    if not any(r["requirement"].strip() for r in lst):
        raise HTTPException(422, "В форме нет требований клиента — сначала заполните столбец «Требование клиента»")
    d = tempfile.mkdtemp()
    try:
        if file is not None and file.filename:
            path, fname = await _save_upload(file, d), file.filename
        else:
            att = db.get(Attachment, attachment_id) if attachment_id else None
            if att is None or att.deal_id != deal.id or not ds.is_spec(att.file_name):
                raise HTTPException(422, "Выберите ответ завода или загрузите его")
            path, fname = os.path.join(d, safe_filename(att.file_name, "answer")), att.file_name
            adapters.storage().download(att.storage_path, path)
        text, pages = _run(lambda: ds.read_text(db, user.id, path))
        if len(text.strip()) < 40:
            raise HTTPException(422, "Текст ответа завода не прочитан")
        res = _run(lambda: ds.factory_check(db, user.id, text, lst))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    audit(db, user.id, deal.id, "deal_spec", deal.id, "factory_check",
          after={"file": fname, "pages": pages, "proposals": len(res["proposals"]), "missing": len(res["missing"]),
                 "statuses": {k: sum(1 for p in res["proposals"] if p["status"] == k) for k in ds.STATUSES}})
    db.commit()
    return {**res, "file": fname, "recognized_pages": pages}
