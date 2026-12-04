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


def inn_of(*texts: str) -> str:
    """ИНН из отдельного поля (только цифры 10 или 12) или из текста вида «ООО Ромашка (ИНН 7701234567)»."""
    for t in texts:
        t = (t or "").strip()
        if not t:
            continue
        digits = re.sub(r"\D", "", t)
        if len(digits) in (10, 12) and re.fullmatch(r"[\d\s]+", t):
            return digits
        m = _INN.search(t)
        if m:
            return m.group(1)
    return ""


def index(db: Session, inns: Iterable[str]) -> dict[str, dict]:
    """{ИНН: {"client": {...} | None, "factory": {...} | None}} — одним запросом на справочник."""
    from ...models import Client, Factory
    keys = sorted({i for i in inns if i})
    out: dict[str, dict] = {i: {"client": None, "factory": None} for i in keys}
    if not keys:
        return out
    for c in db.scalars(select(Client).where(Client.inn.in_(keys))).all():
        out[c.inn]["client"] = {"kind": "client", "id": c.id, "name": c.name, "archived": c.is_active is False,
                                "url": f"/legal?tab=counterparties&type=clients&client={c.id}"}
    for f in db.scalars(select(Factory).where(Factory.inn.in_(keys))).all():
        out[f.inn]["factory"] = {"kind": "factory", "id": f.id, "name": f.short_name or f.name, "archived": f.is_active is False,
                                 "pending": f.approval_status == "pending", "url": f"/legal?tab=counterparties&type=suppliers&factory={f.id}"}
    return out


def pick(entry: Optional[dict], direction: str) -> Optional[dict]:
    """Поступление — сначала клиент, списание — сначала поставщик; если есть только один из двух — он."""
    if not entry:
        return None
    first, second = ("client", "factory") if direction != "out" else ("factory", "client")
    return entry.get(first) or entry.get(second)
