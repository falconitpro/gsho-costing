"""D-298: раздел «Задачи» — API. Правила видимости и прав — services/work_tasks.py."""
from __future__ import annotations

import os
import shutil
import tempfile
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.clock import today as msk_today
from ..db import get_db
from ..models import User, WorkTask, WorkTaskComment, WorkTaskFile
from ..services import work_tasks as svc
from ..services.deadlines import is_overdue
from ..services.deal_service import audit

router = APIRouter(prefix="/api/work-tasks", tags=["work-tasks"])
MAX_FILES, MAX_FILE = 10, 50 * 1024 * 1024


class TaskIn(BaseModel):
    title: str = ""
    details: str = ""
    assignee_ids: list[str] = []
    watcher_ids: list[str] = []
    project: str = ""
    priority: str = "medium"
    due_on: Optional[date] = None
    due_time: str = ""
    estimate_minutes: Optional[int] = None
    deal_id: Optional[str] = None


class CommentIn(BaseModel):
    body: str


class ToAssignmentIn(BaseModel):
    assignee_id: str
    due_on: date
    expected_result: str
    priority: str = "normal"


def _detail(db: Session, user, t: WorkTask) -> dict:
    out = svc.as_dict(db, t, user.id, msk_today())
    cm = db.scalars(select(WorkTaskComment).where(WorkTaskComment.task_id == t.id).order_by(WorkTaskComment.at)).all()
    fl = db.scalars(select(WorkTaskFile).where(WorkTaskFile.task_id == t.id, WorkTaskFile.removed_at.is_(None)).order_by(WorkTaskFile.at)).all()
    names = {u.id: u.display_name for u in db.scalars(select(User).where(User.id.in_({c.author_id for c in cm if c.author_id} | {f.uploaded_by for f in fl if f.uploaded_by}))).all()}
    out["comment_list"] = [{"id": c.id, "author": names.get(c.author_id or "", "") or c.author_label or "система", "author_id": c.author_id,
                            "body": c.body, "at": c.at.isoformat() if c.at else None, "mine": c.author_id == user.id} for c in cm]
    out["file_list"] = [{"id": f.id, "name": f.file_name, "size": f.size, "by": names.get(f.uploaded_by or "", ""), "at": f.at.isoformat() if f.at else None,
                         "can_delete": f.uploaded_by == user.id or out["can_edit"]} for f in fl]
    return out


