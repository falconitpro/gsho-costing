"""Запчасти, шаг 3: заявки клиентов с попозиционным учётом, подбор, цена и визы по марже (ТЗ запчастей, разделы 5–6)."""
from __future__ import annotations

import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from typing import Optional, Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.files import safe_filename
from ..core.roles import Role, filter_payload
from ..db import get_db
from ..models import Client, Factory, LegalEntity, Part, PartKp, PartRequest, PartRequestLine, User
from ..services import settings_service
from ..services.deal_service import audit, notify
from ..services.kp_people import KpForm
from ..services.parts_kp import build_kp_lines, diff_kp, release_expired, render_docx, reserve_soft
from ..services.parts_pricing import CURRENCIES, DELETABLE_LINE, LINE_STATUS, to_rub, kp_summary, request_stage, request_status
from ..services.parts_requests import approvals_pending, supplier_currency_of, line_payload, match_lines, next_number, parse_lines_text, price_lines
from .common import serialize
from .parts_setup import current_policy, latest_fx
from ..core.clock import today as msk_today

router = APIRouter(prefix="/api/parts/requests", tags=["parts-requests"])

CHANNELS = {"email": "почта", "wecom": "WeCom", "phone": "телефон", "excel": "список Excel", "other": "другое", "tender": "торговая площадка"}
CLOSE_KINDS = {"lost": "проиграна", "cancelled": "отменена клиентом", "done": "выполнена"}
EDIT_ROLES = (Role.MANAGER, Role.CD, Role.GD, Role.PURCHASING)
READ_ROLES = (Role.MANAGER, Role.CD, Role.FD, Role.GD, Role.PURCHASING, Role.SERVICE_HEAD, Role.LOGISTICIAN, Role.ADMIN, Role.OBSERVER)


def _can_see(user: CurrentUser, req: PartRequest) -> bool:
    if user.has(Role.CD, Role.FD, Role.GD, Role.PURCHASING, Role.SERVICE_HEAD, Role.LOGISTICIAN, Role.ADMIN, Role.OBSERVER):
        return True
    return user.has(Role.MANAGER) and user.is_manager_of(req.manager_id)


def _req_or_404(db: Session, rid: str, user: CurrentUser) -> PartRequest:
    req = db.get(PartRequest, rid)
    if req is None or not _can_see(user, req):
        raise HTTPException(404, "Заявка не найдена")
    return req


def _editable(user: CurrentUser, req: PartRequest) -> None:
    if not user.has(*EDIT_ROLES) or (user.has(Role.MANAGER) and not user.has(Role.CD, Role.GD, Role.PURCHASING) and req.manager_id != user.id):
        raise HTTPException(403, "Заявку ведёт её менеджер, закупки, КД или ЗГД")
    if req.closed:
        raise HTTPException(409, "Заявка закрыта")


def _recalc(db: Session, req: PartRequest) -> None:
    pol = current_policy(db)
    price_lines(db, req, latest_fx(db), pol.rules if pol else {})


def _payload(db: Session, req: PartRequest, user: CurrentUser) -> dict:
    d = serialize(req)
    client = db.get(Client, req.client_id)
    mgr = db.get(User, req.manager_id) if req.manager_id else None
    from .pricing import _mail_provider
    d["can_mail_kp"] = _mail_provider() != "console" and (user.has(Role.CD, Role.GD) or (user.has(Role.MANAGER) and user.id == req.manager_id))
    d["client_name"] = client.name if client else ""
    d["manager_name"] = mgr.display_name if mgr else ""
    from ..services.parts_requests import stock_by_warehouse
    lines = []
    for l in req.lines:
        p = db.get(Part, l.part_id) if l.part_id else None
        d_ = line_payload(l, p)
        d_["warehouses"] = stock_by_warehouse(db, p) if p else []      # наличие по складам — в строке заявки (D-174)
        lines.append(d_)
    from ..services import mirror_parts
    mirror_parts.mask_lines(db, lines, user)
    d["lines"] = lines
    active = [l for l in lines if l["status"] not in ("cancelled", "unavailable")]
    d["summary"] = kp_summary(active, settings_service.get(db, "parts_min_margin_kp_rub"))
    d["summary"]["approval_needed"] = approvals_pending(req, active)
    d["status"] = request_status(lines)
    d["status_text"] = CLOSE_KINDS.get(req.closed) or d["status"]["text"]
    d.update(request_stage(lines, req.closed))
    d["deal"] = _deal_of_machine(db, req)
    kps = db.scalars(select(PartKp).where(PartKp.request_id == req.id).order_by(PartKp.revision_no.desc())).all()
    d["kps"] = [{**serialize(k), "expired": k.valid_until < msk_today()} for k in kps]
    return filter_payload(d, user)


