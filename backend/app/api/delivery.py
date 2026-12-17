"""Вкладка «Поставка» (логистика, этап 5а): рейсы сделки — вехи с файлами, документы (проекты и сверка), машины и места, счета."""
from __future__ import annotations

import copy
import os
import shutil
import tempfile
import uuid
from datetime import date, datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from .. import adapters
from ..core.auth import CurrentUser, get_current_user
from ..core.clock import today as msk_today
from ..core.files import safe_filename
from ..core.roles import Role
from ..core.workflow import DealStatus
from ..db import get_db
from ..models import Attachment, Batch, Deal, ExecutionStage
from ..services import delivery as dv
from ..services import delivery_docs as dd
from ..services import execution_service as ex
from ..services.deal_service import audit, ensure_folders
from .common import get_deal_or_404

router = APIRouter(prefix="/api/deals/{deal_id}/delivery", tags=["delivery"])
FOLDER = "07_fact"


def _editor(user: CurrentUser) -> bool:
    return user.has(Role.LOGISTICIAN, Role.CD, Role.GD)


def _write(db: Session, deal_id: str, user: CurrentUser) -> Deal:
    deal = get_deal_or_404(db, deal_id, user)
    if not _editor(user):
        raise HTTPException(403, "Поставку ведёт логист; также КД и ЗГД")
    return deal


def _batch(deal: Deal, batch_id: str) -> Batch:
    b = next((x for x in deal.batches if x.id == batch_id), None)
    if b is None:
        raise HTTPException(404, "Рейс не найден")
    return b


def _save(b: Batch, d: dict) -> None:
    b.delivery = d
    flag_modified(b, "delivery")


def _view(db: Session, deal: Deal, b: Batch) -> dict:
    d = dv.data(b)
    ms = dv.machines(db, deal, b)
    docs = dv.doc_rows(db, deal, b, ms)
    miles = dv.milestones(db, deal, b)
    files = dv.attachments(db, b)
    return {"id": b.id, "name": b.name, "route": b.route, "trip": d["trip"], "milestones": miles, "docs": docs, "machines": ms,
            "places": d["places"], "totals": dv.place_totals(d["places"]), "invoices": dv.invoices_view(deal, b), "files": files,
            "positions": [{"id": p.id, "designation": p.designation, "machine_type": p.machine_type, "qty": p.qty, "zip": dv.is_zip(p)} for p in dv.batch_positions(deal, b)],
            "todo": sum(1 for r in docs if r["todo"]),
            "next": next(({"key": m["key"], "title": m["title"], "date": m["forecast"] or m["plan"], "late": m["late"]} for m in miles if not m["fact"]), None)}


