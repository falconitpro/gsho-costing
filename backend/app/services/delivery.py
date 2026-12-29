"""Вкладка «Поставка» (логистика, этапы 5а–5б): исполнение рейсов после контракта.

Партия — единица расчёта и сроков; внутри неё рейсы (5б): машины одной позиции можно разнести по рейсам. Batch.delivery:
  machines — данные машин по единицам (зав. №, двигатель, строка перечня № 81, ДТ, trip_id — рейс машины);
  trips    — [{id, name, trip, milestones, docs, places, invoices}]:
    trip       — перевозчик, экспедитор, таможенный представитель, СВХ, номера CMR и ДТ, ТС и водитель;
    milestones — {key: {forecast, fact, note}}; при одном рейсе факт вех отгрузки, границы, выпуска и доставки — это факт
                 этапа исполнения; при нескольких — факт рейса, а этап партии отмечается, когда веху прошли все рейсы;
    places     — грузовые места рейса (упаковочный лист, графы 6–12 CMR);
    docs       — {code: {status, number, date, comment, version, check: {items, result}}};
    invoices   — счета перевозчика, экспедитора, представителя, СВХ и т. п.
Данные 5а (рейс = партия, ключи trip/milestones/… в корне) читаются как «Рейс 1».
Файлы — Attachment(entity="delivery", entity_id=batch.id, category="@<рейс>|<веха>|<документ>"); без «@» — первый рейс.
"""
from __future__ import annotations

import copy
import re
import uuid
from datetime import date, timedelta
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AcceptanceUnit, Attachment, Batch, Client, Deal, ExecutionStage, Factory, LegalEntity, LegalProfile, Position
from .logistics_kit import is_zip, kit_parent

# веха: (название, кто/где, этап исполнения, нужный документ, подсказка к документу)
MILESTONES: list[dict[str, Any]] = [
    {"key": "ready", "title": "Готово на заводе", "who": "завод", "stage": None, "docs": ["invoice", "packing_list"], "need": "инвойс и упаковочный лист завода"},
    {"key": "picked", "title": "Забрано с завода", "who": "перевозчик", "stage": "shipment", "docs": ["cmr"], "need": "CMR, подписанная при погрузке"},
    {"key": "export", "title": "Экспорт оформлен", "who": "экспортёр", "stage": None, "docs": ["export_decl"], "need": "экспортная декларация КНР"},
    {"key": "border", "title": "Граница пройдена", "who": "перевозчик", "stage": "border", "docs": ["cmr"], "need": "CMR с отметкой таможни"},
    {"key": "svh", "title": "Размещено на СВХ", "who": "склад", "stage": None, "docs": [], "need": "подтверждение приёма на СВХ"},
    {"key": "dt_filed", "title": "ДТ подана", "who": "таможенный представитель", "stage": None, "docs": ["dt"], "need": "ДТ с номером"},
    {"key": "release", "title": "Выпуск", "who": "таможня", "stage": "declaration", "docs": ["dt"], "need": "ДТ с решением о выпуске"},
    {"key": "dispatched", "title": "Вывезено с СВХ", "who": "перевозчик", "stage": None, "docs": [], "need": ""},
    {"key": "delivered", "title": "Вручено клиенту", "who": "клиент", "stage": "delivery", "docs": ["transfer_act"], "need": "подписанный акт и фото выгрузки"},
    {"key": "closed", "title": "Рейс закрыт", "who": "логист", "stage": None, "docs": [], "need": "счета и закрывающие документы"},
]
MS = {m["key"]: m for m in MILESTONES}

