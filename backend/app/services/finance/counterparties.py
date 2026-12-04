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
                               "group_title": t.get(o.group, o.group), "url": f"/legal?tab=counterparties&type=other&cp={o.id}"}
    return out


def pick(entry: Optional[dict], direction: str) -> Optional[dict]:
    """Поступление — сначала клиент, списание — сначала поставщик; если есть только один из двух — он."""
    if not entry:
        return None
    first, second = ("client", "factory") if direction != "out" else ("factory", "client")
    return entry.get(first) or entry.get(second) or entry.get("other")
