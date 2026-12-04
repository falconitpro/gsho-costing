"""D-271: сервисные работы — только по договору из реестра договоров юридического блока (решение владельца 27.11).

- У договора — сервисные условия (`contracts.service_terms`): ставки нормо-часа (одна или несколько) и категории срока реакции:
  {"rates": [{code, title, rate, currency, vat_pct, note}], "sla": [{code, title, reaction_hours, arrival_hours, restore_hours, calendar}]}.
- Обращение может ссылаться на договор и категорию срока реакции из него; наряд за счёт клиента — только по договору
  (исключения: гарантия и «за счёт компании»). Выбор — из действующих договоров этого клиента.
- Смета берёт ставку нормо-часа, валюту и НДС из договора наряда (вместо последней ставки любого клиента).
- Сроки реакции и выезда считаются от времени обращения по категории договора (иначе — по справочнику сроков реакции);
  при просрочке — уведомление руководителю сервиса (и инженеру наряда), один раз на каждый срок.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.clock import MSK, today as msk_today
from ..models import Contract, ServiceRequest, ServiceSlaLevel, WorkOrder

CALENDARS = {"24x7": "круглосуточно", "business": "рабочие часы (пн–пт, 9:00–18:00 МСК)"}
NO_CONTRACT_BILLING = {"warranty", "goodwill"}   # без договора: гарантия и «за счёт компании»


class ServiceContractError(ValueError):
    pass


def _num(v) -> Optional[float]:
    if v in (None, ""):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ServiceContractError(f"Не число: {v}")
    if x < 0:
        raise ServiceContractError("Значение не может быть отрицательным")
    return x


def clean_terms(raw: dict, currency: str = "RUB") -> dict:
    """Проверка и нормализация сервисных условий договора."""
    rates, sla, seen = [], [], set()
    for i, r in enumerate((raw or {}).get("rates") or [], start=1):
        title = str(r.get("title") or "").strip()
        rate = _num(r.get("rate"))
        if not title and rate is None:
            continue
        if rate is None:
            raise ServiceContractError(f"Ставка «{title or i}»: укажите стоимость нормо-часа")
        code = str(r.get("code") or "").strip()[:32] or f"r{i}"
        if code in seen:
            raise ServiceContractError(f"Код ставки «{code}» повторяется")
        seen.add(code)
        rates.append({"code": code, "title": (title or "Нормо-час")[:255], "rate": rate,
                      "currency": (str(r.get("currency") or currency or "RUB").upper())[:3],
                      "vat_pct": _num(r.get("vat_pct")) if r.get("vat_pct") not in (None, "") else None,
                      "note": str(r.get("note") or "").strip()[:500]})
    seen = set()
    for i, s in enumerate((raw or {}).get("sla") or [], start=1):
        title = str(s.get("title") or "").strip()
        hrs = {k: _num(s.get(k)) for k in ("reaction_hours", "arrival_hours", "restore_hours")}
        if not title and all(v is None for v in hrs.values()):
            continue
        code = str(s.get("code") or "").strip()[:32] or f"s{i}"
        if code in seen:
            raise ServiceContractError(f"Код категории «{code}» повторяется")
        seen.add(code)
        cal = s.get("calendar") if s.get("calendar") in CALENDARS else "24x7"
        sla.append({"code": code, "title": (title or code)[:255], **hrs, "calendar": cal})
    return {"rates": rates, "sla": sla}


def is_eligible(c: Contract, client_id: str, on: Optional[date] = None) -> tuple[bool, str]:
    on = on or msk_today()
    if c.cp_kind != "client" or c.cp_id != client_id:
        return False, "договор другого контрагента"
    if c.doc_type != "contract":
        return False, "это не договор (доп. соглашение или спецификация)"
    if c.status != "active":
        return False, "договор не действует"
    if c.unconfirmed:
        return False, "реквизиты договора не подтверждены"
    if c.effective_from and c.effective_from > on:
        return False, f"договор вступает в силу {c.effective_from:%d.%m.%Y}"
    if c.valid_to and c.valid_to < on and not c.auto_renew:
        return False, f"срок договора истёк {c.valid_to:%d.%m.%Y}"
    return True, ""


def eligible(db: Session, client_id: str) -> list[Contract]:
    rows = db.scalars(select(Contract).where(Contract.cp_kind == "client", Contract.cp_id == client_id, Contract.status == "active",
                                             Contract.doc_type == "contract")).all()
    out = [c for c in rows if is_eligible(c, client_id)[0]]
    return sorted(out, key=lambda c: (not (c.service_terms or {}).get("rates"), c.kind != "client_service", c.number))


def brief(c: Optional[Contract]) -> Optional[dict]:
    if c is None:
        return None
    t = c.service_terms or {}
    return {"id": c.id, "number": c.number, "cp_number": c.cp_number, "title": c.title, "kind": c.kind, "signed_on": c.signed_on.isoformat() if c.signed_on else None,
            "valid_to": c.valid_to.isoformat() if c.valid_to else None, "currency": c.currency, "vat_rate": c.vat_rate,
            "rates": t.get("rates") or [], "sla": t.get("sla") or [], "url": f"/legal?tab=contracts&contract={c.id}"}


def check_contract(db: Session, contract_id: Optional[str], client_id: str) -> Optional[Contract]:
    if not contract_id:
        return None
    c = db.get(Contract, contract_id)
    if c is None:
        raise ServiceContractError("Нет такого договора")
    ok, why = is_eligible(c, client_id)
    if not ok:
        raise ServiceContractError(f"Договор {c.number or c.cp_number}: {why}")
    return c


def pick_rate(c: Optional[Contract], rate_code: str) -> Optional[dict]:
    rates = ((c.service_terms or {}).get("rates") or []) if c else []
    if rate_code:
        r = next((x for x in rates if x["code"] == rate_code), None)
        if r is None:
            raise ServiceContractError("В договоре нет такой ставки нормо-часа")
        return r
    return rates[0] if len(rates) == 1 else None


def order_rate(db: Session, wo: WorkOrder) -> Optional[dict]:
    """Ставка нормо-часа наряда из его договора: {rate, currency, vat_pct}; None — договора или ставки нет."""
    c = db.get(Contract, wo.contract_id) if wo.contract_id else None
    try:
        r = pick_rate(c, wo.rate_code or "")
    except ServiceContractError:
        return None
    if r is None:
        return None
    vat = r.get("vat_pct")
    if vat is None and c is not None:
        vat = 0.0 if c.vat_mode == "none" else c.vat_rate
    return {"rate": r["rate"], "currency": r.get("currency") or (c.currency if c else "RUB"), "vat_pct": vat, "title": r["title"], "code": r["code"]}


# ─────────────── сроки реакции ───────────────

def sla_of(db: Session, r: ServiceRequest) -> Optional[dict]:
    """Категория срока реакции обращения: из договора (contract_sla_code), иначе из справочника (sla_code)."""
    if r.contract_id and r.contract_sla_code:
        c = db.get(Contract, r.contract_id)
        s = next((x for x in ((c.service_terms or {}).get("sla") or []) if x["code"] == r.contract_sla_code), None) if c else None
        if s:
            return {**s, "source": "contract"}
    if r.sla_code:
        lv = db.scalar(select(ServiceSlaLevel).where(ServiceSlaLevel.code == r.sla_code))
        if lv:
            return {"code": lv.code, "title": lv.name, "reaction_hours": lv.reaction_hours, "arrival_hours": lv.arrival_hours,
                    "restore_hours": lv.restore_hours, "calendar": lv.calendar or "24x7", "source": "reference"}
    return None


def add_hours(start: datetime, hours: float, calendar: str) -> datetime:
    """Срок: круглосуточно — просто часы; рабочие часы — только пн–пт 9:00–18:00 МСК."""
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    if calendar != "business":
        return start + timedelta(hours=hours)
    t, left = start.astimezone(MSK), timedelta(hours=hours)
    while True:
        day_start, day_end = t.replace(hour=9, minute=0, second=0, microsecond=0), t.replace(hour=18, minute=0, second=0, microsecond=0)
        if t.weekday() >= 5 or t >= day_end:
            t = (t + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
            continue
        if t < day_start:
            t = day_start
        room = day_end - t
        if left <= room:
            return t + left
        left -= room
        t = (t + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)


def deadlines(db: Session, r: ServiceRequest, now: Optional[datetime] = None) -> dict:
    """Сроки обращения и их состояние: реакция — до принятия (создания наряда), выезд — до начала работ по наряду."""
    s = sla_of(db, r)
    if s is None or r.received_at is None:
        return {"sla": s, "reaction_due": None, "arrival_due": None, "reaction_overdue": False, "arrival_overdue": False}
    now = now or datetime.now(timezone.utc)
    rd = add_hours(r.received_at, s["reaction_hours"], s["calendar"]) if s.get("reaction_hours") is not None else None
    ad = add_hours(r.received_at, s["arrival_hours"], s["calendar"]) if s.get("arrival_hours") is not None else None
    started = db.scalar(select(WorkOrder.id).where(WorkOrder.request_id == r.id, WorkOrder.status.in_(("in_progress", "on_hold", "ready_to_close", "closed"))).limit(1))
    return {"sla": s, "reaction_due": rd.isoformat() if rd else None, "arrival_due": ad.isoformat() if ad else None,
            "reaction_overdue": bool(rd and r.status == "new" and now > rd),
            "arrival_overdue": bool(ad and r.status in ("new", "accepted") and not started and now > ad)}


def check_overdue(db: Session, now: Optional[datetime] = None) -> int:
    """Задание по расписанию: просроченные реакция и выезд — уведомление руководителю сервиса (и инженеру наряда), по разу на срок."""
    from ..core.roles import Role
    from ..models import User
    from .deal_service import notify
    heads = [u.id for u in db.scalars(select(User).where(User.is_active.is_(True))).all() if Role.SERVICE_HEAD in (u.roles or [])]
    n = 0
    for r in db.scalars(select(ServiceRequest).where(ServiceRequest.status.in_(("new", "accepted")))).all():
        d = deadlines(db, r, now)
        done = set(r.sla_notified or [])
        for key, flag, text in (("reaction", d["reaction_overdue"], "просрочен срок реакции"), ("arrival", d["arrival_overdue"], "просрочен срок выезда")):
            if not flag or key in done:
                continue
            to = list(heads)
            if key == "arrival":
                to += [o.engineer_id for o in db.scalars(select(WorkOrder).where(WorkOrder.request_id == r.id)).all() if o.engineer_id]
            for uid in dict.fromkeys(to):
                notify(db, None, uid, "service", None, f"Обращение {r.number}: {text}" + (" — машина стоит" if r.machine_down else ""),
                       link="/service?tab=requests")
            done.add(key)
            n += 1
        if done != set(r.sla_notified or []):
            r.sla_notified = sorted(done)
    return n