# документ: код, № реестра (06_documents_registry.md), название, кто оформляет, режим (gen — CRM формирует проект,
# check — получает и сверяет), группа (веха, к которой относится)
DOCS: list[dict[str, Any]] = [
    {"code": "customs_request", "no": 3, "title": "Запрос кода ТН ВЭД и платежей", "who": "логист → таможенный представитель", "mode": "gen", "group": "prep"},
    {"code": "conformity_app", "no": 4, "title": "Заявка на оценку соответствия", "who": "заявитель → орган по сертификации", "mode": "gen", "group": "prep"},
    {"code": "conformity_doc", "no": 5, "title": "ДС / СС с приложениями", "who": "заявитель / орган", "mode": "check", "group": "prep"},
    {"code": "forwarder_order", "no": 7, "title": "Поручение экспедитору", "who": "CRM → экспедитор", "mode": "gen", "group": "prep"},
    {"code": "carrier_order", "no": 8, "title": "Заявка перевозчику", "who": "CRM → перевозчик", "mode": "gen", "group": "prep"},
    {"code": "invoice", "no": 11, "title": "Коммерческий инвойс", "who": "завод", "mode": "check", "group": "ship"},
    {"code": "packing_list", "no": 12, "title": "Упаковочный лист", "who": "завод; перевод — CRM", "mode": "gen", "group": "ship"},
    {"code": "cmr", "no": 13, "title": "Инструкция перевозчику и проект CMR", "who": "отправитель и перевозчик", "mode": "gen", "group": "ship"},
    {"code": "export_decl", "no": 15, "title": "Экспортная декларация КНР", "who": "экспортёр", "mode": "check", "group": "ship"},
    {"code": "package_inventory", "no": 20, "title": "Опись пакета для таможенного представителя", "who": "CRM → представитель", "mode": "gen", "group": "customs"},
    {"code": "dt", "no": 21, "title": "ДТ с решением о выпуске", "who": "таможенный представитель", "mode": "check", "group": "customs"},
    {"code": "dts", "no": 22, "title": "ДТС-1", "who": "таможенный представитель", "mode": "check", "group": "customs"},
    {"code": "util_calc", "no": 23, "title": "Расчёт утилизационного сбора (№ 81)", "who": "CRM → представитель", "mode": "gen", "group": "customs"},
    {"code": "etrn_data", "no": 25, "title": "Данные для транспортной накладной РФ", "who": "CRM → оператор ЭДО", "mode": "gen", "group": "rf"},
    {"code": "transfer_act", "no": 28, "title": "Акт приёма-передачи", "who": "продавец и клиент", "mode": "gen", "group": "rf"},
    {"code": "epsm", "no": 29, "title": "Выписка ЭПСМ", "who": "уполномоченная организация", "mode": "check", "group": "rf"},
]
DOC = {d["code"]: d for d in DOCS}
GROUPS = [("prep", "Подготовка рейса"), ("ship", "Готовность и отгрузка"), ("customs", "Граница и таможня"), ("rf", "Доставка по РФ и передача")]
STATUSES = {"": "не начат", "draft": "проект сформирован", "sent": "отправлен", "received": "получен, не сверен", "checked": "сверен",
            "mismatch": "есть расхождения", "na": "не требуется"}
INVOICE_KINDS = {"freight": "Перевозка", "forwarding": "Экспедирование", "broker": "Таможенный представитель", "svh": "СВХ",
                 "customs": "Таможенные платежи", "util": "Утилизационный сбор", "certification": "Сертификация", "insurance": "Страхование",
                 "rf_delivery": "Доставка по РФ", "other": "Прочее"}
TRIP_FIELDS = ("carrier", "carrier_address", "forwarder", "broker", "svh", "customs_post", "vehicle", "trailer", "driver",
               "cmr_no", "cmr_date", "dt_no", "insurance_policy", "through_cmr", "special", "loading_window", "unloading_window", "invoice_no", "invoice_date")
MACHINE_FIELDS = ("serial", "engine_no", "engine_model", "engine_type", "power_kw", "displacement_cm3", "capacity_t", "manufactured", "util_list_code", "pin", "dt_no")
TRIP_KEYS = {"trip": dict, "milestones": dict, "docs": dict, "places": list, "invoices": list}
SHIPPED = "picked"      # после факта «Забрано с завода» состав рейса не меняется
PLACE_FIELDS = ("marks", "packaging", "contents", "position_id", "qty", "length_m", "width_m", "height_m", "net_kg", "gross_kg")