def _deal_of_machine(db: Session, req: PartRequest) -> Optional[dict]:
    """Сделка ГШО, по которой поставлена машина заявки (связь ГШО ↔ запчасти в едином списке сделок)."""
    if not req.machine_id:
        return None
    from ..models import ClientMachine, Deal
    m = db.get(ClientMachine, req.machine_id)
    d = db.get(Deal, m.deal_id) if m and m.deal_id else None
    return {"id": d.id, "number": d.number} if d else None


@router.get("/meta")
def meta(user: CurrentUser = Depends(get_current_user)):
    return {"channels": CHANNELS, "line_status": LINE_STATUS, "close_kinds": CLOSE_KINDS, "can_create": user.has(*EDIT_ROLES)}


@router.get("")
def requests(open_only: bool = True, q: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if not user.has(*READ_ROLES):
        raise HTTPException(403, "Нет доступа к заявкам на запчасти")
    stmt = select(PartRequest).order_by(PartRequest.created_at.desc())
    if open_only:
        stmt = stmt.where(PartRequest.closed == "")
    clients = {c.id: c.name for c in db.scalars(select(Client)).all()}
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}
    out = []
    for r in db.scalars(stmt).all():
        if not _can_see(user, r):
            continue
        name = clients.get(r.client_id, "")
        if q and q.lower() not in f"{r.number} {name} {r.machine}".lower():
            continue
        lines = [{"status": l.status, "sum_rub": (l.calc or {}).get("sum_rub")} for l in r.lines]
        st = request_status(lines)
        out.append({"id": r.id, "number": r.number, "client_id": r.client_id, "client_name": name, "machine": r.machine, "urgent": r.urgent, "created_at": r.created_at.isoformat(),
                    "manager_id": r.manager_id, "manager_name": names.get(r.manager_id or "", ""), "warranty": r.warranty,
                    "lines": st["total"], "status_text": CLOSE_KINDS.get(r.closed) or st["text"], "closed": r.closed, **request_stage(lines, r.closed),
                    "price_rub": round(sum(l["sum_rub"] or 0 for l in lines if l["status"] not in ("cancelled", "unavailable")), 2)})
    return filter_payload(out, user)


class LineIn(BaseModel):
    raw_article: str = ""
    raw_name: str = ""
    qty: float = 1
    unit: str = "шт"
    part_id: Optional[str] = None          # выбрано из каталога запчастей (D-172)


class RequestIn(BaseModel):
    client_id: str
    contact: str = ""
    channel: str = "email"
    machine: str = ""
    machine_id: Optional[str] = None      # машина из парка клиента
    urgent: bool = False
    warranty: bool = False
    comment: str = ""
    lines: list[LineIn] = Field(default_factory=list)
    lines_text: str = ""          # вставка из письма или Excel: «артикул <Tab> наименование <Tab> количество»


def _with_parts(db: Session, items: list[dict]) -> list[dict]:
    """Строки из каталога: артикул, наименование и единица — из карточки, если не заданы."""
    out = []
    for it in items:
        if it.get("part_id"):
            p = db.get(Part, it["part_id"])
            if p is None:
                raise HTTPException(422, "Карточка запчасти не найдена")
            it = {**it, "raw_article": it.get("raw_article") or p.article, "raw_name": it.get("raw_name") or p.name_ru,
                  "unit": it.get("unit") if it.get("unit") not in (None, "", "шт") else (p.unit or "шт")}
        out.append(it)
    return out


def _add_lines(req: PartRequest, items: list[dict]) -> None:
    n = max([l.no for l in req.lines] or [0])
    for it in items:
        if not (it.get("raw_article") or "").strip() and not (it.get("raw_name") or "").strip():
            continue
        if float(it.get("qty") or 0) <= 0:
            raise HTTPException(422, f"Количество в строке «{it.get('raw_article') or it.get('raw_name')}» должно быть больше нуля")
        n += 1
        line = PartRequestLine(no=n, raw_article=(it.get("raw_article") or "").strip(), raw_name=(it.get("raw_name") or "").strip(),
                               qty=float(it["qty"]), unit=it.get("unit") or "шт")
        if it.get("part_id"):
            line.part_id, line.match_kind = it["part_id"], "manual"
        req.lines.append(line)


