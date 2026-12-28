"""D-263: договор из назначения платежа банковской выписки.

1. Распознавание: «по договору № 45-П от 14.03.2026», «дог. 45-П», «по контракту 2026-CN-15», «согл. № 7», «спец. № 3 к дог. № 45-П»,
   «по договору от 14.03.2026». Достаточно номера или даты. Правила, без ИИ: быстро, бесплатно и проверяемо.
   Счета, УПД и акты договором не считаются; налоги и взносы (КБК, ИФНС, УФК) пропускаются.
2. Сверка с реестром: ИНН контрагента + номер (номер контрагента или наш внутренний) + дата.
   found — найден точно; maybe — похожий (номер совпал, дата другая; или по дате у контрагента один договор); missing — нет в реестре.
3. Решение по строке (в пакете импорта): link — это найденный/выбранный договор; later — «Позже»; not_contract — «Это не договор»;
   create — договор внесён сейчас. При проведении: без решения или «Позже» — договор вносится сам с отметкой «не подтверждён»
   (один на все платежи с той же ссылкой), ответственному — напоминание (services/finance/contract_refs.check_unconfirmed).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ...models import Contract, User

MONTHS = {"января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6, "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}
_DATE = r"\d{1,2}[./]\d{1,2}[./]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+(?:" + "|".join(MONTHS) + r")\s+\d{4}"
_KW = r"(?<![А-Яа-яЁёA-Za-z])(?:договор[а-яё]*|дог\.|дог-р|д-р|дог(?=\s*№)|контракт[а-яё]*|соглашени[а-яё]*|согл\.)"
_QUAL = (r"(?:\s+(?:поставки|подряда|оказания\s+услуг|возмездного\s+оказания\s+услуг|на\s+оказание\s+услуг|купли-продажи|аренды|займа|"
         r"транспортной\s+экспедиции|перевозки|комиссии|агентский|агентского))?")
_NUM = r"(?:\s*(?:№|N|No\.?|#)\s*|\s+)(?P<num>(?=[\w\-/.]*\d)[A-Za-zА-Яа-яЁё0-9][\w\-/.]*[A-Za-zА-Яа-яЁё0-9])"
_ON = r"(?:\s*,?\s*от\s*(?P<on>" + _DATE + r")(?:\s*г\.?)?)?"
RX_NUM = re.compile(_KW + _QUAL + _NUM + _ON, re.I)
# Буквенный номер без цифр — только при явном знаке номера. Без него
# обычные слова после «по договору» не должны превращаться в ссылку.
_ALPHA_NUM = r"\s*(?:№|#)\s*(?P<num>[A-Za-zА-Яа-яЁё]+(?:[-/._][A-Za-zА-Яа-яЁё]+)*)(?![\w/-]|\.\w)"
RX_ALPHA_NUM = re.compile(_KW + _QUAL + _ALPHA_NUM + _ON, re.I)
RX_DATE_ONLY = re.compile(_KW + _QUAL + r"\s+от\s*(?P<on>" + _DATE + r")", re.I)
SKIP = re.compile(r"\bКБК\b|ИФНС|\bУФК\b|страховые взносы|налог на|НДФЛ", re.I)
_LOOK = str.maketrans("АВЕКМНОРСТХУ", "ABEKMHOPCTXY")


def _date(v: str) -> Optional[date]:
    v = (v or "").strip()
    m = re.fullmatch(r"(\d{1,2})\s+([а-я]+)\s+(\d{4})", v.lower())
    if m and m.group(2) in MONTHS:
        try:
            return date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1)))
        except ValueError:
            return None
    for fmt in ("%d.%m.%Y", "%d/%m/%Y", "%d.%m.%y", "%d/%m/%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


def norm(number: str) -> str:
    """«№ 45-П», «45/П», «45 п» → «45P»: без пробелов и разделителей, заглавные, похожие кириллица/латиница сведены."""
    return re.sub(r"[\s\-/_.№#]", "", (number or "").upper()).translate(_LOOK)


def parse(purpose: str) -> Optional[dict]:
    """Первая ссылка на договор в назначении платежа: {number, on (ISO|None), raw} или None."""
    text = purpose or ""
    if not text.strip() or SKIP.search(text):
        return None
    numeric, alphabetic = RX_NUM.search(text), RX_ALPHA_NUM.search(text)
    # Берём самую раннюю явно найденную ссылку, в т.ч. буквенную.
    m = min((m for m in (numeric, alphabetic) if m), key=lambda m: m.start(), default=None)
    if m:
        num = m.group("num").strip(".-/")
        on = _date(m.group("on") or "")
        if _date(num):                      # «по договору 14.03.2026» — это дата, а не номер
            return {"number": "", "on": _date(num).isoformat(), "raw": m.group(0).strip()}
        return {"number": num[:64], "on": on.isoformat() if on else None, "raw": m.group(0).strip()[:200]}
    m = RX_DATE_ONLY.search(text)
    if m and _date(m.group("on")):
        return {"number": "", "on": _date(m.group("on")).isoformat(), "raw": m.group(0).strip()[:200]}
    return None


def _brief(c: Contract) -> dict:
    return {"id": c.id, "number": c.number, "cp_number": c.cp_number, "signed_on": c.signed_on.isoformat() if c.signed_on else None,
            "unconfirmed": bool(c.unconfirmed), "status": c.status, "url": f"/legal?tab=contracts&open={c.id}"}


def _pool(db: Session, inn: str) -> list[Contract]:
    """Договоры контрагента с этим ИНН: по ИНН в договоре или по карточке клиента/поставщика с этим ИНН."""
    from ...models import Client, Factory
    if not inn:
        return []
    ids = [x for x in db.scalars(select(Client.id).where(Client.inn == inn)).all()] + [x for x in db.scalars(select(Factory.id).where(Factory.inn == inn)).all()]
    conds = [Contract.cp_inn == inn] + ([Contract.cp_id.in_(ids)] if ids else [])
    return list(db.scalars(select(Contract).where(or_(*conds), Contract.status != "cancelled", Contract.doc_type == "contract")).all())


def match(db: Session, inn: str, ref: Optional[dict]) -> Optional[dict]:
    """Сверка ссылки с реестром: {status: found|maybe|missing, ref, contract?, candidates?}."""
    if not ref:
        return None
    pool = _pool(db, inn)
    n = norm(ref.get("number") or "")
    on = date.fromisoformat(ref["on"]) if ref.get("on") else None
    if n:
        by_num = [c for c in pool if n in (norm(c.cp_number), norm(c.number))]
        if not by_num:   # наш внутренний номер («К-RU-2026-001») — однозначен и без ИНН
            ids = [cid for cid, num in db.execute(select(Contract.id, Contract.number).where(Contract.status != "cancelled", Contract.doc_type == "contract")).all()
                   if norm(num) == n]
            by_num = [db.get(Contract, cid) for cid in ids[:5]]
        exact = [c for c in by_num if on is None or c.signed_on is None or c.signed_on == on]
        if len(exact) == 1:
            return {"status": "found", "ref": ref, "contract": _brief(exact[0])}
        if by_num:
            return {"status": "maybe", "ref": ref, "candidates": [_brief(c) for c in by_num[:5]],
                    "why": "номер совпал, дата другая" if not exact else "несколько договоров с этим номером"}
    if on:
        same_day = [c for c in pool if c.signed_on == on]
        if len(same_day) == 1 and not n:
            return {"status": "maybe", "ref": ref, "candidates": [_brief(same_day[0])], "why": "у контрагента один договор с этой датой"}
    return {"status": "missing", "ref": ref}


def key(inn: str, ref: dict) -> str:
    """Ключ «одного договора» в выписке: ИНН + номер (или дата, если номера нет)."""
    return f"{inn}|{norm(ref.get('number') or '') or ref.get('on') or ''}"


# ------------------------------------------------------------------ внесение в реестр

def responsible(db: Session, cp_kind: str, cp_id: Optional[str], uploader_id: str) -> str:
    """Ответственный (решение владельца 04.12): клиент — его менеджер; поставщик и прочие — кто загрузил выписку; нет — юрист."""
    from ...models import Client
    if cp_kind == "client" and cp_id:
        cl = db.get(Client, cp_id)
        if cl and cl.manager_id:
            u = db.get(User, cl.manager_id)
            if u and u.is_active:
                return u.id
    if uploader_id:
        return uploader_id
    lawyer = next((u for u in db.scalars(select(User).where(User.is_active.is_(True))).all() if "lawyer" in (u.roles or [])), None)
    return lawyer.id if lawyer else uploader_id


def register(db: Session, user_id: str, *, inn: str, cp_name: str, direction: str, number: str, on: Optional[date], own_entity_id: Optional[str],
             kind: str = "", subject: str = "", amount: Optional[float] = None, currency: str = "RUB", confirmed_now: bool = False,
             note: str = "", fx_row: Optional[dict] = None) -> tuple[Contract, bool]:
    """Договор из выписки в реестр. Существующий с тем же ИНН и номером (или датой) — возвращается он, дубль не создаётся."""
    from ...models import LegalEntity
    from .. import legal_contracts as svc
    from . import counterparties as cps
    ref = {"number": number, "on": on.isoformat() if on else None}
    found = match(db, inn, ref)
    if found and found["status"] == "found":
        return db.get(Contract, found["contract"]["id"]), False
    if found and found["status"] == "maybe" and not number:   # ссылка только по дате: тот же неподтверждённый договор из прошлой выписки
        same = [x for x in found.get("candidates", []) if x["unconfirmed"] and not x["cp_number"]]
        if len(same) == 1:
            return db.get(Contract, same[0]["id"]), False
    entry = cps.pick(cps.index(db, [inn]).get(inn), "in" if direction == "income" else "out") if inn else None
    if fx_row and cps.is_fx(fx_row.get("purpose") or ""):   # D-346: ИНН в строке — банка-посредника; контрагент — из назначения
        w = cps.resolve(db, [fx_row])[0]
        entry, cp_name = w["match"] if w["match"] and w["match"]["kind"] != "own" else None, w["payee"] or cp_name
    cp_kind, cp_id = (entry["kind"], entry["id"]) if entry else ("other", None)
    if not kind or kind not in svc.KINDS:
        kind = "client_supply" if direction == "income" and cp_kind == "client" else "supplier" if cp_kind == "factory" else "other"
    ent = db.get(LegalEntity, own_entity_id) if own_entity_id else svc.default_entity(db)
    today = svc.msk_today()
    num, seq = svc.next_number(db, ent, direction, today)
    cur = responsible(db, cp_kind, cp_id, user_id)
    c = Contract(kind=kind, direction=direction, number=num, seq=seq, created_by=user_id, curator_id=cur, status="active", source="bank_statement",
                 doc_type="contract", cp_kind=cp_kind, cp_id=cp_id, cp_name=(entry["name"] if entry else cp_name)[:255], cp_inn=inn or "",
                 cp_number=(number or "")[:128], signed_on=on, own_entity_id=ent.id if ent else None, subject=subject or "", amount=amount,
                 currency=currency or "RUB", unconfirmed=True, unconfirmed_since=today, penalties=[], payment_terms=[],
                 law={"claim_days": 30, "pre_trial": True}, notes=note or "")
    svc.hist(c, user_id, "created", "из банковской выписки — реквизиты не подтверждены" + (", внесён вручную из строки выписки" if confirmed_now else ""))
    db.add(c)
    db.flush()
    return c, True


def notify_registered(db: Session, contracts: list[Contract]) -> None:
    """Ответственному и юристам: «Заполните договор и приложите скан» — одним сообщением на договор."""
    from .. import legal_contracts as svc
    lawyers = [u.id for u in svc.role_users(db, "lawyer")]
    for c in contracts:
        svc.notify_users(db, c, [c.curator_id or "", *lawyers],
                         f"Договор {c.cp_number or c.number} ({svc.cp_display(db, c)}) внесён из банковской выписки — заполните реквизиты и приложите скан")


# ------------------------------------------------------------------ напоминания: 3 рабочих дня — ответственному, 7 — ЗГД

REMIND_DAYS, ESCALATE_DAYS = 3, 7


def due_dates(db: Session, c: Contract) -> tuple[date, date]:
    from .. import legal_contracts as svc
    cal = svc.work_calendar(db)
    start = c.unconfirmed_since or (c.created_at.date() if c.created_at else svc.msk_today())
    return cal.add_working_days(start, REMIND_DAYS), cal.add_working_days(start, ESCALATE_DAYS)


def check_unconfirmed(db: Session, today: Optional[date] = None) -> int:
    """Ежедневно: срок вышел — напоминание ответственному (и повтор раз в 2 рабочих дня); 7 рабочих дней — ЗГД."""
    from .. import legal_contracts as svc
    today = today or svc.msk_today()
    cal = svc.work_calendar(db)
    n = 0
    gds = [u.id for u in svc.role_users(db, "gd")]
    for c in db.scalars(select(Contract).where(Contract.unconfirmed.is_(True), Contract.status != "cancelled", Contract.source == "bank_statement")).all():
        remind_on, escalate_on = due_dates(db, c)
        sent = list(c.notified or [])
        what = svc.cp_display(db, c)
        if today >= escalate_on and "unconf_gd" not in sent:
            svc.notify_users(db, c, gds, f"Договор {c.cp_number or c.number} ({what}) из банковской выписки не подтверждён {ESCALATE_DAYS} рабочих дней — "
                                         f"нет скана или реквизитов; ответственный: {_name(db, c.curator_id)}")
            sent.append("unconf_gd")
            n += 1
        elif today >= remind_on:
            last = max((x for x in sent if x.startswith("unconf_r:")), default="")
            last_on = date.fromisoformat(last.split(":", 1)[1]) if last else None
            if last_on is None or cal.working_days_between(last_on, today) >= 2:
                svc.notify_users(db, c, [c.curator_id or ""], f"Напоминание: заполните договор {c.cp_number or c.number} ({what}) из банковской выписки и приложите скан")
                sent = [x for x in sent if not x.startswith("unconf_r:")] + [f"unconf_r:{today.isoformat()}"]
                n += 1
        if sent != list(c.notified or []):
            c.notified = sent
    return n


def _name(db: Session, uid: Optional[str]) -> str:
    u = db.get(User, uid) if uid else None
    return u.display_name if u else "не назначен"


def missing_for_confirm(c: Contract) -> list[str]:
    """Что нужно для подтверждения: скан, номер и дата, контрагент, предмет."""
    out = []
    if not any(f.get("kind") == "signed_scan" for f in (c.files or [])):
        out.append("подписанный скан")
    if from_statement(c) and not (c.cp_number or "").strip():   # зарегистрированный подписанный — достаточно нашего номера
        out.append("номер договора")
    if not c.signed_on:
        out.append("дата договора")
    if not (c.cp_id or (c.cp_name or "").strip()):
        out.append("контрагент")
    if not (c.subject or "").strip():
        out.append("предмет договора")
    return out


CONFIRM_ROLES = ("gd", "fd", "cd")   # решение владельца 17.12: ранее подписанный договор без маршрута подтверждает ЗГД, ФД или КД


def from_statement(c: Contract) -> bool:
    """Неподтверждённый договор бывает двух видов: из банковской выписки (D-263) и зарегистрированный подписанный вне системы."""
    return c.source == "bank_statement"


def notify_registered_signed(db: Session, c: Contract, by_id: str) -> None:
    """ЗГД, ФД и КД: «Подтвердите регистрацию подписанного договора»."""
    from .. import legal_contracts as svc
    ids = list(dict.fromkeys(u.id for r in CONFIRM_ROLES for u in svc.role_users(db, r) if u.id != by_id))
    svc.notify_users(db, c, ids, f"Договор {c.cp_number or c.number} ({svc.cp_display(db, c)}) зарегистрирован как подписанный вне системы — "
                                 f"подтвердите регистрацию; внёс: {_name(db, by_id)}")


def confirm(db: Session, c: Contract, user_id: str) -> None:
    from .. import legal_contracts as svc
    c.unconfirmed, c.confirmed_by, c.confirmed_at = False, user_id, datetime.now(timezone.utc)
    c.notified = [x for x in (c.notified or []) if not x.startswith("unconf")]
    svc.hist(c, user_id, "confirmed", "реквизиты договора из выписки подтверждены" if from_statement(c) else "регистрация подписанного договора подтверждена")


def task_items(db: Session, user) -> list[dict]:
    """«Мои задачи»: неподтверждённые договоры, где я ответственный; ЗГД — просроченные больше 7 рабочих дней."""
    from .. import legal_contracts as svc
    today = svc.msk_today()
    ids = {user.id, *getattr(user, "acting_for", set())}
    roles = {str(getattr(r, "value", r)) for r in user.roles}
    is_gd = "gd" in roles
    confirmer = bool(roles & set(CONFIRM_ROLES))
    out = []
    for c in db.scalars(select(Contract).where(Contract.unconfirmed.is_(True), Contract.status != "cancelled")).all():
        remind_on, escalate_on = due_dates(db, c)
        if not from_statement(c):   # зарегистрированный подписанный: задача «подтвердить» у ЗГД, ФД и КД
            if not confirmer:
                continue
            miss = missing_for_confirm(c)
            out.append({"id": f"uc:{c.id}", "kind": "contract_unconfirmed", "url": f"/legal?tab=contracts&open={c.id}", "deal_id": c.deal_id,
                        "deal_number": "Договор", "deal_status": None, "title": f"Подтвердить регистрацию договора № {c.cp_number or c.number}"[:255],
                        "role": "", "block": "contract_unconfirmed", "due": remind_on.isoformat(), "overdue": remind_on < today, "days_left": (remind_on - today).days,
                        "client_name": svc.cp_display(db, c), "site": "", "equipment": "",
                        "hint": ("не хватает: " + ", ".join(miss) if miss else "подписан вне системы — проверьте реквизиты и скан") + f" · внёс: {_name(db, c.created_by)}",
                        "tab": "", "can_close": False, "as_deputy": False})
            continue
        mine = c.curator_id in ids
        if not (mine or (is_gd and today >= escalate_on)):
            continue
        due = remind_on if mine else escalate_on
        miss = missing_for_confirm(c)
        out.append({"id": f"uc:{c.id}", "kind": "contract_unconfirmed", "url": f"/legal?tab=contracts&open={c.id}", "deal_id": c.deal_id,
                    "deal_number": "Договор", "deal_status": None, "title": f"Заполнить договор № {c.cp_number or c.number} и приложить скан"[:255],
                    "role": "", "block": "contract_unconfirmed", "due": due.isoformat(), "overdue": due < today, "days_left": (due - today).days,
                    "client_name": svc.cp_display(db, c), "site": "", "equipment": "",
                    "hint": ("не хватает: " + ", ".join(miss) if miss else "всё заполнено — подтвердите договор") + ("" if mine else f" · ответственный: {_name(db, c.curator_id)}"),
                    "tab": "", "can_close": False, "as_deputy": bool(mine and c.curator_id != user.id)})
    return out