def _d(v) -> Optional[date]:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def data(b: Batch) -> dict:
    """Копия Batch.delivery в форме 5б; данные 5а — один рейс «Рейс 1»."""
    d = copy.deepcopy(b.delivery or {})
    if not d.get("trips"):
        t = {"id": "t1", "name": "Рейс 1"}
        for k, f in TRIP_KEYS.items():
            t[k] = d.pop(k, None) or f()
        d["trips"] = [t]
    for k in TRIP_KEYS:
        d.pop(k, None)
    d.setdefault("machines", [])
    for t in d["trips"]:
        for k, f in TRIP_KEYS.items():
            if not isinstance(t.get(k), f):
                t[k] = f()
    return d


def trip_of(d: dict, tid: str) -> Optional[dict]:
    return next((t for t in d["trips"] if t["id"] == tid), None)


def new_trip_id(d: dict) -> str:
    n = max([int(t["id"][1:]) for t in d["trips"] if t["id"][1:].isdigit()] or [0]) + 1
    return f"t{n}"


def multi(b: Batch) -> bool:
    return len(data(b)["trips"]) > 1


def trip_label(b: Batch, tid: str) -> str:
    d = data(b)
    t = trip_of(d, tid)
    return f"{b.name}, {t['name']}" if t and len(d["trips"]) > 1 else b.name


def batch_positions(deal: Deal, b: Batch) -> list[Position]:
    return [p for p in deal.positions if p.batch_id == b.id]


def trip_lines(db: Session, deal: Deal, b: Batch, tid: str, ms: Optional[list[dict]] = None) -> list[tuple[Position, int]]:
    """Позиции рейса и количество в рейсе: машины — по единицам рейса. ЗИП в комплекте: комплектов столько же, сколько машин, —
    делится вместе с машинами; иначе весь едет с машиной №1 своей позиции."""
    ms = ms if ms is not None else machines(db, deal, b)
    first = {(m["position_id"], m["unit_no"]): m["trip_id"] for m in ms}
    out = []
    for p in batch_positions(deal, b):
        if is_zip(p) and (kp := kit_parent(p, deal.positions)) is not None:
            if (p.qty or 1) == (kp.qty or 1):
                n = sum(1 for m in ms if m["position_id"] == kp.id and m["trip_id"] == tid)
                if n:
                    out.append((p, n))
            elif first.get((kp.id, 1)) == tid:
                out.append((p, p.qty or 1))
            continue
        n = sum(1 for m in ms if m["position_id"] == p.id and m["trip_id"] == tid)
        if n:
            out.append((p, n))
    return out


def trip_positions(db: Session, deal: Deal, b: Batch, tid: str, ms: Optional[list[dict]] = None) -> list[Position]:
    return [p for p, _ in trip_lines(db, deal, b, tid, ms)]


def _stages(db: Session, deal: Deal, b: Batch) -> dict[str, ExecutionStage]:
    rows = db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id, ExecutionStage.batch_id == b.id)).all()
    return {s.code: s for s in rows}


def _readiness_plan(db: Session, deal: Deal, pos: list[Position]) -> tuple[Optional[date], Optional[date]]:
    """Готовность на заводе по позициям рейса: (план — самая поздняя, факт — когда готовы все)."""
    ids = [p.id for p in pos]
    if not ids:
        return None, None
    rows = db.scalars(select(ExecutionStage).where(ExecutionStage.deal_id == deal.id, ExecutionStage.code == "readiness",
                                                   ExecutionStage.position_id.in_(ids))).all()
    acts = [s.actual_on for s in rows]
    plans = [s.refined_on or s.planned_on for s in rows if (s.refined_on or s.planned_on)]
    return (max(plans) if plans else None), (max(a for a in acts if a) if acts and all(acts) else None)


