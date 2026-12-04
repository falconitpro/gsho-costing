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
    from ..models import WarrantyCase   # D-258: число открытых гарантийных случаев — для вкладки раздела
    counts["warranty_cases"] = len(db.scalars(select(WarrantyCase.id).where(WarrantyCase.closed_at.is_(None))).all())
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
                    case_id: str = Form(""), direction: str = Form(""), sender: str = Form(""), to_addr: str = Form(""), cc_addr: str = Form(""), subject: str = Form(""),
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
    if direction and direction not in ("in", "out"):
        raise HTTPException(422, "Письмо: входящее или исходящее")
    if case_id:
        from ..models import WarrantyCase
        wcase = db.get(WarrantyCase, case_id)
        if wcase is None or wcase.machine_id != m.id:
            raise HTTPException(422, "Гарантийный случай не найден у этой машины")
    if not (title.strip() or text.strip() or subject.strip() or files):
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
    e = MachineEvent(machine_id=m.id, on=on, kind=kind, title=(title.strip() or subject.strip())[:300], text=text.strip(), party=party, hours=hours, files=stored,
                     author_id=user.id, case_id=case_id or None, direction=direction, sender=sender.strip()[:300], to_addr=to_addr.strip()[:500],
                     cc_addr=cc_addr.strip()[:500], subject=subject.strip()[:300])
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


# ------------------------------------------------------------------ D-258: гарантийные случаи

from ..services import warranty_cases as wc  # noqa: E402


class CaseIn(BaseModel):
    contact_name: str = ""
    contact_phone: str = ""
    found_on: Optional[date] = None
    reported_on: Optional[date] = None
    hours: Optional[float] = None
    conditions: str = ""
    component: str = ""
    symptom: str = ""
    fault_code: str = ""
    cause: str = ""
    decision: str = ""
    decision_note: str = ""
    remedy: str = ""
    remedy_note: str = ""
    factory_ref: str = ""
    responsible_id: Optional[str] = None
    site_id: Optional[str] = None


CASE_FIELDS = ("contact_name", "contact_phone", "found_on", "reported_on", "hours", "conditions", "component", "symptom", "fault_code", "cause",
               "decision", "decision_note", "remedy", "remedy_note", "factory_ref", "responsible_id", "site_id")


def _case_or_404(db: Session, cid: str):
    from ..models import WarrantyCase
    c = db.get(WarrantyCase, cid)
    if c is None:
        raise HTTPException(404, "Гарантийный случай не найден")
    return c


def _case_apply(db: Session, c, body: CaseIn) -> None:
    from ..models import ClientSite, User
    sent = body.model_fields_set
    if "decision" in sent and body.decision and body.decision not in wc.DECISIONS:
        raise HTTPException(422, "Решение — из списка")
    if "remedy" in sent and body.remedy and body.remedy not in wc.REMEDIES:
        raise HTTPException(422, "Способ устранения — из списка")
    if "responsible_id" in sent and body.responsible_id:
        u = db.get(User, body.responsible_id)
        if u is None or not u.is_active:
            raise HTTPException(422, "Ответственный не найден или отключён")
    if "site_id" in sent and body.site_id:
        s = db.get(ClientSite, body.site_id)
        if s is None or s.client_id != c.client_id:
            raise HTTPException(422, "Площадка не принадлежит клиенту машины")
    if "found_on" in sent and body.found_on and body.found_on > msk_today():
        raise HTTPException(422, "Дата обнаружения не может быть в будущем")
    for k in CASE_FIELDS:
        if k in sent:
            v = getattr(body, k)
            setattr(c, k, v.strip() if isinstance(v, str) else v)


def _stage_event(db: Session, c, user_id: str, title: str, text: str = "") -> None:
    db.add(MachineEvent(machine_id=c.machine_id, on=msk_today(), kind="warranty", title=f"{c.number}: {title}"[:300], text=text, party="internal",
                        case_id=c.id, author_id=user_id))


