"""D-257: паспорт машины парка — две гарантии, «светофор» и единая лента истории от поставки.

Гарантия (решение владельца 04.12.2026): по умолчанию 12 месяцев от даты поставки или от ввода в эксплуатацию (у машины
выбирается основание), может быть ограничена моточасами — что наступит раньше. Гарантия завода по умолчанию такая же,
как гарантия клиенту (fw_same), но может отличаться. Конечная дата, введённая вручную (warranty_until / fw_until), главнее
расчёта — так переносятся старые машины, у которых срок известен из договора.

Лента — только чтение и только из того, что уже есть в системе: поставка и ввод, приёмка, моточасы, обращения и наряды,
гарантийные претензии к заводу, документы, заявки на запчасти, смена владельца, плюс события, внесённые вручную
(machine_events: переписка с клиентом и заводом, ТО, ремонт, заметки — в том числе задним числом).
"""
from __future__ import annotations

import calendar
from datetime import date
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ClientMachine

BASIS = {"delivery": "с даты поставки", "commissioning": "с ввода в эксплуатацию"}
EVENT_KINDS = {
    "delivery": "Поставка", "commissioning": "Ввод в эксплуатацию", "maintenance": "ТО", "repair": "Ремонт",
    "warranty": "Гарантийный случай", "letter": "Переписка", "call": "Звонок / встреча", "inspection": "Осмотр / диагностика",
    "part": "Замена узла / запчасти", "move": "Перемещение", "document": "Документ", "note": "Заметка",
}
PARTIES = {"client": "с клиентом", "factory": "с заводом", "internal": "внутри компании"}
OP_STATUSES = {"working": "Работает", "idle": "Простой", "repair": "В ремонте", "reserve": "Резерв", "decommissioned": "Списана / выбыла", "unknown": "Не указан"}
DATA_SOURCES = {"contract": "Договор / спецификация", "shipping": "Накладная / отгрузка", "act": "Акт приёмки / ввода", "deal": "Сделка в CRM",
                "client": "Со слов клиента", "manual": "Внесено вручную", "import": "Импорт из Excel"}
SOON_DAYS = 30


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _one(start: Optional[date], basis: str, months: Optional[int], hours_limit: Optional[float], until_manual: Optional[date],
         hours_now: Optional[float], today: date) -> dict:
    until = until_manual or (add_months(start, months) if start and months else None)
    out = {"basis": basis, "basis_title": BASIS.get(basis, basis), "start": start, "months": months, "hours_limit": hours_limit,
           "until": until, "manual": bool(until_manual), "days_left": None, "hours_left": None, "state": "unknown", "reason": ""}
    if until is None and hours_limit is None:
        out["reason"] = "нет даты " + ("поставки" if basis == "delivery" else "ввода в эксплуатацию") if months else "срок не задан"
        return out
    expired, soon = False, False
    if until:
        out["days_left"] = (until - today).days
        expired = expired or until < today
        soon = soon or (0 <= out["days_left"] <= SOON_DAYS)
    if hours_limit is not None and hours_now is not None:
        out["hours_left"] = round(hours_limit - hours_now)
        expired = expired or hours_now >= hours_limit
        soon = soon or (hours_limit - hours_now) <= max(50.0, hours_limit * 0.1)
    if until is None and hours_now is None:
        out["state"], out["reason"] = "unknown", "нет даты и показаний моточасов"
        return out
    out["state"] = "expired" if expired else "soon" if soon else "active"
    return out


def completeness(m: ClientMachine, has_hours: bool, has_history: bool) -> dict:
    """Полнота карточки (предложение «Парк техники» v1, п. 8.2): базовый → рабочий → полный уровень и чего не хватает до следующего."""
    base = [("модель", bool(m.equipment_model_id or m.other_model_id or (m.model or "").strip())), ("заводской №", bool((m.serial or "").strip())), ("клиент", bool(m.client_id)),
            ("площадка", bool(m.site_id or (m.site or "").strip())), ("дата поставки", bool(m.delivered_on)), ("ответственный", bool(m.responsible_id))]
    work = [("гарантия сверена с договором", bool(m.warranty_confirmed)), ("статус эксплуатации", (m.op_status or "unknown") != "unknown"),
            ("моточасы", has_hours)]
    full = [("история / документы", has_history), ("завод-изготовитель", bool(m.factory_id or m.equipment_model_id))]
    miss_b, miss_w, miss_f = [t for t, ok in base if not ok], [t for t, ok in work if not ok], [t for t, ok in full if not ok]
    level = "full" if not (miss_b or miss_w or miss_f) else "working" if not (miss_b or miss_w) else "base" if not miss_b else "incomplete"
    titles = {"incomplete": "неполная", "base": "базовая", "working": "рабочая", "full": "полная"}
    missing = miss_b or miss_w or miss_f
    return {"level": level, "title": titles[level], "missing": missing}