def milestones(db: Session, deal: Deal, b: Batch, tid: str) -> list[dict]:
    """Вехи рейса: план (от этапов исполнения или от сроков партии), прогноз логиста, факт, нужный документ, файлы."""
    st = _stages(db, deal, b)
    d = data(b)
    single = len(d["trips"]) == 1
    dm = (trip_of(d, tid) or {}).get("milestones") or {}
    rp = _readiness_plan(db, deal, trip_positions(db, deal, b, tid))
    plan: dict[str, Optional[date]] = {}
    plan["ready"] = rp[0]
    for k in ("picked", "border", "release", "delivered"):
        s = st.get(MS[k]["stage"])
        plan[k] = (s.refined_on or s.planned_on) if s else None
    if not plan["border"] and b.border_planned:
        plan["border"] = b.border_planned
    if not plan["picked"] and plan["border"]:
        plan["picked"] = plan["border"] - timedelta(days=b.transit_days or 0)
    if not plan["release"] and plan["border"]:
        plan["release"] = plan["border"] + timedelta(days=b.customs_days or 0)
    if not plan["delivered"] and plan["release"]:
        plan["delivered"] = plan["release"] + timedelta(days=b.rf_delivery_days or 5)
    plan["export"] = plan["picked"] + timedelta(days=max(1, (b.transit_days or 0) - 2)) if plan["picked"] else None
    plan["svh"] = plan["border"]
    plan["dt_filed"] = plan["border"] + timedelta(days=1) if plan["border"] else None
    plan["dispatched"] = plan["release"] + timedelta(days=1) if plan["release"] else None
    plan["closed"] = plan["delivered"] + timedelta(days=10) if plan["delivered"] else None
    files = attachments(db, b, tid)
    out = []
    for m in MILESTONES:
        s = st.get(m["stage"]) if m["stage"] else None
        own = dm.get(m["key"]) or {}
        fact = s.actual_on if (s and single) else _d(own.get("fact"))
        if m["key"] == "ready" and rp[1]:
            fact = fact or rp[1]
        if m["key"] == "border" and not fact and single:
            fact = b.border_actual
        fc = _d(own.get("forecast"))
        fl = [f for f in files if m["key"] in f["links"]]
        need = [DOC[c]["title"] for c in m["docs"] if not any(c in f["links"] for f in fl)]
        out.append({"key": m["key"], "title": m["title"], "who": m["who"], "plan": plan.get(m["key"]), "forecast": fc, "fact": fact,
                    "late": not fact and (fc or plan.get(m["key"])) is not None and (fc or plan[m["key"]]) < _today(),
                    "shift_days": (fc - plan[m["key"]]).days if fc and plan.get(m["key"]) else None,
                    "stage_id": s.id if s else None, "linked": bool(m["stage"]), "note": own.get("note", ""), "source": own.get("source", ""),
                    "stage_fact": s.actual_on if s else None,
                    "need": m["need"] if m["docs"] and need else ("" if m["docs"] else m["need"]), "files": fl})
    return out


def _today() -> date:
    from ..core.clock import today
    return today()


def shipped(db: Session, deal: Deal, b: Batch, tid: str) -> bool:
    """Рейс забран с завода — состав машин менять нельзя."""
    return any(m["key"] == SHIPPED and m["fact"] for m in milestones(db, deal, b, tid))


# ------------------------------------------------------------------ файлы

def _links(a: Attachment) -> list[str]:
    return [x for x in (a.category or "").split("|") if x and not x.startswith("@")]


def file_trip(a: Attachment, first: str) -> str:
    return next((x[1:] for x in (a.category or "").split("|") if x.startswith("@")), first)


def attachments(db: Session, b: Batch, tid: Optional[str] = None) -> list[dict]:
    first = data(b)["trips"][0]["id"]
    rows = db.scalars(select(Attachment).where(Attachment.entity == "delivery", Attachment.entity_id == b.id).order_by(Attachment.uploaded_at)).all()
    return [{"id": a.id, "name": a.file_name, "url": f"/api/files/{a.storage_path}", "links": _links(a), "comment": a.comment, "trip_id": file_trip(a, first),
             "generated": a.scan_status == "generated", "at": a.uploaded_at} for a in rows if tid is None or file_trip(a, first) == tid]


# ------------------------------------------------------------------ стороны и машины

def _profile(db: Session, kind: str, owner_id: Optional[str]) -> Optional[LegalProfile]:
    if not owner_id:
        return None
    rows = db.scalars(select(LegalProfile).where(LegalProfile.owner_kind == kind, LegalProfile.owner_id == owner_id, LegalProfile.is_active.is_(True))).all()
    return next((p for p in rows if p.is_default), rows[0] if rows else None)


