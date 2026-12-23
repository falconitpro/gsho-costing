"""Задачи и доска, файлы хранилища (с проверкой роли), план vs факт."""
from __future__ import annotations

import os
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..calc.types import COST_ITEMS
from ..core.auth import CurrentUser, get_current_user, require_roles
from ..core.download_audit import note
from ..core.files import file_response
from ..core.config import get_settings
from ..core.roles import Role
from ..core.task_policy import requires_decision, visible_open_tasks
from ..core.workflow import DealStatus, STATUS_TITLES, overdue
from ..db import get_db
from ..models import Attachment, Deal, DealVersion, PlanFactEntry, Task
from ..services import settings_service
from ..services.deal_service import audit
from .common import can_see_deal, get_deal_or_404, serialize
from ..core.clock import msk_date, today as msk_today

router = APIRouter(prefix="/api", tags=["tasks-files-planfact"])


# ------------------------------------------------------------------ задачи

@router.get("/tasks/my")
def my_tasks(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    today = msk_today()
    out = []
    for t, deal in visible_open_tasks(db, user, with_positions=True):
        d = serialize(t)
        if t.block == "tech_register" or t.block.startswith("tech_reply:"):
            from ..services.tech_tasks import link
            d["url"] = link(deal.id) if t.block == "tech_register" else f"/deals/{deal.id}?tab=technique&machine={t.block.split(':')[1]}"
        d["as_deputy"] = bool(t.assignee_id and t.assignee_id in user.acting_for)
        poss = list(deal.positions) if deal else []
        d["title"] = t.display_title
        if t.block.startswith("local_option_install_est:"):
            option_id = t.block.split(":", 1)[1]
            d["url"] = f"/deals/{t.deal_id}?tab=service&option={option_id}"
        d.update({"deal_number": deal.number if deal else None, "deal_status": deal.status.value if deal else None, "overdue": overdue(t.due, today),
                  "days_left": (t.due - today).days,
                  "client_name": deal.client.name if deal and deal.client else "", "site": deal.site if deal else "",
                  "equipment": "; ".join(f"{int(p.qty or 1)} × {p.designation}" for p in poss[:3]) + (f" … ещё {len(poss) - 3}" if len(poss) > 3 else ""),
                  "hint": TASK_HINTS.get(t.block.split(":")[0], ""), "tab": TASK_TABS.get(t.block.split(":")[0], "main"),
                  "can_close": not requires_decision(t.block),
                  # D-303: согласования и решения закрываются только действием в сделке (виза, цена, решение КД) — галочки нет
                  "closes_in_deal": requires_decision(t.block)})
        out.append(d)
    from ..services.finance import questions as fin_questions   # уточнения «Финансов» — task-like элементы (D-141), без финансового контекста
    out.extend(fin_questions.task_items(db, user))
    from ..services.finance import contract_refs   # D-263: договоры из банковских выписок — заполнить и приложить скан
    out.extend(contract_refs.task_items(db, user))
    return out


# что закрывает задачу и куда ведёт — по блоку
TASK_HINTS = {"tech_register": "отметьте исполнение в реестре обязательств", "manager": "заполните данные сделки и отправьте на расчёт", "logistics": "внесите расчёт логистики в сделке", "service": "внесите расчёт сервиса",
              "pricing": "назначьте цену и утвердите", "visa": "поставьте визу или верните на доработку", "gd": "поставьте визу ЗГД",
              "kp": "сформируйте и отправьте КП клиенту", "contract": "отметьте подписание контракта", "stage": "внесите факт или дату этапа",
              "local_option_install_est": "укажите срок и стоимость монтажа в разделе «Сервис»",
              "local_option_quote": "запросите цену у поставщика опции", "waiting": "уточните у клиента решение по КП и отметьте результат"}
TASK_TABS = {"tech_register": "technique", "manager": "main", "logistics": "logistics", "service": "service", "pricing": "pricing", "visa": "pricing", "gd": "pricing", "kp": "pricing",
             "contract": "execution", "stage": "execution", "local_option_quote": "positions", "local_option_install_est": "service", "waiting": "main"}


TASK_TABS["tech_reply"] = "technique"
TASK_HINTS["tech_reply"] = "Отметьте получение ответа или отмену ожидания в «Технике»"


class TaskDoneIn(BaseModel):
    comment: str = ""


@router.post("/tasks/{task_id}/done")
def task_done(task_id: str, body: TaskDoneIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Закрыть задачу вручную (исполнитель, КД, ЗГД) — например, «уточнить статус у клиента» или задача, сделанная вне системы."""
    t = db.get(Task, task_id, with_for_update=True, populate_existing=True)
    if t is None or t.done_at is not None or not (deal := db.get(Deal, t.deal_id)) or not can_see_deal(user, deal):
        raise HTTPException(404, "Задача не найдена или уже закрыта")
    if not (t.assignee_id == user.id or t.assignee_id in user.acting_for or (t.assignee_id is None and Role(t.role) in user.roles) or user.has(Role.CD, Role.GD)):
        raise HTTPException(403, "Закрыть задачу может исполнитель, КД или ЗГД")
    if t.block.startswith("tech_reply:"):
        raise HTTPException(409, "Отметьте получение или отмену запроса в «Технике»")
    if t.block == "tech_register":
        raise HTTPException(409, "Отметьте исполнение в реестре обязательств")
    if requires_decision(t.block):
        raise HTTPException(409, "Откройте сделку и зафиксируйте решение. Вручную закрыть этот шаг нельзя.")
    t.done_at = datetime.now(timezone.utc)
    audit(db, user.id, t.deal_id, "task", t.id, "done", None, {"title": t.title, "comment": body.comment, "manual": True})
    db.commit()
    return {"ok": True}


@router.get("/board")
def board(db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.CD, Role.FD, Role.GD, Role.OBSERVER))):
    """Доска сделок для руководства: по статусам, с просрочками."""
    today = msk_today()
    deals = [d for d in db.scalars(select(Deal).where(Deal.archived_at.is_(None)).order_by(Deal.updated_at.desc())).all() if can_see_deal(user, d)]
    tasks = db.scalars(select(Task).where(Task.done_at.is_(None))).all()
    by_deal: dict[str, list] = {}
    for t in tasks:
        by_deal.setdefault(t.deal_id, []).append({"title": t.display_title, "role": t.role, "due": t.due.isoformat(), "overdue": overdue(t.due, today)})
    from ..services.execution_service import status_detail
    columns = {s.value: {"title": STATUS_TITLES[s], "deals": []} for s in DealStatus}
    # задача 9: связанные заявки одного запроса клиента (исходная + дубли) — общий ключ группы и число связанных
    group_of = {d.id: (d.parent_deal_id or d.id) for d in deals}
    group_size: dict[str, int] = {}
    for g in group_of.values():
        group_size[g] = group_size.get(g, 0) + 1
    numbers = {d.id: d.number for d in deals}
    for d in deals:
        g = group_of[d.id]
        columns[d.status.value]["deals"].append({"id": d.id, "number": d.number, "client": d.client.name if d.client else None,
                                                 "priority": d.priority, "tasks": by_deal.get(d.id, []), "status_detail": status_detail(d),
                                                 "overdue": any(t["overdue"] for t in by_deal.get(d.id, [])),
                                                 "group": g, "group_number": numbers.get(g, ""), "related": group_size.get(g, 1) - 1})
    # заявки на запчасти — свои колонки по общим этапам (единый раздел «Сделки»)
    from ..services import parts_deals
    for st, title in parts_deals.STAGE_TITLES.items():
        columns[f"parts_{st}"] = {"title": f"ЗЧ · {title}", "deals": [], "kind": "parts"}
    for p in parts_deals.rows(db, user, include_closed=False):
        age = (today - parts_deals.as_of(p)).days
        columns[f"parts_{p['stage']}"]["deals"].append({"id": p["id"], "number": p["number"], "client": p["client_name"], "priority": "urgent" if p["urgent"] else "normal", "tasks": [],
                                                        "status_detail": f"{p['status_text']} · {p['lines']} поз." + (f" · {p['machine']}" if p["machine"] else ""),
                                                        "overdue": bool(p["urgent"] and p["stage"] in ("request", "calc")) or (age >= 5 and p["stage"] in ("request", "calc")),
                                                        "group": p["id"], "group_number": "", "related": 0, "url": p["url"]})
    return columns


@router.post("/tasks/check-overdue")
def check_overdue(db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.ADMIN, Role.GD))):
    """Ручной запуск проверки просрочек; автоматически выполняется фоновой задачей раз в час (main.py)."""
    from ..services.deal_service import check_overdue_tasks
    n = check_overdue_tasks(db)
    db.commit()
    return {"notified": n}


@router.get("/tasks/stale")
def stale_tasks_preview(db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.ADMIN, Role.GD))):
    """D-248: предпросмотр разовой чистки — открытые этапные задачи, которые уже не соответствуют статусу сделки."""
    from ..services.deal_service import stale_stage_tasks
    deal_ids = set(db.scalars(select(Task.deal_id).where(Task.done_at.is_(None))).all())
    items, by_block = [], {}
    for deal in db.scalars(select(Deal).where(Deal.id.in_(deal_ids))).all() if deal_ids else []:
        for t in stale_stage_tasks(db, deal):
            by_block[t.block] = by_block.get(t.block, 0) + 1
            items.append({"id": t.id, "deal_id": deal.id, "deal_number": deal.number, "status": STATUS_TITLES.get(deal.status, deal.status.value),
                          "title": t.title, "block": t.block, "due": t.due.isoformat()})
    items.sort(key=lambda x: (x["deal_number"], x["due"]))
    return {"total": len(items), "by_block": by_block, "items": items[:300]}


@router.post("/tasks/stale/close")
def stale_tasks_close(db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.ADMIN, Role.GD))):
    """D-248: разовая чистка — закрыть открытые этапные задачи, не соответствующие текущему статусу сделки (с записью в журнал сделки)."""
    from ..services.deal_service import close_stale_stage_tasks
    deal_ids = set(db.scalars(select(Task.deal_id).where(Task.done_at.is_(None))).all())
    n = sum(close_stale_stage_tasks(db, deal, user.id) for deal in (db.scalars(select(Deal).where(Deal.id.in_(deal_ids))).all() if deal_ids else []))
    db.commit()
    return {"closed": n}


@router.get("/reports/overdue")
def overdue_report(date_from: Optional[date] = None, date_to: Optional[date] = None, user_id: str = "", db: Session = Depends(get_db),
                   user: CurrentUser = Depends(get_current_user)):
    """История просрочек выполнения задач по сотрудникам — только ЗГД.

    Просрочка: задача выполнена позже срока или не выполнена, а срок прошёл. Исполнитель — назначенный сотрудник; задачи без
    назначенного исполнителя показываются по роли («не назначен»). Период — по сроку задачи."""
    from datetime import datetime as _dt
    from ..core.workflow import role_title
    from ..models import User
    if not user.has(Role.GD):
        raise HTTPException(403, "История просрочек доступна только ЗГД")
    today = msk_today()
    users = {u.id: u for u in db.scalars(select(User)).all()}
    q = select(Task)
    if date_from:
        q = q.where(Task.due >= date_from)
    if date_to:
        q = q.where(Task.due <= date_to)
    deals = {d.id: d.number for d in db.scalars(select(Deal)).all()}
    summary: dict[str, dict] = {}
    rows = []
    for t in db.scalars(q).all():
        if not t.due:
            continue
        key = t.assignee_id or f"role:{t.role}"
        if user_id and key != user_id:
            continue
        u = users.get(t.assignee_id) if t.assignee_id else None
        s = summary.setdefault(key, {"user_id": key, "name": u.display_name if u else f"не назначен ({role_title(t.role)})",
                                     "roles": [role_title(r) for r in (u.roles if u else [t.role])], "tasks": 0, "overdue": 0,
                                     "open_overdue": 0, "days_total": 0, "days_max": 0})
        s["tasks"] += 1
        done_on = msk_date(t.done_at) if isinstance(t.done_at, _dt) else t.done_at
        late = (done_on - t.due).days if done_on else (today - t.due).days
        if late <= 0:
            continue
        s["overdue"] += 1
        s["days_total"] += late
        s["days_max"] = max(s["days_max"], late)
        if not done_on:
            s["open_overdue"] += 1
        rows.append({"user_id": key, "name": s["name"], "deal_id": t.deal_id, "deal_number": deals.get(t.deal_id, ""), "title": t.display_title,
                     "role": role_title(t.role), "due": t.due.isoformat(), "done_on": done_on.isoformat() if done_on else None,
                     "days_late": late, "open": not done_on, "notified": bool(t.overdue_notified)})
    out = []
    for s in summary.values():
        s["overdue_pct"] = round(s["overdue"] / s["tasks"] * 100, 1) if s["tasks"] else 0.0
        s["days_avg"] = round(s["days_total"] / s["overdue"], 1) if s["overdue"] else 0.0
        out.append(s)
    out.sort(key=lambda x: (-x["overdue"], -x["days_total"], x["name"]))
    rows.sort(key=lambda r: (not r["open"], -r["days_late"]))
    return {"summary": out, "rows": rows}


# ------------------------------------------------------------------ файлы (локальное хранилище)

BLOCKED_SCAN = {"infected", "error", "pending"}   # 04 §8: заражённые и непроверенные новые файлы не выдаются (D-049)


PREVIEW_OFFICE = {".docx", ".doc", ".xlsx", ".xls", ".pptx", ".odt", ".ods", ".rtf"}


def _file_access(db: Session, path: str, user: CurrentUser):
    att = db.scalar(select(Attachment).where(Attachment.storage_path == path))
    ver = None if att else db.scalar(select(DealVersion).where((DealVersion.excel_path == path) | (DealVersion.excel_manager_path == path) | (DealVersion.kp_path == path)))
    if att is None and ver is None:
        raise HTTPException(404)
    deal = db.get(Deal, att.deal_id if att else ver.deal_id)
    if not can_see_deal(user, deal):
        raise HTTPException(404)
    if att is not None and att.folder == "08_legal" and not user.can("legal_docs"):
        raise HTTPException(403, "Документы сделки закрыты для роли")
    restricted = (att and att.folder == "04_cost") or (ver and path == ver.excel_path)
    if restricted and not user.can("cost_files"):
        raise HTTPException(403, "Папка «04 Расчёт себестоимости» недоступна для роли")
    if att is not None and att.scan_status in BLOCKED_SCAN:
        raise HTTPException(410, "Файл заблокирован проверкой безопасности — обратитесь к администратору")
    return att, ver, deal


def can_download(db: Session, user: CurrentUser, path: str) -> bool:
    """Скачивание (D-077): право группы «Скачивание файлов сделок» или одобренный запрос (действует 24 часа)."""
    if user.can("file_download"):
        return True
    from ..models import FileDownloadRequest
    now = datetime.now(timezone.utc)
    return db.scalar(select(FileDownloadRequest.id).where(FileDownloadRequest.user_id == user.id, FileDownloadRequest.storage_path == path,
                                                          FileDownloadRequest.status == "approved", FileDownloadRequest.expires_at > now).limit(1)) is not None


@router.get("/files/{path:path}")
def get_file(path: str, view: bool = False, page: int = 0, info: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Файл сделки. view=1 — просмотр в системе (изображения, PDF, видео; Word / Excel — как PDF) всем, кто видит сделку;
    без view — скачивание: только с правом «Скачивание файлов сделок» или по одобренному запросу (D-077)."""
    s = get_settings()
    if s.storage_provider not in ("local", "s3"):
        raise HTTPException(404, "Файлы выдаются ссылками хранилища")
    att, ver, deal = _file_access(db, path, user)
    name = att.file_name if att else os.path.basename(path)
    ext = os.path.splitext(name or path)[1].lower()
    from ..core.files import INLINE_TYPES
    if view and ext not in INLINE_TYPES and ext not in PREVIEW_OFFICE:
        raise HTTPException(415, "Просмотр этого типа файла в системе недоступен — запросите скачивание")
    if not view and not can_download(db, user, path):
        raise HTTPException(403, {"code": "download_restricted", "message": "Скачивание файлов закрыто для вашей роли — откройте просмотр или запросите скачивание"})
    # журнал скачиваний (core/download_audit.py): объект и сделка — без пути хранения и имени файла
    note(entity_type="attachment" if att else "deal_version", entity_id=att.id if att else ver.id, deal_id=deal.id, inline=True if view else None)
    if view and (ext in PREVIEW_OFFICE or ext == ".pdf"):
        # PDF и Word / Excel — постранично картинками (встраивать файлы во фреймы политика безопасности не даёт)
        return _pdf_pages(path, name, ext, s, page, info)
    if s.storage_provider == "s3":
        # права проверены выше — только теперь короткая ссылка (5 минут); в ответе и журнале её нет, кроме Location
        from fastapi.responses import RedirectResponse
        from .. import adapters
        note(presigned=True)
        url = adapters.storage(s).presigned(path, name, inline=view and ext in INLINE_TYPES)
        return RedirectResponse(url, status_code=307, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    full = os.path.join(s.storage_local_root, path)
    if not view and ver is not None and path in (ver.excel_path, ver.excel_manager_path):
        # Excel версии собирается заново по сохранённому расчёту (цифры те же) — в текущем формате подписей
        from ..services.deal_service import rebuild_version_excel
        try:
            fresh = rebuild_version_excel(db, ver, manager=path == ver.excel_manager_path)
            if fresh:
                return file_response(fresh, os.path.basename(full) if os.path.basename(full) else os.path.basename(fresh), inline=False)
        except Exception:   # pragma: no cover — при ошибке отдаём сохранённый файл
            pass
    if not os.path.isfile(full):
        raise HTTPException(404)
    return file_response(full, name or os.path.basename(full), inline=view)


def _local_copy(path: str, name: str, s) -> str:
    import shutil
    import tempfile
    from .. import adapters
    local = os.path.join(tempfile.mkdtemp(), name or os.path.basename(path))
    if s.storage_provider == "s3":
        adapters.storage(s).download(path, local)
    else:
        src = os.path.join(s.storage_local_root, path)
        if not os.path.isfile(src):
            raise HTTPException(404)
        shutil.copy(src, local)
    return local


def _pdf_pages(path: str, name: str, ext: str, s, page: int, info: bool):
    """Просмотр PDF / Word / Excel: число страниц (info=1) или страница картинкой PNG; результат кешируется во временной папке."""
    import hashlib
    import tempfile
    import pymupdf
    from fastapi.responses import JSONResponse
    key = hashlib.sha256(path.encode()).hexdigest()[:24]
    root = os.path.join(tempfile.gettempdir(), "gsho-preview", key)
    pdf = os.path.join(root, "doc.pdf")
    if not os.path.isfile(pdf):
        local = _local_copy(path, name, s)
        if ext != ".pdf":
            from .pricing import _to_pdf
            try:
                local = _to_pdf(local)
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(415, "Не удалось подготовить просмотр — запросите скачивание")
        os.makedirs(root, exist_ok=True)
        os.replace(local, pdf)
    try:
        doc = pymupdf.open(pdf)
    except Exception:
        raise HTTPException(415, "Файл не открывается для просмотра")
    n = doc.page_count
    if info:
        doc.close()
        return JSONResponse({"pages": n}, headers={"Cache-Control": "no-store"})
    p = min(max(page, 1), max(n, 1))
    png = os.path.join(root, f"p{p}.png")
    if not os.path.isfile(png):
        pg = doc.load_page(p - 1)
        zoom = min(2.0, 1600 / max(pg.rect.width, 1))
        pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).save(png)
    doc.close()
    return file_response(png, f"{os.path.splitext(name or 'file')[0]}_стр{p}.png", inline=True)


class DownloadRequestIn(BaseModel):
    path: str
    reason: str = ""


@router.post("/files-download-requests", status_code=201)
def request_download(body: DownloadRequestIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Запрос на скачивание файла, когда скачивание закрыто для роли: решает ЗГД (или тот, у кого «Уровни доступа»)."""
    from ..models import FileDownloadRequest, User
    from ..services.deal_service import notify
    att, ver, deal = _file_access(db, body.path, user)
    if can_download(db, user, body.path):
        return {"status": "approved", "already": True}
    open_ = db.scalar(select(FileDownloadRequest).where(FileDownloadRequest.user_id == user.id, FileDownloadRequest.storage_path == body.path,
                                                       FileDownloadRequest.status == "pending"))
    if open_ is not None:
        return {"id": open_.id, "status": "pending"}
    name = att.file_name if att else os.path.basename(body.path)
    r = FileDownloadRequest(user_id=user.id, deal_id=deal.id, storage_path=body.path, file_name=name, reason=body.reason.strip()[:500])
    db.add(r)
    db.flush()
    for u in db.scalars(select(User).where(User.is_active.is_(True))).all():
        roles = set(u.roles or [])
        if "gd" in roles:
            notify(db, deal, u.id, "file_download_request", None, f"{user.display_name or user.email} просит скачать файл «{name}» (сделка {deal.number})"
                   + (f": {r.reason}" if r.reason else ""))
    db.commit()
    return {"id": r.id, "status": "pending"}


@router.get("/files-download-requests")
def list_download_requests(status: str = "pending", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..models import FileDownloadRequest, User
    q = select(FileDownloadRequest).order_by(FileDownloadRequest.requested_at.desc()).limit(200)
    if not (user.has(Role.GD) or user.can("access_admin", 2)):
        q = q.where(FileDownloadRequest.user_id == user.id)
    if status:
        q = q.where(FileDownloadRequest.status == status)
    names = {u.id: u.display_name or u.email for u in db.scalars(select(User)).all()}
    deals = {}
    out = []
    for r in db.scalars(q).all():
        d = deals.get(r.deal_id) or db.get(Deal, r.deal_id)
        deals[r.deal_id] = d
        out.append({"id": r.id, "user": names.get(r.user_id, ""), "deal_id": r.deal_id, "deal_number": d.number if d else "", "file_name": r.file_name,
                    "path": r.storage_path, "reason": r.reason, "status": r.status, "requested_at": r.requested_at.isoformat() if r.requested_at else None,
                    "decided_by": names.get(r.decided_by or "", ""), "expires_at": r.expires_at.isoformat() if r.expires_at else None})
    return out


class DownloadDecisionIn(BaseModel):
    approve: bool
    comment: str = ""


@router.post("/files-download-requests/{rid}")
def decide_download(rid: str, body: DownloadDecisionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from datetime import timedelta
    from ..models import FileDownloadRequest
    from ..services.deal_service import notify
    if not (user.has(Role.GD) or user.can("access_admin", 2)):
        raise HTTPException(403, "Запросы на скачивание решает ЗГД")
    r = db.get(FileDownloadRequest, rid)
    if r is None:
        raise HTTPException(404)
    if r.status != "pending":
        raise HTTPException(409, "Запрос уже рассмотрен")
    now = datetime.now(timezone.utc)
    r.status, r.decided_by, r.decided_at, r.comment = ("approved" if body.approve else "declined"), user.id, now, body.comment.strip()[:500]
    r.expires_at = now + timedelta(hours=24) if body.approve else None
    audit(db, user.id, r.deal_id, "attachment", r.id, "download_" + r.status, comment=r.comment or None)
    deal = db.get(Deal, r.deal_id)
    notify(db, deal, r.user_id, "file_download_decision", None,
           f"Скачивание файла «{r.file_name}» {'разрешено на 24 часа' if body.approve else 'отклонено'}" + (f": {r.comment}" if r.comment else ""))
    db.commit()
    return {"id": r.id, "status": r.status, "expires_at": r.expires_at.isoformat() if r.expires_at else None}


# ------------------------------------------------------------------ план vs факт

class FactIn(BaseModel):
    kind: str                       # cost_item | payment_in | payment_out | delivery | fx
    cost_item_code: Optional[str] = None
    position_id: Optional[str] = None
    ref: str = ""
    amount: float
    currency: str = "RUB"
    fx_rate: Optional[float] = None
    on: date
    deviation_reason: str = ""
    comment: str = ""


FACT_ROLES = {
    "cost_item": {"logistician": {"domestic_logistics", "export_formalities", "intl_freight", "insurance", "customs_duty", "import_vat",
                                  "broker_util", "customs_fee", "util_fee", "certification", "rf_delivery"},
                  "service_head": {"service", "local_completion"},
                  "fd": {"finance", "warranty_reserve", "overhead", "factory_price", "local_completion", "external_commission", "manager_commission", "cd_commission"},
                  "manager": {"factory_price", "local_completion"}, "cd": {"local_completion"}, "purchasing": {"local_completion"}},
}


def _allowed_items(user: CurrentUser) -> set[str]:
    if user.has(Role.CD, Role.GD):
        return {k for _, k, _ in COST_ITEMS}
    allowed: set[str] = set()
    for r in user.roles:
        allowed |= FACT_ROLES["cost_item"].get(r.value, set())
    return allowed


@router.get("/deals/{deal_id}/fact/form")
def fact_form(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Что пользователь может вносить в факт: статьи себестоимости по роли и (ФД) фактические платежи; записи, внесённые им."""
    deal = get_deal_or_404(db, deal_id, user)
    from ..core.workflow import POST_WIN_STATUSES
    allowed = _allowed_items(user)
    mine = db.scalars(select(PlanFactEntry).where(PlanFactEntry.deal_id == deal.id).order_by(PlanFactEntry.on)).all()
    can_all = user.has(Role.CD, Role.FD, Role.GD)
    return {"open": deal.status in POST_WIN_STATUSES and (not deal.plan_fact_closed or user.has(Role.FD)),
            "closed": deal.plan_fact_closed, "items": [{"no": n, "code": k, "title": t} for n, k, t in COST_ITEMS if k in allowed],
            "payments": user.can("execution_payments", 2), "can_close": user.has(Role.FD) and not deal.plan_fact_closed,
            "can_report": can_all, "deviation_pct": settings_service.get(db, "plan_fact_deviation_pct"),
            "entries": [serialize(e) for e in mine if can_all or e.entered_by == user.id]}


@router.post("/deals/{deal_id}/fact", status_code=201)
def add_fact(deal_id: str, body: FactIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    from ..core.workflow import POST_WIN_STATUSES
    if deal.status not in POST_WIN_STATUSES:
        raise HTTPException(409, "Факт вносится после выигрыша (стадии контракта и исполнения)")
    if deal.archived_at:
        raise HTTPException(409, "Архивная сделка доступна только для просмотра")
    if (body.ref or "").startswith("stage:"):
        raise HTTPException(422, "Ссылку платежа на этап создаёт только модуль исполнения")
    if deal.plan_fact_closed and not user.has(Role.FD):
        raise HTTPException(403, "План/факт закрыт — редактирует только ФД")
    if body.currency != "RUB" and not body.fx_rate:
        raise HTTPException(422, "Для суммы в валюте укажите фактический курс")
    if body.kind == "cost_item":
        allowed = _allowed_items(user)
        if body.cost_item_code not in allowed:
            raise HTTPException(403, f"Статью «{next((t for _, k, t in COST_ITEMS if k == body.cost_item_code), body.cost_item_code)}» вносит другая роль")
    elif body.kind in ("payment_in", "payment_out", "fx") and not user.can("execution_payments", 2):
        raise HTTPException(403, "Фактические платежи вносит финансовый директор")
    elif body.kind == "payment_in":
        from ..services.china_scope import china_only
        if china_only(user):   # D-246
            raise HTTPException(403, "Поступления от клиента вносит финансовый директор")
    thr = settings_service.get(db, "plan_fact_deviation_pct")
    e = PlanFactEntry(deal_id=deal.id, entered_by=user.id, **body.model_dump())
    db.add(e)
    db.flush()
    audit(db, user.id, deal.id, "fact", "new", "create", after=body.model_dump(mode="json"))
    from ..services.finance import legacy   # «Финансы»: ручной платёж план/факта — запись «требует сверки» (D-117)
    fin = legacy.from_planfact(db, user.id, e)
    from ..services.finance import recognition   # статья себестоимости → одно событие признания расхода (D-028, D-133)
    recognition.from_planfact(db, user.id, e)
    db.commit()
    out = {"entry": serialize(e), "deviation_threshold_pct": thr}
    if fin.get("status") != "none":
        out["finance"] = {"status": fin["status"], "warning": fin.get("warning", "")}
    return out


@router.delete("/deals/{deal_id}/fact/{entry_id}")
def delete_fact(deal_id: str, entry_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Ошибочная запись факта: удаляет автор (или ФД / ЗГД), пока план/факт не закрыт; запись остаётся в журнале действий."""
    deal = get_deal_or_404(db, deal_id, user)
    e = db.get(PlanFactEntry, entry_id)
    if e is None or e.deal_id != deal.id:
        raise HTTPException(404)
    if deal.archived_at or (e.ref or "").startswith("stage:"):
        raise HTTPException(409, "Отметка этапа исправляется в модуле исполнения; архив доступен только для просмотра")
    if deal.plan_fact_closed:
        raise HTTPException(409, "План/факт закрыт")
    if e.entered_by != user.id and not user.has(Role.FD, Role.GD):
        raise HTTPException(403, "Удалить запись может её автор, ФД или ЗГД")
    audit(db, user.id, deal.id, "fact", str(e.id)[:128], "delete", before=serialize(e))
    if e.kind in ("payment_in", "payment_out") and not (e.ref or "").startswith("stage:"):
        from ..services.finance import legacy   # запись удалена — непроведённая запись сверки отзывается, история остаётся
        legacy.record(db, user.id, origin_type="planfact_legacy", origin_id=e.id, deal_id=deal.id, direction="in" if e.kind == "payment_in" else "out",
                      amount=None, currency=(e.currency or "RUB").upper(), on=None)
    if e.kind == "cost_item":
        from ..services.finance import recognition   # событие признания сторнируется с причиной, история остаётся
        recognition.planfact_deleted(db, user, e)
    db.delete(e)
    db.commit()
    return {"deleted": True}


@router.get("/deals/{deal_id}/plan-fact")
def plan_fact(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.FD, Role.GD, Role.CD))):
    """Отчёт: по каждой из 14 статей план (баз.), план (пессим.), факт, отклонение RUB и %."""
    deal = get_deal_or_404(db, deal_id, user)
    ver = db.get(DealVersion, deal.approved_version_id) if deal.approved_version_id else None
    if ver is None:
        raise HTTPException(409, "Нет утверждённой версии")
    facts = db.scalars(select(PlanFactEntry).where(PlanFactEntry.deal_id == deal.id)).all()
    thr = settings_service.get(db, "plan_fact_deviation_pct")
    from ..services.execution_service import won_variant as _won
    won_variant = _won(deal)
    if won_variant is None:
        raise HTTPException(409, "Нет вариантов")
    res = ((ver.calc_result or {}).get("variants") or {}).get(won_variant.id) or {}
    base, pess = res.get("base"), res.get("pessimistic")
    needed = {"items_rub", "cost_total_rub", "price_rub", "profit_rub", "margin_pct", "cash_gap", "delivery_days"}
    if not all(isinstance(sc, dict) and needed <= sc.keys() and isinstance(sc.get("items_rub"), dict) for sc in (base, pess)):
        raise HTTPException(409, "Утверждённая версия неполна: проверьте расчёт и вариант")
    rows = []
    # факт P&L — по событиям признания (D-134): расход по статьям (старые факты без события учитываются один раз), выручка — только признанная
    from ..services.finance import access as fin_access, economy as fin_economy
    rec = fin_economy.recognized(db, deal.id)
    fact_by_item: dict[str, float] = {k: float(v) for k, v in rec["items_rub"].items()}
    for no, key, title in COST_ITEMS:
        plan_b, plan_p = base["items_rub"].get(key, 0), pess["items_rub"].get(key, 0)
        fact = fact_by_item.get(key)
        dev = None if fact is None else fact - plan_b
        dev_pct = None if dev is None or not plan_b else dev / plan_b * 100
        rows.append({"no": no, "code": key, "title": title, "plan_base": plan_b, "plan_pess": plan_p, "fact": fact, "deviation_rub": dev,
                     "deviation_pct": None if dev_pct is None else round(dev_pct, 2), "flag": dev_pct is not None and abs(dev_pct) > thr})
    cost_fact = sum(fact_by_item.values()) if fact_by_item else None
    revenue_fact = float(rec["revenue_rub"]) if rec["revenue_rub"] is not None else None
    cash = fin_economy.cash(db, fin_access.Visibility(db, user), deal.id, msk_today())
    cf = cash["fact"]
    legacy_in = sum(f.amount * ((f.fx_rate or 1.0) if f.currency != "RUB" else 1.0) for f in facts if f.kind == "payment_in")
    legacy_out = sum(f.amount * ((f.fx_rate or 1.0) if f.currency != "RUB" else 1.0) for f in facts if f.kind == "payment_out")
    totals = {
        "cost_total": {"plan_base": base["cost_total_rub"], "plan_pess": pess["cost_total_rub"], "fact": cost_fact},
        "revenue": {"plan_base": base["price_rub"], "plan_pess": pess["price_rub"], "fact": revenue_fact},
        "margin_pct": {"plan_base": base["margin_pct"], "plan_pess": pess["margin_pct"],
                       "fact": None if revenue_fact in (None, 0) or cost_fact is None else round((revenue_fact - cost_fact) / revenue_fact * 100, 2)},
        "profit": {"plan_base": base["profit_rub"], "plan_pess": pess["profit_rub"], "fact": None if revenue_fact is None or cost_fact is None else revenue_fact - cost_fact},
        "cash_gap": {"plan_base": base["cash_gap"], "plan_pess": pess["cash_gap"],
                     "fact": None if cf["gap"] is None else {"amount_rub": float(cf["gap"]["amount_rub"]), "starts_on": cf["gap"]["starts_on"], "days": cf["gap"]["days"]}},
        "delivery_days": {"plan_base": base["delivery_days"], "plan_pess": pess["delivery_days"],
                          "fact": next((f.amount for f in facts if f.kind == "delivery"), None)},
        "weighted_fx": {"plan_base": _weighted_fx(ver.calc_result, "base"), "plan_pess": _weighted_fx(ver.calc_result, "pessimistic"),
                        "fact": _fact_fx(facts)},
    }
    # неустойки по договорам сделки: к получению уменьшают, к уплате увеличивают себестоимость сделки
    from ..services.legal_contracts import deal_penalties
    pen = deal_penalties(db, deal.id)
    if pen["rows"]:
        net = pen["net_rub"]
        totals["penalties"] = {"plan_base": 0.0, "plan_pess": round(pen["receivable_accruing_rub"] - pen["payable_accruing_rub"], 2), "fact": net}
        pf = totals["profit"]["fact"]
        totals["profit_after_penalties"] = {"plan_base": base["profit_rub"], "plan_pess": pess["profit_rub"], "fact": None if pf is None else round(pf + net, 2)}
    money = {"status": cf["status"], "in_rub": None if cf["in_rub"] is None else float(cf["in_rub"]), "out_rub": None if cf["out_rub"] is None else float(cf["out_rub"]),
             "legacy_in_rub": round(legacy_in, 2) or None, "legacy_out_rub": round(legacy_out, 2) or None,
             "data_gaps": [g["text"] for g in cash["data_gaps"]], "revenue_events": rec["revenue_events"]}
    return {"variant": won_variant.name, "rows": rows, "totals": totals, "entries": [serialize(f) for f in facts], "closed": deal.plan_fact_closed, "penalties": pen,
            "money": money, "economy_url": f"/finance?tab=economy&deal={deal.id}" if fin_access.can_read(user) else None}


def _weighted_fx(res: dict, scen: str) -> Optional[float]:
    rates = [(c.get("rate_by_scenario") or {}).get(scen) for c in (res.get("fx_components") or [])
             if isinstance(c, dict) and "завод" in str(c.get("payment_ref") or "")]
    valid = [r for r in rates if isinstance(r, (int, float)) and r > 0]
    return round(sum(valid) / len(valid), 4) if valid else None


def _fact_fx(facts) -> Optional[float]:
    pts = [(f.amount, f.fx_rate) for f in facts if f.kind == "payment_out" and f.fx_rate and f.currency != "RUB"]
    if not pts:
        return None
    total = sum(a for a, _ in pts)
    return round(sum(a * r for a, r in pts) / total, 4) if total else None


@router.post("/deals/{deal_id}/plan-fact/close")
def close_plan_fact(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.FD))):
    deal = get_deal_or_404(db, deal_id, user)
    deal.plan_fact_closed = True
    from ..services import plan_vs_fact   # D-322: итоговая сводка план/факта по снимку плана — фиксируется при закрытии
    deal.closing_summary = plan_vs_fact.closing_summary(db, deal)
    from ..services.deal_service import complete_tasks
    complete_tasks(db, deal, block="plan_fact")   # D-147: задача ФД после закрытия сделки
    audit(db, user.id, deal.id, "deal", deal.id, "plan_fact_close")
    db.commit()
    return {"closed": True}


@router.get("/reports/estimate-accuracy")
def estimate_accuracy(db: Session = Depends(get_db), user: CurrentUser = Depends(require_roles(Role.FD, Role.GD))):
    """Сводный отчёт по закрытым сделкам: средняя точность оценки по статьям."""
    deals = db.scalars(select(Deal).where(Deal.plan_fact_closed.is_(True))).all()
    acc: dict[str, list[float]] = {}
    for d in deals:
        ver = db.get(DealVersion, d.approved_version_id) if d.approved_version_id else None
        if not ver:
            continue
        v = next((v for v in d.variants if v.price_rub), None)
        if not v:
            continue
        base = ver.calc_result["variants"][v.id]["base"]["items_rub"]
        facts = db.scalars(select(PlanFactEntry).where(PlanFactEntry.deal_id == d.id, PlanFactEntry.kind == "cost_item")).all()
        by_item: dict[str, float] = {}
        for f in facts:
            by_item[f.cost_item_code] = by_item.get(f.cost_item_code, 0) + f.amount * ((f.fx_rate or 1.0) if f.currency != "RUB" else 1.0)
        for k, fact in by_item.items():
            if base.get(k):
                acc.setdefault(k, []).append(abs(fact - base[k]) / base[k] * 100)
    return {"deals": len(deals), "mape_by_item": {k: round(sum(v) / len(v), 2) for k, v in acc.items()}}


# ------------------------------------------------------------------ возвраты на доработку (D-100)
_REWORKERS = require_roles(Role.CD, Role.FD, Role.GD)


@router.get("/rework-reasons")
def rework_reasons_catalog(db: Session = Depends(get_db), user: CurrentUser = Depends(_REWORKERS)):
    """Справочник причин возврата — для экрана «Расчёт и утверждение» (возвращают КД, ФД, ЗГД)."""
    from ..services import rework_reasons as rr
    return {"items": rr.catalog(db), "other": rr.OTHER}


@router.get("/reports/rework")
def rework_report(date_from: Optional[date] = None, date_to: Optional[date] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(_REWORKERS)):
    """Возвраты на доработку: по причинам, по блокам, сделки с повторными кругами, последние возвраты (КД, ФД, ЗГД)."""
    from ..services import rework_reasons as rr
    return rr.report(db, date_from, date_to)



@router.get("/reports/speed")
def speed_report(days: int = 90, db: Session = Depends(get_db), user: CurrentUser = Depends(_REWORKERS)):
    """D-144: «Скорость процесса» — время на этапах сделки, узкое место, сквозные сроки, задачи по сотрудникам (КД, ФД, ЗГД)."""
    from ..services import process_speed
    if days not in (30, 90, 180, 365):
        days = 90
    return process_speed.report(db, days)