def warranties(m: ClientMachine, hours_now: Optional[float], today: date) -> dict:
    def start(basis: str) -> Optional[date]:
        return m.commissioned_on if basis == "commissioning" else m.delivered_on
    client = _one(start(m.warranty_basis or "delivery"), m.warranty_basis or "delivery", m.warranty_months, m.warranty_hours, m.warranty_until, hours_now, today)
    client["confirmed"], client["doc"] = bool(m.warranty_confirmed), m.warranty_doc or ""
    if m.fw_same:
        factory = {**client, "same": True}
    else:
        b = m.fw_basis or "delivery"
        factory = {**_one(start(b), b, m.fw_months, m.fw_hours, m.fw_until, hours_now, today), "same": False,
                   "confirmed": bool(m.warranty_confirmed), "doc": m.warranty_doc or ""}
    return {"client": client, "factory": factory}


def light(w: dict, forecast: dict, open_cases: int, today: date) -> dict:
    """«Светофор» машины: red — нужно действовать, yellow — скоро, green — порядок; reasons — коротко почему."""
    reasons_r, reasons_y = [], []
    nx = forecast.get("next") if forecast else None
    if nx and nx.get("due_on"):
        days = (nx["due_on"] - today).days
        if days < 0:
            reasons_r.append(f"ТО просрочено на {-days} дн.")
        elif days <= 14:
            reasons_y.append(f"ТО через {days} дн.")
    if open_cases:
        reasons_r.append(f"открытых случаев: {open_cases}")
    c = w["client"]
    if c["state"] == "soon":
        reasons_y.append("гарантия заканчивается" + (f" через {c['days_left']} дн." if c["days_left"] is not None and c["days_left"] >= 0 else ""))
    if c["state"] == "unknown" and c.get("months"):
        reasons_y.append("не указана дата начала гарантии")
    last = forecast.get("last_reading") if forecast else None
    if c["state"] in ("active", "soon") and (last is None or (today - last["on"]).days > 45):
        reasons_y.append("нет свежих моточасов")
    tone = "red" if reasons_r else "yellow" if reasons_y else "green"
    return {"tone": tone, "reasons": reasons_r + reasons_y}


def open_cases(db: Session, machine_id: str) -> int:
    from ..models import ServiceRequest, WarrantyClaim, WorkOrder
    n = 0
    from .work_orders import FINAL
    n += sum(1 for _ in db.scalars(select(WorkOrder.id).where(WorkOrder.machine_id == machine_id, WorkOrder.status.notin_(FINAL))).all())
    n += sum(1 for _ in db.scalars(select(WarrantyClaim.id).where(WarrantyClaim.machine_id == machine_id, WarrantyClaim.closed_at.is_(None))).all())
    n += sum(1 for _ in db.scalars(select(ServiceRequest.id).where(ServiceRequest.machine_id == machine_id, ServiceRequest.status == "new")).all())
    from ..models import WarrantyCase   # D-258: открытые гарантийные случаи
    n += sum(1 for _ in db.scalars(select(WarrantyCase.id).where(WarrantyCase.machine_id == machine_id, WarrantyCase.closed_at.is_(None))).all())
    return n


def _d(x) -> Optional[date]:
    if x is None:
        return None
    return x.date() if hasattr(x, "date") and callable(x.date) else x