def _party(p: Optional[LegalProfile], name: str = "", address: str = "", inn: str = "", country: str = "") -> dict:
    if p is None:
        return {"name": name, "name_en": "", "address": address, "inn": inn, "kpp": "", "ogrn": "", "country": country, "signatory": "", "signatory_position": ""}
    n = p.names or {}
    ru, en = n.get("ru") or {}, n.get("en") or {}
    return {"name": ru.get("full") or ru.get("short") or en.get("full") or name, "name_en": en.get("full") or "", "address": p.legal_address or p.actual_address or address,
            "inn": p.tax_number or inn, "kpp": p.kpp, "ogrn": p.reg_number, "country": p.country or country, "signatory": p.signatory_name, "signatory_position": p.signatory_position}


def parties(db: Session, deal: Deal, b: Batch) -> dict:
    ent = db.get(LegalEntity, deal.seller_entity_id) if deal.seller_entity_id else db.scalar(select(LegalEntity).where(LegalEntity.is_default_seller.is_(True)))
    own = _party(_profile(db, "own", ent.id if ent else None), ent.name if ent else "", "", "", ent.country if ent else "RU")
    cl = db.get(Client, deal.client_id)
    client = _party(_profile(db, "client", cl.id if cl else None), cl.name if cl else "", cl.address if cl else "", cl.inn if cl else "", "RU")
    fids = list(dict.fromkeys(p.factory_id for p in batch_positions(deal, b) if p.factory_id))
    f = db.get(Factory, fids[0]) if fids else None
    factory = _party(_profile(db, "factory", f.id if f else None), f.name if f else "", f.address if f else "", "", f.country if f else "CN")
    if f and not factory["name_en"]:
        factory["name_en"] = f.name
    info = deal.logistics_info or {}
    pickup = ((info.get("pickup") or {}).get(f.id) if f else "") or (f.address if f else "")
    return {"own": own, "client": client, "factory": factory, "pickup": pickup or "", "delivery": info.get("delivery_address") or "",
            "contract": deal.contract_number or "", "contract_date": deal.contract_signed_at, "factory_contract": deal.factory_contract_number or "",
            "factory_contract_date": deal.factory_contract_signed_at}


def machines(db: Session, deal: Deal, b: Batch, tid: Optional[str] = None) -> list[dict]:
    """Машины партии по единицам (или только рейса tid): из приёмки (зав. №, двигатель) и данных рейса; ЗИП в комплекте — не машина."""
    pos = batch_positions(deal, b)
    d = data(b)
    trips = {t["id"] for t in d["trips"]}
    first = d["trips"][0]["id"]
    stored = {(m.get("position_id"), int(m.get("unit_no") or 1)): m for m in d["machines"]}
    acc = {(u.position_id, u.unit_no): u for u in db.scalars(select(AcceptanceUnit).where(AcceptanceUnit.position_id.in_([p.id for p in pos] or ["-"]))).all()}
    out = []
    for p in pos:
        if is_zip(p) and kit_parent(p, deal.positions):
            continue
        lg = p.logistics or {}
        for n in range(1, max(1, p.qty or 1) + 1):
            s, u = stored.get((p.id, n)) or {}, acc.get((p.id, n))
            row = {"position_id": p.id, "unit_no": n, "designation": p.designation, "machine_type": p.machine_type, "model": p.model,
                   "trademark": p.trademark or "", "hs_code": lg.get("hs_code") or "", "util_applies": bool(lg.get("util_applies")),
                   "util_base_rate_rub": lg.get("util_base_rate_rub"), "util_coefficient": lg.get("util_coefficient"), "from_acceptance": [],
                   "trip_id": s.get("trip_id") if s.get("trip_id") in trips else first}
            for k in MACHINE_FIELDS:
                row[k] = s.get(k, "")
            if u:
                for k, uk in (("serial", "serial"), ("engine_no", "engine_no")):
                    if getattr(u, uk) and not row[k]:
                        row[k] = getattr(u, uk)
                        row["from_acceptance"].append(k)
            # ЗИП по одному на машину — у каждой; иначе весь комплект — у машины №1 (с ней и едет)
            row["kit"] = [f"{z.designation} × {1 if (z.qty or 1) == (p.qty or 1) else z.qty}"
                          for z in pos if is_zip(z) and (kp := kit_parent(z, deal.positions)) is not None and kp.id == p.id
                          and ((z.qty or 1) == (p.qty or 1) or n == 1)]
            out.append(row)
    return [m for m in out if tid is None or m["trip_id"] == tid]