@router.get("/meta")
def meta(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    people = [{"id": u.id, "name": u.display_name} for u in db.scalars(select(User).where(User.is_active.is_(True)).order_by(User.display_name)).all()]
    from collections import Counter
    projects = [p for p, _ in Counter(t.project for t in svc.visible_rows(db, user, svc.visible_query(user.id)) if t.project).most_common(100)]
    from ..core.roles import Role
    return {"people": people, "projects": projects, "statuses": svc.STATUSES, "priorities": svc.PRIORITIES, "me": user.id,
            "can_assign": user.has(Role.GD)}   # D-302: «Сделать поручением» — поручения создаёт ЗГД


@router.get("/count")
def count_mine(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Счётчик в меню: открытые задачи мне и свои (без поставленных другим и наблюдаемых).
    D-306: today — как вкладка «Сегодня» (срок сегодня, не просрочено; новые без срока за сутки, D-304)."""
    rows = svc.visible_rows(db, user, svc.visible_query(user.id).where(WorkTask.status.in_(svc.OPEN)))
    today = msk_today()
    fresh_from = datetime.now(timezone.utc) - timedelta(hours=24)
    mine = [t for t in rows if user.id in (t.assignee_ids or []) or (t.author_id == user.id and not t.assignee_ids)]
    return {"open": len(mine),
            "overdue": sum(1 for t in mine if is_overdue(t.due_on, t.due_time)),
            "today": sum(1 for t in mine if t.due_on == today
                         or (t.due_on is None and t.status == "new" and t.created_at is not None and t.created_at >= fresh_from))}


@router.get("")
def list_tasks(deal_id: Optional[str] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """deal_id — задачи по сделке (D-302: блок в карточке сделки), открытые и выполненные; только видимые пользователю."""
    if deal_id:
        return {"items": svc.list_for(db, user, msk_today(), deal_id=deal_id), "today": msk_today().isoformat()}
    return {"items": svc.list_for(db, user, msk_today()), "today": msk_today().isoformat()}


@router.post("")
def create_task(body: TaskIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    t = svc.create(db, user, body.model_dump())
    audit(db, user.id, t.deal_id, "work_task", t.id, "create", None, {"seq": t.seq})
    _notify(db, user, t, t.assignee_ids or [], t.watcher_ids or [])
    db.commit()
    return _detail(db, user, t)


@router.get("/{tid}")
def get_task(tid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return _detail(db, user, svc.get_visible(db, user, tid))


@router.patch("/{tid}")
def patch_task(tid: str, body: dict, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    t = svc.get_visible(db, user, tid)
    data = dict(body)
    if "due_on" in data:
        try:
            data["due_on"] = date.fromisoformat(data["due_on"]) if data["due_on"] else None
        except (TypeError, ValueError):
            raise HTTPException(422, "Неверная дата")
    before = t.status
    before_watch, before_due = list(t.watcher_ids or []), (t.due_on, t.due_time or "")
    added = svc.update(db, user, t, data)
    new_watch = [w for w in (t.watcher_ids or []) if w not in before_watch]
    audit(db, user.id, t.deal_id, "work_task", t.id, "update", {"status": before}, {"status": t.status, "fields": sorted(data)})
    _notify(db, user, t, added, new_watch)
    if (t.due_on, t.due_time or "") != before_due and t.status in svc.OPEN:
        _notify_due(db, user, t, added + new_watch)
    if before != t.status and t.status in ("done", "cancelled"):
        from ..services.notification_kinds import close_link_notices
        close_link_notices(db, f"/tasks?t={t.id}")
    if before != t.status and t.status == "done" and t.author_id != user.id:
        _notify_done(db, user, t)
    db.commit()
    return _detail(db, user, t)


@router.post("/{tid}/to-assignment")
def to_assignment(tid: str, body: ToAssignmentIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-302: «Сделать поручением» — задача превращается в поручение с приёмкой результата (создаёт ЗГД, правила поручений
    не меняются: ожидаемый результат обязателен, срок не в прошлом). Описание, файлы и ссылка на задачу переходят в поручение,
    обсуждение остаётся в задаче (ссылка из поручения). Задача закрывается с отметкой «переведена в поручение …»."""
    from ..models import AssignmentFile
    from ..services import assignments as asg
    t = svc.get_visible(db, user, tid)
    if t.assignment_id:
        raise HTTPException(409, "Задача уже переведена в поручение")
    if t.status not in svc.OPEN:
        raise HTTPException(422, "Перевести в поручение можно только открытую задачу")
    a = asg.create(db, user, title=t.title, body=(t.details or "").strip(), mode="direct", assignee_id=body.assignee_id, due_on=body.due_on,
                   priority=body.priority, kind="task", source_url=f"/tasks?t={t.id}", source_key=f"work_task:{t.id}",
                   source_title=f"Задача №{t.seq}", expected_result=body.expected_result)
    for f in db.scalars(select(WorkTaskFile).where(WorkTaskFile.task_id == t.id, WorkTaskFile.removed_at.is_(None))).all():
        db.add(AssignmentFile(assignment_id=a.id, file_name=f.file_name, storage_path=f.storage_path, sha256=f.sha256, size=f.size,
                              scan_status=f.scan_status, uploaded_by=f.uploaded_by or user.id))
    t.assignment_id, t.status = a.id, "cancelled"
    svc.comment(db, t, user.id, f"Переведена в поручение {a.number} — дальше работа и приёмка результата там")
    audit(db, user.id, t.deal_id, "work_task", t.id, "to_assignment", None, {"assignment": a.number})
    audit(db, user.id, None, "assignment", a.id, "create", None, {"number": a.number, "assignee_id": a.assignee_id, "mode": a.mode, "from_task": t.seq})
    db.commit()
    return {"assignment_id": a.id, "number": a.number, "url": f"/assignments?open={a.id}"}


@router.delete("/{tid}")
def delete_task(tid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    t = svc.get_visible(db, user, tid)
    if t.author_id != user.id:
        raise HTTPException(403, "Удалить задачу может только тот, кто её поставил")
    audit(db, user.id, t.deal_id, "work_task", t.id, "delete", {"seq": t.seq, "title": t.title}, None)
    db.delete(t)
    db.commit()
    return {"ok": True}


@router.post("/{tid}/comments")
def add_comment(tid: str, body: CommentIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    t = svc.get_visible(db, user, tid)
    if not body.body.strip():
        raise HTTPException(422, "Пустой комментарий")
    svc.comment(db, t, user.id, body.body[:20000])
    db.commit()
    return _detail(db, user, t)


@router.delete("/{tid}/comments/{cid}")
def delete_comment(tid: str, cid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    t = svc.get_visible(db, user, tid)
    c = db.get(WorkTaskComment, cid)
    if c is None or c.task_id != t.id:
        raise HTTPException(404, "Комментарий не найден")
    if c.author_id != user.id:
        raise HTTPException(403, "Можно удалять только свои комментарии")
    db.delete(c)
    db.commit()
    return _detail(db, user, t)


@router.post("/{tid}/files")
def upload_files(tid: str, files: list[UploadFile] = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from .. import adapters
    from ..core.files import check_size, safe_filename
    from ..core.upload_gate import current_uploads
    t = svc.get_visible(db, user, tid)
    have = db.scalar(select(func.count(WorkTaskFile.id)).where(WorkTaskFile.task_id == t.id, WorkTaskFile.removed_at.is_(None))) or 0
    if not files:
        raise HTTPException(422, "Нет файлов")
    if have + len(files) > 30:
        raise HTTPException(422, "Не больше 30 файлов в задаче")
    for f in files[:MAX_FILES]:
        check_size(f, MAX_FILE)
    scans = current_uploads() or {}
    for f in files[:MAX_FILES]:
        d = tempfile.mkdtemp()
        name = safe_filename(f.filename or "") or "файл"
        path = os.path.join(d, name)
        try:
            with open(path, "wb") as fh:
                f.file.seek(0)
                shutil.copyfileobj(f.file, fh)
            stored = adapters.storage().upload(path, f"Задачи/{t.seq}", "06_mail", f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{os.urandom(3).hex()}-{name}")
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Хранилище недоступно: {type(e).__name__}")
        finally:
            shutil.rmtree(d, ignore_errors=True)
        db.add(WorkTaskFile(task_id=t.id, file_name=name, storage_path=stored.path, sha256=stored.sha256, size=stored.size,
                            content_type=f.content_type or "", scan_status="clean" if scans.get(stored.sha256) else "legacy_unscanned", uploaded_by=user.id))
    db.commit()
    return _detail(db, user, t)


@router.get("/{tid}/files/{fid}")
def download_file(tid: str, fid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..core.config import get_settings
    from ..core.download_audit import note
    from ..core.files import file_response
    t = svc.get_visible(db, user, tid)
    f = db.get(WorkTaskFile, fid)
    if f is None or f.task_id != t.id or f.removed_at is not None:
        raise HTTPException(404, "Файл не найден")
    if f.scan_status not in ("clean", "legacy_unscanned"):
        raise HTTPException(410, "Файл заблокирован проверкой безопасности")
    note(entity_type="work_task_file", entity_id=f.id)
    st = get_settings()
    if st.storage_provider == "s3":
        from fastapi.responses import RedirectResponse
        from .. import adapters
        note(presigned=True)
        return RedirectResponse(adapters.storage(st).presigned(f.storage_path, f.file_name), status_code=307,
                                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    full = os.path.join(st.storage_local_root, f.storage_path)
    if not os.path.isfile(full):
        raise HTTPException(404, "Файл не найден")
    return file_response(full, f.file_name)


@router.delete("/{tid}/files/{fid}")
def delete_file(tid: str, fid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    t = svc.get_visible(db, user, tid)
    f = db.get(WorkTaskFile, fid)
    if f is None or f.task_id != t.id or f.removed_at is not None:
        raise HTTPException(404, "Файл не найден")
    if f.uploaded_by != user.id and t.author_id != user.id:
        raise HTTPException(403, "Убрать файл может тот, кто его приложил, или автор задачи")
    f.removed_at = datetime.now(timezone.utc)
    db.commit()
    return _detail(db, user, t)


def _send(db: Session, uid: str, event: str, t: WorkTask, text: str) -> None:
    """Окно в CRM и письмо (решение владельца 10.12.2026); WeChat — позже."""
    from ..services.deal_service import notify
    from ..models import Deal
    notify(db, db.get(Deal, t.deal_id) if t.deal_id else None, uid, event, None, text[:500], f"/tasks?t={t.id}", popup=True, email=True)


def _due(t: WorkTask) -> str:
    from ..services.deadlines import label
    return f" — срок {label(t.due_on, t.due_time)}" if t.due_on else ""


def _notify(db: Session, user, t: WorkTask, user_ids: list[str], watchers: Optional[list[str]] = None) -> None:
    """Новым исполнителям и наблюдателям — окно в CRM и письмо (себе не шлём)."""
    for uid in dict.fromkeys(user_ids):
        if uid and uid != user.id:
            _send(db, uid, "work_task_assigned", t, f"{user.display_name} поставил(а) задачу №{t.seq}: {t.title[:200]}{_due(t)}")
    for uid in dict.fromkeys(watchers or []):
        if uid and uid != user.id and uid not in user_ids:
            _send(db, uid, "work_task_watch", t, f"{user.display_name} добавил(а) вас наблюдателем: задача №{t.seq} {t.title[:200]}{_due(t)}")


def _notify_due(db: Session, user, t: WorkTask, skip: list[str]) -> None:
    """Срок изменён — всем участникам, кроме того, кто изменил, и тех, кто только что получил задачу."""
    for uid in dict.fromkeys([t.author_id, *(t.assignee_ids or []), *(t.watcher_ids or [])]):
        if uid and uid != user.id and uid not in skip:
            _send(db, uid, "work_task_due", t, f"{user.display_name} изменил(а) срок задачи №{t.seq}: {t.title[:200]}"
                  + (_due(t) if t.due_on else " — срок снят"))


def _notify_done(db: Session, user, t: WorkTask) -> None:
    _send(db, t.author_id, "work_task_done", t, f"{user.display_name} выполнил(а) задачу №{t.seq}: {t.title[:200]}")
