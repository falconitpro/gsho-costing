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
from ..models import Attachment, ClientRequest, ClientRequestItem, Deal, Task, User
from ..services import client_request as cr
from ..services import deal_spec as ds
from ..services import settings_service
from ..services.deal_service import audit, notify
from .common import get_deal_or_404
from .deal_spec import _run, _save_upload
from .tech_params import _can_edit

router = APIRouter(prefix="/api/deals", tags=["client-requests"])


def _name(db: Session, uid: Optional[str]) -> str:
    u = db.get(User, uid) if uid else None
    return u.display_name if u else ""


def _item(i: ClientRequestItem) -> dict:
    return {"id": i.id, "no": i.no, "client_text": i.client_text, "machine_type": i.machine_type, "proposed_model": i.proposed_model, "qty": i.qty,
            "site": i.site, "source": i.source or {}, "flags": i.flags or [], "requirements": i.requirements or [], "removed": i.removed,
            "position_id": i.position_id, "origin_item_id": i.origin_item_id}


def _out(db: Session, r: ClientRequest, user: Optional[CurrentUser] = None) -> dict:
    return {"id": r.id, "version": r.version, "status": r.status, "status_title": cr.STATUSES.get(r.status, r.status), "files": r.files or [],
            "unread": r.unread or [], "incomplete": bool(r.unread), "incomplete_ack": _name(db, r.incomplete_ack_by) if r.incomplete_ack_by else "",
            "conflicts": r.conflicts or [], "changes": r.changes or [], "total_qty": r.total_qty, "total_quote": r.total_quote, "summary": r.summary,
            "model": r.model, "needs_approval": r.needs_approval, "submitted_by": _name(db, r.submitted_by), "submitted_at": r.submitted_at,
            "confirmed_by": _name(db, r.confirmed_by), "confirmed_at": r.confirmed_at, "return_comment": r.return_comment, "created_at": r.created_at,
            "items": [_item(i) for i in r.items], "blockers": cr.blockers(r), "warnings": cr.warnings(r),
            "can_approve": bool(user and user.has(Role.CD, Role.GD))}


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
    return {"versions": [_out(db, r, user) for r in rows], "approval_required": _approval_on(db), "machine_types": cr.machine_types(db),
            "can_edit": _editable(user, deal)}


def _editable(user: CurrentUser, deal: Deal) -> bool:
    try:
        _can_edit(user, deal)
        return True
    except HTTPException:
        return False


@router.post("/{deal_id}/client-requests/parse", status_code=201)
async def parse(deal_id: str, attachment_ids: str = Form(""), files: Optional[list[UploadFile]] = File(None),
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
        if not paths:
            raise HTTPException(422, "Выберите файлы клиента (ТЗ) или загрузите их")
        for path, name, aid in paths:
            s, u, info = _run(lambda: cr.read_segments(db, user.id, path, name))
            segs += s
            unread += u
            finfo.append({**info, "attachment_id": aid})
        if not segs:
            raise HTTPException(422, "Текст файлов не прочитан — заполните позиции вручную")
        text = cr.pack(segs, unread)
        types = cr.machine_types(db)
        raw = _run(lambda: cr.ai_parse(db, user.id, text, types))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    items, conflicts, total, tq = cr.build_items(raw, segs, types)
    prev = db.scalar(select(ClientRequest).where(ClientRequest.deal_id == deal.id, ClientRequest.status == "confirmed").order_by(ClientRequest.version.desc()))
    last_v = db.scalar(select(ClientRequest.version).where(ClientRequest.deal_id == deal.id).order_by(ClientRequest.version.desc())) or 0
    changes: list[dict] = []
    if prev is not None:
        items, changes = cr.diff(items, list(prev.items))
    req = ClientRequest(deal_id=deal.id, version=last_v + 1, files=finfo, unread=unread, conflicts=conflicts, changes=changes, total_qty=total, total_quote=tq,
                        summary=str(raw.get("summary") or "")[:600], model=raw.get("_model") or "", needs_approval=_approval_on(db), created_by=user.id)
    for n, it in enumerate(items, 1):
        req.items.append(ClientRequestItem(no=n, client_text=it["client_text"], machine_type=it["machine_type"], proposed_model=it["proposed_model"], qty=it["qty"],
                                           site=it["site"], source=it["source"], flags=it["flags"], requirements=it["requirements"],
                                           position_id=it.get("position_id"), origin_item_id=it.get("origin_item_id")))
    db.add(req)
    db.flush()
    audit(db, user.id, deal.id, "client_request", req.id, "parse",
          after={"version": req.version, "files": [f["name"] for f in finfo], "items": len(items), "unread": len(unread), "changes": len(changes)})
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
                                               origin_item_id=it["origin_item_id"]))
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
    requirements: Optional[list[dict[str, Any]]] = None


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
                    "disputed": bool(r.get("disputed")), "verified": bool(r.get("verified")), "note": str(r.get("note") or "")[:300]})
    return out


def _apply_item(db: Session, it: ClientRequestItem, body: ItemIn) -> None:
    if body.machine_type is not None:
        mt = body.machine_type.strip()
        if mt and mt not in cr.machine_types(db):
            raise HTTPException(422, "Вид техники выбирается из каталога")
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
    if body.removed is not None:
        it.removed = body.removed
    if body.requirements is not None:
        it.requirements = _clean_reqs(body.requirements)
        if all(r["verified"] or not r["quote"] for r in it.requirements):
            it.flags = [f for f in (it.flags or []) if f != cr.FLAG_REQ]


@router.post("/{deal_id}/client-requests/{rid}/items", status_code=201)
def add_item(deal_id: str, rid: str, body: ItemIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    r = _get(db, deal, rid)
    _draft(r)
    it = ClientRequestItem(no=max([i.no for i in r.items] or [0]) + 1, client_text=(body.client_text or "").strip()[:500], source={"manual": True})
    _apply_item(db, it, body)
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
    _apply_item(db, it, body)
    audit(db, user.id, deal.id, "client_request", r.id, "item_edit", before=before, after=_item(it))
    db.commit()
    db.refresh(r)
    return _out(db, r, user)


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
    audit(db, user.id, deal.id, "client_request", r.id, f"change_{body.decision}", after={"kind": ch["kind"], "title": ch.get("title"), "field": ch.get("field_title")})
    db.commit()
    db.refresh(r)
    return _out(db, r, user)


class ConflictIn(BaseModel):
    comment: str


@router.post("/{deal_id}/client-requests/{rid}/conflicts/{cid}")
def resolve_conflict(deal_id: str, rid: str, cid: str, body: ConflictIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Противоречие ТЗ: решение (какое значение берём и почему, например «уточнили у клиента письмом от …») — обязательно с комментарием."""
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    r = _get(db, deal, rid)
    _draft(r)
    if len(body.comment.strip()) < 3:
        raise HTTPException(422, "Укажите решение по противоречию")
    lst = [dict(c) for c in r.conflicts or []]
    c = next((x for x in lst if x["id"] == cid), None)
    if c is None:
        raise HTTPException(404, "Противоречие не найдено")
    c.update(resolved=True, comment=body.comment.strip()[:500], by=user.id, by_name=user.display_name, at=cr._now().isoformat())
    r.conflicts = lst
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