def suggest_places(db: Session, deal: Deal, b: Batch, tid: str) -> list[dict]:
    """Места рейса по умолчанию: машина — одно место без упаковки; ЗИП в комплекте — ящик в рейсе машины №1 своей позиции."""
    ms = machines(db, deal, b)
    out = []
    for m in [x for x in ms if x["trip_id"] == tid]:
        out.append({"id": uuid.uuid4().hex[:8], "marks": m["serial"] or f"{m['model']} №{m['unit_no']}", "packaging": "без упаковки",
                    "contents": f"{m['machine_type']} {m['designation']}".strip() + (f", зав. № {m['serial']}" if m["serial"] else ""),
                    "position_id": m["position_id"], "qty": 1, "length_m": None, "width_m": None, "height_m": None, "net_kg": None, "gross_kg": None})
    for p, n in trip_lines(db, deal, b, tid, ms):
        if is_zip(p):
            out.append({"id": uuid.uuid4().hex[:8], "marks": f"{p.model} ЗИП", "packaging": "ящик", "contents": f"{p.designation} × {n}",
                        "position_id": p.id, "qty": 1, "length_m": None, "width_m": None, "height_m": None, "net_kg": None, "gross_kg": None})
    return out


def place_totals(places: list[dict]) -> dict:
    def s(k):
        return round(sum(float(x.get(k) or 0) for x in places), 3)
    vol = round(sum(float(x.get("length_m") or 0) * float(x.get("width_m") or 0) * float(x.get("height_m") or 0) for x in places), 3)
    return {"places": len(places), "net_kg": s("net_kg"), "gross_kg": s("gross_kg"), "volume_m3": vol,
            "incomplete": sum(1 for x in places if not x.get("gross_kg") or not x.get("length_m"))}


def batch_place_totals(b: Batch) -> dict:
    return place_totals([pl for t in data(b)["trips"] for pl in t["places"]])


def dt_numbers(trip: dict, ms: list[dict]) -> list[str]:
    """ДТ рейса: у машины может быть своя ДТ, иначе — ДТ рейса."""
    return list(dict.fromkeys(x for x in [*(m.get("dt_no") for m in ms), trip.get("dt_no")] if x))


# ------------------------------------------------------------------ документы

def applicable(code: str, deal: Deal, pos: list[Position], ms: list[dict], trip: dict) -> Optional[str]:
    """Пусто — документ нужен; иначе причина «не требуется»."""
    if not ms and not pos:
        return "в рейсе нет машин"
    conf = {((p.logistics or {}).get("conformity") or {}).get("type") for p in pos if not (is_zip(p) and kit_parent(p, deal.positions))}
    if code == "conformity_app" and conf and conf <= {"none", "ДС"}:
        return "по позициям — ДС или не требуется; заявка в орган нужна для СС"
    if code == "conformity_doc" and conf == {"none"}:
        return "документ соответствия не требуется"
    if code == "util_calc" and not any(m["util_applies"] for m in ms):
        return "утилизационный сбор по машинам рейса не начисляется"
    if code == "etrn_data" and trip.get("through_cmr"):
        return "сквозная CMR до клиента — накладная РФ не нужна"
    return None


