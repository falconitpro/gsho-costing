"""D-257: раздел «Парк» — список машин со «светофором» и паспорт машины с единой лентой истории.

Права — те же, что у парка (группа «Клиенты: парк техники», D-186); вносят записи сервис, инженеры, менеджеры, КД, ЗГД,
офис-менеджер и логист (решение владельца 04.12.2026). Лента только дописывается: ошибочную запись отменяют с причиной,
она остаётся видна зачёркнутой.
"""
from __future__ import annotations

import os
import tempfile
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser
from ..core.clock import today as msk_today
from ..core.files import file_response, safe_filename
from ..core.roles import Role
from ..db import get_db
from ..models import ClientMachine, MachineEvent
from ..services import fleet_passport as fpp
from ..services.deal_service import audit
from .parts_fleet import _editor, _m_or_404, _payload, _reader

router = APIRouter(prefix="/api/fleet", tags=["fleet"])
MAX_FILES, MAX_SIZE = 10, 25 * 1024 * 1024


def _numbers(db: Session) -> dict[str, str]:
    """Номера претензий заводу, обращений и нарядов по машинам — для поиска по номеру случая."""
    from ..models import ServiceRequest, WarrantyClaim, WorkOrder
    out: dict[str, list[str]] = {}
    for model in (WarrantyClaim, ServiceRequest, WorkOrder):
        for mid, num in db.execute(select(model.machine_id, model.number).where(model.machine_id.is_not(None))).all():
            out.setdefault(mid, []).append(num or "")
    return {k: " ".join(v) for k, v in out.items()}


@router.get("/overview")
def overview(q: str = "", client_id: str = "", tone: str = "", warranty: str = "", flag: str = "", db: Session = Depends(get_db),
             user: CurrentUser = Depends(_reader)):
    """Парк целиком: строки со «светофором», гарантией и ближайшим ТО; счётчики — по всему парку, до фильтров tone/warranty."""
    stmt = select(ClientMachine).where(ClientMachine.active.is_(True)).order_by(ClientMachine.created_at.desc())
    if client_id:
        stmt = stmt.where(ClientMachine.client_id == client_id)
    rows, counts = [], {"total": 0, "red": 0, "yellow": 0, "green": 0, "on_warranty": 0, "warranty_soon": 0, "to_overdue": 0, "open_cases": 0, "no_start": 0,
                        "unconfirmed": 0, "no_responsible": 0, "incomplete": 0}
    ql = q.strip().lower()
    nums = _numbers(db) if ql else {}
    for m in db.scalars(stmt).all():
        d = _payload(db, m)
        if ql and ql not in " ".join([d["client_name"], d["manufacturer"], d["model"], m.serial or "", d.get("site_name") or "", d["deal_number"],
                                      d.get("responsible_name") or "", nums.get(m.id, "")]).lower():
            continue
        w = d["warranty"]["client"]
        counts["total"] += 1
        counts[d["light"]["tone"]] += 1
        counts["on_warranty"] += w["state"] in ("active", "soon")
        counts["warranty_soon"] += w["state"] == "soon"
        counts["open_cases"] += 1 if d["open_cases"] else 0
        counts["no_start"] += w["state"] == "unknown"
        counts["unconfirmed"] += not m.warranty_confirmed
        counts["no_responsible"] += not m.responsible_id
        counts["incomplete"] += d["completeness"]["level"] in ("incomplete", "base")
        nx = d["forecast"]["next"]
        counts["to_overdue"] += 1 if nx and nx.get("due_on") and nx["due_on"] < msk_today() else 0
        if tone and d["light"]["tone"] != tone:
            continue
        if warranty == "on" and w["state"] not in ("active", "soon"):
            continue
        if warranty == "soon" and w["state"] != "soon":
            continue
        if warranty == "off" and w["state"] != "expired":
            continue
        if warranty == "unknown" and w["state"] != "unknown":
            continue
        if flag == "unconfirmed" and m.warranty_confirmed:
            continue
        if flag == "no_responsible" and m.responsible_id:
            continue
        if flag == "incomplete" and d["completeness"]["level"] not in ("incomplete", "base"):
            continue
        rows.append({k: d.get(k) for k in ("id", "client_id", "client_name", "manufacturer", "model", "serial", "site_name", "deal_number", "deal_id",
                                           "delivered_on", "commissioned_on", "origin_title", "warranty", "light", "open_cases", "forecast", "factory_name",
                                           "responsible_name", "op_status", "op_status_title", "completeness")})
    order = {"red": 0, "yellow": 1, "green": 2}
    rows.sort(key=lambda r: (order[r["light"]["tone"]], r["client_name"], r["model"]))
    return {"counts": counts, "items": rows, "kinds": fpp.EVENT_KINDS, "parties": fpp.PARTIES, "basis": fpp.BASIS, "op_statuses": fpp.OP_STATUSES}