def case_summary(db: Session, c) -> dict:
    from ..models import ClientMachine, User
    m = db.get(ClientMachine, c.machine_id)
    resp = db.get(User, c.responsible_id) if c.responsible_id else None
    today = msk_today()
    start = c.reported_on or (c.created_at.date() if c.created_at else today)
    waiting = None
    if c.stage == "factory":   # сколько дней ждём завод: с последнего перехода на «Рассмотрение заводом»
        ev = db.scalars(select(MachineEvent).where(MachineEvent.case_id == c.id, MachineEvent.title.like(f"%{wc.STAGE_TITLES['factory']}%"))
                        .order_by(MachineEvent.created_at.desc())).first()
        waiting = (today - ev.on).days if ev else None
    return {"id": c.id, "number": c.number, "machine_id": c.machine_id, "machine": f"{m.manufacturer} {m.model}".strip() if m else "", "serial": m.serial if m else "",
            "client_id": c.client_id, "component": c.component, "symptom": c.symptom[:200], "stage": c.stage, "stage_title": wc.STAGE_TITLES.get(c.stage, c.stage),
            "stage_index": wc.stage_index(c.stage), "decision": c.decision, "decision_title": wc.DECISIONS.get(c.decision, ""), "responsible_name": resp.display_name if resp else "",
            "reported_on": c.reported_on, "days_open": (today - start).days if not c.closed_at else None, "factory_waiting_days": waiting,
            "closed_at": c.closed_at, "costs_total": wc.cost_totals([x for x in c.costs or [] if not x.get("removed")])}