def doc_rows(db: Session, deal: Deal, b: Batch, tid: str, ms_all: Optional[list[dict]] = None) -> list[dict]:
    t = trip_of(data(b), tid) or {}
    ms_all = ms_all if ms_all is not None else machines(db, deal, b)
    ms = [m for m in ms_all if m["trip_id"] == tid]
    pos = trip_positions(db, deal, b, tid, ms_all)
    files = attachments(db, b, tid)
    out = []
    for d in DOCS:
        st = dict(t.get("docs", {}).get(d["code"]) or {})
        na = applicable(d["code"], deal, pos, ms, t.get("trip") or {})
        fl = [f for f in files if d["code"] in f["links"]]
        status = st.get("status") or ""
        if not status and na:
            status = "na"
        if not status and fl:
            status = "draft" if d["mode"] == "gen" and all(f["generated"] for f in fl) else "received"
        if status in ("na", "checked"):
            action = ""
        elif d["mode"] == "gen":
            action = "generate" if status == "" else ("regenerate" if status == "draft" else "open")
        else:
            action = "check" if fl or status in ("received", "mismatch") else "attach"
        out.append({**d, "status": status, "status_title": STATUSES.get(status, status), "na_reason": na or "", "number": st.get("number", ""),
                    "date": st.get("date"), "comment": st.get("comment", ""), "version": st.get("version", 0), "files": fl, "action": action,
                    "check": st.get("check") or None, "todo": action in ("generate", "check", "attach", "regenerate")})
    return out


# ------------------------------------------------------------------ сверка входящих

def _fmt(v: Any) -> str:
    if v is None or v == "":
        return "—"
    if isinstance(v, float):
        return f"{v:,.2f}".replace(",", " ").replace(".00", "")
    if isinstance(v, date):
        return v.strftime("%d.%m.%Y")
    return str(v)


def check_template(db: Session, deal: Deal, b: Batch, tid: str, code: str) -> list[dict]:
    """Строки сверки входящего документа: что ожидаем по данным CRM для рейса; фактическое значение вносит логист."""
    ms_all = machines(db, deal, b)
    ms = [m for m in ms_all if m["trip_id"] == tid]
    lines = trip_lines(db, deal, b, tid, ms_all)
    pos = [p for p, _ in lines]
    t = trip_of(data(b), tid) or {}
    trip = t.get("trip") or {}
    tot = place_totals(t.get("places") or [])
    serials = ", ".join(m["serial"] for m in ms if m["serial"]) or "—"
    models = ", ".join(dict.fromkeys(f"{p.designation} × {n}" for p, n in lines)) or "—"
    plan = {m["key"]: m for m in milestones(db, deal, b, tid)}
    if code == "invoice":
        cur = {p.currency for p in pos}
        amount = sum(float(p.unit_price or 0) * n for p, n in lines)
        rows = [("number", "Номер и дата инвойса", "внесите"), ("seller", "Продавец", parties(db, deal, b)["factory"]["name"]),
                ("amount", "Сумма", f"{_fmt(amount)} {'/'.join(cur)}"), ("models", "Модели и количество", models),
                ("serials", "Заводские номера", serials), ("contract", "Ссылка на контракт", deal.factory_contract_number or "—")]
    elif code == "conformity_doc":
        conf = [((p.logistics or {}).get("conformity") or {}) for p in pos if not is_zip(p)]
        rows = [("number", "Номер документа", "внесите"), ("type", "Вид и схема", ", ".join(dict.fromkeys(f"{c.get('type') or '—'} {c.get('scheme') or ''}".strip() for c in conf)) or "—"),
                ("valid", "Действует до (не раньше выпуска)", _fmt(plan["release"]["forecast"] or plan["release"]["plan"])),
                ("scope", "Модели в области действия", models), ("applicant", "Заявитель", parties(db, deal, b)["own"]["name"] or "—"),
                ("reg", "Технический регламент", "ТР ТС 010/2011")]
    elif code == "export_decl":
        rows = [("number", "Номер декларации", "внесите"), ("places", "Количество мест", _fmt(tot["places"])),
                ("gross", "Брутто, кг", _fmt(tot["gross_kg"])), ("models", "Товар и количество", models)]
    elif code == "dt":
        hs = ", ".join(dict.fromkeys(f"{p.designation}: {(p.logistics or {}).get('hs_code') or '—'}" for p in pos if not (is_zip(p) and kit_parent(p, deal.positions)))) or "—"
        rows = [("number", "Номер ДТ", ", ".join(dt_numbers(trip, ms)) or "внесите"), ("release", "Дата выпуска", "внесите"), ("hs", "Коды ТН ВЭД по товарам", hs),
                ("models", "Товары и количество", models), ("serials", "Заводские номера", serials), ("payments", "Пошлина, НДС, сбор за ДТ", "сверить с расчётом")]
    elif code == "dts":
        rows = [("method", "Метод определения стоимости", "1 — по стоимости сделки"), ("value", "Таможенная стоимость", "сверить с ДТ")]
    elif code == "epsm":
        rows = [("number", "Номера выписок ЭПСМ", "внесите"), ("status", "Статус", "действующий"), ("serials", "Заводской номер (PIN) по машинам", serials)]
    else:
        rows = []
    saved = {i.get("key"): i for i in (((t.get("docs") or {}).get(code) or {}).get("check") or {}).get("items", [])}
    return [{"key": k, "label": lbl, "expected": exp, "actual": (saved.get(k) or {}).get("actual", ""), "result": (saved.get(k) or {}).get("result", "")}
            for k, lbl, exp in rows]


