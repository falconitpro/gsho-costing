"""Вкладка «Поставка» (логистика, этапы 5а–5б): рейсы партий — состав машин, вехи с файлами, документы (проекты и сверка), места, счета."""
from __future__ import annotations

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
from ..models import Attachment, Batch, Deal, ExecutionStage, FeedEntry
from ..services import delivery as dv
from ..services import delivery_docs as dd
from ..services import delivery_mail as dm
from ..services import execution_service as ex
from ..services.deal_service import audit, ensure_folders
from .common import get_deal_or_404, lock_active_deal

router = APIRouter(prefix="/api/deals/{deal_id}/delivery", tags=["delivery"])
FOLDER = "07_fact"


def _editor(user: CurrentUser) -> bool:
    return user.has(Role.LOGISTICIAN, Role.CD, Role.GD)


def _write(db: Session, deal_id: str, user: CurrentUser) -> Deal:
    deal = lock_active_deal(db, deal_id, user)
    if not _editor(user):
        raise HTTPException(403, "Поставку ведёт логист; также КД и ЗГД")
    return deal


def _batch(deal: Deal, batch_id: str) -> Batch:
    b = next((x for x in deal.batches if x.id == batch_id), None)
    if b is None:
        raise HTTPException(404, "Партия не найдена")
    return b


def _trip(deal: Deal, batch_id: str, trip_id: str) -> tuple[Batch, dict, dict]:
    """Партия, копия её данных поставки и рейс внутри копии (правки — в копии, затем _save)."""
    b = _batch(deal, batch_id)
    d = dv.data(b)
    t = dv.trip_of(d, trip_id)
    if t is None:
        raise HTTPException(404, "Рейс не найден")
    return b, d, t


def _save(b: Batch, d: dict) -> None:
    b.delivery = d
    flag_modified(b, "delivery")


def _view(db: Session, deal: Deal, b: Batch, tid: str) -> dict:
    d = dv.data(b)
    t = dv.trip_of(d, tid) or d["trips"][0]
    tid = t["id"]
    ms_all = dv.machines(db, deal, b)
    ms = [m for m in ms_all if m["trip_id"] == tid]
    docs = dv.doc_rows(db, deal, b, tid, ms_all)
    miles = dv.milestones(db, deal, b, tid)
    lines = dv.trip_lines(db, deal, b, tid, ms_all)
    return {"id": f"{b.id}:{tid}", "batch_id": b.id, "trip_id": tid, "name": t["name"], "batch_name": b.name, "label": dv.trip_label(b, tid),
            "route": b.route, "trip": t["trip"], "milestones": miles, "docs": docs, "machines": ms,
            "places": t["places"], "totals": dv.place_totals(t["places"]), "invoices": dv.invoices_view(db, deal, b, tid), "files": dv.attachments(db, b, tid),
            "positions": [{"id": p.id, "designation": p.designation, "machine_type": p.machine_type, "qty": n, "zip": dv.is_zip(p)} for p, n in lines],
            "todo": sum(1 for r in docs if r["todo"]), "shipped": any(m["key"] == dv.SHIPPED and m["fact"] for m in miles), "multi": len(d["trips"]) > 1,
            "batch_trips": [{"id": x["id"], "name": x["name"], "units": sum(1 for m in ms_all if m["trip_id"] == x["id"]),
                             "shipped": dv.shipped(db, deal, b, x["id"])} for x in d["trips"]],
            "batch_machines": [{"position_id": m["position_id"], "unit_no": m["unit_no"], "trip_id": m["trip_id"], "serial": m["serial"],
                                "label": f"{m['machine_type']} {m['designation']} №{m['unit_no']}".strip(), "kit": m["kit"]} for m in ms_all],
            "next": next(({"key": m["key"], "title": m["title"], "date": m["forecast"] or m["plan"], "late": m["late"]} for m in miles if not m["fact"]), None)}


def _views(db: Session, deal: Deal) -> list[dict]:
    return [_view(db, deal, b, t["id"]) for b in deal.batches for t in dv.data(b)["trips"]]


