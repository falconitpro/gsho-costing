"""Реестр договоров (юридический блок, этап 1): справочники, нумерация, график платежей по событиям,
неустойки по умолчанию, проверки полноты, импорт договоров из сделок и юридических пакетов."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..calc.calendar import WorkCalendar
from ..calc.types import DEFAULT_CLIENT_PAYMENTS, DEFAULT_FACTORY_PAYMENTS, EVENT_TITLES
from ..models import Client, Contract, Deal, ExecutionStage, Factory, LegalEntity, LegalPackage, User
from ..core.clock import today as msk_today
from ..core.workflow import POST_WIN_STATUSES

# ------------------------------------------------------------------ справочники
KINDS: dict[str, dict[str, str]] = {
    "client_supply":  {"title": "С клиентом: поставка ГШО", "direction": "income", "cp_kind": "client"},
    "client_parts":   {"title": "С клиентом: запасные части", "direction": "income", "cp_kind": "client"},
    "client_service": {"title": "С клиентом: сервис", "direction": "income", "cp_kind": "client"},
    "supplier":       {"title": "С поставщиком / заводом", "direction": "expense", "cp_kind": "factory"},
    "logistics":      {"title": "Перевозка / экспедирование", "direction": "expense", "cp_kind": "other"},
    "customs":        {"title": "Таможенный брокер", "direction": "expense", "cp_kind": "other"},
    "works":          {"title": "Подряд: монтаж, ПНР, доукомплектование", "direction": "expense", "cp_kind": "other"},
    "certification":  {"title": "Сертификация", "direction": "expense", "cp_kind": "other"},
    "agency":         {"title": "Агентский", "direction": "expense", "cp_kind": "other"},
    "lease":          {"title": "Аренда", "direction": "expense", "cp_kind": "other"},
    "services":       {"title": "Прочие услуги", "direction": "expense", "cp_kind": "other"},
    "nda":            {"title": "NDA / соглашение без оплаты", "direction": "none", "cp_kind": "other"},
    "other":          {"title": "Прочий", "direction": "none", "cp_kind": "other"},
}
DIRECTIONS = {"income": "доходный (платят нам)", "expense": "расходный (платим мы)", "none": "без денежного потока"}
DOC_TYPES = {"contract": "Договор", "amendment": "Дополнительное соглашение", "specification": "Спецификация"}
STATUSES = {"draft": "проект", "legal_review": "юридическая проверка", "approval": "согласование", "approved": "утверждён", "signing": "на подписании",
            "active": "действует", "closed": "исполнен", "terminated": "расторгнут", "cancelled": "аннулирован"}
LOCKED = {"active", "closed", "terminated"}          # подписанные: условия меняются только доп. соглашением
FILE_KINDS = {"draft": "Проект (версия)", "disagreements": "Протокол разногласий", "conclusion": "Заключение юриста", "for_signing": "Редакция на подпись",
              "signed_scan": "Подписанный скан", "edo": "Файл ЭДО с ЭП / квитанции", "correspondence": "Переписка", "reconciliation": "Акт сверки", "other": "Прочее"}
# события-основания: расчётные события сделки + события договора
EVENTS: dict[str, str] = {**{k.value: v for k, v in EVENT_TITLES.items()},
                          "invoice": "выставление счёта", "act_signed": "подписание УПД / акта", "batch_delivery": "поставка партии",
                          "fixed_date": "фиксированная дата", "monthly": "ежемесячно, N-го числа"}
EVENTS["contract"] = "подписание договора"
EVENTS["factory_contract"] = "подписание договора с заводом"
STAGE_BY_EVENT = {"client_prepayment": "client_advance", "lc_opened": "lc_opened", "factory_prepayment": "factory_advance", "readiness": "readiness",
                  "shipment": "shipment", "border": "border", "declaration": "declaration", "delivery": "delivery", "commissioning": "commissioning",
                  "batch_delivery": "delivery", "act_signed": "delivery"}
PERFORMANCE_CODES = {"delivery": "поставка", "readiness": "готовность на заводе", "shipment": "отгрузка", "works": "выполнение работ", "commissioning": "ПНР", "defects": "устранение недостатков", "other": "прочее"}
PENALTY_PAYERS = {"cp": "контрагент нам", "us": "мы контрагенту"}
PENALTY_REASONS = {"late_payment": "просрочка оплаты", "late_delivery": "просрочка поставки / готовности", "late_works": "просрочка работ (ПНР, монтаж)",
                   "late_defects": "просрочка устранения недостатков", "other": "прочее нарушение (штраф)"}
RATE_KINDS = {"pct_day": "% в день", "pct_week": "% в неделю", "fixed_day": "сумма в день", "one_time": "разовый штраф", "key_rate": "ключевая ставка ЦБ / N"}
PENALTY_BASES = {"overdue_amount": "просроченная сумма", "undelivered_value": "стоимость не исполненного в срок", "contract_price": "цена договора"}
CAP_KINDS = {"none": "без предела", "pct_base": "% базы", "pct_contract": "% цены договора", "amount": "сумма"}
NUM_PREFIX = {"income": "К", "expense": "П", "none": "С"}

DEFAULT_PENALTY_SETTINGS = {
    "late_delivery": {"rate_kind": "pct_day", "rate": 0.1, "base": "undelivered_value", "grace_days": 0, "cap_kind": "pct_base", "cap_value": 5},
    "late_payment": {"rate_kind": "pct_day", "rate": 0.1, "base": "overdue_amount", "grace_days": 0, "cap_kind": "none", "cap_value": None},
    "liability_cap_pct": 10,
}


def catalog() -> dict:
    return {"kinds": KINDS, "directions": DIRECTIONS, "doc_types": DOC_TYPES, "statuses": STATUSES, "file_kinds": FILE_KINDS, "events": EVENTS,
            "performance_codes": PERFORMANCE_CODES, "penalty_payers": PENALTY_PAYERS, "penalty_reasons": PENALTY_REASONS, "rate_kinds": RATE_KINDS,
            "penalty_bases": PENALTY_BASES, "cap_kinds": CAP_KINDS}


def penalty_defaults(db: Session) -> dict:
    from . import settings_service
    cur = settings_service.get(db, "contract_penalty_defaults") or {}
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT_PENALTY_SETTINGS.items()}
    for k, v in cur.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        elif v is not None:
            out[k] = v
    return out


def default_penalties(db: Session, direction: str) -> tuple[list[dict], Optional[float]]:
    """Типовые неустойки (правила юридического блока; меняет ЗГД в Настройках): за просрочку поставки платит поставщик, за просрочку оплаты — покупатель."""
    if direction not in ("income", "expense"):
        return [], None
    d = penalty_defaults(db)
    supplier_side = "us" if direction == "income" else "cp"
    buyer_side = "cp" if direction == "income" else "us"
    rows = [{"payer": supplier_side, "reason": "late_delivery", "term": "delivery", **d["late_delivery"], "note": "типовое условие"},
            {"payer": buyer_side, "reason": "late_payment", "term": "", **d["late_payment"], "note": "типовое условие"}]
    return rows, d.get("liability_cap_pct")


def default_entity(db: Session) -> Optional[LegalEntity]:
    """D-244: компания по умолчанию для новых договоров — ООО «Берг-Хаус» (решение владельца 03.12.2026);
    не найдена по названию — компания-продавец клиентам, затем российская компания группы, затем первая."""
    from sqlalchemy import select as _sel
    from .group_seller import default_seller
    ds = default_seller(db)
    if ds is not None and ds.is_default_seller:   # задан ЗГД явно
        return ds
    ents = db.scalars(_sel(LegalEntity).order_by(LegalEntity.name)).all()
    named = [e for e in ents if re.search(r"берг[\s\-]*ха[уy]с|berg[\s\-]*haus", e.name or "", re.I)]
    if named:   # несколько — сначала продавец клиентам, затем самое короткое название
        return sorted(named, key=lambda e: (not getattr(e, "sells_to_clients", False), len(e.name or "")))[0]
    return (next((e for e in ents if getattr(e, "sells_to_clients", False)), None)       # продавец клиентам (в РФ — Берг-Хаус)
            or next((e for e in ents if (e.country or "").upper() == "RU"), ents[0] if ents else None))


def next_number(db: Session, entity: Optional[LegalEntity], direction: str, on: date) -> tuple[str, int]:
    """Внутренний номер: <К|П|С>-<код компании>-<год>-<порядковый в пределах компании и года>."""
    code = (entity.code if entity else "XX").upper()
    start, end = datetime(on.year, 1, 1, tzinfo=timezone.utc), datetime(on.year + 1, 1, 1, tzinfo=timezone.utc)
    q = select(func.max(Contract.seq)).where(Contract.created_at >= start, Contract.created_at < end)
    q = q.where(Contract.own_entity_id == entity.id) if entity else q.where(Contract.own_entity_id.is_(None))
    seq = (db.scalar(q) or 0) + 1
    return f"{NUM_PREFIX.get(direction, 'С')}-{code}-{on.year}-{seq:03d}", seq


def work_calendar(db: Session) -> WorkCalendar:
    from . import settings_service
    hol = []
    for x in settings_service.get(db, "rf_holidays") or []:
        try:
            hol.append(date.fromisoformat(str(x)[:10]))
        except ValueError:
            pass
    return WorkCalendar(holidays=hol)


def _plus(cal: WorkCalendar, on: date, days: int, kind: str) -> date:
    if kind == "working":
        return cal.add_working_days(on, days)
    return on + timedelta(days=days)


# ------------------------------------------------------------------ даты событий и график
def event_dates(db: Session, c: Contract) -> dict[str, dict]:
    """Дата каждого события: факт (юридически значимо) или план — из договора и этапов исполнения сделки."""
    out: dict[str, dict] = {}
    if c.signed_on:
        out["contract"] = out["factory_contract"] = {"on": c.signed_on, "fact": True, "source": "дата подписания договора"}
    if c.deal_id:
        stages = db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == c.deal_id)).all()
        by_code: dict[str, list[ExecutionStage]] = {}
        for s in stages:
            by_code.setdefault(s.code, []).append(s)
        sign_code = "factory_contract" if c.direction == "expense" else "contract_signed"
        if "contract" not in out and by_code.get(sign_code):
            s = by_code[sign_code][0]
            on = s.actual_on or s.refined_on or s.planned_on
            if on:
                out["contract"] = out["factory_contract"] = {"on": on, "fact": bool(s.actual_on), "source": s.title}
        for ev, code in STAGE_BY_EVENT.items():
            ss = by_code.get(code) or []
            facts = [s.actual_on for s in ss if s.actual_on]
            plans = [s.actual_on or s.refined_on or s.planned_on for s in ss if (s.actual_on or s.refined_on or s.planned_on)]
            if ss and len(facts) == len(ss):
                out[ev] = {"on": max(facts), "fact": True, "source": ss[0].title}       # событие наступило полностью (по всем позициям/партиям)
            elif plans:
                out[ev] = {"on": max(plans), "fact": False, "source": ss[0].title}
    return out


BY_DOCUMENT_EVENTS = {"act_signed", "invoice", "batch_delivery"}   # D-331: сумма каждого платежа — по акту / УПД, счёту, партии


def by_document(c: Contract, line: dict) -> bool:
    """Платёж без доли и суммы допустим, если сумма берётся из документа (акт / УПД, счёт, партия) или договор рамочный:
    сервис оплачивается по ежемесячным актам, рамочный — по спецификациям."""
    return (line.get("event") or "") in BY_DOCUMENT_EVENTS or bool(c.is_framework)


def line_price_basis(c: Contract, line: dict) -> Optional[Decimal]:
    """Сумма строки в той же базе цены, что и цена договора (до НДС при on_top)."""
    if line.get("amount") not in (None, ""):
        return Decimal(str(line["amount"]))
    if line.get("share_pct") not in (None, "") and c.amount is not None:
        return Decimal(str(c.amount)) * Decimal(str(line["share_pct"])) / 100
    return None


def line_amount(c: Contract, line: dict) -> Optional[float]:
    """Сумма к оплате; график и финансовая проекция используют одну базу."""
    amount = line_price_basis(c, line)
    if amount is None:
        return None
    if c.vat_mode == "on_top":
        if c.vat_rate is None or c.vat_rate < 0:
            return None
        amount *= Decimal(1) + Decimal(str(c.vat_rate)) / 100
    return float(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def schedule(db: Session, c: Contract, today: Optional[date] = None) -> list[dict]:
    """График платежей договора: сумма, дата события (факт/план), срок оплаты; просрочка — только от факта события."""
    today = today or msk_today()
    cal = work_calendar(db)
    ev = event_dates(db, c)
    rows = []
    for i, l in enumerate(c.payment_terms or []):
        e = l.get("event") or "contract"
        base: Optional[dict] = None
        if e == "fixed_date" and l.get("event_on"):
            base = {"on": date.fromisoformat(l["event_on"][:10]), "fact": True, "source": "дата из договора"}
        elif e == "monthly":
            dom = int(l.get("day_of_month") or 1)
            nxt = today.replace(day=min(dom, 28)) if today.day <= dom else (today.replace(day=1) + timedelta(days=32)).replace(day=min(dom, 28))
            base = {"on": nxt, "fact": False, "source": f"ежемесячно {dom}-го"}
        elif l.get("event_on"):
            base = {"on": date.fromisoformat(l["event_on"][:10]), "fact": True, "source": "дата события внесена вручную"}
        else:
            base = ev.get(e)
        due = _plus(cal, base["on"], int(l.get("offset_days") or 0), l.get("offset_kind") or "calendar") if base else None
        overdue = (today - due).days if (due and base and base["fact"] and due < today) else 0
        rows.append({"no": l.get("no") or i + 1, "amount": line_amount(c, l), "currency": c.currency, "share_pct": l.get("share_pct"), "event": e, "event_title": EVENTS.get(e, e),
                     "offset_days": int(l.get("offset_days") or 0), "offset_kind": l.get("offset_kind") or "calendar", "via": l.get("via") or "transfer",
                     "event_on": base["on"].isoformat() if base else None, "event_fact": bool(base and base["fact"]), "event_source": base["source"] if base else "",
                     "due_on": due.isoformat() if due else None, "due_legal": bool(base and base["fact"]), "days_overdue": overdue, "text": term_text(l)})
    return rows


def term_text(l: dict) -> str:
    amt = f"{l['share_pct']:g} %" if l.get("share_pct") not in (None, "") else (f"{float(l['amount']):,.2f}".replace(",", " ") if l.get("amount") not in (None, "") else "сумма по документу")
    e = l.get("event") or "contract"
    if e == "fixed_date":
        return f"{amt} — до {l.get('event_on') or '…'}"
    if e == "monthly":
        return f"{amt} — ежемесячно {l.get('day_of_month') or 1}-го числа"
    off = int(l.get("offset_days") or 0)
    tail = f" в течение {off} {'рабочих' if l.get('offset_kind') == 'working' else 'календарных'} дней после события «{EVENTS.get(e, e)}»" if off else f" в день события «{EVENTS.get(e, e)}»"
    return amt + tail + (" (аккредитив)" if l.get("via") == "lc" else "")


# ------------------------------------------------------------------ проверки полноты
def check(c: Contract) -> dict:
    errors, warnings = [], []
    if not c.own_entity_id:
        errors.append("Не выбрана компания группы")
    if not (c.cp_id or c.cp_name):
        errors.append("Не указан контрагент")
    if not (c.subject or c.title):
        warnings.append("Не описан предмет договора")
    if c.direction in ("income", "expense"):
        main = c.doc_type == "contract"          # доп. соглашение меняет только то, что в нём указано
        if main and c.amount is None and c.price_type == "fixed" and not c.is_framework:   # у рамочного сумма — лишь лимит
            errors.append("Не указана цена договора")
        lines = c.payment_terms or []
        if c.vat_mode == "on_top" and (c.vat_rate is None or c.vat_rate < 0):
            errors.append("Для цены с НДС сверху укажите ставку НДС")
        if main and not lines:   # решение владельца 17.12: оплаты не обязательны (рамочный, сервис с ежемесячными актами / УПД)
            warnings.append("График оплат не задан — договор не попадёт в платёжный календарь «Финансов»")
        for i, l in enumerate(lines, 1):
            if not l.get("event"):
                errors.append(f"Платёж {i}: не указано событие-основание")
            if l.get("event") == "fixed_date" and not l.get("event_on"):
                errors.append(f"Платёж {i}: не указана дата")
            if l.get("share_pct") in (None, "") and l.get("amount") in (None, "") and not by_document(c, l):
                errors.append(f"Платёж {i}: не указана доля или сумма")
        shares = [float(l["share_pct"]) for l in lines if l.get("share_pct") not in (None, "")]
        if shares and len(shares) == len(lines) and abs(sum(shares) - 100) > 0.01:
            errors.append(f"Доли платежей дают {sum(shares):g} %, должно быть 100 %")
        amounts = [float(l["amount"]) for l in lines if l.get("amount") not in (None, "") and l.get("share_pct") in (None, "")]
        if amounts and len(amounts) == len(lines) and c.amount is not None and abs(sum(amounts) - float(c.amount)) > 0.01:
            errors.append(f"Сумма платежей {sum(amounts):,.2f} не равна цене договора {float(c.amount):,.2f}".replace(",", " "))
        if main and not c.penalties:
            warnings.append("Неустойки не заданы — просрочки не попадут в расчёт и претензии")
        if main and not c.performance_terms and c.direction == "expense":
            warnings.append("Не указан срок исполнения (поставки / работ) — неустойку за просрочку не рассчитать")
        if main and not (c.law or {}).get("claim_days"):
            warnings.append("Не указан срок ответа на претензию")
    if not (c.signatory or {}).get("name"):
        warnings.append("Не указан подписант с нашей стороны")
    return {"ok": not errors, "errors": errors, "warnings": warnings}


# ------------------------------------------------------------------ выдача
def _names(db: Session) -> dict[str, str]:
    return {u.id: u.display_name for u in db.scalars(select(User)).all()}


def cp_display(db: Session, c: Contract) -> str:
    if c.cp_name:
        return c.cp_name
    if c.cp_kind == "client" and c.cp_id:
        x = db.get(Client, c.cp_id)
        return x.name if x else ""
    if c.cp_kind == "factory" and c.cp_id:
        x = db.get(Factory, c.cp_id)
        return (x.short_name or x.name) if x else ""
    if c.cp_kind == "other" and c.cp_id:   # D-265: прочий контрагент из справочника
        from ..models import Counterparty
        x = db.get(Counterparty, c.cp_id)
        return x.name if x else ""
    return ""


def payload(db: Session, c: Contract, names: Optional[dict] = None, ents: Optional[dict] = None, full: bool = True) -> dict:
    names = names if names is not None else _names(db)
    ents = ents if ents is not None else {e.id: e.name for e in db.scalars(select(LegalEntity)).all()}
    deal = db.get(Deal, c.deal_id) if c.deal_id else None
    today = msk_today()
    out = {"id": c.id, "parent_id": c.parent_id, "doc_type": c.doc_type, "doc_type_title": DOC_TYPES.get(c.doc_type, c.doc_type), "kind": c.kind, "kind_title": KINDS.get(c.kind, {}).get("title", c.kind),
           "direction": c.direction, "direction_title": DIRECTIONS.get(c.direction, ""), "number": c.number, "cp_number": c.cp_number, "title": c.title, "subject": c.subject,
           "status": c.status, "status_title": STATUSES.get(c.status, c.status) + (" · не подтверждён" if c.unconfirmed else ""),
           "locked": c.status in LOCKED and not c.unconfirmed, "unconfirmed": bool(c.unconfirmed), "source": c.source,
           "service_terms": {"rates": (c.service_terms or {}).get("rates") or [], "sla": (c.service_terms or {}).get("sla") or []},   # D-271
           "own_entity_id": c.own_entity_id, "own_entity_name": ents.get(c.own_entity_id or "", ""), "cp_kind": c.cp_kind, "cp_id": c.cp_id, "cp_name": cp_display(db, c), "cp_inn": c.cp_inn,
           "is_framework": bool(c.is_framework), "framework": framework_summary(db, c) if c.is_framework else None,
           "deal_id": c.deal_id, "deal_number": deal.number if deal else "", "amount": c.amount, "currency": c.currency, "vat_mode": c.vat_mode, "vat_rate": c.vat_rate, "price_type": c.price_type,
           "signed_on": c.signed_on.isoformat() if c.signed_on else None, "valid_to": c.valid_to.isoformat() if c.valid_to else None,
           "days_to_expiry": (c.valid_to - today).days if c.valid_to else None, "sign_method": c.sign_method,
           "has_scan": any(f.get("kind") == "signed_scan" for f in (c.files or [])), "curator_id": c.curator_id, "curator_name": names.get(c.curator_id or "", ""),
           "source": c.source, "updated_at": c.updated_at.isoformat() if c.updated_at else None,
           "terms_text": "; ".join(term_text(l) for l in (c.payment_terms or [])),
           "pending": [x["title"] for x in pending_steps(c)], "package": _pkg_brief(db, c)}
    if not full:
        return out
    chk = check(c)
    out.update({"own_profile_id": c.own_profile_id, "own_bank_id": c.own_bank_id, "signatory": c.signatory or {}, "cp_profile_id": c.cp_profile_id, "deal_ids": c.deal_ids or [],
                "package_id": c.package_id, "fx_clause": c.fx_clause, "effective_from": c.effective_from.isoformat() if c.effective_from else None, "auto_renew": c.auto_renew,
                "payment_terms": c.payment_terms or [], "performance_terms": c.performance_terms or [], "penalties": c.penalties or [], "liability_cap_pct": c.liability_cap_pct,
                "security": c.security or {}, "warranty": c.warranty or {}, "law": c.law or {}, "edo": c.edo or {}, "original": c.original or {},
                "files": [{**f, "kind_title": FILE_KINDS.get(f.get("kind"), f.get("kind")), "uploaded_by_name": names.get(f.get("uploaded_by") or "", "")} for f in (c.files or [])],
                "history": [{**h, "by_name": names.get(h.get("by") or "", "")} for h in reversed(c.history or [])], "notes": c.notes, "lawyer_id": c.lawyer_id,
                "created_by_name": names.get(c.created_by or "", ""), "created_at": c.created_at.isoformat() if c.created_at else None,
                "schedule": schedule(db, c), "check": chk, "client_order": bool(c.client_order),
                "approval": approval_view(db, c, names), "route_preview": [STEP_TITLES[x] for x in route(db, c)], "sign_checklist": sign_checklist(c),
                "amends": amend_changes(db, c) if c.doc_type == "amendment" else [], "obligations": obligations(db, c, today) if c.status in LOCKED else None,
                "children": [payload(db, x, names, ents, full=False) for x in db.scalars(select(Contract).where(Contract.parent_id == c.id).order_by(Contract.created_at)).all()]})
    return out


def _pkg_brief(db: Session, c: Contract) -> Optional[dict]:
    p = db.get(LegalPackage, c.package_id) if c.package_id else None
    if p is None:
        return None
    from .legal_packages import STATUS_TITLES as PST
    return {"id": p.id, "version_no": p.version_no, "status": p.status, "status_title": PST.get(p.status, p.status)}


def hist(c: Contract, user_id: Optional[str], action: str, comment: str = "", changes: Optional[dict] = None) -> None:
    row = {"at": datetime.now(timezone.utc).isoformat(), "by": user_id, "action": action, "comment": comment}
    if changes:
        row["changes"] = changes
    c.history = list(c.history or []) + [row]


# ------------------------------------------------------------------ из сделок и пакетов
def _won_variant(deal: Deal):
    from .execution_service import won_variant
    return won_variant(deal) if deal.variants else None


def deal_client_terms(deal: Deal, db: Optional[Session] = None) -> tuple[list[dict], Optional[float], str]:
    """Условия договора с клиентом из выигранного предложения. Сумма — к оплате клиентом, с НДС (договор «НДС включён»), как в графике
    исполнения (D-120): при наличии этапов «Аванс» и «Окончательный расчёт» — их сумма в валюте договора (D-147)."""
    lines, amount, cur = _client_terms_net(deal)
    from .accepted_kp import active
    if a := active(deal):
        return lines, a["offer"]["gross"], cur
    if db is None or amount is None:
        return lines, amount, cur
    from ..models import ExecutionStage
    st = db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id, ExecutionStage.code.in_(("client_advance", "client_final")))).all()
    if st and all(x.amount is not None and x.currency for x in st) and len({x.currency for x in st}) == 1:
        return lines, round(sum(float(x.amount) for x in st), 2), st[0].currency.upper()
    from . import settings_service
    return lines, round(amount * (1 + float(settings_service.get(db, "sales_vat_pct") or 22.0) / 100.0), 2), cur


def sales_vat(db: Session) -> float:
    from . import settings_service
    return float(settings_service.get(db, "sales_vat_pct") or 22.0)


def _client_terms_net(deal: Deal) -> tuple[list[dict], Optional[float], str]:
    """Условия и цена выигранного предложения без НДС (как в КП)."""
    from .accepted_kp import active
    if a := active(deal):
        o=a["offer"]
        return o["payments"], o["net"], o["currency"]
    v = _won_variant(deal)
    from .deal_calc import actual_offer
    ao = actual_offer(deal, v) if v is not None else {}     # D-093: цена и условия после торгов
    lines = list((ao.get("client_payments") if v else None) or deal.client_payments or DEFAULT_CLIENT_PAYMENTS)
    amount = None
    cur = "RUB"
    if v is not None:
        if ao.get("price_amount") is not None and v.price_currency:
            amount, cur = float(ao["price_amount"]), v.price_currency
        elif ao.get("price_rub") is not None:
            amount, cur = float(ao["price_rub"]), "RUB"
    return [_norm_line(l, i) for i, l in enumerate(lines)], amount, cur


def deal_factory_terms(deal: Deal, factory_id: str) -> tuple[list[dict], Optional[float], str]:
    from .execution_service import supply_positions
    selected = supply_positions(deal) if (deal.won_variant_id or deal.status in POST_WIN_STATUSES) else list(deal.positions)
    poss = [p for p in selected if p.factory_id == factory_id] if factory_id else selected
    if factory_id and not poss and not any(p.factory_id == factory_id for p in deal.positions):   # конечный поставщик через компанию группы — по его ответу (D-160)
        from sqlalchemy.orm import object_session
        from .mirror_offers import mirror_positions
        sess = object_session(deal)
        poss = mirror_positions(sess, deal, factory_id) if sess is not None else []
    first = poss[0] if poss else None
    lines = list((first.factory_payments or first.factory_payments_offer) if first else []) or DEFAULT_FACTORY_PAYMENTS
    currencies = {(p.currency or "CNY").upper() for p in poss}
    amount = sum((float(p.unit_price or 0) + float(p.options_price or 0)) * int(p.qty or 1) for p in poss) if poss and len(currencies) == 1 else None
    cur = (first.currency if first else "CNY") or "CNY"
    return [_norm_line(l, i) for i, l in enumerate(lines)], (round(amount, 2) if amount else None), cur.upper()


def _norm_line(l: dict, i: int) -> dict:
    return {"no": i + 1, "share_pct": l.get("share_pct"), "amount": l.get("amount") if l.get("share_pct") in (None, "") else None, "event": l.get("event") or "contract",
            "offset_days": int(l.get("offset_days") or 0), "offset_kind": l.get("offset_kind") or "calendar", "via": l.get("via") or "transfer", "note": ""}


def _default_entity(db: Session, income: bool) -> Optional[LegalEntity]:
    ents = db.scalars(select(LegalEntity).where(LegalEntity.is_active.is_(True)).order_by(LegalEntity.code)).all()
    return next((e for e in ents if e.sells_to_clients), ents[0] if ents else None) if income else (ents[0] if ents else None)


def upsert_from_package(db: Session, pkg: LegalPackage, deal: Deal, user_id: Optional[str]) -> Contract:
    """Пакет сделки → проект договора в реестре (или обновление ещё не подписанного): стороны, цена, условия оплаты, типовые неустойки."""
    income = pkg.kind == "sale"
    snap = pkg.snapshot or {}
    fw_id = (snap.get("framework") or {}).get("id")
    if fw_id:     # сделка оформляется спецификацией к рамочному договору (D-168)
        return _upsert_spec(db, pkg, deal, db.get(Contract, fw_id), user_id)
    c = db.scalars(select(Contract).where(Contract.deal_id == deal.id, Contract.cp_id == pkg.counterparty_id, Contract.doc_type == "contract",
                                          Contract.direction == ("income" if income else "expense"))).first()
    totals = snap.get("totals") or {}
    if income:   # D-147: в пакете — цена без НДС (как в КП); в реестре и «Финансах» — к оплате клиентом, с НДС
        lines, amount, cur = deal_client_terms(deal, db)
    else:
        lines, amount, cur = deal_factory_terms(deal, pkg.counterparty_id)
        if totals.get("amount") is not None:
            amount, cur = float(totals["amount"]), totals.get("currency") or cur
    fresh = c is None
    if fresh:
        ent = db.get(LegalEntity, pkg.own_entity_id) if pkg.own_entity_id else None
        direction = "income" if income else "expense"
        num, seq = next_number(db, ent, direction, msk_today())
        pens, cap = default_penalties(db, direction)
        c = Contract(doc_type="contract", kind="client_supply" if income else "supplier", direction=direction, number=num, seq=seq, own_entity_id=pkg.own_entity_id,
                     cp_kind=pkg.counterparty_kind, cp_id=pkg.counterparty_id, deal_id=deal.id, deal_ids=[deal.id], subject=(snap.get("contract") or {}).get("subject") or "поставка горно-шахтного оборудования",
                     penalties=pens, liability_cap_pct=cap, curator_id=deal.manager_id, created_by=user_id, source="package", status="draft",
                     law={"claim_days": 30, "pre_trial": True}, cp_number=(snap.get("contract") or {}).get("number") or "",
                     mirror_kind="via_group" if snap.get("mirror") else "")
        if snap.get("mirror"):
            c.subject = f"{c.subject} (сделка {deal.number}, поставка через {snap['mirror'].get('entity_name') or 'компанию группы'})"
        db.add(c)
    if c.status in LOCKED:
        c.package_id = c.package_id or pkg.id
        return c
    c.package_id, c.own_profile_id, c.own_bank_id, c.cp_profile_id = pkg.id, pkg.own_profile_id, pkg.own_bank_id, pkg.cp_profile_id
    c.amount, c.currency, c.payment_terms = amount, (cur or "RUB").upper(), lines
    if income:
        c.vat_mode, c.vat_rate = "included", sales_vat(db)     # D-147: сумма из расчёта — с НДС
    if not c.performance_terms:
        c.performance_terms = [{"code": "delivery" if income else "readiness", "title": "", "event": "contract", "offset_days": 0, "offset_kind": "calendar", "fixed_on": None,
                                "note": (snap.get("contract") or {}).get("delivery_term" if income else "production_term") or ""}]
    hist(c, user_id, "created" if fresh else "package", f"из юридического пакета v{pkg.version_no}")
    return c


def import_from_deals(db: Session, only: Optional[Deal] = None) -> int:
    """Договоры, уже подписанные в сделках (номер и дата контракта), — в реестр. Идемпотентно.
    only — одна сделка (сразу после отметки подписания на стадии «Заключение контракта»)."""
    n = 0
    q = select(Contract).where(Contract.deal_id.is_not(None), Contract.doc_type == "contract", Contract.kind.in_(("client_supply", "supplier")))
    if only is not None:
        q = q.where(Contract.deal_id == only.id)
    known = {(x.deal_id, x.direction) for x in db.scalars(q).all()}
    deals = [only] if only is not None else db.scalars(select(Deal).where(Deal.deleted_at.is_(None))).all()
    for deal in deals:
        from .group_seller import deal_seller
        ent = deal_seller(db, deal) or _default_entity(db, True)
        if (deal.contract_number or deal.contract_signed_at) and (deal.id, "income") not in known:
            lines, amount, cur = deal_client_terms(deal, db)
            pens, cap = default_penalties(db, "income")
            db.add(Contract(doc_type="contract", kind="client_supply", direction="income", number=deal.contract_number or deal.number, cp_number=deal.contract_number or "",
                            own_entity_id=ent.id if ent else None, cp_kind="client", cp_id=deal.client_id, deal_id=deal.id, deal_ids=[deal.id], subject="поставка горно-шахтного оборудования",
                            amount=amount, currency=cur, vat_mode="included", vat_rate=sales_vat(db), payment_terms=lines, penalties=pens, liability_cap_pct=cap, signed_on=deal.contract_signed_at,
                            status="active" if deal.contract_signed_at else "draft", curator_id=deal.manager_id, source="deal_import", law={"claim_days": 30, "pre_trial": True},
                            history=[{"at": datetime.now(timezone.utc).isoformat(), "by": None, "action": "imported", "comment": f"из реквизитов контракта сделки {deal.number}"}]))
            n += 1
        if (deal.factory_contract_number or deal.factory_contract_signed_at) and (deal.id, "expense") not in known:
            from .execution_service import supply_positions
            selected = supply_positions(deal)
            factories = {p.factory_id for p in selected if p.factory_id}
            if len(factories) > 1 or len({(p.currency or "CNY").upper() for p in selected}) > 1:
                continue  # один общий реквизит нельзя превратить в договор произвольного завода или валюты
            fid = next(iter(factories), None)
            lines, amount, cur = deal_factory_terms(deal, fid or "")
            pens, cap = default_penalties(db, "expense")
            db.add(Contract(doc_type="contract", kind="supplier", direction="expense", number=deal.factory_contract_number or f"{deal.number}-З", cp_number=deal.factory_contract_number or "",
                            own_entity_id=ent.id if ent else None, cp_kind="factory", cp_id=fid, deal_id=deal.id, deal_ids=[deal.id], subject="поставка горно-шахтного оборудования",
                            amount=amount, currency=cur, vat_mode="none", payment_terms=lines, penalties=pens, liability_cap_pct=cap, signed_on=deal.factory_contract_signed_at,
                            status="active" if deal.factory_contract_signed_at else "draft", curator_id=deal.manager_id, source="deal_import", law={"claim_days": 30, "pre_trial": True},
                            history=[{"at": datetime.now(timezone.utc).isoformat(), "by": None, "action": "imported", "comment": f"из реквизитов контракта с заводом сделки {deal.number}"}]))
            n += 1
    return n


def sync_deal_signing(db: Session, deal: Deal, user_id: Optional[str]) -> int:
    """Подписание отмечено в сделке → договор в реестре и строки графика в «Финансах» сразу, без перезапуска и ручной пересборки (D-146).
    Договор, оформляемый через юридический пакет (проект, согласование), не трогаем: он подписывается в своей карточке."""
    from .finance.obligations import eligible, sync_contract
    n = import_from_deals(db, deal)
    db.flush()
    for c in db.scalars(select(Contract).where(Contract.deal_id == deal.id, Contract.doc_type == "contract")).all():
        num, on = (deal.contract_number, deal.contract_signed_at) if c.direction == "income" else (deal.factory_contract_number, deal.factory_contract_signed_at)
        if c.source == "deal_import" and c.status in ("draft", "signing") and on:     # D-149: подписание сняли и отметили снова
            c.status, c.number, c.signed_on = "active", num or c.number, on
            hist(c, user_id, "signed", f"подписание снова отмечено в сделке {deal.number}: № {c.number} от {on:%d.%m.%Y}")
        elif c.source == "deal_import" and c.status == "active" and on and ((num and num != c.number) or on != c.signed_on):   # D-149: реквизиты изменены в сделке
            hist(c, user_id, "edit", f"реквизиты изменены в сделке {deal.number}: № {c.number} от {c.signed_on.strftime('%d.%m.%Y') if c.signed_on else '—'} → № {num or c.number} от {on:%d.%m.%Y}")
            c.number, c.signed_on = num or c.number, on
        if eligible(c):
            sync_contract(db, c, user_id)
    return n


def unsign_from_deal(db: Session, deal: Deal, side: str, reason: str, user_id: Optional[str]) -> list[str]:
    """Подписание снято в сделке (КД или ЗГД, с причиной) → договор, созданный из сделки, — «на подписании», его строки в «Финансах»
    выключаются (не удаляются: где есть разнесения, они остаются и видны в сверке). Договор из юридического пакета, подписанный в своей
    карточке, не меняем — возвращаем его номер для предупреждения (D-149)."""
    from .finance.obligations import project_lines
    direction = "income" if side == "client" else "expense"
    kept = []
    for c in db.scalars(select(Contract).where(Contract.deal_id == deal.id, Contract.direction == direction, Contract.doc_type == "contract",
                                               Contract.status == "active")).all():
        if c.source != "deal_import":
            kept.append(c.number)
            continue
        c.status = "signing"
        hist(c, user_id, "unsigned", f"подписание снято в сделке {deal.number}: {reason}")
        project_lines(db, "contract", c.id, [], user_id, deal.id, f"подписание договора снято в сделке: {reason}"[:255])
    return kept


def repair_client_vat(db: Session) -> int:
    """Разово (D-147): договоры с клиентом, созданные из сделки или пакета с ценой без НДС, — сумма к оплате с НДС, как в графике исполнения.
    Меняем только договоры, сумма которых в точности равна цене предложения без НДС (вписанную вручную сумму не трогаем); строки в «Финансах»
    пересобираются — где уже есть разнесения, строка встаёт на сверку. Повтор ничего не меняет."""
    from .finance.obligations import eligible, sync_contract
    n = 0
    rows = db.scalars(select(Contract).where(Contract.direction == "income", Contract.deal_id.is_not(None), Contract.source.in_(("deal_import", "package")),
                                             Contract.doc_type.in_(("contract", "specification")), Contract.amount.is_not(None))).all()
    for c in rows:
        deal = db.get(Deal, c.deal_id)
        if deal is None:
            continue
        _, net, net_cur = _client_terms_net(deal)
        if net is None or (net_cur or "").upper() != (c.currency or "").upper() or abs(float(c.amount) - float(net)) > 0.005:
            continue
        _, gross, cur = deal_client_terms(deal, db)
        if gross is None or (cur or "").upper() != (c.currency or "").upper() or abs(gross - float(net)) < 0.005:
            continue
        old = c.amount
        c.amount, c.vat_mode, c.vat_rate = gross, "included", sales_vat(db)
        sp = lambda x: f"{x:,.2f}".replace(",", " ")   # noqa: E731
        hist(c, None, "vat_fix", f"сумма {sp(old)} → {sp(gross)} {c.currency}: цена из сделки была без НДС, клиент платит с НДС (D-147)")
        if eligible(c):
            sync_contract(db, c, None)
        n += 1
    db.commit()
    return n


def repair_unprojected(db: Session) -> int:
    """Разово (D-146): подписанные договоры из сделок, у которых нет ни одной строки в «Финансах», — проецируем график. Повтор ничего не меняет."""
    from ..models.finance import FinanceObligation
    from .finance.obligations import PROJECTED_STATUSES, eligible, sync_contract
    has = select(FinanceObligation.id).where(FinanceObligation.source_type == "contract", FinanceObligation.source_id == Contract.id).exists()
    n = 0
    for c in db.scalars(select(Contract).where(Contract.status.in_(PROJECTED_STATUSES), Contract.deal_id.is_not(None), ~has)).all():
        if eligible(c):
            sync_contract(db, c, None)
            n += 1
    db.commit()
    return n


def apply_signed_to_deal(db: Session, c: Contract, overwrite: bool = False, user_id: Optional[str] = None) -> None:
    """Подписанный основной договор → реквизиты, подэтап и уже созданный этап сделки."""
    if not c.deal_id or c.doc_type != "contract" or c.mirror_kind or not c.signed_on:
        return
    deal = db.get(Deal, c.deal_id, with_for_update=True)
    if not deal or deal.archived_at or deal.deleted_at:
        return
    num = c.cp_number or c.number
    if c.direction == "income" and c.kind == "client_supply":
        deal.contract_number = num if overwrite else (deal.contract_number or num)
        deal.contract_signed_at = c.signed_on if overwrite else (deal.contract_signed_at or c.signed_on)
        step_code, stage_code, on = "client_signed", "contract_signed", deal.contract_signed_at
    elif c.direction == "expense" and c.kind == "supplier":
        from .execution_service import supply_positions
        selected = supply_positions(deal)
        factories = {p.factory_id for p in selected if p.factory_id}
        if len(factories) > 1 or len({(p.currency or "CNY").upper() for p in selected}) > 1 or (factories and c.cp_id and c.cp_id not in factories):
            return  # индивидуальное подписание не означает, что подписаны договоры всех заводов
        deal.factory_contract_number = num if overwrite else (deal.factory_contract_number or num)
        deal.factory_contract_signed_at = c.signed_on if overwrite else (deal.factory_contract_signed_at or c.signed_on)
        step_code, stage_code, on = "factory_signed", "factory_contract", deal.factory_contract_signed_at
    else:
        return
    if not on:
        return
    from ..models import Task
    from .execution_service import push_history
    steps = dict(deal.contract_steps or {})
    old = steps.get(step_code) or {}
    if not old.get("done") or old.get("on") != on.isoformat():
        steps[step_code] = {**old, "done": True, "on": on.isoformat(), "by": user_id or old.get("by"),
                            "comment": "Подписание в реестре договоров"}
        deal.contract_steps = steps
    for st in db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id, ExecutionStage.code == stage_code)).all():
        if st.actual_on != on:
            st.actual_on, st.done_by = on, user_id
            push_history(st, "actual", on, "Подписание в реестре договоров", user_id)
        for t in db.scalars(select(Task).where(Task.deal_id == deal.id, Task.block == f"stage:{st.id}", Task.done_at.is_(None))).all():
            t.done_at = datetime.now(timezone.utc)


def any_fields(d: dict[str, Any], keys: list[str]) -> dict:
    return {k: d[k] for k in keys if k in d}



# ------------------------------------------------------------------ этап 2: маршрут согласования, подписание, доп. соглашения, сроки
STEP_TITLES = {"lawyer": "Юрист", "fd": "ФД", "cd": "КД", "gd": "ЗГД"}
STEP_ROLE = {"lawyer": "lawyer", "fd": "fd", "cd": "cd", "gd": "gd"}
IN_ROUTE = {"legal_review", "approval", "approved", "signing"}       # условия заморожены: правит юрист / ЗГД, после виз — согласование заново
AMEND_FIELDS = ("amount", "payment_terms", "performance_terms", "penalties", "liability_cap_pct", "valid_to", "subject", "security", "warranty")


def gd_threshold(db: Session) -> float:
    from . import settings_service
    try:
        return float(settings_service.get(db, "contract_gd_threshold") or 100000)
    except (TypeError, ValueError):
        return 100000.0


def amount_rub(db: Session, c: Contract) -> Optional[float]:
    if c.amount is None:
        return None
    cur = (c.currency or "RUB").upper()
    if cur == "RUB":
        return float(c.amount)
    from ..models import FxRate
    r = db.scalars(select(FxRate).where(FxRate.currency == cur).order_by(FxRate.on.desc()).limit(1)).first()
    return float(c.amount) * r.rate if r else None


def route(db: Session, c: Contract) -> list[str]:
    """Маршрут: юрист и ФД — всегда; КД — закупки под заказы клиентов (ГШО или запчасти); ЗГД — цена выше порога (100 000 ₽) или цена не определена."""
    steps = ["lawyer", "fd"]
    if c.direction == "expense" and (c.kind == "supplier" or c.client_order) and (c.client_order or c.deal_id):
        steps.append("cd")
    rub = amount_rub(db, c)
    if (rub is None and c.direction != "none") or (rub is not None and rub > gd_threshold(db)):
        steps.append("gd")
    return steps


def start_route(db: Session, c: Contract, user_id: Optional[str]) -> None:
    rnd = int((c.approval or {}).get("round") or 0) + 1
    c.approval = {"round": rnd, "submitted_at": datetime.now(timezone.utc).isoformat(), "submitted_by": user_id,
                  "steps": [{"code": x, "title": STEP_TITLES[x], "decision": None, "by": None, "at": None, "comment": ""} for x in route(db, c)]}
    c.status = "legal_review"


def pending_steps(c: Contract) -> list[dict]:
    """Ожидающие визы: сначала юрист, затем параллельно ФД, КД, ЗГД."""
    if c.status not in ("legal_review", "approval"):
        return []
    steps = (c.approval or {}).get("steps") or []
    law = [x for x in steps if x["code"] == "lawyer" and x["decision"] != "approve"]
    if law:
        return law
    return [x for x in steps if x["decision"] != "approve"]


def user_steps(c: Contract, roles) -> list[dict]:
    roles = {str(getattr(r, "value", r)) for r in roles}
    return [x for x in pending_steps(c) if STEP_ROLE[x["code"]] in roles]


def approval_view(db: Session, c: Contract, names: dict) -> dict:
    a = dict(c.approval or {})
    pend = {x["code"] for x in pending_steps(c)}
    a["steps"] = [{**x, "by_name": names.get(x.get("by") or "", ""), "pending": x["code"] in pend} for x in a.get("steps") or []]
    a["submitted_by_name"] = names.get(a.get("submitted_by") or "", "")
    return a


def reset_visas(db: Session, c: Contract, user_id: Optional[str], why: str) -> bool:
    """Изменились условия на маршруте: маршрут пересобирается; если визы уже были — согласование заново (новый круг)."""
    a = dict(c.approval or {})
    had = any(x.get("decision") for x in a.get("steps") or [])
    a["steps"] = [{"code": x, "title": STEP_TITLES[x], "decision": None, "by": None, "at": None, "comment": ""} for x in route(db, c)] if had else \
        [next((y for y in a.get("steps") or [] if y["code"] == x), {"code": x, "title": STEP_TITLES[x], "decision": None, "by": None, "at": None, "comment": ""}) for x in route(db, c)]
    if had:
        a["round"] = int(a.get("round") or 1) + 1
        c.status = "legal_review"
    c.approval = a
    if had:
        hist(c, user_id, "route_reset", f"{why} — согласование заново (круг {a['round']})")
    return had


def sign_checklist(c: Contract) -> list[dict]:
    files = {f.get("kind") for f in (c.files or [])}
    out = [{"code": "approved", "title": "Договор согласован", "ok": c.status in ("approved", "signing") or c.status in LOCKED},
           {"code": "signatory", "title": "Подписант и основание (устав / доверенность)", "ok": bool((c.signatory or {}).get("name") and (c.signatory or {}).get("basis"))},
           {"code": "signed_on", "title": "Дата подписания", "ok": bool(c.signed_on)},
           {"code": "scan", "title": "Подписанный скан загружен", "ok": "signed_scan" in files}]
    if c.sign_method == "edo":
        out.append({"code": "edo", "title": "Файл ЭДО с ЭП / квитанции оператора", "ok": "edo" in files,
                    **({"optional": True} if c.status in ("draft", "legal_review", "approval") else {})})   # D-331: при регистрации подписанного — необязателен
    else:
        out.append({"code": "original", "title": "Оригинал получен и передан на хранение", "ok": bool((c.original or {}).get("received_on")), "optional": True})
    return out


def amend_changes(db: Session, c: Contract) -> list[dict]:
    """Что меняет доп. соглашение в основном договоре: заполненные в нём поля."""
    parent = db.get(Contract, c.parent_id) if c.parent_id else None
    if parent is None:
        return []
    titles = {"amount": "цена", "payment_terms": "условия оплаты", "performance_terms": "сроки исполнения", "penalties": "неустойки", "liability_cap_pct": "предел ответственности",
              "valid_to": "срок действия", "subject": "предмет", "security": "обеспечение", "warranty": "гарантия"}
    out = []
    for k in AMEND_FIELDS:
        v = getattr(c, k)
        if v in (None, "", [], {}) or v == getattr(parent, k):
            continue
        out.append({"field": k, "title": titles[k]})
    return out


def apply_amendment(db: Session, c: Contract, user_id: Optional[str]) -> list[str]:
    """Доп. соглашение вступило в силу → основной договор принимает изменённые условия (с записью в истории)."""
    parent = db.get(Contract, c.parent_id) if c.parent_id else None
    if parent is None or c.doc_type != "amendment":
        return []
    changed = []
    for ch in amend_changes(db, c):
        k = ch["field"]
        setattr(parent, k, getattr(c, k))
        if k == "amount":
            parent.currency = c.currency
        changed.append(ch["title"])
    if changed:
        hist(parent, user_id, "amendment", f"{c.number} вступило в силу: " + ", ".join(changed))
    return changed


def role_users(db: Session, *roles: str) -> list[User]:
    return [u for u in db.scalars(select(User).where(User.is_active.is_(True))).all() if set(roles) & set(u.roles or [])]


def notify_users(db: Session, c: Contract, user_ids: list[str], text: str, event: str = "contract") -> None:
    from .deal_service import notify
    deal = db.get(Deal, c.deal_id) if c.deal_id else None
    for uid in dict.fromkeys(x for x in user_ids if x):
        notify(db, deal, uid, event, None, text)


def notify_pending(db: Session, c: Contract) -> None:
    roles = {STEP_ROLE[x["code"]] for x in pending_steps(c)}
    if not roles:
        return
    if roles == {"lawyer"} and c.lawyer_id:
        ids = [c.lawyer_id]                     # назначенный юрист
    else:
        ids = [u.id for u in role_users(db, *roles)]
    notify_users(db, c, ids, f"Договор {c.number} ({cp_display(db, c)}) ждёт вашей визы: {', '.join(x['title'] for x in pending_steps(c))}")


def check_expiring(db: Session, today: Optional[date] = None) -> int:
    """Действующие договоры: напоминания куратору и юристам за 30 и 7 дней до окончания; автопролонгация на год; уведомление об истечении."""
    today = today or msk_today()
    n = 0
    lawyers = [u.id for u in role_users(db, "lawyer")]
    for c in db.scalars(select(Contract).where(Contract.status == "active", Contract.valid_to.is_not(None))).all():
        dl = (c.valid_to - today).days
        if dl < 0 and c.auto_renew:
            old = c.valid_to
            try:
                c.valid_to = old.replace(year=old.year + 1)
            except ValueError:
                c.valid_to = old + timedelta(days=365)
            c.notified = []
            hist(c, None, "renewed", f"автопролонгация: до {c.valid_to:%d.%m.%Y} (было {old:%d.%m.%Y})")
            notify_users(db, c, [c.curator_id or "", *lawyers], f"Договор {c.number} ({cp_display(db, c)}) продлён автоматически до {c.valid_to:%d.%m.%Y}")
            n += 1
            continue
        key = "expired" if dl < 0 else "expiring_7" if dl <= 7 else "expiring_30" if dl <= 30 else None
        if key is None or key in (c.notified or []):
            continue
        text = (f"Срок действия договора {c.number} ({cp_display(db, c)}) истёк {c.valid_to:%d.%m.%Y} — продлите доп. соглашением или отметьте исполненным" if key == "expired"
                else f"Договор {c.number} ({cp_display(db, c)}) действует до {c.valid_to:%d.%m.%Y} — осталось {dl} дн." + (" (автопролонгация)" if c.auto_renew else ""))
        if key == "expiring_30" and c.auto_renew:
            c.notified = list(c.notified or []) + [key]
            continue
        notify_users(db, c, [c.curator_id or "", *lawyers], text)
        c.notified = list(c.notified or []) + [key] + (["expiring_30"] if key != "expiring_30" and "expiring_30" not in (c.notified or []) else [])
        n += 1
    return n


def inbox(db: Session, user) -> dict:
    """Договоры к действию для пользователя: мои визы, мои проекты/возвраты, на подпись, без скана, истекающие."""
    today = msk_today()
    roles = {str(getattr(r, "value", r)) for r in user.roles}
    sees_all = bool(roles & {"lawyer", "gd", "fd", "cd", "admin"})
    rows = db.scalars(select(Contract).where(Contract.status.not_in(("cancelled", "closed", "terminated")))).all()
    out: dict[str, list] = {"visas": [], "drafts": [], "signing": [], "no_scan": [], "expiring": []}
    names = None
    for c in rows:
        mine = c.curator_id == user.id or c.created_by == user.id
        base = {"id": c.id, "number": c.number, "cp_name": cp_display(db, c), "status": c.status, "status_title": STATUSES.get(c.status, c.status),
                "url": f"/legal?tab=contracts&open={c.id}", "updated_at": c.updated_at.isoformat() if c.updated_at else None, "amount": c.amount, "currency": c.currency}
        steps = user_steps(c, roles)
        if steps:
            sub = (c.approval or {}).get("submitted_at")
            out["visas"].append({**base, "steps": [x["title"] for x in steps], "waiting_since": sub})
        if mine and c.status == "draft" and any(h.get("action") == "visa" for h in (c.history or [])):
            last = next((h for h in reversed(c.history or []) if h.get("action") == "visa"), {})
            out["drafts"].append({**base, "comment": last.get("comment", "")})
        if c.status in ("approved", "signing") and (mine or sees_all):
            out["signing"].append(base)
        if c.status == "active" and (mine or sees_all):
            if not any(f.get("kind") == "signed_scan" for f in (c.files or [])):
                out["no_scan"].append(base)
            if c.valid_to and (c.valid_to - today).days <= 30:
                out["expiring"].append({**base, "valid_to": c.valid_to.isoformat(), "days": (c.valid_to - today).days, "auto_renew": c.auto_renew})
    out["expiring"].sort(key=lambda x: x["days"])
    return {**out, "counts": {k: len(v) for k, v in out.items()}}



# ------------------------------------------------------------------ этап 3: обязательства, просрочки, неустойки → себестоимость, план-факт, денежный поток
PERF_EVENT = {"delivery": "delivery", "readiness": "readiness", "shipment": "shipment", "commissioning": "commissioning"}   # факт исполнения из этапов сделки
REASON_CODES = {"late_delivery": {"delivery", "readiness", "shipment"}, "late_works": {"works", "commissioning"}, "late_defects": {"defects"}}
PEN_STATUS = {"accruing": "начисляется (просрочка идёт)", "accrued": "начислена (исполнено с просрочкой)", "claimed": "предъявлена претензией",
              "recognized": "признана контрагентом", "paid": "оплачена / зачтена", "waived": "не взыскиваем / списана"}
PEN_MANUAL = ("claimed", "recognized", "paid", "waived")


def _d(v) -> Optional[date]:
    if not v:
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def to_rub(db: Session, amount: Optional[float], currency: str) -> Optional[float]:
    if amount is None:
        return None
    cur = (currency or "RUB").upper()
    if cur == "RUB":
        return float(amount)
    from ..models import FxRate
    r = db.scalars(select(FxRate).where(FxRate.currency == cur).order_by(FxRate.on.desc()).limit(1)).first()
    return float(amount) * r.rate if r else None


def key_rate(db: Session) -> float:
    from . import settings_service
    try:
        return float(settings_service.get(db, "key_rate_pct") or 16)
    except (TypeError, ValueError):
        return 16.0


def obligations(db: Session, c: Contract, today: Optional[date] = None) -> dict:
    """Обязательства договора с фактом исполнения и неустойками.
    Оплата: должник — контрагент (доходный) или мы (расходный); исполнение (поставка, работы) — наоборот.
    Неустойка = база × ставка × (дни просрочки − льгота), не больше предела по строке и общего предела ответственности (% цены)."""
    today = today or msk_today()
    cal = work_calendar(db)
    ev = event_dates(db, c)
    facts = dict(c.facts or {})
    fpay, fperf, fpen = dict(facts.get("pay") or {}), dict(facts.get("perf") or {}), dict(facts.get("pen") or {})
    payer_of_pay = "cp" if c.direction == "income" else "us"
    performer = "us" if c.direction == "income" else "cp"
    pays = []
    for r in schedule(db, c, today):
        m = fpay.get(str(r["no"])) or {}
        paid_on = _d(m.get("paid_on"))
        due = _d(r["due_on"]) if r["due_legal"] else None
        late = max(0, ((paid_on or today) - due).days) if due else 0
        st = "paid" if paid_on else ("overdue" if late else "due" if r["due_on"] else "planned")
        pays.append({"key": f"pay:{r['no']}", "no": r["no"], "title": f"Платёж {r['no']}: {r['text']}", "debtor": payer_of_pay, "amount": r["amount"], "currency": c.currency,
                     "due_on": r["due_on"], "due_legal": r["due_legal"], "done_on": paid_on.isoformat() if paid_on else None, "paid_amount": m.get("amount"),
                     "days_late": late, "status": st, "event_title": r["event_title"]})
    perfs = []
    for i, t in enumerate(c.performance_terms or []):
        code = t.get("code") or "other"
        if t.get("fixed_on"):
            base = {"on": _d(t["fixed_on"]), "fact": True}
        else:
            base = ev.get(t.get("event") or "contract")
        due = _plus(cal, base["on"], int(t.get("offset_days") or 0), t.get("offset_kind") or "calendar") if base else None
        m = fperf.get(str(i)) or {}
        done = _d(m.get("done_on"))
        src = "отмечено вручную" if done else ""
        if not done and PERF_EVENT.get(code) and (ev.get(PERF_EVENT[code]) or {}).get("fact"):
            done, src = ev[PERF_EVENT[code]]["on"], ev[PERF_EVENT[code]]["source"]
        legal = bool(base and base.get("fact") and due)
        late = max(0, ((done or today) - due).days) if legal else 0
        st = "done" if done else ("overdue" if late else "due" if due else "planned")
        perfs.append({"key": f"perf:{i}", "idx": i, "code": code, "title": f"{PERFORMANCE_CODES.get(code, code).capitalize()}" + (f" — {t['note']}" if t.get("note") else ""),
                      "debtor": performer, "amount": float(t["amount"]) if t.get("amount") not in (None, "") else c.amount, "currency": c.currency,
                      "due_on": due.isoformat() if due else None, "due_legal": legal, "done_on": done.isoformat() if done else None, "done_source": src,
                      "days_late": late, "status": st})
    kr = key_rate(db)
    pens = []
    for pi, p in enumerate(c.penalties or []):
        reason = p.get("reason")
        if reason == "late_payment":
            obs = [o for o in pays if o["debtor"] == p.get("payer")]
        elif reason in REASON_CODES:
            codes = {p["term"]} if p.get("term") in PERFORMANCE_CODES else REASON_CODES[reason]
            obs = [o for o in perfs if o["debtor"] == p.get("payer") and o["code"] in codes]
        else:
            obs = []
        for o in obs:
            days = max(0, o["days_late"] - int(p.get("grace_days") or 0))
            if days <= 0:
                continue
            base_kind = p.get("base") or "overdue_amount"
            if base_kind == "contract_price":
                base = c.amount
            else:   # просроченная сумма / стоимость не исполненного в срок
                base = o["amount"] if o["amount"] is not None else c.amount
            rate = float(p.get("rate") or 0)
            rk = p.get("rate_kind") or "pct_day"
            if rk == "fixed_day":
                amt = rate * days
            elif rk == "one_time":
                amt = rate                                   # разовый штраф — сумма
            elif base is None:
                amt = None
            elif rk == "pct_week":
                amt = base * rate / 100 * days / 7
            elif rk == "key_rate":
                amt = base * kr / 100 / 300 * days        # 1/300 ключевой ставки в день
            else:
                amt = base * rate / 100 * days
            cap = None
            ck = p.get("cap_kind") or "none"
            if ck == "pct_base" and base is not None and p.get("cap_value") not in (None, ""):
                cap = base * float(p["cap_value"]) / 100
            elif ck == "pct_contract" and c.amount is not None and p.get("cap_value") not in (None, ""):
                cap = float(c.amount) * float(p["cap_value"]) / 100
            elif ck == "amount" and p.get("cap_value") not in (None, ""):
                cap = float(p["cap_value"])
            capped = amt is not None and cap is not None and amt > cap
            if capped:
                amt = cap
            key = f"{pi}:{o['key']}"
            m = fpen.get(key) or {}
            status = m.get("status") if m.get("status") in PEN_MANUAL else ("accrued" if o["status"] in ("paid", "done") else "accruing")
            final = float(m["amount"]) if m.get("amount") not in (None, "") and status in ("claimed", "recognized", "paid") else (round(amt, 2) if amt is not None else None)
            pens.append({"key": key, "payer": p.get("payer"), "payer_title": PENALTY_PAYERS.get(p.get("payer"), ""), "reason": reason, "reason_title": PENALTY_REASONS.get(reason, reason),
                         "obligation": o["title"], "obligation_key": o["key"], "days": days, "base": base, "rate_text": f"{rate:g} {RATE_KINDS.get(rk, rk)}",
                         "calc_amount": round(amt, 2) if amt is not None else None, "amount": final, "currency": c.currency, "capped": capped, "status": status,
                         "status_title": PEN_STATUS[status], "mark": m})
    # общий предел ответственности по каждой стороне (% цены договора)
    if c.liability_cap_pct and c.amount:
        lim = float(c.amount) * float(c.liability_cap_pct) / 100
        for side in ("cp", "us"):
            rows = [x for x in pens if x["payer"] == side and x["status"] != "waived" and x["amount"]]
            tot = sum(x["amount"] for x in rows)
            if tot > lim > 0:
                k = lim / tot
                for x in rows:
                    if not x["mark"].get("amount"):
                        x["amount"] = round(x["amount"] * k, 2)
                        x["capped"] = True
    def s(side: str, sts: tuple) -> float:
        return round(sum(x["amount"] or 0 for x in pens if x["payer"] == side and x["status"] in sts), 2)
    final_sts = ("accrued", "claimed", "recognized", "paid")
    totals = {"receivable": s("cp", final_sts), "payable": s("us", final_sts), "receivable_accruing": s("cp", ("accruing",)), "payable_accruing": s("us", ("accruing",)),
              "overdue_payments": sum(1 for x in pays if x["status"] == "overdue"), "overdue_performance": sum(1 for x in perfs if x["status"] == "overdue"), "currency": c.currency}
    totals["net"] = round(totals["receivable"] - totals["payable"], 2)
    _fin_paid(db, c, pens)
    return {"payments": pays, "performance": perfs, "penalties": pens, "totals": totals, "statuses": PEN_STATUS, "key_rate": kr}


def _fin_paid(db: Session, c: Contract, pens: list[dict]) -> None:
    """D-150: неустойка предъявлена/признана, а в «Финансах» по ней уже разнесена оплата — подсказка юристу отметить «оплачена»
    (статус в договоре — решение юриста, автоматически не меняется)."""
    open_ = {f"penalty:{x['key']}": x for x in pens if x.get("status") in ("claimed", "recognized")}
    if not open_:
        return
    try:
        from ..models.finance import FinanceObligation
        from .finance.obligations import paid_map
        obs = db.scalars(select(FinanceObligation).where(FinanceObligation.source_type == "penalty", FinanceObligation.source_id == c.id,
                                                         FinanceObligation.source_line_key.in_(list(open_)), FinanceObligation.is_active.is_(True))).all()
        paid = paid_map(db, [o.id for o in obs])
        for o in obs:
            got = paid[o.id]["confirmed"]
            if got > 0:
                open_[o.source_line_key]["fin_paid"] = float(got)
    except Exception:  # noqa: BLE001 — подсказка не ломает карточку договора
        return


def set_fact(c: Contract, kind: str, key: str, data: dict) -> None:
    facts = {k: dict(v) for k, v in (c.facts or {}).items()}
    bucket = dict(facts.get(kind) or {})
    if data.get("clear"):
        bucket.pop(key, None)
    else:
        bucket[key] = {k: v for k, v in data.items() if k != "clear" and v not in (None, "")}
    facts[kind] = bucket
    c.facts = facts


CONTRACT_ALL_SEE = ("lawyer", "gd", "cd", "fd", "admin", "observer")


def can_see(db: Session, user, c: Contract) -> bool:
    """Единая видимость договора (юридический блок и раздел «Финансы»): руководители, юрист, наблюдатель, куратор, автор
    или видимость основной сделки."""
    from ..api.common import can_see_deal   # видимость сделки живёт в api.common
    from ..core.roles import Role
    from .mirror_offers import can_see_mirror_docs
    if c.mirror_kind and not can_see_mirror_docs(user):   # договор компании группы с конечным поставщиком — цена поставщика (D-160)
        return False
    if user.has(*(Role(r) for r in CONTRACT_ALL_SEE)) or c.curator_id == user.id or c.created_by == user.id:
        return True
    if c.source == "bank_statement" and user.has(Role.ACCOUNTANT, Role.PAYROLL):   # D-263: договоры из выписок видит бухгалтерия
        return True
    if user.has(Role.INTL_CN):   # D-246: договоры китайской компании группы, с заводами КНР и по сделкам китайского направления
        from .china_scope import china_contract
        if china_contract(db, c):
            return True
    if c.deal_id:
        d = db.get(Deal, c.deal_id)
        return bool(d and can_see_deal(user, d))
    return False


def deal_penalties(db: Session, deal_id: str, today: Optional[date] = None) -> dict:
    """Неустойки по всем действующим договорам сделки — в рублях, для план-факта и себестоимости сделки."""
    rows, rec, pay, rec_acc, pay_acc = [], 0.0, 0.0, 0.0, 0.0
    for c in db.scalars(select(Contract).where(Contract.deal_id == deal_id, Contract.status.in_(("active", "closed", "terminated")))).all():
        ob = obligations(db, c, today)
        for x in ob["penalties"]:
            if x["status"] == "waived" or not x["amount"]:
                continue
            rub = to_rub(db, x["amount"], x["currency"]) or 0.0
            rows.append({"contract_id": c.id, "number": c.number, "cp_name": cp_display(db, c), **{k: x[k] for k in ("key", "payer", "reason_title", "obligation", "days", "amount", "currency", "status", "status_title")}, "amount_rub": round(rub, 2)})
            if x["status"] == "accruing":
                rec_acc += rub if x["payer"] == "cp" else 0
                pay_acc += rub if x["payer"] == "us" else 0
            else:
                rec += rub if x["payer"] == "cp" else 0
                pay += rub if x["payer"] == "us" else 0
    return {"rows": rows, "receivable_rub": round(rec, 2), "payable_rub": round(pay, 2), "net_rub": round(rec - pay, 2),
            "receivable_accruing_rub": round(rec_acc, 2), "payable_accruing_rub": round(pay_acc, 2)}


def money_rows(db: Session, today: date, horizon: date) -> list[dict]:
    """Денежный поток по договорам: платежи по договорам без сделки (у сделок платежи уже в этапах исполнения)
    и неустойки — предъявленные / признанные (к получению и к уплате)."""
    out = []
    for c in db.scalars(select(Contract).where(Contract.status == "active")).all():
        if c.direction not in ("income", "expense"):
            continue
        ob = None
        if not c.deal_id:
            ob = obligations(db, c, today)
            for x in ob["payments"]:
                if x["status"] == "paid" or not x["due_on"] or x["amount"] is None:
                    continue
                on = _d(x["due_on"])
                if on > horizon:
                    continue
                out.append({"deal_id": None, "deal_number": c.number, "client": cp_display(db, c), "manager": "", "title": f"Оплата по договору ({x['event_title']})",
                            "direction": "in" if c.direction == "income" else "out", "on": on, "amount": x["amount"], "currency": c.currency,
                            "overdue_days": (today - on).days if on < today else 0, "url": f"/legal?tab=contracts&open={c.id}", "source": "contract"})
        if c.penalties:
            ob = ob or obligations(db, c, today)
            claim_days = int((c.law or {}).get("claim_days") or 30)
            for x in ob["penalties"]:
                if x["status"] not in ("claimed", "recognized") or not x["amount"]:
                    continue
                on = _d(x["mark"].get("due_on")) or ((_d(x["mark"].get("on")) or today) + timedelta(days=claim_days if x["status"] == "claimed" else 10))
                if on > horizon:
                    continue
                out.append({"deal_id": c.deal_id, "deal_number": c.number, "client": cp_display(db, c), "manager": "", "title": f"Неустойка: {x['reason_title']} ({x['status_title']})",
                            "direction": "in" if x["payer"] == "cp" else "out", "on": max(on, today), "amount": x["amount"], "currency": c.currency,
                            "overdue_days": 0, "url": f"/legal?tab=contracts&open={c.id}", "source": "penalty"})
    return out



# ------------------------------------------------------------------ пакеты документов внутри карточки договора (реестр пакетов убран 08.11.2026)
def link_packages(db: Session) -> int:
    """Каждый действующий пакет сделки — при своём договоре: нет договора → проект из пакета; подписанный — только привязка. Идемпотентно."""
    n = 0
    for pkg in db.scalars(select(LegalPackage).where(LegalPackage.status.not_in(("superseded", "archived"))).order_by(LegalPackage.created_at)).all():
        deal = db.get(Deal, pkg.deal_id)
        if deal is None:
            continue
        direction = "income" if pkg.kind == "sale" else "expense"
        c = db.scalars(select(Contract).where(Contract.deal_id == deal.id, Contract.cp_id == pkg.counterparty_id, Contract.doc_type == "contract", Contract.direction == direction)).first()
        if c is not None and c.package_id:
            continue
        upsert_from_package(db, pkg, deal, None)
        n += 1
    return n


def contract_packages(db: Session, c: Contract) -> list[LegalPackage]:
    """Пакеты договора: привязанный и все версии пакетов той же сделки, того же контрагента и направления (новые сверху)."""
    if not c.deal_id and not c.package_id:
        return []
    kind = "sale" if c.direction == "income" else "purchase"
    rows = []
    if c.deal_id and c.cp_id:
        rows = db.scalars(select(LegalPackage).where(LegalPackage.deal_id == c.deal_id, LegalPackage.counterparty_id == c.cp_id, LegalPackage.kind == kind)
                          .order_by(LegalPackage.created_at.desc())).all()
    if c.package_id and all(p.id != c.package_id for p in rows):
        p = db.get(LegalPackage, c.package_id)
        if p is not None:
            rows = [p, *rows]
    return list(rows)



# ------------------------------------------------------------------ рамочные договоры и спецификации к ним (D-168…D-170)

def frameworks_for(db: Session, cp_id: str, direction: str, own_entity_id: Optional[str] = None) -> list[Contract]:
    """Действующие и проектные рамочные договоры с контрагентом (для выбора в мастере пакета)."""
    q = select(Contract).where(Contract.is_framework.is_(True), Contract.cp_id == cp_id, Contract.direction == direction, Contract.doc_type == "contract",
                               Contract.status.notin_(("terminated", "closed")))
    if own_entity_id:
        q = q.where(Contract.own_entity_id == own_entity_id)
    return list(db.scalars(q.order_by(Contract.created_at.desc())).all())


def framework_specs(db: Session, fw: Contract) -> list[Contract]:
    return list(db.scalars(select(Contract).where(Contract.parent_id == fw.id, Contract.doc_type == "specification").order_by(Contract.created_at)).all())


def next_child_number(db: Session, parent: Contract, doc_type: str) -> str:
    n = len(db.scalars(select(Contract.id).where(Contract.parent_id == parent.id)).all()) + 1
    return f"{parent.number}/{'ДС' if doc_type == 'amendment' else 'СП'}-{n}"


def spec_for_deal(db: Session, fw: Contract, deal_id: str) -> Optional[Contract]:
    return db.scalar(select(Contract).where(Contract.parent_id == fw.id, Contract.doc_type == "specification", Contract.deal_id == deal_id))


def framework_summary(db: Session, fw: Contract) -> dict:
    """Спецификации рамочного договора: сколько, суммы по валютам, лимит (сумма договора) и остаток лимита."""
    specs = framework_specs(db, fw)
    by_cur: dict[str, float] = {}
    for x in specs:
        if x.amount is not None and x.status != "terminated":
            by_cur[x.currency or "RUB"] = round(by_cur.get(x.currency or "RUB", 0.0) + float(x.amount), 2)
    used = by_cur.get(fw.currency or "RUB", 0.0)
    limit = float(fw.amount) if fw.amount is not None else None
    other = sorted(k for k in by_cur if k != (fw.currency or "RUB"))
    return {"specs": len(specs), "signed": sum(1 for x in specs if x.status in LOCKED), "by_currency": by_cur, "limit": limit, "currency": fw.currency,
            "remaining": round(limit - used, 2) if limit is not None else None, "exceeded": limit is not None and used > limit + 0.005,
            "other_currencies": other}


def _upsert_spec(db: Session, pkg: LegalPackage, deal: Deal, fw: Optional[Contract], user_id: Optional[str]) -> Contract:
    """Пакет сделки → спецификация к рамочному договору (или обновление ещё не подписанной): цена, условия оплаты, сроки — из пакета."""
    if fw is None or not fw.is_framework:
        raise ValueError("Рамочный договор не найден")
    income = pkg.kind == "sale"
    snap = pkg.snapshot or {}
    totals = snap.get("totals") or {}
    lines, amount, cur = deal_client_terms(deal, db) if income else deal_factory_terms(deal, pkg.counterparty_id)
    if totals.get("amount") is not None and not income:
        amount, cur = float(totals["amount"]), totals.get("currency") or cur
    c = spec_for_deal(db, fw, deal.id)
    fresh = c is None
    if fresh:
        c = Contract(doc_type="specification", parent_id=fw.id, kind=fw.kind, direction=fw.direction, number=next_child_number(db, fw, "specification"),
                     own_entity_id=fw.own_entity_id, own_profile_id=fw.own_profile_id, own_bank_id=fw.own_bank_id, cp_kind=fw.cp_kind, cp_id=fw.cp_id,
                     cp_name=fw.cp_name, cp_inn=fw.cp_inn, cp_profile_id=fw.cp_profile_id, deal_id=deal.id, deal_ids=[deal.id],
                     subject=f"Спецификация к договору {fw.cp_number or fw.number}: сделка {deal.number}", penalties=list(fw.penalties or []),
                     liability_cap_pct=fw.liability_cap_pct, law=dict(fw.law or {}), curator_id=deal.manager_id, created_by=user_id, source="package",
                     status="draft", mirror_kind=fw.mirror_kind)
        db.add(c)
        if deal.id not in (fw.deal_ids or []):
            fw.deal_ids = [*(fw.deal_ids or []), deal.id]
    if c.status in LOCKED:
        c.package_id = c.package_id or pkg.id
        return c
    c.package_id = pkg.id
    c.amount, c.currency, c.payment_terms = amount, (cur or "RUB").upper(), lines
    if income:
        c.vat_mode, c.vat_rate = "included", sales_vat(db)     # D-147: сумма из расчёта — с НДС
    if not c.performance_terms:
        c.performance_terms = [{"code": "delivery" if income else "readiness", "title": "", "event": "contract", "offset_days": 0, "offset_kind": "calendar", "fixed_on": None,
                                "note": (snap.get("contract") or {}).get("delivery_term" if income else "production_term") or ""}]
    hist(c, user_id, "created" if fresh else "package", f"из юридического пакета v{pkg.version_no} — спецификация к рамочному договору {fw.number}")
    if fresh:
        hist(fw, user_id, "specification", f"спецификация {c.number}: сделка {deal.number}")
    return c