@router.get("/cases")
def cases(open_only: bool = True, machine_id: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    from ..models import Client, WarrantyCase
    stmt = select(WarrantyCase).order_by(WarrantyCase.created_at.desc())
    if open_only:
        stmt = stmt.where(WarrantyCase.closed_at.is_(None))
    if machine_id:
        stmt = stmt.where(WarrantyCase.machine_id == machine_id)
    rows = db.scalars(stmt).all()
    names = dict(db.execute(select(Client.id, Client.name).where(Client.id.in_({c.client_id for c in rows if c.client_id} or {"-"}))).all())
    return {"items": [{**case_summary(db, c), "client_name": names.get(c.client_id, "")} for c in rows], "stages": wc.STAGES, "decisions": wc.DECISIONS}


@router.post("/machines/{mid}/cases", status_code=201)
def create_case(mid: str, body: CaseIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    from ..models import WarrantyCase
    from .parts_warranty import _number
    m = _m_or_404(db, mid)
    if not (body.symptom.strip() or body.component.strip()):
        raise HTTPException(422, "Опишите неисправность: узел или симптом")
    c = WarrantyCase(number=_number(db, WarrantyCase, "ГС"), machine_id=m.id, client_id=m.client_id, site_id=m.site_id, created_by=user.id,
                     responsible_id=user.id, reported_on=msk_today(), costs=[])
    _case_apply(db, c, body)
    db.add(c)
    db.flush()
    _stage_event(db, c, user.id, f"гарантийный случай открыт — {c.component or c.symptom[:80]}", c.symptom)
    audit(db, user.id, m.deal_id, "warranty_case", c.id, "create", None, {"number": c.number, "machine": m.id})
    db.commit()
    return {"id": c.id, "number": c.number}


@router.get("/cases/{cid}")
def case(cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    from ..models import Client, ClientSite, Factory, ServiceRequest, User, WarrantyClaim, WorkOrder
    from ..services.parts_warranty import CLAIM_STATUS
    from ..services.work_orders import REQUEST_STATUSES, STATUSES as ORDER_STATUSES
    c = _case_or_404(db, cid)
    m = _m_or_404(db, c.machine_id)
    d = {k: getattr(c, k) for k in ("id", "number", "machine_id", "client_id", "site_id", "closed_at", "close_reason", "outcome", "client_act", "created_at", *CASE_FIELDS)}
    d.update(case_summary(db, c))
    cl = db.get(Client, c.client_id) if c.client_id else None
    site = db.get(ClientSite, c.site_id) if c.site_id else None
    d["client_name"], d["site_name"] = (cl.name if cl else ""), (site.name if site else m.site)
    d["machine_factory_id"] = m.factory_id
    d["costs"] = [{**x, "payer_title": wc.PAYERS.get(x.get("payer"), ""), "kind_title": wc.COST_KINDS.get(x.get("kind"), "")} for x in c.costs or []]
    d["claims"] = []
    for x in db.scalars(select(WarrantyClaim).where(WarrantyClaim.case_id == c.id)).all():
        f = db.get(Factory, x.supplier_id)
        d["claims"].append({"id": x.id, "number": x.number, "factory": (f.short_name or f.name) if f else "", "status": CLAIM_STATUS.get(x.status, x.status),
                            "sent_at": x.sent_at, "answer_due": x.answer_due, "answer": x.answer})
    d["orders"] = [{"id": w.id, "number": w.number, "status": ORDER_STATUSES.get(w.status, w.status)} for w in
                   db.scalars(select(WorkOrder).where(WorkOrder.warranty_case_id == c.id)).all()]
    d["requests"] = [{"id": r.id, "number": r.number, "status": REQUEST_STATUSES.get(r.status, r.status)} for r in
                     db.scalars(select(ServiceRequest).where(ServiceRequest.warranty_case_id == c.id)).all()]
    # кандидаты для привязки: наряды, обращения и претензии этой машины без случая
    d["link_candidates"] = {
        "order": [{"id": w.id, "number": w.number} for w in db.scalars(select(WorkOrder).where(WorkOrder.machine_id == m.id, WorkOrder.warranty_case_id.is_(None))).all()],
        "request": [{"id": r.id, "number": r.number} for r in db.scalars(select(ServiceRequest).where(ServiceRequest.machine_id == m.id, ServiceRequest.warranty_case_id.is_(None))).all()],
        "claim": [{"id": x.id, "number": x.number} for x in db.scalars(select(WarrantyClaim).where(WarrantyClaim.machine_id == m.id, WarrantyClaim.case_id.is_(None))).all()],
    }
    names: dict[str, str] = {}

    def who(uid):
        if uid and uid not in names:
            u = db.get(User, uid)
            names[uid] = u.display_name if u else ""
        return names.get(uid, "") if uid else ""
    d["messages"] = [{"id": e.id, "on": e.on, "kind": e.kind, "party": e.party, "party_title": fpp.PARTIES.get(e.party, ""), "direction": e.direction,
                      "sender": e.sender, "to_addr": e.to_addr, "cc_addr": e.cc_addr, "subject": e.subject, "title": e.title, "text": e.text,
                      "files": [{"i": i, "name": f.get("name", "")} for i, f in enumerate(e.files or [])], "author": who(e.author_id),
                      "voided": bool(e.voided_at), "void_reason": e.void_reason, "created_at": e.created_at}
                     for e in db.scalars(select(MachineEvent).where(MachineEvent.case_id == c.id).order_by(MachineEvent.on.desc(), MachineEvent.created_at.desc())).all()]
    d["dicts"] = {"stages": wc.STAGES, "decisions": wc.DECISIONS, "remedies": wc.REMEDIES, "payers": wc.PAYERS, "cost_kinds": wc.COST_KINDS}
    d["can_edit"] = user.can("client_fleet", 2)
    return d


@router.put("/cases/{cid}")
def update_case(cid: str, body: CaseIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    c = _case_or_404(db, cid)
    before = (c.decision, c.remedy)
    _case_apply(db, c, body)
    if (c.decision, c.remedy) != before:
        _stage_event(db, c, user.id, "решение: " + " · ".join(x for x in (wc.DECISIONS.get(c.decision, ""), wc.REMEDIES.get(c.remedy, "")) if x),
                     "\n".join(x for x in (c.decision_note, c.remedy_note) if x))
    audit(db, user.id, None, "warranty_case", c.id, "update", None, {k: str(getattr(c, k)) for k in body.model_fields_set})
    db.commit()
    return {"ok": True}


class StageIn(BaseModel):
    stage: str
    comment: str = ""


@router.post("/cases/{cid}/stage")
def case_stage(cid: str, body: StageIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    c = _case_or_404(db, cid)
    if c.closed_at:
        raise HTTPException(409, "Случай закрыт — сначала откройте его снова")
    if body.stage not in wc.OPEN:
        raise HTTPException(422, "Закрытие — отдельной кнопкой «Закрыть случай» с итогом")
    i = wc.stage_index(body.stage)
    if i >= wc.stage_index("decision") and not c.decision:
        raise HTTPException(422, "Сначала укажите решение по случаю")
    if i >= wc.stage_index("remedy") and c.decision not in ("rejected", "not_warranty") and not c.remedy:
        raise HTTPException(422, "Сначала укажите способ устранения")
    if body.stage == c.stage:
        return {"ok": True}
    back = i < wc.stage_index(c.stage)
    c.stage = body.stage
    _stage_event(db, c, user.id, ("возврат на этап «" if back else "этап «") + wc.STAGE_TITLES[body.stage] + "»", body.comment)
    audit(db, user.id, None, "warranty_case", c.id, "stage", None, {"stage": body.stage})
    db.commit()
    return {"ok": True}


class CostIn(BaseModel):
    kind: str = "other"
    payer: str = "berghaus"
    amount: float
    currency: str = "RUB"
    note: str = ""


@router.post("/cases/{cid}/costs", status_code=201)
def add_cost(cid: str, body: CostIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    import uuid
    c = _case_or_404(db, cid)
    if body.payer not in wc.PAYERS or body.kind not in wc.COST_KINDS:
        raise HTTPException(422, "Вид затрат и плательщик — из списка")
    if body.amount <= 0:
        raise HTTPException(422, "Сумма должна быть больше нуля")
    item = {"id": uuid.uuid4().hex[:12], "kind": body.kind, "payer": body.payer, "amount": round(body.amount, 2), "currency": (body.currency or "RUB").upper()[:3],
            "note": body.note.strip(), "by": user.id, "at": datetime.now(timezone.utc).isoformat()}
    c.costs = [*(c.costs or []), item]
    audit(db, user.id, None, "warranty_case", c.id, "cost_add", None, item)
    db.commit()
    return item


class ReasonIn(BaseModel):
    reason: str


@router.post("/cases/{cid}/costs/{cost_id}/remove")
def remove_cost(cid: str, cost_id: str, body: ReasonIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """Затраты не удаляются: строка помечается снятой с причиной и не входит в итоги."""
    c = _case_or_404(db, cid)
    if not body.reason.strip():
        raise HTTPException(422, "Укажите причину")
    found = False
    items = []
    for x in c.costs or []:
        if x.get("id") == cost_id and not x.get("removed"):
            x = {**x, "removed": True, "removed_reason": body.reason.strip(), "removed_by": user.id}
            found = True
        items.append(x)
    if not found:
        raise HTTPException(404, "Строка затрат не найдена")
    c.costs = items
    audit(db, user.id, None, "warranty_case", c.id, "cost_remove", None, {"id": cost_id, "reason": body.reason})
    db.commit()
    return {"ok": True}


class CloseCaseIn(BaseModel):
    outcome: str
    close_reason: str
    client_act: bool = False


@router.post("/cases/{cid}/close")
def close_case(cid: str, body: CloseCaseIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    c = _case_or_404(db, cid)
    if c.closed_at:
        raise HTTPException(409, "Случай уже закрыт")
    if not body.outcome.strip() or not body.close_reason.strip():
        raise HTTPException(422, "Для закрытия нужны итог и основание (акт, письмо завода, решение)")
    if not c.decision:
        raise HTTPException(422, "Перед закрытием укажите решение по случаю")
    c.outcome, c.close_reason, c.client_act = body.outcome.strip(), body.close_reason.strip(), body.client_act
    c.stage, c.closed_at = "closed", datetime.now(timezone.utc)
    _stage_event(db, c, user.id, "случай закрыт — " + wc.DECISIONS.get(c.decision, ""), f"{c.outcome}\nОснование: {c.close_reason}" + ("\nАкт клиента получен" if c.client_act else ""))
    audit(db, user.id, None, "warranty_case", c.id, "close", None, {"outcome": c.outcome})
    db.commit()
    return {"ok": True}


@router.post("/cases/{cid}/reopen")
def reopen_case(cid: str, body: ReasonIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    c = _case_or_404(db, cid)
    if not c.closed_at:
        raise HTTPException(409, "Случай не закрыт")
    if not body.reason.strip():
        raise HTTPException(422, "Укажите причину")
    c.closed_at, c.stage = None, "remedy" if c.remedy else "decision"
    _stage_event(db, c, user.id, "случай открыт снова", body.reason.strip())
    audit(db, user.id, None, "warranty_case", c.id, "reopen", None, {"reason": body.reason})
    db.commit()
    return {"ok": True}


class FactoryClaimIn(BaseModel):
    supplier_id: Optional[str] = None
    answer_days: int = 14


@router.post("/cases/{cid}/factory-claim", status_code=201)
def case_factory_claim(cid: str, body: FactoryClaimIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """Претензия заводу из случая: завод машины, узел и описание, моточасы и дата отказа — черновик в «Гарантии» снабжения."""
    from ..models import Factory, WarrantyClaim
    from .parts_warranty import _number
    c = _case_or_404(db, cid)
    m = _m_or_404(db, c.machine_id)
    sid = body.supplier_id or m.factory_id
    if not sid or db.get(Factory, sid) is None:
        raise HTTPException(422, "Укажите завод: в паспорте машины или здесь")
    desc = "\n".join(x for x in (c.symptom, f"Узел: {c.component}" if c.component else "", f"Код неисправности: {c.fault_code}" if c.fault_code else "",
                                 f"Условия эксплуатации: {c.conditions}" if c.conditions else "", f"Диагностика: {c.cause}" if c.cause else "") if x)
    cl = WarrantyClaim(number=_number(db, WarrantyClaim, "ГП"), supplier_id=sid, client_id=c.client_id, machine_id=m.id, deal_id=m.deal_id, case_id=c.id,
                       failure_on=c.found_on, machine_hours=c.hours, description=desc, created_by=user.id,
                       lines=[{"part_id": None, "article": "", "name": c.component or "узел (уточнить)", "qty": 1, "cost_rub": None}])
    db.add(cl)
    db.flush()
    if wc.stage_index(c.stage) < wc.stage_index("claim"):
        c.stage = "claim"
    _stage_event(db, c, user.id, f"подготовлена претензия заводу {cl.number}")
    audit(db, user.id, m.deal_id, "warranty_claim", cl.id, "create", None, {"number": cl.number, "case": c.number})
    db.commit()
    return {"id": cl.id, "number": cl.number}


class LinkIn(BaseModel):
    kind: str
    id: str


@router.post("/cases/{cid}/link")
def case_link(cid: str, body: LinkIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """Привязать к случаю уже существующий наряд, обращение или претензию заводу этой же машины."""
    from ..models import ServiceRequest, WarrantyClaim, WorkOrder
    c = _case_or_404(db, cid)
    model, attr = {"order": (WorkOrder, "warranty_case_id"), "request": (ServiceRequest, "warranty_case_id"), "claim": (WarrantyClaim, "case_id")}.get(body.kind, (None, ""))
    if model is None:
        raise HTTPException(422, "Что привязать: наряд, обращение или претензию")
    obj = db.get(model, body.id)
    if obj is None or obj.machine_id != c.machine_id:
        raise HTTPException(422, "Документ не найден или относится к другой машине")
    setattr(obj, attr, c.id)
    _stage_event(db, c, user.id, f"привязан документ {obj.number}")
    db.commit()
    return {"ok": True}