@router.get("")
def get_delivery(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    return {"batches": [_view(db, deal, b) for b in deal.batches], "groups": [{"key": k, "title": t} for k, t in dv.GROUPS],
            "statuses": dv.STATUSES, "can_edit": _editor(user), "status": deal.status.value, "parties": dv.parties(db, deal, deal.batches[0]) if deal.batches else None}


# ------------------------------------------------------------------ рейс

class TripIn(BaseModel):
    trip: dict[str, Any]


@router.put("/{batch_id}/trip")
def put_trip(deal_id: str, batch_id: str, body: TripIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    d = copy.deepcopy(dv.data(b))
    before = dict(d["trip"])
    for k, v in body.trip.items():
        if k not in dv.TRIP_FIELDS:
            continue
        d["trip"][k] = (str(v).strip()[:500] if not isinstance(v, bool) else v) if v not in (None, "") else ("" if k != "through_cmr" else False)
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_trip", before, d["trip"])
    db.commit()
    return _view(db, deal, b)


# ------------------------------------------------------------------ вехи

class MilestoneIn(BaseModel):
    forecast: Optional[date] = None
    fact: Optional[date] = None
    note: str = ""
    set_fact: bool = False          # явно менять факт (в т. ч. снять)
    set_forecast: bool = False


@router.post("/{batch_id}/milestones/{key}")
def set_milestone(deal_id: str, batch_id: str, key: str, body: MilestoneIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    if key not in dv.MS:
        raise HTTPException(404, "Неизвестная веха")
    if body.set_fact and body.fact and body.fact > msk_today():
        raise HTTPException(422, "Фактическая дата не может быть в будущем — для ожидаемой даты укажите прогноз")
    d = copy.deepcopy(dv.data(b))
    own = dict(d["milestones"].get(key) or {})
    before = dict(own)
    if body.set_forecast:
        own["forecast"] = body.forecast.isoformat() if body.forecast else None
    if body.note:
        own["note"] = body.note.strip()[:500]
    m = dv.MS[key]
    if body.set_fact:
        st: Optional[ExecutionStage] = None
        if m["stage"]:
            st = dv._stages(db, deal, b).get(m["stage"])
        if st is not None and deal.status in (DealStatus.CONTRACT, DealStatus.EXECUTION):
            if not ex.can_set(user, st):
                raise HTTPException(403, f"Этап «{st.title}» отмечают другие роли")
            if body.fact:
                prev = ex.previous_open(db, deal, st, body.fact)
                if prev:
                    raise HTTPException(409, prev)
            ex.set_actual(db, deal, st, body.fact, None, body.note, user)
            ex.push_history(st, "actual", body.fact, body.note or ("" if body.fact else "факт снят"), user.id)
            if deal.status == DealStatus.EXECUTION:
                ex.create_stage_tasks(db, deal, user.id)
        else:
            own["fact"] = body.fact.isoformat() if body.fact else None
            if key == "border":
                b.border_actual = body.fact
    d["milestones"][key] = own
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, f"delivery_milestone:{key}", before, {**own, "fact": str(body.fact) if body.set_fact else own.get("fact")})
    db.commit()
    db.refresh(b)
    return _view(db, deal, b)


# ------------------------------------------------------------------ файлы к вехам и документам

def _store(db: Session, deal: Deal, b: Batch, user: CurrentUser, path: str, name: str, links: list[str], comment: str = "", generated: bool = False) -> Attachment:
    try:
        ensure_folders(db, deal)
        stem, ext = os.path.splitext(name)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        stored = adapters.storage().upload(path, deal.storage_folder, FOLDER, f"{stem} [{stamp}-{uuid.uuid4().hex[:6]}]{ext}")
    except Exception as e:   # noqa: BLE001
        raise HTTPException(502, f"Хранилище недоступно: {e}")
    att = Attachment(deal_id=deal.id, folder=FOLDER, entity="delivery", entity_id=b.id, category="|".join(dict.fromkeys(x for x in links if x)),
                     comment=comment[:500], file_name=name, storage_path=stored.path, storage_url=stored.url, sha256=stored.sha256, size=stored.size,
                     uploaded_by=user.id, **({"scan_status": "generated"} if generated else {}))
    db.add(att)
    db.flush()
    return att


@router.post("/{batch_id}/files")
async def upload_files(deal_id: str, batch_id: str, files: list[UploadFile] = File(...), milestone: str = Form(""), doc: str = Form(""),
                       comment: str = Form(""), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Файлы к вехе и (или) документу: подписанные документы, фото, письма. Файл к документу «проверки» → «получен, не сверен»."""
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    if milestone and milestone not in dv.MS:
        raise HTTPException(422, "Неизвестная веха")
    if doc and doc not in dv.DOC:
        raise HTTPException(422, "Неизвестный документ")
    if not milestone and not doc:
        raise HTTPException(422, "Укажите веху или документ")
    names = []
    for f in files:
        data = await f.read()
        if not data:
            continue
        tmp = tempfile.mkdtemp()
        name = safe_filename(f.filename or "file", "file")
        p = os.path.join(tmp, name)
        with open(p, "wb") as fh:
            fh.write(data)
        try:
            _store(db, deal, b, user, p, name, [milestone, doc], comment)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        names.append(name)
    if not names:
        raise HTTPException(422, "Файлы пустые")
    if doc:
        d = copy.deepcopy(dv.data(b))
        st = dict(d["docs"].get(doc) or {})
        if st.get("status") in (None, "", "draft", "sent", "na"):
            st["status"] = "received"
            d["docs"][doc] = st
            _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_files", None, {"files": names, "milestone": milestone, "doc": doc})
    db.commit()
    return _view(db, deal, b)


class LinkIn(BaseModel):
    links: list[str]


@router.put("/{batch_id}/files/{att_id}")
def relink_file(deal_id: str, batch_id: str, att_id: str, body: LinkIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    a = db.get(Attachment, att_id)
    if a is None or a.entity != "delivery" or a.entity_id != b.id:
        raise HTTPException(404)
    a.category = "|".join(x for x in dict.fromkeys(body.links) if x in dv.MS or x in dv.DOC)
    db.commit()
    return _view(db, deal, b)


@router.delete("/{batch_id}/files/{att_id}")
def delete_file(deal_id: str, batch_id: str, att_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    a = db.get(Attachment, att_id)
    if a is None or a.entity != "delivery" or a.entity_id != b.id:
        raise HTTPException(404)
    audit(db, user.id, deal.id, "attachment", a.id, "delivery_file_delete", {"name": a.file_name, "links": a.category}, None)
    a.entity, a.entity_id = "delivery_removed", None     # файл остаётся в хранилище и журнале; из рейса убран
    db.commit()
    return _view(db, deal, b)


# ------------------------------------------------------------------ машины и места

class MachinesIn(BaseModel):
    machines: list[dict[str, Any]]


@router.put("/{batch_id}/machines")
def put_machines(deal_id: str, batch_id: str, body: MachinesIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    ids = {p.id for p in dv.batch_positions(deal, b)}
    d = copy.deepcopy(dv.data(b))
    rows = []
    for m in body.machines:
        if m.get("position_id") not in ids:
            continue
        r = {"position_id": m["position_id"], "unit_no": int(m.get("unit_no") or 1)}
        for k in dv.MACHINE_FIELDS:
            v = m.get(k)
            r[k] = str(v).strip()[:120] if v not in (None,) else ""
        rows.append(r)
    before = d["machines"]
    d["machines"] = rows
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_machines", before, rows)
    db.commit()
    return _view(db, deal, b)


class PlacesIn(BaseModel):
    places: list[dict[str, Any]]


def _num(v) -> Optional[float]:
    try:
        return round(float(str(v).replace(",", ".")), 3) if v not in (None, "") else None
    except ValueError:
        raise HTTPException(422, f"Не число: {v}")


@router.put("/{batch_id}/places")
def put_places(deal_id: str, batch_id: str, body: PlacesIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    d = copy.deepcopy(dv.data(b))
    rows = []
    for x in body.places:
        r = {"id": str(x.get("id") or uuid.uuid4().hex[:8])[:16]}
        for k in dv.PLACE_FIELDS:
            r[k] = _num(x.get(k)) if k in ("length_m", "width_m", "height_m", "net_kg", "gross_kg") else (int(x.get(k) or 1) if k == "qty" else str(x.get(k) or "")[:300])
        if r["net_kg"] and r["gross_kg"] and r["net_kg"] > r["gross_kg"]:
            raise HTTPException(422, f"Место «{r['marks'] or r['contents']}»: нетто больше брутто")
        rows.append(r)
    before = d["places"]
    d["places"] = rows
    _save(b, d)
    t = dv.place_totals(rows)
    if t["gross_kg"]:
        b.weight_kg = t["gross_kg"]
    if t["volume_m3"]:
        b.volume_m3 = t["volume_m3"]
    audit(db, user.id, deal.id, "batch", b.id, "delivery_places", before, rows)
    db.commit()
    return _view(db, deal, b)


@router.post("/{batch_id}/places/suggest")
def suggest_places(deal_id: str, batch_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Черновик мест из позиций и приёмки (не сохраняется, пока логист не нажмёт «Сохранить»)."""
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    return {"places": dv.suggest_places(deal, b, dv.machines(db, deal, b))}


# ------------------------------------------------------------------ документы

class DocIn(BaseModel):
    status: Optional[str] = None
    number: Optional[str] = None
    date: Optional[date] = None
    comment: Optional[str] = None


@router.put("/{batch_id}/docs/{code}")
def put_doc(deal_id: str, batch_id: str, code: str, body: DocIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    if code not in dv.DOC:
        raise HTTPException(404, "Неизвестный документ")
    if body.status is not None and body.status not in dv.STATUSES:
        raise HTTPException(422, "Неизвестный статус")
    if body.number and not dv.number_ok(body.number.strip()):
        raise HTTPException(422, "Номер документа: буквы, цифры, «-», «/», «.»; до 64 знаков")
    d = copy.deepcopy(dv.data(b))
    st = dict(d["docs"].get(code) or {})
    before = dict(st)
    for k in ("status", "number", "comment"):
        v = getattr(body, k)
        if v is not None:
            st[k] = v.strip()
    if body.date is not None:
        st["date"] = body.date.isoformat()
    d["docs"][code] = st
    if code == "dt" and st.get("number"):
        d["trip"]["dt_no"] = st["number"]
    if code == "invoice" and st.get("number"):
        d["trip"]["invoice_no"] = st["number"]
        if st.get("date"):
            d["trip"]["invoice_date"] = st["date"]
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, f"delivery_doc:{code}", before, st)
    db.commit()
    return _view(db, deal, b)


@router.get("/{batch_id}/docs/{code}/check")
def get_check(deal_id: str, batch_id: str, code: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    b = _batch(deal, batch_id)
    if code not in dv.DOC or dv.DOC[code]["mode"] != "check":
        raise HTTPException(404, "Сверка предусмотрена только для входящих документов")
    return {"items": dv.check_template(db, deal, b, code), "doc": dv.DOC[code]}


class CheckIn(BaseModel):
    items: list[dict[str, Any]]
    number: str = ""
    comment: str = ""


@router.put("/{batch_id}/docs/{code}/check")
def put_check(deal_id: str, batch_id: str, code: str, body: CheckIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Итог сверки: все строки «совпадает» → «сверен»; есть «расхождение» → «есть расхождения» (с комментарием)."""
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    if code not in dv.DOC or dv.DOC[code]["mode"] != "check":
        raise HTTPException(404)
    keys = {i["key"] for i in dv.check_template(db, deal, b, code)}
    items = [{"key": i["key"], "actual": str(i.get("actual") or "")[:300], "result": i.get("result") if i.get("result") in ("ok", "diff") else ""}
             for i in body.items if i.get("key") in keys]
    if any(i["result"] == "diff" for i in items) and not body.comment.strip():
        raise HTTPException(422, "Опишите расхождение — оно уйдёт в комментарий документа")
    d = copy.deepcopy(dv.data(b))
    st = dict(d["docs"].get(code) or {})
    before = dict(st)
    done = items and all(i["result"] for i in items) and len(items) == len(keys)
    st["check"] = {"items": items, "by": user.id, "at": datetime.now(timezone.utc).isoformat()}
    st["status"] = "mismatch" if any(i["result"] == "diff" for i in items) else ("checked" if done else (st.get("status") or "received"))
    if body.comment.strip():
        st["comment"] = body.comment.strip()[:1000]
    num = body.number.strip() or next((i["actual"] for i in items if i["key"] == "number" and i["actual"]), "")
    if num:
        if not dv.number_ok(num):
            raise HTTPException(422, "Номер документа: буквы, цифры, «-», «/», «.»; до 64 знаков")
        st["number"] = num
        if code == "dt":
            d["trip"]["dt_no"] = num
    d["docs"][code] = st
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, f"delivery_check:{code}", before, st)
    db.commit()
    return _view(db, deal, b)


@router.get("/{batch_id}/docs/{code}/preview")
def preview_doc(deal_id: str, batch_id: str, code: str, lang: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    b = _batch(deal, batch_id)
    if code not in dd.BUILDERS:
        raise HTTPException(404, "Этот документ CRM не формирует")
    return {**dd.preview(db, deal, b, code, lang if code in dd.LANG_DOCS else ""), "langs": ["en", "zh"] if code in dd.LANG_DOCS else []}


class GenIn(BaseModel):
    lang: str = ""
    pdf: bool = False
    milestone: str = ""


@router.post("/{batch_id}/docs/{code}/generate")
def generate_doc(deal_id: str, batch_id: str, code: str, body: GenIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Проект документа (DOCX, по желанию и PDF) — в документы рейса; статус «проект сформирован», версия +1."""
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    if code not in dd.BUILDERS:
        raise HTTPException(404, "Этот документ CRM не формирует")
    tmp = tempfile.mkdtemp()
    try:
        path, missing = dd.build(db, deal, b, code, tmp, body.lang if code in dd.LANG_DOCS else "")
        links = [code, body.milestone if body.milestone in dv.MS else ""]
        made = [_store(db, deal, b, user, path, os.path.basename(path), links, "проект CRM", generated=True)]
        if body.pdf:
            from ..services.legal_poa import to_pdf
            pdf = to_pdf(path, tmp)
            if pdf:
                made.append(_store(db, deal, b, user, pdf, os.path.basename(pdf), links, "проект CRM", generated=True))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    d = copy.deepcopy(dv.data(b))
    st = dict(d["docs"].get(code) or {})
    before = dict(st)
    st["version"] = int(st.get("version") or 0) + 1
    if st.get("status") in (None, "", "na"):
        st["status"] = "draft"
    st["missing"] = missing
    d["docs"][code] = st
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, f"dlv_gen:{code}", before, {**st, "files": [a.file_name for a in made]})
    db.commit()
    return {**_view(db, deal, b), "generated": [{"id": a.id, "name": a.file_name, "url": f"/api/files/{a.storage_path}"} for a in made],
            "missing": missing, "pdf_missing": body.pdf and len(made) < 2}


# ------------------------------------------------------------------ счета и платежи

class InvoiceIn(BaseModel):
    kind: str = "other"
    vendor: str = Field("", max_length=255)
    number: str = Field("", max_length=64)
    issued: Optional[date] = None
    amount: float = 0
    currency: str = "RUB"
    due: Optional[date] = None
    paid_on: Optional[date] = None
    comment: str = Field("", max_length=500)


def _inv(body: InvoiceIn, iid: str) -> dict:
    if body.kind not in dv.INVOICE_KINDS:
        raise HTTPException(422, "Неизвестная статья")
    if body.amount < 0:
        raise HTTPException(422, "Сумма не может быть отрицательной")
    if body.paid_on and body.paid_on > msk_today():
        raise HTTPException(422, "Дата оплаты не может быть в будущем")
    return {"id": iid, "kind": body.kind, "vendor": body.vendor.strip(), "number": body.number.strip(), "issued": body.issued.isoformat() if body.issued else None,
            "amount": round(body.amount, 2), "currency": (body.currency or "RUB").upper()[:3], "due": body.due.isoformat() if body.due else None,
            "paid_on": body.paid_on.isoformat() if body.paid_on else None, "comment": body.comment.strip()}


@router.post("/{batch_id}/invoices")
def add_invoice(deal_id: str, batch_id: str, body: InvoiceIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    d = copy.deepcopy(dv.data(b))
    row = _inv(body, uuid.uuid4().hex[:10])
    d["invoices"].append(row)
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_invoice_add", None, row)
    db.commit()
    return _view(db, deal, b)


@router.put("/{batch_id}/invoices/{iid}")
def put_invoice(deal_id: str, batch_id: str, iid: str, body: InvoiceIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    d = copy.deepcopy(dv.data(b))
    i = next((n for n, x in enumerate(d["invoices"]) if x.get("id") == iid), None)
    if i is None:
        raise HTTPException(404)
    before = d["invoices"][i]
    d["invoices"][i] = _inv(body, iid)
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_invoice", before, d["invoices"][i])
    db.commit()
    return _view(db, deal, b)


@router.delete("/{batch_id}/invoices/{iid}")
def del_invoice(deal_id: str, batch_id: str, iid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    d = copy.deepcopy(dv.data(b))
    before = [x for x in d["invoices"] if x.get("id") == iid]
    if not before:
        raise HTTPException(404)
    d["invoices"] = [x for x in d["invoices"] if x.get("id") != iid]
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_invoice_delete", before[0], None)
    db.commit()
    return _view(db, deal, b)
