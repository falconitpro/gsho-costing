"""D-262: контрагент банковской операции по ИНН из выписки — клиент или поставщик из справочника «Контрагенты».

Связь живёт через ИНН: операция хранит ИНН другой стороны, карточка находится по нему при каждом показе. Поэтому контрагент,
заведённый позже, сразу «подхватывается» у всех прежних операций с тем же ИНН — без ручной перепривязки.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

_INN = re.compile(r"ИНН[\s:№]*(\d{12}|\d{10})(?!\d)", re.I)


_INN_KPP = re.compile(r"ИНН\s*/\s*КПП[\s:№]*(\d{12}|\d{10})(?!\d)", re.I)


def inn_of(*texts: str) -> str:
    """ИНН другой стороны; «000000000000» (так банк пишет физлицо без ИНН) — ИНН не указан (D-346)."""
    inn = _inn_of(*texts)
    return inn if inn.strip("0") else ""


def _inn_of(*texts: str) -> str:
    """ИНН из отдельного поля (цифры 10 или 12; «7707083893/770701001» — ИНН/КПП) или из текста вида «ООО Ромашка (ИНН 7701234567)».
    Первый аргумент — значение колонки ИНН (если есть), остальные — текст с наименованием."""
    for n, t in enumerate(texts):
        t = (t or "").strip()
        if not t:
            continue
        if n == 0 and re.fullmatch(r"[\d\s/\\,;.-]+", t):   # колонка ИНН: «7707083893», «7707 083893», «7707083893/770701001»
            digits = re.sub(r"\s", "", t)
            m = re.match(r"(\d{12}|\d{10})(?!\d)", re.split(r"[/\\,;]", digits)[0])
            if m:
                return m.group(1)
        digits = re.sub(r"\D", "", t)
        if len(digits) in (10, 12) and re.fullmatch(r"[\d\s]+", t):
            return digits
        m = _INN_KPP.search(t) or _INN.search(t)
        if m:
            return m.group(1)
    return ""


def index(db: Session, inns: Iterable[str]) -> dict[str, dict]:
    """{ИНН: {"client": {...} | None, "factory": {...} | None}} — одним запросом на справочник."""
    from ...models import Client, Counterparty, Factory
    keys = sorted({i for i in inns if i})
    out: dict[str, dict] = {i: {"client": None, "factory": None, "other": None} for i in keys}
    if not keys:
        return out
    for c in db.scalars(select(Client).where(Client.inn.in_(keys))).all():
        out[c.inn]["client"] = {"kind": "client", "id": c.id, "name": c.name, "archived": c.is_active is False,
                                "url": f"/legal?tab=counterparties&type=clients&client={c.id}"}
    for f in db.scalars(select(Factory).where(Factory.inn.in_(keys))).all():
        out[f.inn]["factory"] = {"kind": "factory", "id": f.id, "name": f.short_name or f.name, "archived": f.is_active is False,
                                 "pending": f.approval_status == "pending", "url": f"/legal?tab=counterparties&type=suppliers&factory={f.id}"}
    from ..counterparty_groups import titles   # D-265: прочие контрагенты с группами
    t = titles(db)
    for o in db.scalars(select(Counterparty).where(Counterparty.inn.in_(keys))).all():
        out[o.inn]["other"] = {"kind": "other", "id": o.id, "name": o.name, "archived": o.is_active is False, "group": o.group,
                               "group_title": t.get(o.group, o.group), "review": bool(o.needs_review), "url": f"/legal?tab=counterparties&type=other&cp={o.id}"}
    return out


def pick(entry: Optional[dict], direction: str) -> Optional[dict]:
    """Поступление — сначала клиент, списание — сначала поставщик; если есть только один из двух — он."""
    if not entry:
        return None
    first, second = ("client", "factory") if direction != "out" else ("factory", "client")
    have = [e for e in (entry.get(first), entry.get(second), entry.get("other")) if e]
    return next((e for e in have if not e.get("archived")), have[0] if have else None)   # D-346: после смены типа — действующая карточка


# ------------------------------------------------------------------ D-346: кто на другой стороне операции

_FX = re.compile(r"^\s*\{\s*VO\s*\d+", re.I)                 # код валютной операции в назначении платежа
_PAYEE = re.compile(r"(?:\bполучатель|\bbeneficiary)\s*:?\s*(?P<name>[^,;]{3,120}?)\s*(?=[,;]|\bр/с|\bINN\b|\bИНН\b|$)", re.I)
_FX_TAX = re.compile(r"\bINN\b[\s:№]*(\d{8,20})\b", re.I)                       # налоговый номер страны получателя, не российский ИНН
_FX_ACC = re.compile(r"(?:\bр/с|\baccount|\bacc\.?)[\s:№]*([A-Z]{0,2}\d[A-Z0-9]{7,33})\b", re.I)
_FX_SWIFT = re.compile(r"\bSWIFT\b[\s:]*([A-Z]{6}[A-Z0-9]{2,5})\b", re.I)
_TAIL = re.compile(r"\s*\bР/С\s*\d{20}\b.*$", re.I | re.S)      # «… Р/С 4070… в Банк ВТБ (ПАО) г Москва»
_IP = re.compile(r"\bИП\b|индивидуальн\w*\s+предприним|крестьянск\w*\s+\(?фермерск|\bКФХ\b", re.I)
_FORMS = {"ооо", "осоо", "оао", "зао", "ао", "пао", "llc", "ltd", "co", "ooo"}


def clean_name(name: str) -> str:
    """Наименование из выписки без «(ИНН …)», «ИНН/КПП …» и хвоста «Р/С … в Банк …»."""
    s = re.sub(r"\(?\s*ИНН(?:\s*/\s*КПП)?[\s:№]*\d{10,12}(?:\s*/\s*\d{9})?\s*\)?", " ", name or "", flags=re.I)
    return re.sub(r"\s{2,}", " ", _TAIL.sub("", s)).strip(" ,;")


def name_key(name: str) -> str:
    words = re.sub(r"[^\w\s]", " ", clean_name(name).lower().replace("ё", "е")).split()
    return " ".join(w for w in words if w not in _FORMS)


def is_fx(purpose: str) -> bool:
    return bool(_FX.search(purpose or ""))


def fx_payee(purpose: str) -> str:
    """Настоящий получатель валютного перевода — в назначении; в поле «Получатель» стоит банк-посредник со своим ИНН."""
    m = _PAYEE.search(purpose or "") if is_fx(purpose) else None
    return m.group("name").strip() if m else ""


def is_person(inn: str, name: str) -> bool:
    """12 знаков и нет «ИП» в наименовании — физлицо: выплаты сотрудникам и подотчётным, карточка не нужна."""
    return len(inn) == 12 and not _IP.search(name or "")


def own_inns(db: Session) -> set[str]:
    """ИНН компаний группы: из профилей и из реквизитов, с которых ведутся их счета."""
    from .plan_pnl import _own_inns
    return _own_inns(db)


def _own_names(db: Session) -> dict[str, str]:
    from ...models import LegalEntity, LegalProfile
    ents = {e.id: e.name for e in db.scalars(select(LegalEntity)).all()}
    out = {name_key(n): n for n in ents.values() if name_key(n)}
    for p in db.scalars(select(LegalProfile).where(LegalProfile.owner_kind == "own")).all():
        for lang in (p.names or {}).values():
            for v in (lang or {}).values() if isinstance(lang, dict) else ():
                if name_key(v or ""):
                    out.setdefault(name_key(v), ents.get(p.owner_id) or v)
    return out


def fx_party(purpose: str, name: str) -> Optional[dict]:
    """Иностранный контрагент валютной операции {VO…}: {name, tax, account, swift} из назначения. Нет получателя в назначении — сторона из
    выписки, если это не банк. ИНН из выписки не берётся: у исходящих переводов это ИНН банка-посредника."""
    from ..counterparty_groups import is_bank
    if not is_fx(purpose):
        return None
    who = fx_payee(purpose) or ("" if is_bank(clean_name(name)) else clean_name(name))
    if not name_key(who):
        return None
    one = lambda rx: m.group(1) if (m := rx.search(purpose)) else ""   # noqa: E731
    return {"name": who[:255], "tax": one(_FX_TAX), "account": one(_FX_ACC).upper(), "swift": one(_FX_SWIFT).upper()}


def foreign_index(db: Session) -> dict[str, dict]:
    """Прочие контрагенты-иностранцы по налоговому номеру, счёту и наименованию; архивные — тоже: заново не создаются."""
    from ...models import Counterparty
    out: dict[str, dict] = {"tax": {}, "account": {}, "name": {}}
    for c in db.scalars(select(Counterparty).where(Counterparty.is_foreign.is_(True)).order_by(Counterparty.is_active.desc(), Counterparty.created_at)).all():
        for k, v in (("tax", c.tax_number), ("account", (c.bank_details or {}).get("account") or ""), ("name", name_key(c.name))):
            if v:
                out[k].setdefault(v, c)
    return out


def foreign_card(idx: dict[str, dict], who: dict):
    return idx["tax"].get(who["tax"]) or idx["account"].get(who["account"]) or idx["name"].get(name_key(who["name"]))


def named_index(db: Session) -> dict[str, tuple[str, object]]:
    """Клиенты и поставщики по наименованию — для валютных операций, где российского ИНН нет. Поставщик важнее."""
    from ...models import Client, Factory
    out: dict[str, tuple[str, object]] = {}
    for kind, model in (("factory", Factory), ("client", Client)):
        for o in db.scalars(select(model).order_by(model.is_active.desc())).all():
            for n in {name_key(o.name), name_key(getattr(o, "short_name", "") or "")} - {""}:
                out.setdefault(n, (kind, o))
    return out


def skip_reason(inn: str, name: str, purpose: str, own: set[str], own_names: dict[str, str]) -> str:
    """Почему по операции карточка не создаётся сама: own | person | no_inn | fx (получатель не указан); пусто — создаётся."""
    from ...adapters.company_registry import inn_valid
    if is_fx(purpose):
        who = fx_party(purpose, name)
        return "fx" if who is None else "own" if name_key(who["name"]) in own_names else ""
    if inn and (inn in own or name_key(name) in own_names):
        return "own"
    if not inn or not inn_valid(inn):
        return "no_inn"
    return "person" if is_person(inn, name) else ""


def resolve(db: Session, items: list[dict], name_field: str = "counterparty") -> list[dict]:
    """Для каждой операции: {match — карточка или None, skip — почему карточка не создаётся сама, payee — иностранный контрагент {VO…}}."""
    from ..counterparty_groups import titles
    idx = index(db, ((x.get("counterparty_inn") or "") for x in items))
    own, names = own_inns(db), _own_names(db)
    fx = any(is_fx(x.get("purpose") or "") for x in items)
    foreign, named, t = (foreign_index(db), named_index(db), titles(db)) if fx else ({}, {}, {})
    out = []
    for x in items:
        inn, name, purpose = x.get("counterparty_inn") or "", x.get(name_field) or "", x.get("purpose") or ""
        skip, who = skip_reason(inn, name, purpose, own, names), fx_party(purpose, name)
        if is_fx(purpose):   # ИНН банка-посредника с карточкой не сопоставляется: под ним идут разные получатели
            m, k = None, name_key(who["name"]) if who else ""
            c = foreign_card(foreign, who) if who else None
            if who and k in names:
                m = {"kind": "own", "id": "", "name": names[k], "url": "", "archived": False}
            elif who and k in named and not (named[k][1].is_active is False and c is not None and c.is_active):
                kind, o = named[k]
                m = {"kind": kind, "id": o.id, "name": getattr(o, "short_name", "") or o.name, "archived": o.is_active is False,
                     "url": f"/legal?tab=counterparties&type=suppliers&factory={o.id}" if kind == "factory" else f"/legal?tab=counterparties&type=clients&client={o.id}"}
                if kind == "factory":
                    m["pending"] = o.approval_status == "pending"
            elif c is not None:
                m = {"kind": "other", "id": c.id, "name": c.name, "archived": c.is_active is False, "group": c.group, "group_title": t.get(c.group, c.group),
                     "foreign": True, "review": bool(c.needs_review), "url": f"/legal?tab=counterparties&type=other&cp={c.id}"}
            out.append({"match": m, "skip": skip, "payee": who["name"] if who else ""})
            continue
        m = pick(idx.get(inn), x.get("direction") or "")
        if m is None and skip == "own":
            m = {"kind": "own", "id": "", "name": names.get(name_key(name)) or clean_name(name), "url": "", "archived": False}
        out.append({"match": m, "skip": skip, "payee": ""})
    return out