# ------------------------------------------------------------------ счета

def invoice_plan(db: Session, deal: Deal, b: Batch, tid: str) -> dict[str, dict]:
    """План по статьям счетов рейса: расчёт партии × доля машин рейса (суммы на 1 машину × машин рейса)."""
    it = b.items or {}
    ms_all = machines(db, deal, b)
    units_all = len(ms_all) or 1
    units = sum(1 for m in ms_all if m["trip_id"] == tid)
    share = units / units_all
    k = units if it.get("per_unit") else share
    out: dict[str, dict] = {}
    d2d = it.get("door_to_door") or {}
    if d2d.get("amount"):
        out["freight"] = {"amount": round(float(d2d["amount"]) * k, 2), "currency": d2d.get("currency") or "CNY"}
    else:
        fr = it.get("intl_freight") or {}
        if fr.get("amount"):
            out["freight"] = {"amount": round(float(fr["amount"]) * k, 2), "currency": fr.get("currency") or "CNY"}
        if it.get("rf_delivery_rub"):
            out["rf_delivery"] = {"amount": round(float(it["rf_delivery_rub"]) * k, 2), "currency": "RUB"}
    if it.get("broker_rub"):
        out["broker"] = {"amount": round(float(it["broker_rub"]) * k, 2), "currency": "RUB"}
    util = sum(float((m_pos.logistics or {}).get("util_fee_rub") or 0) * n for m_pos, n in trip_lines(db, deal, b, tid, ms_all))
    if util:
        out["util"] = {"amount": round(util, 2), "currency": "RUB"}
    return out


def invoices_view(db: Session, deal: Deal, b: Batch, tid: str) -> dict:
    inv = [dict(i) for i in (trip_of(data(b), tid) or {}).get("invoices", [])]
    plan = invoice_plan(db, deal, b, tid)
    kinds = list(dict.fromkeys([*plan.keys(), *[i.get("kind") or "other" for i in inv]]))
    summary = []
    for k in kinds:
        rows = [i for i in inv if (i.get("kind") or "other") == k]
        cur = (plan.get(k) or {}).get("currency") or (rows[0].get("currency") if rows else "RUB")
        same = [i for i in rows if (i.get("currency") or "RUB") == cur]
        summary.append({"kind": k, "title": INVOICE_KINDS.get(k, k), "currency": cur, "plan": (plan.get(k) or {}).get("amount"),
                        "invoiced": round(sum(float(i.get("amount") or 0) for i in same), 2),
                        "paid": round(sum(float(i.get("amount") or 0) for i in same if i.get("paid_on")), 2),
                        "other_currency": len(rows) - len(same)})
    today = _today()
    for i in inv:
        i["overdue"] = bool(i.get("due") and not i.get("paid_on") and _d(i["due"]) and _d(i["due"]) < today)
    return {"invoices": inv, "summary": summary, "kinds": INVOICE_KINDS}


def number_ok(v: str) -> bool:
    return bool(re.fullmatch(r"[\w\-/\. №]{1,64}", v or "", flags=re.UNICODE))
