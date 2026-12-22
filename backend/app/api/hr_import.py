"""D-241: загрузка кадровых данных из 1С ЗУП (отчёт «Кадровые данные сотрудников», .xlsx/.csv).

Сначала «Проверить» (dry_run) — ничего не записывается, видно, что изменится. Потом «Загрузить».
Права: кадры — «Персонал: правка» и работодатель в области доступа; личные данные — только с правом
«Личные данные: правка», оклад — только с «Оплата труда: правка». ИИ не используется.
Ответ и журнал аудита содержат только названия полей, без значений личных данных и окладов."""
from __future__ import annotations

import os
import hashlib
import shutil
import tempfile
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser
from ..core.clock import today
from ..core.files import safe_filename
from ..core.roles import EDIT
from ..db import get_db
from ..services import hr_zup_import as zi
from ..services.deal_service import audit
from .hr import _editor, _employer

router = APIRouter(prefix="/api/hr/import", tags=["hr"])

MAX_BYTES = 20 << 20
EXT = (".xlsx", ".xlsm", ".csv", ".txt", ".xls")


@router.post("/zup")
async def import_zup(file: UploadFile = File(...), employer_id: str = Form(...), on: Optional[date] = Form(None),
                     dry_run: bool = Form(True), expected_hash: str = Form(""), user: CurrentUser = Depends(_editor), db: Session = Depends(get_db)):
    le = _employer(db, user, employer_id)
    name = safe_filename(file.filename, "zup").replace("/", "-")[:200] or "zup.xlsx"
    if os.path.splitext(name)[1].lower() not in EXT:
        raise HTTPException(422, "Нужен файл Excel (.xlsx) или CSV — отчёт 1С ЗУП, сохранённый через «Сохранить как»")
    d = tempfile.mkdtemp()
    try:
        path = os.path.join(d, name)
        size = 0
        checksum = hashlib.sha256()
        with open(path, "wb") as fh:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise HTTPException(413, "Файл больше 20 МБ — выгрузите отчёт частями (по подразделениям)")
                fh.write(chunk)
                checksum.update(chunk)
        digest = checksum.hexdigest()
        if not dry_run and expected_hash and digest != expected_hash:
            raise HTTPException(409, "Файл изменился после проверки — проверьте его снова")
        try:
            rows = zi.read_rows(path, name)
            recs, errs, cols = zi.parse(rows)
        except ValueError as e:
            raise HTTPException(422, str(e))
        except Exception:
            raise HTTPException(422, "Файл не прочитан — сохраните отчёт 1С в формате «Лист Excel (.xlsx)»")
    finally:
        shutil.rmtree(d, ignore_errors=True)
    if not recs and not errs:
        raise HTTPException(422, "В файле нет строк с сотрудниками")
    # Один файл — один работодатель. Не позволяем смешанному отчёту
    # создать кадровые события/оклады другого юрлица даже при прямом вызове API.
    # При проверке оставляем только предварительный результат и блокируем запись.
    orgs = sorted({r["org"] for r in recs if r["org"]})
    if len(orgs) > 1 and not dry_run:
        raise HTTPException(422, "В файле несколько организаций — выгрузите отдельный отчёт по каждому работодателю")
    can_personal = user.can("hr_personal", EDIT)
    can_pay = user.can("hr_payroll", EDIT)
    eff = on or today()
    if not dry_run:
        from sqlalchemy import func, select
        # Один импорт на работодателя; повторный файл перепроверяет актуальное состояние.
        db.execute(select(func.pg_advisory_xact_lock(143, func.hashtext(le.id))))
    res = zi.apply(db, user.id, le.id, recs, eff, dry_run, can_personal, can_pay)
    res.update({
        "file_hash": digest,
        "parse_errors": errs,
        "columns": sorted(zi.FIELD_TITLES.get(k, zi.COLUMN_TITLES.get(k, k)) for k in cols),
        "orgs": orgs,
        "on": eff.isoformat(),
        "skipped_personal": bool(not can_personal and any(r["personal"] for r in recs)),
        "skipped_salary": bool(not can_pay and any(r["salary"] for r in recs)),
    })
    if dry_run:
        db.rollback()
    else:
        audit(db, user.id, None, "hr_import", le.id, "zup_import",
              after={"counts": res["counts"], "created": res["created"], "file_rows": len(recs) + len(errs), "file_hash": digest}, comment=name)
        db.commit()
    return res
