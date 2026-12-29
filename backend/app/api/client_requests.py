"""D-316 (этап 5а): «Запрос клиента» в сделке — версии ТЗ, проверяемый список машин, подтверждение и создание позиций."""
from __future__ import annotations

import os
import shutil
import tempfile
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import adapters
from ..core.auth import CurrentUser, get_current_user
from ..core.clock import today as msk_today
from ..core.files import safe_filename
from ..core.roles import Role
from ..core.workflow import add_business_days
from ..db import get_db
from ..models import Attachment, ClientRequest, ClientRequestItem, Deal, Position, Task, User
from ..services import client_intake as ci
from ..services import client_request as cr
from ..services import deal_spec as ds
from ..services import settings_service
from ..services.deal_service import audit, notify
from .common import can_see_deal, get_deal_or_404
from .deal_spec import _run, _save_upload
from .tech_params import _can_edit

router = APIRouter(prefix="/api/deals", tags=["client-requests"])


def _name(db: Session, uid: Optional[str]) -> str:
    u = db.get(User, uid) if uid else None
    return u.display_name if u else ""


def _item(i: ClientRequestItem) -> dict:
    return {"id": i.id, "no": i.no, "client_text": i.client_text, "machine_type": i.machine_type, "proposed_model": i.proposed_model, "qty": i.qty,
            "site": i.site, "source": i.source or {}, "flags": i.flags or [], "requirements": i.requirements or [], "removed": i.removed,
            "position_id": i.position_id, "origin_item_id": i.origin_item_id, "profile": i.profile or ""}


def _out(db: Session, r: ClientRequest, user: Optional[CurrentUser] = None) -> dict:
    return {"id": r.id, "version": r.version, "status": r.status, "status_title": cr.STATUSES.get(r.status, r.status), "files": r.files or [],
            "unread": r.unread or [], "incomplete": bool(r.unread), "incomplete_ack": _name(db, r.incomplete_ack_by) if r.incomplete_ack_by else "",
            "conflicts": r.conflicts or [], "changes": r.changes or [], "total_qty": r.total_qty, "total_quote": r.total_quote, "summary": r.summary,
            "model": r.model, "needs_approval": r.needs_approval, "submitted_by": _name(db, r.submitted_by), "submitted_at": r.submitted_at,
            "confirmed_by": _name(db, r.confirmed_by), "confirmed_at": r.confirmed_at, "return_comment": r.return_comment, "created_at": r.created_at,
            "items": [_item(i) for i in r.items], "blockers": cr.blockers(r), "warnings": cr.warnings(r),
            "can_approve": bool(user and user.has(Role.CD, Role.GD)), "analysis": r.analysis or {}, "review": ci.review(r),
            "kind_title": ci.KINDS.get((r.analysis or {}).get("kind", ""), "")}


def _get(db: Session, deal: Deal, rid: str) -> ClientRequest:
    r = db.get(ClientRequest, rid)
    if r is None or r.deal_id != deal.id:
        raise HTTPException(404, "Версия запроса не найдена")
    return r


def _draft(r: ClientRequest) -> None:
    if r.status != "draft":
        raise HTTPException(409, "Править можно только черновик — подтверждённую версию меняет новая версия ТЗ")


def _approval_on(db: Session) -> bool:
    v = settings_service.get(db, cr.SETTING)
    return True if v is None else bool(v)