@router.post("", status_code=201)
def create(body: RequestIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    req = prepare_request(body, db, user)
    db.commit()
    return _payload(db, req, user)


def prepare_request(body: RequestIn, db: Session, user: CurrentUser):
    if not user.has(*EDIT_ROLES):
        raise HTTPException(403, "Заявки на запчасти заводят менеджеры, закупки, КД и ЗГД")
    if db.get(Client, body.client_id) is None:
        raise HTTPException(422, "Выберите клиента")
    if body.channel not in CHANNELS:
        raise HTTPException(422, "Неизвестный канал заявки")
    machine = body.machine
    if body.machine_id:
        from ..models import ClientMachine
        m = db.get(ClientMachine, body.machine_id)
        if m is None or m.client_id != body.client_id:
            raise HTTPException(422, "Машина не из парка этого клиента")
        machine = machine or " ".join(x for x in (m.manufacturer, m.model, f"зав. № {m.serial}" if m.serial else "") if x)
    req = PartRequest(number=next_number(db), client_id=body.client_id, manager_id=user.id, contact=body.contact, channel=body.channel,
                      machine=machine, machine_id=body.machine_id, urgent=body.urgent, warranty=body.warranty, comment=body.comment)
    _add_lines(req, _with_parts(db, [l.model_dump() for l in body.lines]) + parse_lines_text(body.lines_text))
    if not req.lines:
        raise HTTPException(422, "Добавьте хотя бы одну строку: артикул или наименование")
    db.add(req)
    db.flush()
    match_lines(db, req)
    _recalc(db, req)
    audit(db, user.id, None, "part_request", req.id, "create", None, {"number": req.number, "lines": len(req.lines)})
    return req


@router.get("/{rid}")
def card(rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    req = _req_or_404(db, rid, user)
    if release_expired(db):       # истёкшие мягкие резервы снимаются при обращении
        db.commit()
    return _payload(db, req, user)


class AddLinesIn(BaseModel):
    lines: list[LineIn] = Field(default_factory=list)
    lines_text: str = ""


@router.post("/{rid}/lines")
def add_lines(rid: str, body: AddLinesIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    req = _req_or_404(db, rid, user)
    _editable(user, req)
    _add_lines(req, _with_parts(db, [l.model_dump() for l in body.lines]) + parse_lines_text(body.lines_text))
    db.flush()
    match_lines(db, req)
    _recalc(db, req)
    db.commit()
    return _payload(db, req, user)


class LinePatch(BaseModel):
    part_id: Optional[str] = None
    clear_part: bool = False
    qty: Optional[float] = None
    source: Optional[str] = None            # stock | order
    route_id: Optional[str] = None
    supplier_id: Optional[str] = None
    lead_days: Optional[int] = None
    price: Optional[float] = None           # ручная цена; 0 — вернуть автоматическую
    currency: Optional[str] = None
    status: Optional[str] = None
    comment: Optional[str] = None


def _line(req: PartRequest, line_id: str) -> PartRequestLine:
    line = next((l for l in req.lines if l.id == line_id), None)
    if line is None:
        raise HTTPException(404, "Строка не найдена")
    return line


@router.patch("/{rid}/lines/{line_id}")
def patch_line(rid: str, line_id: str, body: LinePatch, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    req = _req_or_404(db, rid, user)
    _editable(user, req)
    line = _line(req, line_id)
    data = body.model_dump(exclude_unset=True)
    if data.get("clear_part"):
        line.part_id, line.match_kind = None, ""
    if data.get("part_id"):
        if db.get(Part, data["part_id"]) is None:
            raise HTTPException(422, "Карточка запчасти не найдена")
        line.part_id, line.match_kind = data["part_id"], "manual"
        line.calc = {k: v for k, v in (line.calc or {}).items() if k != "candidates"}
    if "qty" in data:
        if not data["qty"] or data["qty"] <= 0:
            raise HTTPException(422, "Количество должно быть больше нуля")
        line.qty = data["qty"]
    if "source" in data:
        if data["source"] not in ("stock", "order"):
            raise HTTPException(422, "Источник: со склада или под заказ")
        line.source = data["source"]
    if "supplier_id" in data:
        from ..services import mirror_parts
        data = mirror_parts.on_supplier_change(db, line, data)
    for k in ("route_id", "supplier_id", "lead_days", "comment"):
        if k in data:
            setattr(line, k, data[k])
    if data.get("supplier_id"):
        if db.get(Factory, data["supplier_id"]) is None:
            raise HTTPException(422, "Поставщик не найден")
        if "currency" not in data and line.price is None:       # валюта по умолчанию — по поставщику (GRP — евро, Китай — CNY, Россия — рубли)
            line.currency = supplier_currency_of(db, data["supplier_id"])
    cur = None
    if "currency" in data:
        cur = (data["currency"] or "").upper()
        if cur not in CURRENCIES:
            raise HTTPException(422, f"Валюта: {', '.join(CURRENCIES)}")
        if "price" not in data and line.price and line.price_source != "manual" and cur != line.currency:
            # автоматическая цена посчитана в рублях: пересчитываем в выбранную валюту по курсу и фиксируем как введённую вручную
            fx = latest_fx(db)
            if cur != "RUB" and not fx.get(cur):
                raise HTTPException(422, f"Нет курса {cur} — задайте его в «Курсах»")
            rub = to_rub(line.price, line.currency, fx)
            if rub is not None:
                line.price, line.price_source = round(rub / (1.0 if cur == "RUB" else fx[cur]), 2), "manual"
        line.currency = cur
    if "status" in data:
        if data["status"] not in LINE_STATUS:
            raise HTTPException(422, "Неизвестный статус строки")
        line.status = data["status"]
    if "price" in data:
        if data["price"]:
            line.price, line.price_source = data["price"], "manual"
            line.currency = cur or line.currency or "RUB"
        else:
            line.price, line.price_source = None, ""
    db.flush()
    _recalc(db, req)
    audit(db, user.id, None, "part_request_line", line.id, "update", None, data)
    db.commit()
    return _payload(db, req, user)


@router.delete("/{rid}/lines/{line_id}")
def delete_line(rid: str, line_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Удалить ошибочно введённую строку. Нельзя, если по ней уже есть заказ клиента, КП, заказ у поставщика, движение или отгрузка
    (тогда — статус «отменена клиентом»); последнюю строку заявки не удалить."""
    req = _req_or_404(db, rid, user)
    _editable(user, req)
    line = _line(req, line_id)
    if line.status not in DELETABLE_LINE:
        raise HTTPException(409, f"Строка в статусе «{LINE_STATUS.get(line.status, line.status)}» — удалить нельзя, отметьте её «отменена клиентом»")
    if len(req.lines) <= 1:
        raise HTTPException(409, "Это единственная строка заявки — добавьте новую или закройте заявку")
    info = {"no": line.no, "article": line.raw_article, "name": line.raw_name, "qty": line.qty}
    for ch in req.lines:
        if ch.parent_line_id == line.id:
            ch.parent_line_id = None
    req.lines.remove(line)
    db.flush()
    _recalc(db, req)
    audit(db, user.id, None, "part_request_line", line_id, "delete", info, None)
    db.commit()
    return _payload(db, req, user)


class SplitIn(BaseModel):
    qty: float


@router.post("/{rid}/lines/{line_id}/split")
def split_line(rid: str, line_id: str, body: SplitIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Разделить строку: часть со склада, остаток под заказ (или у другого поставщика). Связь с исходной строкой сохраняется."""
    req = _req_or_404(db, rid, user)
    _editable(user, req)
    line = _line(req, line_id)
    if not 0 < body.qty < (line.qty or 0):
        raise HTTPException(422, "Отделяемое количество должно быть больше нуля и меньше количества строки")
    line.qty -= body.qty
    req.lines.append(PartRequestLine(no=max(l.no for l in req.lines) + 1, parent_line_id=line.parent_line_id or line.id, raw_article=line.raw_article,
                                     raw_name=line.raw_name, qty=body.qty, unit=line.unit, part_id=line.part_id, match_kind=line.match_kind,
                                     source="order" if line.source == "stock" else "stock"))
    db.flush()
    _recalc(db, req)
    db.commit()
    return _payload(db, req, user)


@router.post("/{rid}/match")
def rematch(rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    req = _req_or_404(db, rid, user)
    _editable(user, req)
    res = match_lines(db, req)
    _recalc(db, req)
    db.commit()
    return {**_payload(db, req, user), "match_result": res}


@router.post("/{rid}/reprice")
def reprice(rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    req = _req_or_404(db, rid, user)
    _editable(user, req)
    _recalc(db, req)
    db.commit()
    return _payload(db, req, user)


class DecisionIn(BaseModel):
    comment: str = ""


@router.post("/{rid}/approve")
def approve(rid: str, body: DecisionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Виза по цене ниже порога маржи: до допуска (5 п. п.) — КД, ниже — ФД (ЗГД — как ФД). ФД получает уведомление о каждой визе КД."""
    req = _req_or_404(db, rid, user)
    if user.has(Role.FD, Role.GD):
        level = "fd"
    elif user.has(Role.CD):
        level = "cd"
    else:
        raise HTTPException(403, "Цену ниже порога утверждают КД или ФД")
    payload = _payload(db, req, Role_all())
    need = payload["summary"]["approval_needed"]
    if not need:
        raise HTTPException(409, "Виза не требуется: все цены не ниже порога маржи или уже утверждены")
    if need == "fd" and level == "cd":
        raise HTTPException(403, "Маржа ниже порога больше чем на допуск — утверждает ФД")
    lines = [{"id": l["id"], "price": l["price"], "margin_pct": l["margin_pct"], "threshold_pct": l["threshold_pct"]}
             for l in payload["lines"] if l.get("approval") and (level == "fd" or l["approval"] == "cd")]
    req.approvals = [*(req.approvals or []), {"level": level, "user_id": user.id, "name": user.display_name, "comment": body.comment,
                                               "at": datetime.now(timezone.utc).isoformat(), "lines": lines}]
    lost = round(sum(((l["threshold_pct"] or 0) - (l["margin_pct"] or 0)) / 100 * (next(x for x in payload["lines"] if x["id"] == l["id"])["sum_rub"] or 0)
                     for l in lines), 2)
    if level == "cd":   # ФД видит все отклонения, в том числе утверждённые КД
        for u in db.scalars(select(User).where(User.is_active.is_(True))).all():
            if "fd" in (u.roles or []):
                notify(db, None, u.id, "parts_margin", None,
                       f"КД утвердил цену ниже порога маржи по заявке {req.number}: строк {len(lines)}, недополучено ≈ {lost:,.0f} ₽".replace(",", " "))
    audit(db, user.id, None, "part_request", req.id, f"approve_{level}", None, {"lines": lines, "lost_margin_rub": lost, "comment": body.comment})
    db.commit()
    return _payload(db, req, user)


class CloseIn(BaseModel):
    closed: str
    reason: str = ""


@router.post("/{rid}/close")
def close(rid: str, body: CloseIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    req = _req_or_404(db, rid, user)
    _editable(user, req)
    if body.closed not in CLOSE_KINDS:
        raise HTTPException(422, "Итог заявки: проиграна, отменена клиентом или выполнена")
    if body.closed in ("lost", "cancelled") and not body.reason.strip():
        raise HTTPException(422, "Укажите причину")
    req.closed, req.close_reason = body.closed, body.reason
    audit(db, user.id, None, "part_request", req.id, "close", None, body.model_dump())
    db.commit()
    return _payload(db, req, user)


@router.post("/{rid}/reopen")
def reopen(rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    req = _req_or_404(db, rid, user)
    if not user.has(*EDIT_ROLES):
        raise HTTPException(403, "Нет прав")
    req.closed, req.close_reason = "", ""
    db.commit()
    return _payload(db, req, user)


# ------------------------------------------------------------------ КП (частичная отправка, редакции, мягкий резерв)

class KpIn(KpForm):
    line_ids: list[str]
    currency: str = "RUB"
    remove_handling_fee: bool = False
    comment: str = ""


@router.post("/{rid}/kp", status_code=201)
def create_kp(rid: str, body: KpIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Редакция КП по выбранным строкам: цены в валюте КП по курсу ЦБ, «Обработка заказа», срок действия, мягкий резерв строк «со склада»."""
    req = _req_or_404(db, rid, user)
    _editable(user, req)
    release_expired(db)
    _recalc(db, req)
    full = _payload(db, req, Role_all())
    chosen = [l for l in full["lines"] if l["id"] in set(body.line_ids)]
    if not chosen:
        raise HTTPException(422, "Отметьте строки, которые войдут в КП")
    bad = [str(l["no"]) for l in chosen if l["price"] is None or l["status"] in ("cancelled", "unavailable")]
    if bad:
        raise HTTPException(422, f"В КП нельзя включить строки без цены или отменённые: {', '.join(bad)}")
    from ..services.mirror_parts import require_chain_visa
    require_chain_visa(db, req, set(body.line_ids))      # строки через компанию группы — с визой ФД/ЗГД на цепочку (D-166)
    need = approvals_pending(req, chosen)
    if need:
        raise HTTPException(409, f"Есть цены ниже порога маржи — сначала виза {'ФД' if need == 'fd' else 'КД'}")
    fx = latest_fx(db)
    try:
        snap = build_kp_lines(chosen, body.currency, fx)
    except ValueError as e:
        raise HTTPException(422, str(e))
    summ = kp_summary(chosen, settings_service.get(db, "parts_min_margin_kp_rub"))
    rate = 1.0 if body.currency == "RUB" else fx[body.currency]
    fee = round(summ["handling_fee_rub"] / rate, 2)
    removed_by = None
    if fee and body.remove_handling_fee:
        if not user.has(Role.CD, Role.GD):
            raise HTTPException(403, "Убрать «Обработку заказа» может КД или ЗГД")
        removed_by, fee = user.id, 0.0
    prev = db.scalars(select(PartKp).where(PartKp.request_id == req.id).order_by(PartKp.revision_no.desc())).first()
    rev = (prev.revision_no if prev else 0) + 1
    today = msk_today()
    kp = PartKp(kp_people=body.people.resolved(db).model_dump(), request_id=req.id, revision_no=rev, number=f"КП-{req.number}/{rev}", currency=body.currency, fx_rate=None if body.currency == "RUB" else rate,
                lines=snap, handling_fee=fee, handling_fee_removed_by=removed_by, total=round(sum(l["sum"] for l in snap) + fee, 2),
                valid_until=today + timedelta(days=int(settings_service.get(db, "parts_kp_validity_days") or 30)),
                changes=diff_kp(prev.lines, snap) if prev else [], comment=body.comment, created_by=user.id)
    db.add(kp)
    db.flush()
    short = []
    for line in req.lines:
        if line.id not in set(body.line_ids):
            continue
        if line.status in ("new", "quoted"):
            line.status = "in_kp"
        if line.source == "stock" and line.part_id:
            got = reserve_soft(db, line, kp.id, kp.valid_until)
            if got < (line.qty or 0):
                short.append(f"{line.no} (зарезервировано {got:g} из {line.qty:g})")
    if removed_by:   # ФД видит каждое снятие «Обработки заказа»
        for u in db.scalars(select(User).where(User.is_active.is_(True))).all():
            if "fd" in (u.roles or []):
                notify(db, None, u.id, "parts_margin", None, f"В КП {kp.number} убрана «Обработка заказа» на {summ['handling_fee_rub']:,.0f} ₽".replace(",", " "))
    audit(db, user.id, None, "part_kp", kp.id, "create", None, {"number": kp.number, "lines": len(snap), "total": kp.total, "currency": kp.currency,
                                                                 "handling_fee_removed": bool(removed_by)})
    db.commit()
    out = _payload(db, req, user)
    out["reserve_short"] = short
    return out


def _kp_or_404(db: Session, kid: str, user: CurrentUser) -> tuple[PartKp, PartRequest]:
    kp = db.get(PartKp, kid)
    if kp is None:
        raise HTTPException(404, "КП не найдено")
    return kp, _req_or_404(db, kp.request_id, user)


def _part_document(db, kp, req, directory):
    from hashlib import sha256
    from zipfile import ZipFile
    client = db.get(Client, req.client_id)
    from ..services.group_seller import default_seller
    seller = default_seller(db)
    path = os.path.join(directory, safe_filename(kp.number.replace("/", "-") + ".docx", "KP.docx"))
    render_docx({"number": kp.number, "date": (kp.created_at or datetime.now(timezone.utc)).strftime("%d.%m.%Y"), "valid_until": kp.valid_until.strftime("%d.%m.%Y"),
                 "currency": kp.currency, "fx_rate": kp.fx_rate, "lines": kp.lines, "handling_fee": kp.handling_fee, "total": kp.total, "machine": req.machine, "people": kp.kp_people},
                client.name if client else "", path, seller.name if seller and seller.code != "ru" else "")
    # Сравниваем содержимое, а не дату упаковки ZIP.
    digest = sha256()
    with ZipFile(path) as archive:
        for key in sorted(archive.namelist()):
            digest.update(archive.read(key))
    return path, digest.hexdigest(), seller


@router.get("/kp/{kid}/docx")
def kp_docx(kid: str, format: Literal["docx", "pdf"] = "docx", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from urllib.parse import quote
    from pathlib import Path
    from .pricing import _to_pdf
    kp, req = _kp_or_404(db, kid, user)
    with tempfile.TemporaryDirectory() as directory:
        path, _, _ = _part_document(db, kp, req, directory)
        out = Path(_to_pdf(path, directory) if format == "pdf" else path)
        mime = "application/pdf" if format == "pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        return Response(out.read_bytes(), media_type=mime,
                        headers={"Content-Disposition": "attachment; filename*=utf-8''" + quote(out.name)})


def _mail_target(db, kid, user):
    from .pricing import _mail_provider
    kp, req = _kp_or_404(db, kid, user)
    _editable(user, req)
    if not (user.has(Role.CD, Role.GD) or (user.has(Role.MANAGER) and user.id == req.manager_id)):
        raise HTTPException(403, "Отправляет менеджер заявки, КД или ЗГД")
    if _mail_provider() == "console" or kp.sent_at or kp.valid_until < msk_today():
        raise HTTPException(409, "Проверьте подключение почты, срок действия и отметку об отправке КП")
    return kp, req


@router.get("/kp/{kid}/mail")
def kp_mail(kid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.kp_dispatch import candidates
    kp, req = _mail_target(db, kid, user)
    with tempfile.TemporaryDirectory() as directory:
        _, digest, _ = _part_document(db, kp, req, directory)
    return {"hash": digest, "contacts": [{"name": c["name"], "email": email} for c in candidates(db, req) for email in c["emails"]]}


class PartSend(BaseModel):
    email: str
    digest: str
    format: Literal["pdf", "docx", "both"]
    message: str = Field(min_length=1, max_length=5000)


@router.post("/kp/{kid}/send")
def kp_send(kid: str, body: PartSend, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    import html
    from .. import adapters
    from ..adapters.mail import MailNotAllowed, OutgoingMail
    from ..services.kp_dispatch import resolve
    from ..services.letterhead import branded
    from .pricing import _to_pdf
    db.scalar(select(PartKp).where(PartKp.id == kid).with_for_update())
    kp, req = _mail_target(db, kid, user)
    address = resolve(db, req, [body.email])[0]["email"]
    with tempfile.TemporaryDirectory() as directory:
        path, digest, seller = _part_document(db, kp, req, directory)
        if body.digest != digest:
            raise HTTPException(409, "КП изменилось. Откройте отправку заново и проверьте вложение.")
        files = [] if body.format == "pdf" else [path]
        if body.format != "docx":
            files.append(_to_pdf(path, directory))
        content = "<p>" + html.escape(body.message).replace("\n", "<br>") + "</p>"
        try:
            mid = adapters.mail().send(OutgoingMail(to=[address], subject=f"Коммерческое предложение {kp.number}",
                body_html=branded(db, content, seller.id if seller else None), attachments=files, sender=user.email or "",
                box="sales", actor=user.id, ref=f"parts_kp:{kid}"))
        except MailNotAllowed as exc:
            raise HTTPException(403, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, "Нет подтверждения отправки. Проверьте исходящую почту перед повтором.") from exc
    kp.sent_at, kp.sent_by = datetime.now(timezone.utc), user.id
    audit(db, user.id, None, "part_kp", kp.id, "sent", None, {"number": kp.number, "email": address,
          "format": body.format, "digest": digest, "message_id": mid})
    db.commit()
    return _payload(db, req, user)


@router.post("/kp/{kid}/sent")
def kp_sent(kid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    kp, req = _kp_or_404(db, kid, user)
    _editable(user, req)
    kp.sent_at, kp.sent_by = datetime.now(timezone.utc), user.id
    audit(db, user.id, None, "part_kp", kp.id, "sent", None, {"number": kp.number})
    db.commit()
    return _payload(db, req, user)


def Role_all():   # noqa: N802 — полный набор прав для внутренней проверки виз (данные не уходят пользователю)
    return {Role.CD, Role.FD, Role.GD}



# ------------------------------------------------------------------ удобное заведение заявки: файл заказа, предпросмотр подбора (D-171, D-172)

@router.post("/ai-file")
async def ai_file(file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-240: заявка клиента из любого файла (Word, PDF, скан, фото, письмо .eml, Excel) → строки с подбором по каталогу и шапка.
    Excel/CSV с понятными колонками разбирается без ИИ (как «Из файла заказа»); остальное — ИИ. Ничего не сохраняет."""
    import shutil
    from ..adapters.llm import LLMNotConfigured, LLMProviderError
    from ..services import ai_gateway as gw
    from ..services import deal_spec as ds
    from ..services import parts_ai
    from ..services.parts_requests import parse_order_file, preview_lines
    if not user.has(*EDIT_ROLES):
        raise HTTPException(403, "Заявки на запчасти заводят менеджеры, закупки, КД и ЗГД")
    name = safe_filename(file.filename, "zayavka").replace("/", "-")[:200] or "zayavka"
    ext = os.path.splitext(name)[1].lower()
    if not ds.is_spec(name):
        raise HTTPException(422, "Файл заявки: Word (.doc, .docx), PDF, Excel, CSV, письмо .eml, скан или фото")
    d = tempfile.mkdtemp()
    path = os.path.join(d, name)
    try:
        with open(path, "wb") as fh:
            shutil.copyfileobj(file.file, fh)
        if ext in (".xlsx", ".xlsm", ".csv"):
            try:
                res = parse_order_file(path, name)
                if res.get("lines"):
                    res["lines"] = preview_lines(db, res["lines"])
                    return {**res, "ai": None}
            except Exception:   # noqa: BLE001 — колонки не найдены: читает ИИ
                pass
        try:
            text, pages = ds.read_text(db, user.id, path)
            if len(text.strip()) < 20:
                raise HTTPException(422, "Текст файла не прочитан — добавьте строки вручную или вставкой")
            ai = parts_ai.extract(db, user.id, text)
        except gw.AiBlocked as e:
            raise HTTPException(409, str(e))
        except LLMNotConfigured as e:
            raise HTTPException(409, f"ИИ не подключён: {e}")
        except LLMProviderError as e:
            raise HTTPException(502, f"Модель не ответила: {str(e)[:300]}")
        except ValueError as e:
            raise HTTPException(422, str(e))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    lines = preview_lines(db, ai["lines"])
    audit(db, user.id, None, "parts_ai", "file", "recognize", after={"file": name, "pages": pages, "lines": len(lines)})
    db.commit()
    return {"lines": lines, "columns": {}, "header_row": None, "skipped": [],
            "ai": {**ai["head"], "model": ai["model"], "recognized_pages": pages, "unverified": sum(1 for x in lines if not x.get("ai_verified", True))}}



@router.post("/parse-file")
def parse_file(file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Файл заказа клиента (Excel, CSV) → строки заявки с подбором по каталогу. Ничего не сохраняет."""
    from ..services.parts_requests import parse_order_file, preview_lines
    if not user.has(*EDIT_ROLES):
        raise HTTPException(403, "Заявки на запчасти заводят менеджеры, закупки, КД и ЗГД")
    fd, path = tempfile.mkstemp(suffix=os.path.splitext(file.filename or "")[1])
    with os.fdopen(fd, "wb") as f:
        f.write(file.file.read())
    try:
        res = parse_order_file(path, file.filename or "")
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception:   # noqa: BLE001 — повреждённый файл
        raise HTTPException(422, "Файл не читается — сохраните его как .xlsx или CSV и загрузите снова")
    finally:
        os.unlink(path)
    res["lines"] = preview_lines(db, res["lines"])
    return res


class PreviewIn(BaseModel):
    lines: list[LineIn] = Field(default_factory=list)
    lines_text: str = ""


@router.post("/preview-lines")
def preview(body: PreviewIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Подбор строк по каталогу до создания заявки: найдена ли карточка, остаток, кандидаты."""
    from ..services.parts_requests import preview_lines
    if not user.has(*EDIT_ROLES):
        raise HTTPException(403, "Заявки на запчасти заводят менеджеры, закупки, КД и ЗГД")
    return {"lines": preview_lines(db, [l.model_dump() for l in body.lines] + parse_lines_text(body.lines_text))}


@router.delete("/{rid}")
def delete_request(rid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Удалить ошибочно заведённую заявку (D-173): менеджер своей заявки, КД, ЗГД — пока по ней нет КП, заказа клиента,
    заказа поставщику, отгрузки и гарантии. Запросы поставщикам только по этой заявке закрываются; снимок — в журнале."""
    from ..models import PartShipment, PoLine, SupplierRfq, SupplierRfqLine, WarrantyClaim
    req = _req_or_404(db, rid, user)
    if not (user.has(Role.CD, Role.GD) or (user.has(*EDIT_ROLES) and req.manager_id == user.id)):
        raise HTTPException(403, "Удалить заявку может её менеджер, КД или ЗГД")
    why = []
    if db.scalar(select(PartKp.id).where(PartKp.request_id == req.id).limit(1)):
        why.append("по ней сформировано КП")
    bad = [str(l.no) for l in req.lines if l.status not in DELETABLE_LINE]
    if bad:
        why.append(f"строки {', '.join(bad)} уже заказаны клиентом или поставщику")
    ids = [l.id for l in req.lines]
    if ids and db.scalar(select(PoLine.id).where(PoLine.request_line_id.in_(ids)).limit(1)):
        why.append("есть заказ поставщику")
    if db.scalar(select(PartShipment.id).where(PartShipment.request_id == req.id).limit(1)):
        why.append("есть отгрузка")
    if db.scalar(select(WarrantyClaim.id).where(WarrantyClaim.request_id == req.id).limit(1)):
        why.append("есть гарантийная претензия")
    if why:
        raise HTTPException(409, "Заявку удалить нельзя: " + "; ".join(why) + ". Закройте её («закрыть заявку…» → отменена клиентом)")
    rfq_ids = set(db.scalars(select(SupplierRfqLine.rfq_id).where(SupplierRfqLine.request_line_id.in_(ids))).all()) if ids else set()
    snap = {**serialize(req), "lines": [serialize(l) for l in req.lines]}
    for l in req.lines:
        for rl in db.scalars(select(SupplierRfqLine).where(SupplierRfqLine.request_line_id == l.id)).all():
            rl.request_line_id = None
    for rq in (db.get(SupplierRfq, x) for x in rfq_ids):
        if rq is not None and not any(x.request_line_id for x in rq.lines):
            rq.status = "closed"
    audit(db, user.id, None, "part_request", req.id, "delete", before=snap, after=None)
    number = req.number
    db.delete(req)
    db.commit()
    return {"ok": True, "deleted": number}