@router.get("/meta")
def meta(db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Справочники формы машины: статусы, источники сведений, сотрудники для «ответственного»."""
    from ..models import User
    users = [{"id": u.id, "name": u.display_name} for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)).all()]
    return {"op_statuses": fpp.OP_STATUSES, "data_sources": fpp.DATA_SOURCES, "users": users}


class ConfirmIn(BaseModel):
    confirmed: bool = True
    doc: str = ""


@router.post("/machines/{mid}/warranty-confirm")
def warranty_confirm(mid: str, body: ConfirmIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """«Условия гарантии сверены с договором» — с основанием (договор, пункт). Снять отметку можно тем же способом."""
    m = _m_or_404(db, mid)
    if body.confirmed and not body.doc.strip() and not m.warranty_doc.strip():
        raise HTTPException(422, "Укажите основание: договор и пункт о гарантии")
    m.warranty_confirmed = body.confirmed
    m.warranty_confirmed_by, m.warranty_confirmed_at = (user.id, datetime.now(timezone.utc)) if body.confirmed else (None, None)
    if body.doc.strip():
        m.warranty_doc = body.doc.strip()[:300]
    audit(db, user.id, m.deal_id, "client_machine", m.id, "warranty_confirm" if body.confirmed else "warranty_unconfirm", None, {"doc": m.warranty_doc})
    db.commit()
    return {"ok": True}


@router.get("/machines/{mid}/passport")
def passport(mid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    m = _m_or_404(db, mid)
    d = _payload(db, m, True)
    d["timeline"] = fpp.timeline(db, m)
    d["kinds"], d["parties_titles"], d["basis_titles"] = fpp.EVENT_KINDS, fpp.PARTIES, fpp.BASIS
    d["can_edit"] = user.can("client_fleet", 2)
    return d


@router.post("/machines/{mid}/events", status_code=201)
async def add_event(mid: str, on: date = Form(...), kind: str = Form(...), title: str = Form(""), text: str = Form(""), party: str = Form(""),
                    hours: Optional[float] = Form(None), files: list[UploadFile] = File(default=[]),
                    db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """Запись в ленту: переписка с клиентом или заводом, ТО, ремонт, осмотр, заметка — можно задним числом (старая история)."""
    from .. import adapters
    m = _m_or_404(db, mid)
    if kind not in fpp.EVENT_KINDS:
        raise HTTPException(422, "Выберите вид записи")
    if party and party not in fpp.PARTIES:
        raise HTTPException(422, "Переписка: с клиентом, с заводом или внутри компании")
    if on > msk_today():
        raise HTTPException(422, "Дата записи не может быть в будущем")
    if not (title.strip() or text.strip() or files):
        raise HTTPException(422, "Напишите, что произошло, или приложите файл")
    if len(files) > MAX_FILES:
        raise HTTPException(422, f"Не больше {MAX_FILES} файлов в одной записи")
    stored = []
    folder = f"Парк/{(m.model or 'машина').replace('/', '-')} {(m.serial or m.id[:8]).replace('/', '-')}/История"
    for f in files:
        name = safe_filename(f.filename, "file").replace("/", "-")
        fd, path = tempfile.mkstemp()
        with os.fdopen(fd, "wb") as fh:
            fh.write(await f.read())
        try:
            size = os.path.getsize(path)
            if size == 0:
                continue
            if size > MAX_SIZE:
                raise HTTPException(422, f"Файл «{name}» больше 25 МБ")
            st = adapters.storage().upload(path, folder, "07_fact", f"{on.isoformat()} {name}")
            stored.append({"name": name[:255], "path": st.path, "size": size})
        finally:
            os.unlink(path)
    e = MachineEvent(machine_id=m.id, on=on, kind=kind, title=title.strip()[:300], text=text.strip(), party=party, hours=hours, files=stored, author_id=user.id)
    db.add(e)
    db.flush()
    audit(db, user.id, m.deal_id, "machine_event", e.id, "create", None, {"machine": m.id, "serial": m.serial, "kind": kind, "on": on.isoformat(), "files": len(stored)})
    db.commit()
    return {"id": e.id}


class VoidIn(BaseModel):
    reason: str


@router.post("/events/{eid}/void")
def void_event(eid: str, body: VoidIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """Отмена ошибочной записи: автор или руководитель сервиса / ЗГД; запись остаётся в ленте зачёркнутой, с причиной."""
    e = db.get(MachineEvent, eid)
    if e is None:
        raise HTTPException(404, "Запись не найдена")
    if e.voided_at:
        raise HTTPException(409, "Запись уже отменена")
    if e.author_id != user.id and not user.has(Role.SERVICE_HEAD, Role.GD):
        raise HTTPException(403, "Отменить запись может её автор, руководитель сервиса или ЗГД")
    if not body.reason.strip():
        raise HTTPException(422, "Укажите причину отмены")
    e.voided_at, e.voided_by, e.void_reason = datetime.now(timezone.utc), user.id, body.reason.strip()
    audit(db, user.id, None, "machine_event", e.id, "void", None, {"reason": e.void_reason})
    db.commit()
    return {"ok": True}


@router.get("/events/{eid}/files/{i}")
def event_file(eid: str, i: int, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    from .. import adapters
    e = db.get(MachineEvent, eid)
    if e is None or not (0 <= i < len(e.files or [])):
        raise HTTPException(404, "Файл не найден")
    from starlette.background import BackgroundTask
    f = e.files[i]
    fd, path = tempfile.mkstemp(suffix=os.path.splitext(f["name"])[1])
    os.close(fd)
    adapters.storage().download(f["path"], path)
    return file_response(path, f["name"], background=BackgroundTask(os.unlink, path))
