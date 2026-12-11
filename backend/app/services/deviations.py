"""D-317 (этап 5б): отклонения ответа завода от требований заказчика и решения по ним.

Отклонение — строка таблицы позиции с требованием заказчика, где значение завода не соответствует требованию
(или обязательная строка осталась без ответа, когда завод уже ответил). Решение хранится в строке (`deviation`)
вместе со значением, к которому оно принято: если завод потом прислал другое значение — решение снова нужно.
Решения: согласовано с клиентом / запросили альтернативу у завода / дооснащение в РФ (создаёт опцию РФ) / не можем выполнить.
Отклонение без решения не блокирует КП — только предупреждение.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from ..models import Deal, LocalOption, Position, PositionTechParam

DECISIONS = {
    "agreed": "согласовано с клиентом",
    "alternative": "запросили альтернативу у завода",
    "local_ru": "дооснащение в РФ",
    "cannot": "не можем выполнить",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _answered(pos: Position) -> bool:
    """Завод уже ответил по позиции: есть строки из ответа завода/RFQ или привязан ответ-кандидат."""
    return bool(pos.offer_id or pos.rfq_import_id) or any((r.source or "") in ("factory_answer", "rfq") for r in pos.tech_param_rows or [])


def _value(r: PositionTechParam) -> str:
    return (r.value_ru or r.value_zh or "").strip()


def row_state(r: PositionTechParam, answered: bool) -> Optional[str]:
    """mismatch | no_answer | None (не отклонение)."""
    from .offers_service import req_status
    req = (r.customer_requirement_ru or "").strip()
    if not req or r.local_ru:
        return None
    val = _value(r)
    if not val:
        return "no_answer" if (answered and r.required) else None
    status = req_status(val, req, r.unit)
    return None if status == "match" else status


def _decided(r: PositionTechParam) -> bool:
    d = r.deviation or {}
    if not d.get("decision"):
        return False
    if d["decision"] == "local_ru":
        return True          # строка ушла в опции РФ — значение завода больше не важно
    return (d.get("value") or "") == _value(r)


def items(deal: Deal) -> list[dict]:
    out = []
    for p in deal.positions:
        answered = _answered(p)
        for r in sorted(p.tech_param_rows or [], key=lambda x: x.no):
            st = row_state(r, answered)
            d = r.deviation or {}
            if st is None and not d.get("decision"):
                continue
            stale = st is not None and bool(d.get("decision")) and not _decided(r)   # завод прислал другое значение
            out.append({
                "position_id": p.id, "position": p.designation or p.model or p.machine_type or "позиция", "row_id": r.id, "no": r.no, "name": r.name_ru, "unit": r.unit,
                "requirement": r.customer_requirement_ru, "value": _value(r), "comment": r.comment_ru, "required": r.required,
                "state": st or ("local_ru" if d.get("decision") == "local_ru" else "resolved"), "source_ref": r.source_ref or {},
                "decision": d.get("decision") or "", "decision_title": DECISIONS.get(d.get("decision") or "", ""),
                "decision_comment": d.get("comment") or "", "by_name": d.get("by_name") or "", "at": d.get("at"),
                "stale": stale, "stale_value": d.get("value") if stale else None,
                "pending": st is not None and not _decided(r),
            })
    return out


def pending(deal: Deal) -> list[dict]:
    return [x for x in items(deal) if x["pending"]]


def kp_warnings(deal: Deal) -> list[str]:
    """Предупреждение перед КП: отклонения без решения (не блокирует). Плюс напоминание о том, что «не можем» уйдёт клиенту."""
    out = []
    pend = pending(deal)
    if pend:
        names = "; ".join(f"{x['position']} — {x['name']}" for x in pend[:5]) + (f" и ещё {len(pend) - 5}" if len(pend) > 5 else "")
        out.append(f"Отклонения от ТЗ без решения: {len(pend)} ({names}). КП можно отправить, но клиент увидит несоответствие.")
    cannot = [x for x in items(deal) if x["decision"] == "cannot" and not x["stale"]]
    if cannot:
        out.append("Не можем выполнить требования клиента: " + "; ".join(f"{x['position']} — {x['name']}" for x in cannot[:5])
                   + ". Укажите это в КП или письме клиенту.")
    return out


def decide(db: Session, deal: Deal, pos: Position, row: PositionTechParam, decision: str, comment: str, user_id: str, user_name: str,
           option: Optional[dict] = None) -> dict:
    """Принять решение по отклонению. local_ru — создать опцию РФ (или оставить существующую) и вывести строку из запроса заводу."""
    from fastapi import HTTPException
    if decision not in DECISIONS and decision != "":
        raise HTTPException(422, "Неизвестное решение")
    if decision in ("agreed", "cannot") and not (comment or "").strip():
        raise HTTPException(422, "Укажите, с кем и как согласовано (или почему не можем) — комментарий обязателен")
    prev = dict(row.deviation or {})
    opt = None
    if prev.get("decision") == "local_ru" and decision != "local_ru":
        opt = db.get(LocalOption, prev.get("option_id")) if prev.get("option_id") else None
        if opt is not None:
            if opt.status not in ("estimate",) or opt.contract_id:
                raise HTTPException(409, f"Опция РФ «{opt.name}» уже в работе ({opt.status}) — сначала снимите её в блоке опций РФ")
            db.delete(opt)
        row.local_ru = False
        opt = None
    if decision == "local_ru":
        opt = db.get(LocalOption, prev.get("option_id")) if prev.get("option_id") else None
        if opt is None:
            o = option or {}
            opt = LocalOption(deal_id=deal.id, position_id=pos.id, tech_param_id=row.id, per_unit=True, qty=1,
                              name=(o.get("name") or row.name_ru)[:255], supplier=o.get("supplier") or "",
                              cost=float(o.get("cost") or 0), currency=o.get("currency") or "RUB",
                              comment=f"Дооснащение в РФ по отклонению от ТЗ: требование «{row.customer_requirement_ru}», у завода «{_value(row) or 'нет ответа'}»"
                              + (f". {comment}" if comment else ""))
            db.add(opt)
            db.flush()
        row.local_ru = True
    task_id = prev.get("task_id")
    if decision == "alternative" and not (prev.get("decision") == "alternative" and task_id):
        from ..core.clock import today as msk_today
        from ..core.roles import Role
        from ..core.workflow import add_business_days
        from ..models import Task
        t = Task(deal_id=deal.id, role=Role.MANAGER.value, assignee_id=deal.manager_id, block=f"deviation:{row.id}",
                 title=f"Запросить у завода альтернативу: {pos.designation} — {row.name_ru} (нужно «{row.customer_requirement_ru}»)",
                 due=add_business_days(msk_today(), 2))
        db.add(t)
        db.flush()
        task_id = t.id
    if decision == "cannot" and prev.get("decision") != "cannot":   # D-318: позиция под угрозой — КД узнаёт сразу (план 5б)
        from ..models import User
        from .deal_service import notify
        for u in db.query(User).filter(User.is_active.is_(True)).all():
            if "cd" in (u.roles or []) and u.id != user_id:
                notify(db, deal, u.id, "info", ["app"], f"{deal.number}: не можем выполнить требование клиента — {pos.designation}, {row.name_ru}: {(comment or '').strip()}")
    row.deviation = {} if not decision else {
        "decision": decision, "comment": (comment or "").strip(), "value": _value(row), "by": user_id, "by_name": user_name,
        "at": _now().isoformat(), "option_id": opt.id if opt is not None else None, "task_id": task_id if decision == "alternative" else None,
    }
    return {"before": prev, "after": row.deviation}