@router.get("/{deal_id}/client-requests")
def list_requests(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    rows = db.scalars(select(ClientRequest).where(ClientRequest.deal_id == deal.id).order_by(ClientRequest.version.desc())).all()
    from ..services.machine_binding import names
    from ..services.tech_profiles import PROFILES
    return {"versions": [_out(db, r, user) for r in rows], "approval_required": _approval_on(db), "machine_types": names(db, pending=True),
            "can_edit": _editable(user, deal), "profiles": {k: v[0] for k, v in PROFILES.items()}}


def _editable(user: CurrentUser, deal: Deal) -> bool:
    try:
        _can_edit(user, deal)
        return True
    except HTTPException:
        return False


@router.post("/{deal_id}/client-requests/parse", status_code=201)
async def parse(deal_id: str, attachment_ids: str = Form(""), text: str = Form(""), files: Optional[list[UploadFile]] = File(None),
                db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Разбор файлов клиента (файлы сделки и/или загруженные сейчас) в черновик новой версии запроса.
    Если есть подтверждённая версия — черновик начинается с её значений, отличия — построчно в «Изменения»."""
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    if db.scalar(select(ClientRequest.id).where(ClientRequest.deal_id == deal.id, ClientRequest.status.in_(("draft", "approval")))):
        raise HTTPException(409, "Уже есть черновик или версия на подтверждении — завершите или удалите её")
    ids = [x for x in (attachment_ids or "").split(",") if x.strip()]
    d = tempfile.mkdtemp()
    segs, unread, finfo = [], [], []
    try:
        paths: list[tuple[str, str, Optional[str]]] = []
        for aid in ids[:10]:
            att = db.get(Attachment, aid)
            if att is None or att.deal_id != deal.id or not ds.is_spec(att.file_name):
                raise HTTPException(422, "Файл клиента не найден в сделке")
            path = os.path.join(d, f"{len(paths)}_{safe_filename(att.file_name, 'tz')}")
            adapters.storage().download(att.storage_path, path)
            paths.append((path, att.file_name, att.id))
        for f in (files or [])[:10]:
            if f is not None and f.filename:
                sub = tempfile.mkdtemp(dir=d)
                paths.append((await _save_upload(f, sub), f.filename, None))
        letter = text.strip()
        if len(letter) > 150000:
            raise HTTPException(422, "Текст письма длиннее 150 000 знаков — приложите его файлом")
        if not paths and len(letter) < 8:
            raise HTTPException(422, "Приложите файлы клиента или вставьте текст письма")
        if letter:   # письмо или сообщение клиента без файла — такой же источник, как файл
            segs.append({"file": ci.TEXT_FILE, "page": None, "sheet": "", "text": letter})
            finfo.append({"name": ci.TEXT_FILE, "attachment_id": None})
        for path, name, aid in paths:
            s, u, info = _run(lambda: cr.read_segments(db, user.id, path, name))
            segs += s
            unread += u
            finfo.append({**info, "attachment_id": aid})
        if not segs:
            raise HTTPException(422, "Текст файлов не прочитан — заполните позиции вручную")
        packed = cr.pack(segs, unread)
        types = cr.machine_types(db)
        note = ""
        try:
            raw = _run(lambda: cr.ai_parse(db, user.id, packed, types))
        except HTTPException as e:   # ИИ отключён, заблокирован или не ответил — работа не останавливается
            note = str(e.detail).split(" — ")[0][:200]   # причина без технических подробностей настройки
            raw = ci.local_parse(segs, types)
            ci.spot(db, raw["items"])
    finally:
        shutil.rmtree(d, ignore_errors=True)
    items, conflicts, total, tq = cr.build_items(raw, segs, types)
    prev = db.scalar(select(ClientRequest).where(ClientRequest.deal_id == deal.id, ClientRequest.status == "confirmed").order_by(ClientRequest.version.desc()))
    shared = {"rows": ci.common(raw, segs), "state": ""}
    if shared["rows"] and prev is not None and ((prev.analysis or {}).get("common") or {}).get("state") == "applied":
        for it in items:   # в подтверждённой версии общие условия уже разнесены — иначе новая редакция показала бы их как «снятые»
            have = {r["key"] for r in it["requirements"]}
            it["requirements"] += [{**r, "shared": True} for r in shared["rows"] if r["key"] not in have]
        shared.update(state="applied", by_name="как в подтверждённой версии")
    for it in items:
        it["profile"] = ci.profile(it, it.get("profile") or "")
        if not it["profile"]:
            it["flags"].append(ci.FLAG_PROFILE)
        ci.canon(it["requirements"], it["profile"], db)
    analysis = {"kind": ci.kind(segs, items), "journal": ci.journal(finfo, segs, unread), "ai": not raw.get("_local"), "note": note,
                "terms": ci.terms(segs), "common": shared}
    last_v = db.scalar(select(ClientRequest.version).where(ClientRequest.deal_id == deal.id).order_by(ClientRequest.version.desc())) or 0
    changes: list[dict] = []
    if prev is not None:
        items, changes = cr.diff(items, list(prev.items))
    req = ClientRequest(deal_id=deal.id, version=last_v + 1, files=finfo, unread=unread, conflicts=conflicts, changes=changes, total_qty=total, total_quote=tq,
                        summary=str(raw.get("summary") or "")[:600], model=raw.get("_model") or "", needs_approval=_approval_on(db), created_by=user.id, analysis=analysis)
    for n, it in enumerate(items, 1):
        req.items.append(ClientRequestItem(no=n, client_text=it["client_text"], machine_type=it["machine_type"], proposed_model=it["proposed_model"], qty=it["qty"],
                                           site=it["site"], source=it["source"], flags=it["flags"], requirements=it["requirements"],
                                           position_id=it.get("position_id"), origin_item_id=it.get("origin_item_id"), profile=it.get("profile") or ""))
    db.add(req)
    db.flush()
    ci.sync_disputes(req)   # одно поле с разными значениями — противоречие, а не выбор системы
    audit(db, user.id, deal.id, "client_request", req.id, "parse",
          after={"version": req.version, "files": [f["name"] for f in finfo], "items": len(items), "unread": len(unread), "changes": len(changes),
                 "ai": analysis["ai"], "kind": analysis["kind"]})
    db.commit()
    db.refresh(req)
    return _out(db, req, user)


@router.post("/{deal_id}/client-requests/manual", status_code=201)
def manual(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Пустой черновик — список машин вручную (ТЗ без файла или ИИ не подключён)."""
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    if db.scalar(select(ClientRequest.id).where(ClientRequest.deal_id == deal.id, ClientRequest.status.in_(("draft", "approval")))):
        raise HTTPException(409, "Уже есть черновик или версия на подтверждении")
    prev = db.scalar(select(ClientRequest).where(ClientRequest.deal_id == deal.id, ClientRequest.status == "confirmed").order_by(ClientRequest.version.desc()))
    last_v = db.scalar(select(ClientRequest.version).where(ClientRequest.deal_id == deal.id).order_by(ClientRequest.version.desc())) or 0
    req = ClientRequest(deal_id=deal.id, version=last_v + 1, needs_approval=_approval_on(db), created_by=user.id)
    if prev is not None:
        items, _ = cr.diff([], list(prev.items))
        for n, it in enumerate(items, 1):
            req.items.append(ClientRequestItem(no=n, client_text=it["client_text"], machine_type=it["machine_type"], proposed_model=it["proposed_model"], qty=it["qty"],
                                               site=it["site"], source=it["source"], requirements=it["requirements"], position_id=it["position_id"],
                                               origin_item_id=it["origin_item_id"], profile=it.get("profile") or ""))
    db.add(req)
    db.flush()
    audit(db, user.id, deal.id, "client_request", req.id, "manual", after={"version": req.version})
    db.commit()
    db.refresh(req)
    return _out(db, req, user)


class ItemIn(BaseModel):
    client_text: Optional[str] = None
    machine_type: Optional[str] = None
    proposed_model: Optional[str] = None
    qty: Optional[int] = None
    site: Optional[str] = None
    removed: Optional[bool] = None
    profile: Optional[str] = None
    requirements: Optional[list[dict[str, Any]]] = None
    pick: Optional[str] = None      # модель из подбора: «m:<модель каталога>» или «p:<позиция прошлой сделки>»


def _clean_reqs(lst: list[dict]) -> list[dict]:
    out, seen = [], set()
    for r in lst[:200]:
        name, val = str(r.get("name") or "").strip()[:200], str(r.get("value") or "").strip()[:500]
        if not name:
            continue
        k = str(r.get("key") or "") or cr._key(name)
        if k in seen:
            continue
        seen.add(k)
        out.append({"key": k, "name": name, "unit": str(r.get("unit") or "")[:40], "value": val, "quote": str(r.get("quote") or "")[:500],
                    "file": str(r.get("file") or ""), "page": r.get("page"), "sheet": str(r.get("sheet") or ""), "required": bool(r.get("required")),
                    "disputed": bool(r.get("disputed")), "verified": bool(r.get("verified")), "note": str(r.get("note") or "")[:300],
                    "field": str(r.get("field") or "")[:64], "unlinked": bool(r.get("unlinked")), **({"shared": True} if r.get("shared") else {})})
    return out


def _apply_item(db: Session, it: ClientRequestItem, body: ItemIn, deal_id: str, user: CurrentUser) -> None:
    previous_type = it.machine_type
    if body.machine_type is not None:
        mt = body.machine_type.strip()
        from ..services import machine_binding as mb
        if mt:      # D-352: утверждённый тип или уже предложенный ЗГД
            mt = mb.choose(db, mt).name
        pos = db.get(Position, it.position_id) if it.position_id else None
        if pos is not None and pos.machine_type and mt != pos.machine_type:
            raise HTTPException(409, f"Позиция уже ведётся как «{pos.machine_type}» — тип меняется в самой позиции")
        it.machine_type = mt
        it.flags = [f for f in (it.flags or []) if f != cr.FLAG_TYPE] + ([] if mt else [cr.FLAG_TYPE])
    if body.qty is not None:
        if body.qty < 1 or body.qty > 500:
            raise HTTPException(422, "Количество — от 1 до 500")
        if body.qty != it.qty:
            it.flags = [f for f in (it.flags or []) if f != cr.FLAG_QTY]   # количество ввёл человек
        it.qty = body.qty
    for f in ("client_text", "proposed_model", "site"):
        v = getattr(body, f)
        if v is not None:
            setattr(it, f, v.strip()[:500 if f == "client_text" else 255])
    chosen = (it.source or {}).get("pick")
    if body.pick is not None:
        profile = body.profile if body.profile is not None else it.profile
        chosen = ci.pick(db, deal_id, it.machine_type, profile or "", body.pick, lambda d: can_see_deal(user, d)) if body.pick else None
        if body.pick and chosen is None:
            raise HTTPException(422, "Модель выбирается из подбора")
        if chosen:
            it.proposed_model = chosen["model"]
    elif chosen and (previous_type != it.machine_type or (body.profile is not None and body.profile != it.profile)):
        chosen = None
        if body.proposed_model is None:
            it.proposed_model = ""
    elif chosen and (it.proposed_model or "").strip().lower() != (chosen.get("model") or "").strip().lower():
        chosen = None   # модель изменена вручную — прежний выбор больше не действует
    it.source = {k: v for k, v in (it.source or {}).items() if k != "pick"} | ({"pick": chosen} if chosen else {})
    if body.removed is not None:
        it.removed = body.removed
    if body.requirements is not None:
        it.requirements = _clean_reqs(body.requirements)
        if all(r["verified"] or not r["quote"] for r in it.requirements):
            it.flags = [f for f in (it.flags or []) if f != cr.FLAG_REQ]
    if body.profile is not None:
        from ..services.tech_profiles import PROFILES
        if body.profile and body.profile not in PROFILES:
            raise HTTPException(422, "Исполнение выбирается из списка")
        it.profile = body.profile
    elif not it.profile:
        it.profile = ci.profile({"client_text": it.client_text, "machine_type": it.machine_type, "proposed_model": it.proposed_model,
                                 "requirements": it.requirements or []})
    it.flags = [f for f in (it.flags or []) if f != ci.FLAG_PROFILE] + ([] if it.profile else [ci.FLAG_PROFILE])
    reqs = [dict(r) for r in it.requirements or []]
    off = {r["key"] for r in reqs if r.get("unlinked")}   # менеджер снял привязку к полю карты — не предлагаем снова
    ci.canon(reqs, it.profile, db)
    for r in reqs:
        if r["key"] in off:
            r.update(field="", field_name="", unlinked=True)
    it.requirements = reqs


@router.post("/{deal_id}/client-requests/{rid}/items", status_code=201)
def add_item(deal_id: str, rid: str, body: ItemIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    r = _get(db, deal, rid)
    _draft(r)
    it = ClientRequestItem(no=max([i.no for i in r.items] or [0]) + 1, client_text=(body.client_text or "").strip()[:500], source={"manual": True})
    _apply_item(db, it, body, deal.id, user)
    if not it.machine_type:
        it.flags = [cr.FLAG_TYPE]
    r.items.append(it)
    audit(db, user.id, deal.id, "client_request", r.id, "item_add", after=body.model_dump(exclude_none=True))
    db.commit()
    db.refresh(r)
    return _out(db, r, user)


@router.patch("/{deal_id}/client-requests/{rid}/items/{iid}")
def patch_item(deal_id: str, rid: str, iid: str, body: ItemIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    r = _get(db, deal, rid)
    _draft(r)
    it = next((i for i in r.items if i.id == iid), None)
    if it is None:
        raise HTTPException(404, "Строка не найдена")
    before = _item(it)
    _apply_item(db, it, body, deal.id, user)
    ci.sync_disputes(r)
    audit(db, user.id, deal.id, "client_request", r.id, "item_edit", before=before, after=_item(it))
    db.commit()
    db.refresh(r)
    return _out(db, r, user)


def _settle(db: Session, r: ClientRequest) -> None:
    """После принятия отличий: исполнение, привязка к полям карты и спорные строки — заново по всей версии."""
    db.flush()
    for it in r.items:
        if not it.profile:
            it.profile = ci.profile({"client_text": it.client_text, "machine_type": it.machine_type, "proposed_model": it.proposed_model,
                                     "requirements": it.requirements or []})
        off = {x["key"] for x in it.requirements or [] if x.get("unlinked")}
        reqs = ci.canon([dict(x) for x in it.requirements or []], it.profile, db)
        for x in reqs:
            if x["key"] in off:
                x.update(field="", field_name="", unlinked=True)
        it.requirements = reqs
    ci.sync_disputes(r)


class DecisionIn(BaseModel):
    decision: str            # accept | reject
    comment: str = ""


@router.post("/{deal_id}/client-requests/{rid}/changes/{cid}")
def decide_change(deal_id: str, rid: str, cid: str, body: DecisionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Отличие новой версии ТЗ: «применить» переносит новое значение в черновик, «отклонить» оставляет подтверждённое."""
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    r = _get(db, deal, rid)
    _draft(r)
    if body.decision not in ("accept", "reject"):
        raise HTTPException(422, "Решение: применить или отклонить")
    lst = [dict(c) for c in r.changes or []]
    ch = next((c for c in lst if c["id"] == cid), None)
    if ch is None:
        raise HTTPException(404, "Изменение не найдено")
    if ch["decision"] != "pending":
        raise HTTPException(409, "По этому изменению уже есть решение")
    if body.decision == "accept":
        cr.apply_change(r, ch)
    ch.update(decision="accepted" if body.decision == "accept" else "rejected", by=user.id, by_name=user.display_name, at=cr._now().isoformat(),
              comment=body.comment[:300])
    r.changes = lst
    if body.decision == "accept":
        _settle(db, r)
    audit(db, user.id, deal.id, "client_request", r.id, f"change_{body.decision}", after={"kind": ch["kind"], "title": ch.get("title"), "field": ch.get("field_title")})
    db.commit()
    db.refresh(r)
    return _out(db, r, user)


@router.post("/{deal_id}/client-requests/{rid}/changes")
def decide_plain(deal_id: str, rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Принять разом однозначные отличия новой редакции: источник найден в файлах, ничего не удаляется.
    Удаление машин и требований, спорные и неподтверждённые строки остаются на решение по одной."""
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    r = _get(db, deal, rid)
    _draft(r)
    lst = [dict(c) for c in r.changes or []]
    done = 0
    for ch in lst:
        if ch["decision"] == "pending" and ci.plain(ch):
            cr.apply_change(r, ch)
            ch.update(decision="accepted", by=user.id, by_name=user.display_name, at=cr._now().isoformat(), comment="принято вместе с однозначными")
            done += 1
    if not done:
        raise HTTPException(409, "Однозначных отличий нет — решите оставшиеся по одному")
    r.changes = lst
    _settle(db, r)
    audit(db, user.id, deal.id, "client_request", r.id, "change_accept_plain", after={"count": done})
    db.commit()
    db.refresh(r)
    return {**_out(db, r, user), "accepted": done}


class CommonIn(BaseModel):
    action: str   # apply — добавить во все машины; skip — оставить без переноса


@router.post("/{deal_id}/client-requests/{rid}/common")
def common_rows(deal_id: str, rid: str, body: CommonIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Общие условия объекта (названы один раз для всех машин): одним решением — во все машины или без переноса."""
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    r = _get(db, deal, rid)
    _draft(r)
    if body.action not in ("apply", "skip"):
        raise HTTPException(422, "Решение: добавить во все машины или оставить без переноса")
    info = dict(r.analysis or {})
    shared = dict(info.get("common") or {})
    if not shared.get("rows") or shared.get("state"):
        raise HTTPException(409, "Общих условий без решения нет")
    added = ci.spread(r, shared["rows"]) if body.action == "apply" else 0
    shared.update(state="applied" if body.action == "apply" else "skipped", added=added, by_name=user.display_name, at=cr._now().isoformat())
    r.analysis = {**info, "common": shared}
    _settle(db, r)
    audit(db, user.id, deal.id, "client_request", r.id, f"common_{body.action}", after={"rows": len(shared["rows"]), "added": added})
    db.commit()
    db.refresh(r)
    return _out(db, r, user)


@router.get("/{deal_id}/client-requests/{rid}/questions")
def client_questions(deal_id: str, rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Черновик вопросов клиенту: противоречия, недостающие количества и единицы, нечитаемые страницы. Не отправляется."""
    deal = get_deal_or_404(db, deal_id, user)
    return ci.questions(_get(db, deal, rid), db)


@router.get("/{deal_id}/client-requests/{rid}/items/{iid}/models")
def item_models(deal_id: str, rid: str, iid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Модели того же вида техники из каталога и прошлых сделок — подсказка для выбора, не ответ завода."""
    deal = get_deal_or_404(db, deal_id, user)
    it = next((i for i in _get(db, deal, rid).items if i.id == iid), None)
    if it is None:
        raise HTTPException(404, "Строка не найдена")
    return ci.models(db, deal.id, it.machine_type, it.profile or "", it.requirements or [], lambda d: can_see_deal(user, d))


class ConflictIn(BaseModel):
    comment: str = ""
    value: Optional[str] = None      # автоматическое противоречие: какое из значений остаётся


@router.post("/{deal_id}/client-requests/{rid}/conflicts/{cid}")
def resolve_conflict(deal_id: str, rid: str, cid: str, body: ConflictIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Противоречие ТЗ: решение (какое значение берём и почему, например «уточнили у клиента письмом от …») — обязательно с комментарием."""
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    r = _get(db, deal, rid)
    _draft(r)
    lst = [dict(c) for c in r.conflicts or []]
    c = next((x for x in lst if x["id"] == cid), None)
    if c is None:
        raise HTTPException(404, "Противоречие не найдено")
    note = body.comment.strip()[:500]
    if body.value is not None:
        if c.get("auto") != "dup" or c.get("resolved"):
            raise HTTPException(409, "Выбор значения доступен только для нерешённого повтора одного поля")
        gone = ci.choose(r, c, body.value)
        if not gone:
            raise HTTPException(422, "Такого значения в противоречии нет")
        note = f"берём «{body.value.strip()[:200]}»" + (f": {note}" if note else "")
        c.update(dropped=[{"name": g["name"], "value": g["value"], "quote": g.get("quote") or ""} for g in gone], values=[ci._norm(body.value)])
    elif len(note) < 3:
        raise HTTPException(422, "Укажите решение по противоречию")
    c.update(resolved=True, comment=note, by=user.id, by_name=user.display_name, at=cr._now().isoformat())
    r.conflicts = lst
    ci.sync_disputes(r)
    audit(db, user.id, deal.id, "client_request", r.id, "conflict_resolve", after={"text": c["text"], "comment": c["comment"]})
    db.commit()
    db.refresh(r)
    return _out(db, r, user)


@router.post("/{deal_id}/client-requests/{rid}/ack-incomplete")
def ack_incomplete(deal_id: str, rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Непрочитанные страницы проверил вручную» — без этой отметки неполную версию подтвердить нельзя."""
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    r = _get(db, deal, rid)
    _draft(r)
    r.incomplete_ack_by = user.id
    audit(db, user.id, deal.id, "client_request", r.id, "ack_incomplete", after={"unread": r.unread})
    db.commit()
    db.refresh(r)
    return _out(db, r, user)


def _confirm(db: Session, deal: Deal, r: ClientRequest, user: CurrentUser) -> dict:
    res = cr.apply_to_positions(db, deal, r, user.id)
    for old in db.scalars(select(ClientRequest).where(ClientRequest.deal_id == deal.id, ClientRequest.status == "confirmed", ClientRequest.id != r.id)).all():
        old.status = "superseded"
    r.status, r.confirmed_by, r.confirmed_at = "confirmed", user.id, cr._now()
    for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.block == f"client_request:{r.id}", Task.done_at.is_(None))).all():
        t.done_at = cr._now()
    if res["removed"]:
        db.add(Task(deal_id=deal.id, role=Role.MANAGER.value, assignee_id=deal.manager_id, block=f"client_request_removed:{r.id}",
                    title=f"Клиент исключил машины в версии ТЗ v{r.version} — удалите или оставьте позиции ({len(res['removed'])})",
                    due=add_business_days(msk_today(), 2)))
    audit(db, user.id, deal.id, "client_request", r.id, "confirm", after={"version": r.version, **{k: len(v) for k, v in res.items()}})
    from ..services.legal_remarks import start_parallel
    res["started"] = start_parallel(db, deal, r, user.id)   # D-318: логист, сервис, юрист и опросники заводам — одновременно
    return res


@router.post("/{deal_id}/client-requests/{rid}/submit")
def submit(deal_id: str, rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Менеджер подтверждает список. При включённой настройке — на подтверждение КД или ЗГД; иначе позиции создаются сразу.
    КД и ЗГД подтверждают свой черновик сразу."""
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    r = _get(db, deal, rid)
    _draft(r)
    b = cr.blockers(r)
    if b:
        raise HTTPException(422, {"message": "Нельзя подтвердить: " + "; ".join(b), "blockers": b})
    r.submitted_by, r.submitted_at, r.return_comment = user.id, cr._now(), ""
    r.needs_approval = _approval_on(db)
    if r.needs_approval and not user.has(Role.CD, Role.GD):
        r.status = "approval"
        db.add(Task(deal_id=deal.id, role=Role.CD.value, assignee_id=None, block=f"client_request:{r.id}",
                    title=f"Подтвердить список позиций из ТЗ v{r.version} ({len([i for i in r.items if not i.removed])} строк)",
                    due=add_business_days(msk_today(), 1)))
        for u in db.scalars(select(User).where(User.is_active.is_(True))).all():
            if {"cd", "gd"} & set(u.roles or []):
                notify(db, deal, u.id, "task_new", ["app"], f"{deal.number}: подтвердить список позиций из ТЗ v{r.version}")
        audit(db, user.id, deal.id, "client_request", r.id, "submit", after={"version": r.version})
        db.commit()
        db.refresh(r)
        return {**_out(db, r, user), "result": None}
    res = _confirm(db, deal, r, user)
    db.commit()
    db.refresh(r)
    return {**_out(db, r, user), "result": res}


@router.post("/{deal_id}/client-requests/{rid}/approve")
def approve(deal_id: str, rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Список позиций из ТЗ подтверждает КД или ЗГД")
    r = _get(db, deal, rid)
    if r.status != "approval":
        raise HTTPException(409, "Версия не на подтверждении")
    b = cr.blockers(r)
    if b:
        raise HTTPException(422, {"message": "Нельзя подтвердить: " + "; ".join(b), "blockers": b})
    res = _confirm(db, deal, r, user)
    if deal.manager_id:
        notify(db, deal, deal.manager_id, "info", ["app"], f"{deal.number}: список позиций из ТЗ v{r.version} подтверждён")
    db.commit()
    db.refresh(r)
    return {**_out(db, r, user), "result": res}


class ReturnIn(BaseModel):
    comment: str


@router.post("/{deal_id}/client-requests/{rid}/return")
def return_draft(deal_id: str, rid: str, body: ReturnIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    if not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Вернуть на доработку может КД или ЗГД")
    r = _get(db, deal, rid)
    if r.status != "approval":
        raise HTTPException(409, "Версия не на подтверждении")
    if len(body.comment.strip()) < 3:
        raise HTTPException(422, "Укажите, что исправить")
    r.status, r.return_comment = "draft", body.comment.strip()[:500]
    for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.block == f"client_request:{r.id}", Task.done_at.is_(None))).all():
        t.done_at = cr._now()
    if deal.manager_id:
        notify(db, deal, deal.manager_id, "info", ["app"], f"{deal.number}: список позиций из ТЗ возвращён — {r.return_comment}")
    audit(db, user.id, deal.id, "client_request", r.id, "return", after={"comment": r.return_comment})
    db.commit()
    db.refresh(r)
    return _out(db, r, user)


@router.delete("/{deal_id}/client-requests/{rid}")
def delete_draft(deal_id: str, rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    r = _get(db, deal, rid)
    _draft(r)
    audit(db, user.id, deal.id, "client_request", r.id, "delete", before={"version": r.version, "items": len(r.items)})
    db.delete(r)
    db.commit()
    return {"ok": True}