@router.get("")
def get_delivery(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    return {"trips": _views(db, deal), "multi_batch": len(deal.batches) > 1, "groups": [{"key": k, "title": t} for k, t in dv.GROUPS],
            "statuses": dv.STATUSES, "can_edit": _editor(user), "status": deal.status.value, "parties": dv.parties(db, deal, deal.batches[0]) if deal.batches else None}


# ------------------------------------------------------------------ состав рейсов партии (5б)

class UnitRef(BaseModel):
    position_id: str
    unit_no: int = 1
    trip_id: str = ""


class NewTripIn(BaseModel):
    name: str = Field("", max_length=40)
    units: list[UnitRef] = []


def _freeze_single(db: Session, deal: Deal, b: Batch, d: dict) -> None:
    """Переход 1 → N рейсов: факты этапов партии переносятся в вехи первого рейса — дальше факт ведётся по рейсам."""
    if len(d["trips"]) != 1:
        return
    t = d["trips"][0]
    for m in dv.milestones(db, deal, b, t["id"]):
        if m["fact"] and not (t["milestones"].get(m["key"]) or {}).get("fact"):
            t["milestones"].setdefault(m["key"], {})["fact"] = m["fact"].isoformat()


def _move(db: Session, deal: Deal, b: Batch, d: dict, moves: list[UnitRef]) -> list[dict]:
    """Перенос машин между рейсами партии. Нельзя трогать рейс, забранный с завода."""
    cur = {(m["position_id"], m["unit_no"]): m for m in dv.machines(db, deal, b)}
    trips = {t["id"] for t in d["trips"]}
    shipped = {t["id"]: dv.shipped(db, deal, b, t["id"]) for t in d["trips"]}
    rows = {(r.get("position_id"), int(r.get("unit_no") or 1)): r for r in d["machines"]}
    done = []
    for u in moves:
        m = cur.get((u.position_id, u.unit_no))
        if m is None:
            raise HTTPException(422, "Машина не из этой партии")
        if u.trip_id not in trips:
            raise HTTPException(422, "Неизвестный рейс")
        if m["trip_id"] == u.trip_id:
            continue
        for tid in (m["trip_id"], u.trip_id):
            if shipped[tid]:
                name = dv.trip_of(d, tid)["name"]
                raise HTTPException(409, f"«{name}» уже забран с завода — состав рейса не меняется")
        r = rows.get((u.position_id, u.unit_no))
        if r is None:
            r = {"position_id": u.position_id, "unit_no": u.unit_no}
            d["machines"].append(r)
            rows[(u.position_id, u.unit_no)] = r
        r["trip_id"] = u.trip_id
        done.append({"unit": f"{m['designation']} №{u.unit_no}", "from": m["trip_id"], "to": u.trip_id})
    return done


@router.post("/{batch_id}/trips")
def add_trip(deal_id: str, batch_id: str, body: NewTripIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Новый рейс партии; машины переносятся сразу (если указаны) или потом в «Составе рейсов»."""
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    d = dv.data(b)
    if len(d["trips"]) >= 20:
        raise HTTPException(422, "Не больше 20 рейсов в партии")
    _freeze_single(db, deal, b, d)
    tid = dv.new_trip_id(d)
    name = body.name.strip() or f"Рейс {tid[1:]}"
    d["trips"].append({"id": tid, "name": name, "trip": {}, "milestones": {}, "docs": {}, "places": [], "invoices": []})
    moved = _move(db, deal, b, d, [UnitRef(position_id=u.position_id, unit_no=u.unit_no, trip_id=tid) for u in body.units])
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_trip_add", None, {"trip": tid, "name": name, "moved": moved})
    db.commit()
    return {"trips": _views(db, deal), "current": f"{b.id}:{tid}"}


class AssignIn(BaseModel):
    units: list[UnitRef]


@router.put("/{batch_id}/assign")
def assign_units(deal_id: str, batch_id: str, body: AssignIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    d = dv.data(b)
    moved = _move(db, deal, b, d, body.units)
    if moved:
        _save(b, d)
        audit(db, user.id, deal.id, "batch", b.id, "delivery_assign", None, {"moved": moved})
        db.commit()
    return {"trips": _views(db, deal), "moved": len(moved)}


class TripNameIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)


@router.put("/{batch_id}/t/{trip_id}")
def rename_trip(deal_id: str, batch_id: str, trip_id: str, body: TripNameIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Укажите название рейса")
    if any(x["name"].lower() == name.lower() and x["id"] != trip_id for x in d["trips"]):
        raise HTTPException(422, "Рейс с таким названием уже есть в партии")
    before, t["name"] = t["name"], name
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_trip_name", {"name": before}, {"name": name})
    db.commit()
    return {"trips": _views(db, deal)}


@router.delete("/{batch_id}/t/{trip_id}")
def delete_trip(deal_id: str, batch_id: str, trip_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Удалить можно только пустой рейс: без машин, файлов, счетов и фактов вех. Последний рейс партии не удаляется."""
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    if len(d["trips"]) == 1:
        raise HTTPException(409, "В партии должен остаться хотя бы один рейс")
    why = []
    if dv.machines(db, deal, b, trip_id):
        why.append("машины — перенесите их в другой рейс")
    if dv.attachments(db, b, trip_id):
        why.append("файлы")
    if t["invoices"]:
        why.append("счета")
    if any((v or {}).get("fact") for v in t["milestones"].values()):
        why.append("факты вех")
    if why:
        raise HTTPException(409, "Рейс не пустой: " + ", ".join(why))
    d["trips"] = [x for x in d["trips"] if x["id"] != trip_id]
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_trip_delete", {"trip": trip_id, "name": t["name"]}, None)
    db.commit()
    return {"trips": _views(db, deal)}


# ------------------------------------------------------------------ данные рейса

class TripIn(BaseModel):
    trip: dict[str, Any]


@router.put("/{batch_id}/t/{trip_id}/trip")
def put_trip(deal_id: str, batch_id: str, trip_id: str, body: TripIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    before = dict(t["trip"])
    for k, v in body.trip.items():
        if k not in dv.TRIP_FIELDS:
            continue
        t["trip"][k] = (str(v).strip()[:500] if not isinstance(v, bool) else v) if v not in (None, "") else ("" if k != "through_cmr" else False)
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_trip", before, {"trip_id": trip_id, **t["trip"]})
    db.commit()
    return _view(db, deal, b, trip_id)


# ------------------------------------------------------------------ вехи

class MilestoneIn(BaseModel):
    forecast: Optional[date] = None
    fact: Optional[date] = None
    note: str = ""
    set_fact: bool = False          # явно менять факт (в т. ч. снять)
    set_forecast: bool = False
    source: str = Field("", max_length=36)     # сообщение ленты, из которого взята дата (6б)


LINKED = [m["key"] for m in dv.MILESTONES if m["stage"]]


def _stage_fact(db: Session, deal: Deal, st: ExecutionStage, on: Optional[date], note: str, user: CurrentUser) -> None:
    if on:
        prev = ex.previous_open(db, deal, st, on)
        if prev:
            raise HTTPException(409, prev)
    if not ex.stage_in_scope(deal, st):
        raise HTTPException(409, "Этап не входит в выигранный состав поставки")
    conflict = ex.following_actual_conflict(db, deal, st, on)
    if conflict:
        raise HTTPException(409, conflict)
    ex.set_actual(db, deal, st, on, None, note, user)
    ex.push_history(st, "actual", on, note or ("" if on else "факт снят"), user.id)
    if deal.status == DealStatus.EXECUTION:
        ex.create_stage_tasks(db, deal, user.id)


@router.post("/{batch_id}/t/{trip_id}/milestones/{key}")
def set_milestone(deal_id: str, batch_id: str, trip_id: str, key: str, body: MilestoneIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    if key not in dv.MS:
        raise HTTPException(404, "Неизвестная веха")
    if body.set_fact and body.fact and body.fact > msk_today():
        raise HTTPException(422, "Фактическая дата не может быть в будущем — для ожидаемой даты укажите прогноз")
    own = dict(t["milestones"].get(key) or {})
    before = dict(own)
    if body.set_forecast:
        own["forecast"] = body.forecast.isoformat() if body.forecast else None
    if body.note:
        own["note"] = body.note.strip()[:500]
    if body.source:
        own["source"] = body.source
    elif body.set_fact or body.set_forecast:
        own.pop("source", None)          # дату поставили вручную или по документу — письмо больше не источник
    m = dv.MS[key]
    st: Optional[ExecutionStage] = dv._stages(db, deal, b).get(m["stage"]) if m["stage"] else None
    live = st is not None and deal.status in (DealStatus.CONTRACT, DealStatus.EXECUTION)
    single = len(d["trips"]) == 1
    if body.set_fact:
        if live and not ex.can_set(user, st):
            raise HTTPException(403, f"Этап «{st.title}» отмечают другие роли")
        if single and live:
            _stage_fact(db, deal, st, body.fact, body.note, user)
        else:
            if not single and body.fact and key in LINKED and LINKED.index(key) > 0:
                pk = LINKED[LINKED.index(key) - 1]
                pf = dv._d((t["milestones"].get(pk) or {}).get("fact"))
                if not pf or pf > body.fact:
                    raise HTTPException(409, f"Сначала отметьте в этом рейсе «{dv.MS[pk]['title']}» (не позже {body.fact.strftime('%d.%m.%Y')})")
            own["fact"] = body.fact.isoformat() if body.fact else None
            if key == "border" and single:
                b.border_actual = body.fact
    t["milestones"][key] = own
    _save(b, d)
    if body.set_fact and not single and m["stage"]:
        # этап партии — когда веху прошли все рейсы с машинами (дата — самая поздняя)
        occupied = [x for x in d["trips"] if dv.machines(db, deal, b, x["id"])] or d["trips"]
        facts = [dv._d((x["milestones"].get(key) or {}).get("fact")) for x in occupied]
        target = max(facts) if facts and all(facts) else None
        if key == "border":
            b.border_actual = target
        if live and st.actual_on != target:
            _stage_fact(db, deal, st, target, f"все рейсы партии: {', '.join(x['name'] for x in occupied)}" if target else "не все рейсы прошли веху", user)
    audit(db, user.id, deal.id, "batch", b.id, f"delivery_milestone:{key}", before, {**own, "trip_id": trip_id, "fact": str(body.fact) if body.set_fact else own.get("fact")})
    db.commit()
    db.refresh(b)
    return _view(db, deal, b, trip_id)


# ------------------------------------------------------------------ файлы к вехам и документам

def _store(db: Session, deal: Deal, b: Batch, tid: str, user: CurrentUser, path: str, name: str, links: list[str], comment: str = "", generated: bool = False) -> Attachment:
    try:
        ensure_folders(db, deal)
        stem, ext = os.path.splitext(name)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        stored = adapters.storage().upload(path, deal.storage_folder, FOLDER, f"{stem} [{stamp}-{uuid.uuid4().hex[:6]}]{ext}")
    except Exception as e:   # noqa: BLE001
        raise HTTPException(502, f"Хранилище недоступно: {e}")
    att = Attachment(deal_id=deal.id, folder=FOLDER, entity="delivery", entity_id=b.id, category="|".join(dict.fromkeys(x for x in [f"@{tid}", *links] if x)),
                     comment=comment[:500], file_name=name, storage_path=stored.path, storage_url=stored.url, sha256=stored.sha256, size=stored.size,
                     uploaded_by=user.id, **({"scan_status": "generated"} if generated else {}))
    db.add(att)
    db.flush()
    return att


@router.post("/{batch_id}/t/{trip_id}/files")
async def upload_files(deal_id: str, batch_id: str, trip_id: str, files: list[UploadFile] = File(...), milestone: str = Form(""), doc: str = Form(""),
                       comment: str = Form(""), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Файлы к вехе и (или) документу рейса: подписанные документы, фото, письма. Файл к документу «проверки» → «получен, не сверен»."""
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    if milestone and milestone not in dv.MS:
        raise HTTPException(422, "Неизвестная веха")
    if doc and doc not in dv.DOC:
        raise HTTPException(422, "Неизвестный документ")
    if not milestone and not doc:
        raise HTTPException(422, "Укажите веху или документ")
    names = []
    for f in files:
        raw = await f.read()
        if not raw:
            continue
        tmp = tempfile.mkdtemp()
        name = safe_filename(f.filename or "file", "file")
        p = os.path.join(tmp, name)
        with open(p, "wb") as fh:
            fh.write(raw)
        try:
            _store(db, deal, b, trip_id, user, p, name, [milestone, doc], comment)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        names.append(name)
    if not names:
        raise HTTPException(422, "Файлы пустые")
    if doc:
        st = dict(t["docs"].get(doc) or {})
        if st.get("status") in (None, "", "draft", "sent", "na"):
            st["status"] = "received"
            t["docs"][doc] = st
            _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_files", None, {"files": names, "trip_id": trip_id, "milestone": milestone, "doc": doc})
    db.commit()
    return _view(db, deal, b, trip_id)


class LinkIn(BaseModel):
    links: list[str]


def _att(db: Session, b: Batch, trip_id: str, att_id: str) -> Attachment:
    a = db.get(Attachment, att_id)
    if a is None or a.entity != "delivery" or a.entity_id != b.id or dv.file_trip(a, dv.data(b)["trips"][0]["id"]) != trip_id:
        raise HTTPException(404)
    return a


@router.put("/{batch_id}/t/{trip_id}/files/{att_id}")
def relink_file(deal_id: str, batch_id: str, trip_id: str, att_id: str, body: LinkIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b, _, _ = _trip(deal, batch_id, trip_id)
    a = _att(db, b, trip_id, att_id)
    a.category = "|".join([f"@{trip_id}", *[x for x in dict.fromkeys(body.links) if x in dv.MS or x in dv.DOC]])
    db.commit()
    return _view(db, deal, b, trip_id)


@router.delete("/{batch_id}/t/{trip_id}/files/{att_id}")
def delete_file(deal_id: str, batch_id: str, trip_id: str, att_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b, _, _ = _trip(deal, batch_id, trip_id)
    a = _att(db, b, trip_id, att_id)
    audit(db, user.id, deal.id, "attachment", a.id, "delivery_file_delete", {"name": a.file_name, "links": a.category}, None)
    a.entity, a.entity_id = "delivery_removed", None     # файл остаётся в хранилище и журнале; из рейса убран
    db.commit()
    return _view(db, deal, b, trip_id)


# ------------------------------------------------------------------ машины и места

class MachinesIn(BaseModel):
    machines: list[dict[str, Any]]
    trip_id: str = ""


@router.put("/{batch_id}/machines")
def put_machines(deal_id: str, batch_id: str, body: MachinesIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Данные машин (зав. №, двигатель, № 81, ДТ машины). Рейс машины здесь не меняется — для этого «Состав рейсов»."""
    deal = _write(db, deal_id, user)
    b = _batch(deal, batch_id)
    ids = {p.id for p in dv.batch_positions(deal, b)}
    d = dv.data(b)
    rows = {(r.get("position_id"), int(r.get("unit_no") or 1)): r for r in d["machines"]}
    before = [dict(r) for r in d["machines"]]
    for m in body.machines:
        if m.get("position_id") not in ids:
            continue
        key = (m["position_id"], int(m.get("unit_no") or 1))
        r = rows.get(key)
        if r is None:
            r = {"position_id": key[0], "unit_no": key[1]}
            d["machines"].append(r)
            rows[key] = r
        for k in dv.MACHINE_FIELDS:
            v = m.get(k)
            r[k] = str(v).strip()[:120] if v is not None else ""
        if r.get("dt_no") and not dv.number_ok(r["dt_no"]):
            raise HTTPException(422, "Номер ДТ: буквы, цифры, «-», «/», «.»; до 64 знаков")
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_machines", before, d["machines"])
    db.commit()
    tid = body.trip_id if dv.trip_of(d, body.trip_id) else d["trips"][0]["id"]
    return _view(db, deal, b, tid)


class PlacesIn(BaseModel):
    places: list[dict[str, Any]]


def _num(v) -> Optional[float]:
    try:
        return round(float(str(v).replace(",", ".")), 3) if v not in (None, "") else None
    except ValueError:
        raise HTTPException(422, f"Не число: {v}")


@router.put("/{batch_id}/t/{trip_id}/places")
def put_places(deal_id: str, batch_id: str, trip_id: str, body: PlacesIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    rows = []
    for x in body.places:
        r = {"id": str(x.get("id") or uuid.uuid4().hex[:8])[:16]}
        for k in dv.PLACE_FIELDS:
            r[k] = _num(x.get(k)) if k in ("length_m", "width_m", "height_m", "net_kg", "gross_kg") else (int(x.get(k) or 1) if k == "qty" else str(x.get(k) or "")[:300])
        if r["net_kg"] and r["gross_kg"] and r["net_kg"] > r["gross_kg"]:
            raise HTTPException(422, f"Место «{r['marks'] or r['contents']}»: нетто больше брутто")
        rows.append(r)
    before = t["places"]
    t["places"] = rows
    _save(b, d)
    tot = dv.batch_place_totals(b)
    if tot["gross_kg"]:
        b.weight_kg = tot["gross_kg"]
    if tot["volume_m3"]:
        b.volume_m3 = tot["volume_m3"]
    audit(db, user.id, deal.id, "batch", b.id, "delivery_places", before, {"trip_id": trip_id, "places": rows})
    db.commit()
    return _view(db, deal, b, trip_id)


@router.post("/{batch_id}/t/{trip_id}/places/suggest")
def suggest_places(deal_id: str, batch_id: str, trip_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Черновик мест рейса из позиций и приёмки (не сохраняется, пока логист не нажмёт «Сохранить»)."""
    deal = _write(db, deal_id, user)
    b, _, _ = _trip(deal, batch_id, trip_id)
    return {"places": dv.suggest_places(db, deal, b, trip_id)}


# ------------------------------------------------------------------ документы

class DocIn(BaseModel):
    status: Optional[str] = None
    number: Optional[str] = None
    date: Optional[date] = None
    comment: Optional[str] = None


@router.put("/{batch_id}/t/{trip_id}/docs/{code}")
def put_doc(deal_id: str, batch_id: str, trip_id: str, code: str, body: DocIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    if code not in dv.DOC:
        raise HTTPException(404, "Неизвестный документ")
    if body.status is not None and body.status not in dv.STATUSES:
        raise HTTPException(422, "Неизвестный статус")
    if body.number and not dv.number_ok(body.number.strip()):
        raise HTTPException(422, "Номер документа: буквы, цифры, «-», «/», «.»; до 64 знаков")
    st = dict(t["docs"].get(code) or {})
    before = dict(st)
    for k in ("status", "number", "comment"):
        v = getattr(body, k)
        if v is not None:
            st[k] = v.strip()
    if body.date is not None:
        st["date"] = body.date.isoformat()
    t["docs"][code] = st
    if code == "dt" and st.get("number"):
        t["trip"]["dt_no"] = st["number"]
    if code == "invoice" and st.get("number"):
        t["trip"]["invoice_no"] = st["number"]
        if st.get("date"):
            t["trip"]["invoice_date"] = st["date"]
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, f"delivery_doc:{code}", before, {**st, "trip_id": trip_id})
    db.commit()
    return _view(db, deal, b, trip_id)


@router.get("/{batch_id}/t/{trip_id}/docs/{code}/check")
def get_check(deal_id: str, batch_id: str, trip_id: str, code: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    b, _, _ = _trip(deal, batch_id, trip_id)
    if code not in dv.DOC or dv.DOC[code]["mode"] != "check":
        raise HTTPException(404, "Сверка предусмотрена только для входящих документов")
    return {"items": dv.check_template(db, deal, b, trip_id, code), "doc": dv.DOC[code]}


class CheckIn(BaseModel):
    items: list[dict[str, Any]]
    number: str = ""
    comment: str = ""


@router.put("/{batch_id}/t/{trip_id}/docs/{code}/check")
def put_check(deal_id: str, batch_id: str, trip_id: str, code: str, body: CheckIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Итог сверки: все строки «совпадает» → «сверен»; есть «расхождение» → «есть расхождения» (с комментарием)."""
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    if code not in dv.DOC or dv.DOC[code]["mode"] != "check":
        raise HTTPException(404)
    keys = {i["key"] for i in dv.check_template(db, deal, b, trip_id, code)}
    items = [{"key": i["key"], "actual": str(i.get("actual") or "")[:300], "result": i.get("result") if i.get("result") in ("ok", "diff") else ""}
             for i in body.items if i.get("key") in keys]
    if any(i["result"] == "diff" for i in items) and not body.comment.strip():
        raise HTTPException(422, "Опишите расхождение — оно уйдёт в комментарий документа")
    st = dict(t["docs"].get(code) or {})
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
            t["trip"]["dt_no"] = num
    t["docs"][code] = st
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, f"delivery_check:{code}", before, {**st, "trip_id": trip_id})
    db.commit()
    return _view(db, deal, b, trip_id)


@router.get("/{batch_id}/t/{trip_id}/docs/{code}/preview")
def preview_doc(deal_id: str, batch_id: str, trip_id: str, code: str, lang: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    b, _, _ = _trip(deal, batch_id, trip_id)
    if code not in dd.BUILDERS:
        raise HTTPException(404, "Этот документ CRM не формирует")
    return {**dd.preview(db, deal, b, trip_id, code, lang if code in dd.LANG_DOCS else ""), "langs": ["en", "zh"] if code in dd.LANG_DOCS else []}


class GenIn(BaseModel):
    lang: str = ""
    pdf: bool = False
    milestone: str = ""


@router.post("/{batch_id}/t/{trip_id}/docs/{code}/generate")
def generate_doc(deal_id: str, batch_id: str, trip_id: str, code: str, body: GenIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Проект документа рейса (DOCX, по желанию и PDF) — в документы рейса; статус «проект сформирован», версия +1."""
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    if code not in dd.BUILDERS:
        raise HTTPException(404, "Этот документ CRM не формирует")
    tmp = tempfile.mkdtemp()
    try:
        path, missing = dd.build(db, deal, b, trip_id, code, tmp, body.lang if code in dd.LANG_DOCS else "")
        links = [code, body.milestone if body.milestone in dv.MS else ""]
        made = [_store(db, deal, b, trip_id, user, path, os.path.basename(path), links, "проект CRM", generated=True)]
        if body.pdf:
            from ..services.legal_poa import to_pdf
            pdf = to_pdf(path, tmp)
            if pdf:
                made.append(_store(db, deal, b, trip_id, user, pdf, os.path.basename(pdf), links, "проект CRM", generated=True))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    st = dict(t["docs"].get(code) or {})
    before = dict(st)
    st["version"] = int(st.get("version") or 0) + 1
    if st.get("status") in (None, "", "na"):
        st["status"] = "draft"
    st["missing"] = missing
    t["docs"][code] = st
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, f"dlv_gen:{code}", before, {**st, "trip_id": trip_id, "files": [a.file_name for a in made]})
    db.commit()
    return {**_view(db, deal, b, trip_id), "generated": [{"id": a.id, "name": a.file_name, "url": f"/api/files/{a.storage_path}"} for a in made],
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


@router.post("/{batch_id}/t/{trip_id}/invoices")
def add_invoice(deal_id: str, batch_id: str, trip_id: str, body: InvoiceIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    row = _inv(body, uuid.uuid4().hex[:10])
    t["invoices"].append(row)
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_invoice_add", None, {**row, "trip_id": trip_id})
    db.commit()
    return _view(db, deal, b, trip_id)


@router.put("/{batch_id}/t/{trip_id}/invoices/{iid}")
def put_invoice(deal_id: str, batch_id: str, trip_id: str, iid: str, body: InvoiceIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    i = next((n for n, x in enumerate(t["invoices"]) if x.get("id") == iid), None)
    if i is None:
        raise HTTPException(404)
    before = t["invoices"][i]
    t["invoices"][i] = _inv(body, iid)
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_invoice", before, {**t["invoices"][i], "trip_id": trip_id})
    db.commit()
    return _view(db, deal, b, trip_id)


@router.delete("/{batch_id}/t/{trip_id}/invoices/{iid}")
def del_invoice(deal_id: str, batch_id: str, trip_id: str, iid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    before = [x for x in t["invoices"] if x.get("id") == iid]
    if not before:
        raise HTTPException(404)
    t["invoices"] = [x for x in t["invoices"] if x.get("id") != iid]
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, "delivery_invoice_delete", before[0], None)
    db.commit()
    return _view(db, deal, b, trip_id)


# ------------------------------------------------------------------ этап 6: ИИ читает входящий документ

class RecognizeIn(BaseModel):
    attachment_id: str


@router.post("/{batch_id}/t/{trip_id}/docs/{code}/recognize")
def recognize_doc(deal_id: str, batch_id: str, trip_id: str, code: str, body: RecognizeIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Черновик по файлу документа: строки сверки, поля рейса, данные машин, факты вех. Ничего не сохраняет."""
    from ..adapters.llm import LLMNotConfigured, LLMProviderError
    from ..services import ai_gateway as gw
    from ..services import deal_spec as ds
    from ..services import delivery_ai as dai
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    if code not in dai.CODES:
        raise HTTPException(404, "ИИ читает входящие документы: инвойс, ДС/СС, экспортную декларацию, ДТ, ДТС-1, ЭПСМ, CMR")
    att = _att(db, b, trip_id, body.attachment_id)
    if not ds.is_spec(att.file_name):
        raise HTTPException(422, "Формат не читается: нужен PDF, DOCX, XLSX, скан или фото")
    tmp = tempfile.mkdtemp()
    try:
        path = os.path.join(tmp, safe_filename(att.file_name, "doc"))
        adapters.storage().download(att.storage_path, path)
        text, pages = ds.read_text(db, user.id, path, dai.OCR_PROMPT)
        if len(text.strip()) < 40:
            raise HTTPException(422, "Текст документа не прочитан — проверьте файл или внесите данные вручную")
        raw, model = dai.recognize(db, user.id, code, text)
    except gw.AiBlocked as e:
        raise HTTPException(409, str(e))
    except LLMNotConfigured as e:
        raise HTTPException(409, f"ИИ не подключён: {e}")
    except LLMProviderError as e:
        raise HTTPException(502, f"Модель не ответила: {str(e)[:300]}")
    except ValueError as e:
        raise HTTPException(422, str(e))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    rows = dv.check_template(db, deal, b, trip_id, code) if dv.DOC[code]["mode"] == "check" else []
    res = dai.build(code, raw, text, rows, t["trip"], dv.machines(db, deal, b, trip_id), dv.milestones(db, deal, b, trip_id))
    audit(db, user.id, deal.id, "batch", b.id, f"delivery_ai:{code}", None,
          {"trip_id": trip_id, "file": att.file_name, "pages": pages, "model": model, "rows": sum(1 for r in res["rows"] if r["ai"]),
           "trip": len(res["trip"]), "machines": len(res["machines"]), "milestones": len(res["milestones"])})
    db.commit()
    return {**res, "file": att.file_name, "attachment_id": att.id, "recognized_pages": pages, "model": model}


class AiMachine(BaseModel):
    position_id: str
    unit_no: int
    values: dict[str, str]


class AiMs(BaseModel):
    key: str
    fact: date


class ApplyIn(BaseModel):
    code: str
    number: str = ""
    doc_date: Optional[date] = None
    trip: dict[str, str] = Field(default_factory=dict)
    machines: list[AiMachine] = Field(default_factory=list)
    milestones: list[AiMs] = Field(default_factory=list)


@router.post("/{batch_id}/t/{trip_id}/ai/apply")
def apply_ai(deal_id: str, batch_id: str, trip_id: str, body: ApplyIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Применить выбранные логистом предложения ИИ: поля рейса, данные машин, номер документа и факты вех (с обычными проверками)."""
    from ..services import delivery_ai as dai
    deal = _write(db, deal_id, user)
    b, d, t = _trip(deal, batch_id, trip_id)
    if body.code not in dai.CODES:
        raise HTTPException(404)
    allowed = {f for _, f in dai.TRIP_MAP.get(body.code, [])}
    before = {"trip": dict(t["trip"]), "machines": [dict(m) for m in d["machines"]], "doc": dict(t["docs"].get(body.code) or {})}
    for k, v in body.trip.items():
        if k in allowed and v.strip():
            if k == "dt_no" and not dv.number_ok(v.strip()):
                raise HTTPException(422, "Номер ДТ: буквы, цифры, «-», «/», «.»; до 64 знаков")
            t["trip"][k] = v.strip()[:500]
    mine = {(m["position_id"], m["unit_no"]) for m in dv.machines(db, deal, b, trip_id)}
    rows = {(r.get("position_id"), int(r.get("unit_no") or 1)): r for r in d["machines"]}
    fields = {f for _, f, _ in dai.MACHINE_MAP}
    for m in body.machines:
        key = (m.position_id, m.unit_no)
        if key not in mine:
            raise HTTPException(409, "Машина не в этом рейсе")
        r = rows.get(key)
        if r is None:
            r = {"position_id": key[0], "unit_no": key[1], "trip_id": trip_id}
            d["machines"].append(r)
            rows[key] = r
        for k, v in m.values.items():
            if k in fields and v.strip():
                r[k] = v.strip()[:120]
    st = dict(t["docs"].get(body.code) or {})
    if body.number.strip():
        if not dv.number_ok(body.number.strip()):
            raise HTTPException(422, "Номер документа: буквы, цифры, «-», «/», «.»; до 64 знаков")
        st["number"] = body.number.strip()
    if body.doc_date:
        st["date"] = body.doc_date.isoformat()
    if dv.DOC[body.code]["mode"] == "check" and st.get("status", "") in ("", "sent"):
        st["status"] = "received"
    t["docs"][body.code] = st
    _save(b, d)
    audit(db, user.id, deal.id, "batch", b.id, f"delivery_ai_apply:{body.code}", before,
          {"trip_id": trip_id, "trip": body.trip, "machines": [m.model_dump() for m in body.machines], "doc": st,
           "milestones": [{"key": x.key, "fact": x.fact.isoformat()} for x in body.milestones]})
    db.commit()
    errors: list[str] = []
    order = [m["key"] for m in dv.MILESTONES]
    for x in sorted(body.milestones, key=lambda x: order.index(x.key) if x.key in order else 99):
        try:
            set_milestone(deal_id, batch_id, trip_id, x.key,
                          MilestoneIn(fact=x.fact, set_fact=True, note=f"по документу: {dv.DOC[body.code]['title']}"), db, user)
        except HTTPException as e:
            db.rollback()
            errors.append(f"{dv.MS.get(x.key, {}).get('title', x.key)}: {e.detail}")
    db.refresh(b)
    return {**_view(db, deal, b, trip_id), "errors": errors}


# ------------------------------------------------------------------ этап 6б: даты вех из писем и сообщений

def _mail_trips(db: Session, deal: Deal) -> list[dict]:
    out = []
    for b in deal.batches:
        d = dv.data(b)
        for t in d["trips"]:
            out.append({"key": f"{b.id}:{t['id']}", "label": f"{b.name}, {t['name']}" if len(deal.batches) > 1 else t["name"],
                        "idents": dm.idents(t["trip"], dv.machines(db, deal, b, t["id"])),
                        "milestones": {m["key"]: {"fact": m["fact"], "forecast": m["forecast"]} for m in dv.milestones(db, deal, b, t["id"])}})
    return out


def _mail_entry(db: Session, deal: Deal, entry_id: str, user: CurrentUser) -> FeedEntry:
    from ..services import deal_feed as feed
    e = db.get(FeedEntry, entry_id)
    if e is None or e.deal_id != deal.id or e.deleted_at is not None or not (e.kind == "mail_in" or dm.pasted(e)) \
            or feed.entry_section(e) not in feed.visible_sections(user):
        raise HTTPException(404, "Сообщение не найдено")
    return e


def _mail_view(db: Session, deal: Deal, rows: list[FeedEntry]) -> list[dict]:
    st = dm.states(deal)
    ids = {i for e in rows for i in (e.attachment_ids or [])}
    atts = {a.id: a for a in db.query(Attachment).filter(Attachment.id.in_(ids)).all()} if ids else {}
    return [{"id": e.id, "at": e.at.isoformat(), "label": dm.source_label(e), "subject": "" if dm.pasted(e) else e.subject, "body": e.body,
             "state": (st.get(e.id) or {}).get("st", ""),
             "files": [{"id": a.id, "name": a.file_name, "url": f"/api/files/{a.storage_path}"} for a in (atts.get(i) for i in e.attachment_ids or []) if a]}
            for e in rows]


def _mail_list(db: Session, deal: Deal, user: CurrentUser) -> dict:
    items = _mail_view(db, deal, dm.entries(db, deal, user))
    return {"items": items, "open": sum(1 for x in items if not x["state"]),
            "trips": [{"key": t["key"], "label": t["label"]} for t in _mail_trips(db, deal)]}


def _mail_state(deal: Deal, entry_id: str, st: str, user: CurrentUser) -> None:
    for i, b in enumerate(deal.batches):
        d = dv.data(b)
        mail = dict(d.get("mail") or {})
        had = mail.pop(entry_id, None)
        if st and i == 0:
            mail[entry_id] = {"st": st, "at": datetime.now(timezone.utc).isoformat(), "by": user.id}
        if had or (st and i == 0):
            d["mail"] = mail
            _save(b, d)


@router.get("/mail")
def list_mail(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return _mail_list(db, get_deal_or_404(db, deal_id, user), user)


@router.get("/mail/{entry_id}")
def one_mail(deal_id: str, entry_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    return _mail_view(db, deal, [_mail_entry(db, deal, entry_id, user)])[0]


@router.post("/mail", status_code=201)
async def paste_message(deal_id: str, source: str = Form("wechat"), sender: str = Form("", max_length=200), on: Optional[date] = Form(None),
                        text: str = Form("", max_length=20000), files: list[UploadFile] = File([]), db: Session = Depends(get_db),
                        user: CurrentUser = Depends(get_current_user)):
    """Сообщение WeChat или запись разговора — в ленту сделки (раздел «Логистика»): текст и (или) снимки."""
    from .deal_feed import _store as store_feed
    deal = _write(db, deal_id, user)
    if not deal.batches:
        raise HTTPException(409, "Рейсов пока нет")
    if source not in dm.SOURCES:
        raise HTTPException(422, "Неизвестный источник")
    if on and on > msk_today():
        raise HTTPException(422, "Дата сообщения не может быть в будущем")
    if len(files) > 5:
        raise HTTPException(422, "Не больше 5 снимков за раз")
    shots = []
    for f in files:
        name = f.filename or "снимок.png"
        if not name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            raise HTTPException(422, "Снимок переписки — PNG, JPG или WEBP")
        raw = await f.read()
        if raw:
            shots.append((name, raw))
    if not text.strip() and not shots:
        raise HTTPException(422, "Вставьте текст сообщения или снимок")
    atts = [store_feed(db, deal, user, n, raw, "снимок переписки") for n, raw in shots]
    at = datetime.now(timezone.utc) if not on or on == msk_today() else datetime(on.year, on.month, on.day, 9, tzinfo=timezone.utc)
    e = FeedEntry(deal_id=deal.id, kind="comment", direction="in", section="logistics", subject=dm.SOURCES[source], counterparty=sender.strip(),
                  body=text.strip(), user_id=user.id, tags=["a_carrier"], attachment_ids=[a.id for a in atts], at=at)
    db.add(e)
    db.flush()
    for a in atts:
        a.entity_id = e.id
    audit(db, user.id, deal.id, "deal_feed", e.id, "delivery_message", None, {"source": source, "files": len(atts)})
    db.commit()
    return {**_mail_list(db, deal, user), "id": e.id}


@router.post("/mail/{entry_id}/parse")
def parse_mail(deal_id: str, entry_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Предложения дат вех по сообщению. Ничего не сохраняет."""
    from ..adapters.llm import LLMNotConfigured, LLMProviderError
    from ..services import ai_gateway as gw
    from ..services import deal_spec as ds
    deal = get_deal_or_404(db, deal_id, user)          # без блокировки сделки: модель отвечает до минуты
    if not _editor(user):
        raise HTTPException(403, "Поставку ведёт логист; также КД и ЗГД")
    e = _mail_entry(db, deal, entry_id, user)
    trips = _mail_trips(db, deal)
    if not trips:
        raise HTTPException(409, "Рейсов пока нет")
    text, shots = "\n".join(x for x in ("" if dm.pasted(e) else e.subject, dm.fresh(e.body)) if x), ""
    tmp = tempfile.mkdtemp()
    try:
        if dm.pasted(e):
            for i, aid in enumerate(e.attachment_ids or []):
                a = db.get(Attachment, aid)
                if a is None:
                    continue
                path = os.path.join(tmp, f"{i}{os.path.splitext(a.file_name)[1].lower()}")
                adapters.storage().download(a.storage_path, path)
                shots += "\n" + ds.read_text(db, user.id, path, dm.OCR_PROMPT)[0]
        text = (text + shots).strip()
        if len(text) < 5:
            raise HTTPException(422, "Текст не прочитан — вставьте сообщение текстом")
        base = dm.msk_date(dm._aware(e.at))
        raw, model = dm.ask(db, user.id, text, base, trips)
    except gw.AiBlocked as x:
        raise HTTPException(409, str(x))
    except LLMNotConfigured as x:
        raise HTTPException(409, f"ИИ не подключён: {x}")
    except LLMProviderError as x:
        raise HTTPException(502, f"Модель не ответила: {str(x)[:300]}")
    except ValueError as x:
        raise HTTPException(422, str(x))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    items, dropped = dm.build(raw, text, base, trips)
    audit(db, user.id, deal.id, "deal_feed", e.id, "delivery_mail_ai", None, {"model": model, "found": len(items), "dropped": dropped})
    db.commit()
    return {"items": items, "dropped": dropped, "recognized": shots.strip(), "model": model}


class MailMs(BaseModel):
    trip: str
    key: str
    kind: str = Field(pattern="^(fact|forecast)$")
    on: date
    quote: str = Field("", max_length=300)


class MailApplyIn(BaseModel):
    items: list[MailMs] = Field(min_length=1, max_length=40)


@router.post("/mail/{entry_id}/apply")
def apply_mail(deal_id: str, entry_id: str, body: MailApplyIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Применить выбранные даты: прогнозы и факты вех — теми же проверками, что при ручном вводе. Источник — сообщение и цитата."""
    deal = _write(db, deal_id, user)
    e = _mail_entry(db, deal, entry_id, user)
    label = dm.source_label(e)
    known = {t["key"] for t in _mail_trips(db, deal)}
    if any(x.trip not in known for x in body.items):
        raise HTTPException(422, "Выберите рейс для каждой отмеченной даты")
    if any(x.key not in dm.KEYS for x in body.items):
        raise HTTPException(422, "Неизвестная веха")
    if len({(x.trip, x.key, x.kind) for x in body.items}) != len(body.items):
        raise HTTPException(422, "Одна и та же веха отмечена дважды — оставьте одну дату")
    errors: list[str] = []
    done = 0
    for x in sorted(body.items, key=lambda x: (dm.KEYS.index(x.key), x.kind)):
        bid, tid = x.trip.split(":", 1)
        fact = x.kind == "fact"
        ms = MilestoneIn(fact=x.on if fact else None, set_fact=fact, forecast=None if fact else x.on, set_forecast=not fact, source=e.id,
                         note=label + (f": «{x.quote.strip()}»" if x.quote.strip() else ""))
        try:
            set_milestone(deal_id, bid, tid, x.key, ms, db, user)
            done += 1
        except HTTPException as err:
            db.rollback()
            errors.append(f"{dv.MS[x.key]['title']}: {err.detail}")
    deal = _write(db, deal_id, user)
    if not errors:
        _mail_state(deal, entry_id, "done", user)
        db.commit()
    return {"trips": _views(db, deal), "mail": _mail_list(db, deal, user), "applied": done, "errors": errors}


class MailStateIn(BaseModel):
    skip: bool = True


@router.post("/mail/{entry_id}/state")
def mail_state(deal_id: str, entry_id: str, body: MailStateIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Не относится» / «Вернуть»."""
    deal = _write(db, deal_id, user)
    e = _mail_entry(db, deal, entry_id, user)
    _mail_state(deal, e.id, "skip" if body.skip else "", user)
    audit(db, user.id, deal.id, "deal_feed", e.id, "delivery_mail_skip" if body.skip else "delivery_mail_return")
    db.commit()
    return _mail_list(db, deal, user)
