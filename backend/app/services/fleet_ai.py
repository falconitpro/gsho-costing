"""D-260: ИИ по парку — сводка по машине и черновик претензии заводу по гарантийному случаю.

Только подсказка: ничего не сохраняется и не применяется. В модель уходят данные машины и ленты истории без имён сотрудников,
адресов почты и телефонов; адреса и телефоны в тексте дополнительно закрываются метками. Класс данных — 2 (рабочие данные
компании), кадровые данные (класс 4) сюда не попадают.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ClientMachine, MachineEvent

MAX_CONTEXT = 14000
MAX_EVENTS = 80
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?<!\d)(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?!\d)")


def scrub(text: str) -> str:
    """Убирает адреса почты и телефоны: модели они не нужны."""
    return _PHONE.sub("[телефон]", _EMAIL.sub("[почта]", text or ""))


def _line(e: dict) -> str:
    parts = [str(e.get("on") or ""), e.get("kind_title") or e.get("kind") or ""]
    if e.get("party_title"):
        parts.append(e["party_title"])
    if e.get("hours") is not None:
        parts.append(f"{e['hours']:g} м/ч")
    title = e.get("title") or ""
    text = (e.get("text") or "").strip().replace("\n", " ")
    body = title + (f": {text[:400]}" if text else "")
    if e.get("subject") and e["subject"] not in body:
        body = f"{e['subject']} — {body}"
    return " | ".join(p for p in parts if p) + " — " + scrub(body)


def _machine_context(db: Session, m: ClientMachine, today: Optional[date] = None) -> str:
    from ..core.clock import today as msk_today
    from ..models import Client, MachineHours
    from . import fleet_passport as fpp
    today = today or msk_today()
    cl = db.get(Client, m.client_id) if m.client_id else None
    last = db.scalars(select(MachineHours).where(MachineHours.machine_id == m.id).order_by(MachineHours.on.desc())).first()
    hours_now = last.hours if last else None
    w = fpp.warranties(m, hours_now, today)
    head = [
        f"Машина: {m.manufacturer} {m.model}".strip(),
        f"Заводской номер: {m.serial or 'не указан'}",
        f"Клиент: {cl.name if cl else 'не указан'}; площадка: {m.site or 'не указана'}",
        f"Год выпуска: {m.year_made or 'не указан'}; поставка: {m.delivered_on or 'не указана'}; ввод в эксплуатацию: {m.commissioned_on or 'не указан'}",
        f"Состояние: {fpp.OP_STATUSES.get(m.op_status, m.op_status)}",
        f"Моточасы: {f'{hours_now:g} на {last.on}' if last else 'нет данных'}",
    ]
    states = {"active": "действует", "soon": "скоро заканчивается", "expired": "истекла", "unknown": "срок не определён"}
    for key, label in (("client", "Гарантия клиенту"), ("factory", "Гарантия завода")):
        x = (w or {}).get(key) or {}
        if key == "factory" and x.get("same"):
            head.append("Гарантия завода: на тех же условиях, что клиенту")
            continue
        if x:
            terms = (f"{x['months']} мес. от {x.get('basis_title', '')}" if x.get("months") else "") + (f", до {x['hours_limit']:g} м/ч" if x.get("hours_limit") else "")
            head.append(f"{label}: {states.get(x.get('state'), x.get('state'))}; {terms or 'условия не заданы'}; до {x.get('until') or '—'}"
                        + (f" ({x['reason']})" if x.get("reason") else "") + ("" if x.get("confirmed") else "; условия не сверены с договором"))
    events = [e for e in fpp.timeline(db, m) if not e.get("voided")][:MAX_EVENTS]
    lines = [_line(e) for e in events]
    text = "\n".join(head) + "\n\nИстория (новые сверху):\n" + ("\n".join(lines) if lines else "записей нет")
    return text[:MAX_CONTEXT]


def _case_context(db: Session, c) -> str:
    from ..models import Factory
    from . import fleet_passport as fpp
    from . import warranty_cases as wc
    m = db.get(ClientMachine, c.machine_id)
    f = db.get(Factory, m.factory_id) if m and m.factory_id else None
    head = [
        f"Гарантийный случай {c.number}; этап: {wc.STAGE_TITLES.get(c.stage, c.stage)}",
        f"Узел: {c.component or 'не указан'}",
        f"Неисправность со слов клиента: {scrub(c.symptom or '') or 'не описана'}",
        f"Дата обращения: {c.reported_on or 'не указана'}; моточасы при отказе: {f'{c.hours:g}' if c.hours is not None else 'не указаны'}",
        f"Завод-изготовитель: {(f.name if f else '') or 'не указан'}",
    ]
    for k, label in (("conditions", "Условия работы при отказе"), ("fault_code", "Код ошибки"), ("cause", "Причина по диагностике"),
                     ("decision", "Решение"), ("decision_note", "Пояснение к решению"), ("factory_ref", "Номер у завода")):
        v = getattr(c, k, "") or ""
        if v:
            head.append(f"{label}: {scrub(wc.DECISIONS.get(v, v) if k == 'decision' else str(v))[:800]}")
    msgs = db.scalars(select(MachineEvent).where(MachineEvent.case_id == c.id, MachineEvent.voided_at.is_(None))
                      .order_by(MachineEvent.on.desc(), MachineEvent.created_at.desc()).limit(40)).all()
    lines = [_line({"on": e.on, "kind_title": fpp.EVENT_KINDS.get(e.kind, e.kind), "party_title": fpp.PARTIES.get(e.party, ""),
                    "hours": e.hours, "title": e.title, "text": e.text, "subject": e.subject}) for e in msgs]
    mctx = _machine_context(db, m) if m else ""
    text = "\n".join(head) + "\n\nПереписка и записи по случаю:\n" + ("\n".join(lines) if lines else "нет") + "\n\n" + mctx
    return text[:MAX_CONTEXT]


def _model(llm) -> str:
    """Короткое имя модели: без адреса каталога облака."""
    return re.sub(r"^\w+://[^/]+/", "", str(getattr(llm, "model", "") or ""))


def _strs(v, limit: int = 8, size: int = 300) -> list[str]:
    if not isinstance(v, list):
        return []
    return [str(x).strip()[:size] for x in v if str(x).strip()][:limit]


SYSTEM = ("Ты инженер сервисной службы поставщика горной техники. Пишешь кратко и по делу, на русском. "
          "Опираешься только на переданные данные; чего нет в данных — так и пишешь «нет данных». Ничего не придумываешь. Отвечай только JSON.")


def machine_summary(db: Session, user_id: Optional[str], m: ClientMachine) -> dict:
    from . import ai_gateway as gw
    llm = gw.llm_for(db, user_id, "fleet_summary")
    ctx = _machine_context(db, m)
    raw = llm.complete_json(SYSTEM, f"Данные машины:\n<<<\n{ctx}\n>>>\n\n"
                            "Верни JSON: {\"summary\": 3–6 предложений — что это за машина, как работает, что с гарантией, что происходило за последнее время, "
                            "\"risks\": [до 5 коротких пунктов — что требует внимания (гарантия истекает, просрочено ТО, открытые случаи, пробелы в данных)], "
                            "\"next_steps\": [до 5 коротких пунктов — что сделать сервису], \"gaps\": [каких данных не хватает]}.", max_tokens=1500)
    if not isinstance(raw, dict):
        raise ValueError("Модель вернула не JSON — повторите")
    return {"summary": str(raw.get("summary") or "")[:2000], "risks": _strs(raw.get("risks"), 5), "next_steps": _strs(raw.get("next_steps"), 5),
            "gaps": _strs(raw.get("gaps"), 6), "model": _model(llm), "draft": True}


def case_draft(db: Session, user_id: Optional[str], c) -> dict:
    from . import ai_gateway as gw
    llm = gw.llm_for(db, user_id, "warranty_draft")
    ctx = _case_context(db, c)
    raw = llm.complete_json(SYSTEM, f"Данные гарантийного случая:\n<<<\n{ctx}\n>>>\n\n"
                            "Верни JSON: {\"summary\": 2–4 предложения — суть случая и где он сейчас, "
                            "\"claim_text\": черновик письма-претензии заводу-изготовителю на русском: машина, заводской номер, дата и моточасы отказа, "
                            "описание неисправности, результаты диагностики, что просим (замена/ремонт/компенсация — только если это следует из данных), "
                            "перечень прилагаемых документов из переписки. Без выдуманных фактов; если данных нет — оставь пометку [уточнить], "
                            "\"missing\": [чего не хватает для претензии: фото, акт, моточасы, диагностика и т. п.], "
                            "\"next_steps\": [до 5 коротких шагов]}.", max_tokens=2500)
    if not isinstance(raw, dict):
        raise ValueError("Модель вернула не JSON — повторите")
    return {"summary": str(raw.get("summary") or "")[:1500], "claim_text": str(raw.get("claim_text") or "")[:6000],
            "missing": _strs(raw.get("missing"), 8), "next_steps": _strs(raw.get("next_steps"), 5), "model": _model(llm), "draft": True}