def timeline(db: Session, m: ClientMachine) -> list[dict]:
    """Вся история машины по дате, новые сверху. Источник у каждой записи — чтобы открыть её там, где с ней работают."""
    from ..models import (Deal, MachineDocument, MachineEvent, MachineHours, MachineParty, PartRequest, ServiceRequest, User,
                          WarrantyClaim, WorkOrder)
    from .parts_warranty import CLAIM_STATUS as CLAIM_STATUSES
    from .work_orders import REQUEST_STATUSES, STATUSES as ORDER_STATUSES
    out: list[dict] = []
    names: dict[str, str] = {}

    def who(uid: Optional[str]) -> str:
        if not uid:
            return ""
        if uid not in names:
            u = db.get(User, uid)
            names[uid] = u.display_name if u else ""
        return names[uid]

    def add(on, kind: str, title: str, text: str = "", source: str = "", url: str = "", author: str = "", **extra):
        on = _d(on)
        if on:
            out.append({"on": on, "kind": kind, "kind_title": EVENT_KINDS.get(kind, extra.pop("kind_title", kind)), "title": title, "text": text,
                        "source": source, "url": url, "author": author, **extra})

    deal = db.get(Deal, m.deal_id) if m.deal_id else None
    if m.delivered_on:
        add(m.delivered_on, "delivery", "Поставка клиенту" + (f" по сделке {deal.number}" if deal else ""), source="machine",
            url=f"/deals/{deal.id}" if deal else "")
    if m.commissioned_on:
        add(m.commissioned_on, "commissioning", "Ввод в эксплуатацию", source="machine")
    if m.warranty_confirmed and m.warranty_confirmed_at:
        add(m.warranty_confirmed_at, "warranty_ok", "Условия гарантии сверены с договором", m.warranty_doc or "", source="machine",
            author=who(m.warranty_confirmed_by), kind_title="Гарантия подтверждена")
    for h in db.scalars(select(MachineHours).where(MachineHours.machine_id == m.id)).all():
        add(h.on, "hours", f"Моточасы: {h.hours:g}", h.comment or "", source="hours", author=who(h.entered_by), kind_title="Моточасы")
    for e in db.scalars(select(MachineEvent).where(MachineEvent.machine_id == m.id)).all():
        add(e.on, e.kind, e.title or EVENT_KINDS.get(e.kind, ""), e.text, source="event", author=who(e.author_id), id=e.id,
            party=e.party, party_title=PARTIES.get(e.party, ""), hours=e.hours, case_id=e.case_id, direction=e.direction, sender=e.sender,
            to_addr=e.to_addr, cc_addr=e.cc_addr, subject=e.subject,
            files=[{"i": i, "name": f.get("name", ""), "size": f.get("size", 0)} for i, f in enumerate(e.files or [])],
            voided=bool(e.voided_at), void_reason=e.void_reason, voided_by=who(e.voided_by), created_at=e.created_at, author_id=e.author_id)
    for r in db.scalars(select(ServiceRequest).where(ServiceRequest.machine_id == m.id)).all():
        add(r.received_at, "request", f"Обращение {r.number}", r.description, source="service", url="/service?tab=requests", kind_title="Обращение",
            status=REQUEST_STATUSES.get(r.status, r.status))
    for w in db.scalars(select(WorkOrder).where(WorkOrder.machine_id == m.id)).all():
        add(w.planned_start or w.created_at, "order", f"Заказ-наряд {w.number}", (w.diagnosis or w.description or "")[:500], source="service",
            url="/service", kind_title="Заказ-наряд", status=ORDER_STATUSES.get(w.status, w.status), closed_on=_d(w.closed_at))
    for c in db.scalars(select(WarrantyClaim).where(WarrantyClaim.machine_id == m.id)).all():
        add(c.failure_on or c.created_at, "claim", f"Гарантийная претензия заводу {c.number}", c.description[:500], source="warranty",
            url="/supply?tab=claims", kind_title="Претензия заводу", status=CLAIM_STATUSES.get(c.status, c.status), answer=c.answer[:500] if c.answer else "")
    for d in db.scalars(select(MachineDocument).where(MachineDocument.machine_id == m.id, MachineDocument.active.is_(True))).all():
        add(d.uploaded_at, "document", d.title or d.file_name, d.comment, source="document", author=who(d.uploaded_by),
            url=f"/api/parts/fleet/machines/{m.id}/own-documents/{d.id}")
    for p in db.scalars(select(PartRequest).where(PartRequest.machine_id == m.id)).all():
        add(p.created_at, "part_request", f"Заявка на запчасти {p.number}", source="parts", url="/supply", kind_title="Заявка на запчасти")
    from ..models import Client
    for p in db.scalars(select(MachineParty).where(MachineParty.machine_id == m.id)).all():
        cl = db.get(Client, p.client_id)
        from . import fleet_parties as fp
        if p.valid_from:
            add(p.valid_from, "party", f"{fp.ROLES.get(p.role, p.role)}: {cl.name if cl else ''}", source="party", kind_title="Владелец / эксплуатант")
    out.sort(key=lambda x: (x["on"], str(x.get("created_at") or "")), reverse=True)
    return out
