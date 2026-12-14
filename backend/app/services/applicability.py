"""Применимость запчастей (J-b, D-196): статусы проверки, основание, диапазон серийных номеров, подбор к машине.

Статус говорит, насколько можно доверять связи «деталь подходит к модели»:
- confirmed — подтверждено документом (каталог завода, письмо поставщика, опыт сервиса); нужно основание;
- probable — вероятно (аналог, данные похожей модели), заказывать с проверкой;
- unverified — не подтверждено: так помечены все связи, заведённые до J-b (решение владельца 7);
- not_applicable — проверено, не подходит; в подбор к машине не попадает, но остаётся как знание;
- replaced — деталь заменена другой (номер замены — в кросс-номерах); в подбор попадает с пометкой.
"""
from __future__ import annotations

import re
from typing import Optional

STATUSES = {"confirmed": "Подтверждено", "probable": "Вероятно", "unverified": "Не подтверждено",
            "not_applicable": "Не подходит", "replaced": "Заменена"}
BASIS_KINDS = {"manual": "Каталог / руководство завода", "supplier": "Поставщик", "service": "Опыт сервиса",
               "analog": "По аналогии", "comment": "Комментарий"}
NEED_BASIS = {"confirmed", "not_applicable", "replaced"}      # без основания эти статусы не ставятся
ORDER = {"confirmed": 0, "replaced": 1, "probable": 2, "unverified": 3, "not_applicable": 9}

_TAIL = re.compile(r"^(.*?)(\d+)$")


def _key(serial: str) -> tuple:
    """Ключ сравнения серийного номера: префикс и число в конце сравниваются отдельно (BH-099 < BH-1000)."""
    s = (serial or "").strip().upper().replace(" ", "")
    m = _TAIL.match(s)
    return (m.group(1), int(m.group(2))) if m else (s, -1)


def serial_in_range(serial: str, frm: str, to: str) -> Optional[bool]:
    """True/False — входит ли номер в диапазон; None — проверить нельзя (номер машины не известен или диапазон пуст,
    или префиксы разные). None не исключает деталь из подбора, а помечается «проверьте номер»."""
    if not (frm or to):
        return True
    if not (serial or "").strip():
        return None
    k = _key(serial)
    lo, hi = (_key(frm) if frm else None), (_key(to) if to else None)
    for b in (lo, hi):
        if b is not None and b[0] != k[0]:
            return None
    if lo is not None and k < lo:
        return False
    if hi is not None and k > hi:
        return False
    return True


def parts_for_machine(db, machine, model_text: str, q: str = "", limit: Optional[int] = 300) -> list[dict]:
    """Запчасти, применимые к машине: по модели каталога ГШО или модели другого производителя.
    «Не подходит» и номера вне диапазона исключаются; по каждой детали — лучший статус из её связей."""
    from sqlalchemy import or_, select

    from ..models import Part, PartApplicability
    conds = []
    if machine.equipment_model_id:
        conds.append(PartApplicability.equipment_model_id == machine.equipment_model_id)
    if model_text:
        conds.append(PartApplicability.other_model.ilike(model_text))
    if not conds:
        return []
    from sqlalchemy.orm import selectinload
    rows = db.execute(select(Part, PartApplicability).join(PartApplicability, PartApplicability.part_id == Part.id)
                      .where(or_(*conds), Part.status == "active").options(selectinload(Part.stock))).all()
    # D-326: строки «с = по» (один серийный номер) — данные завода по конкретной машине. Если по этой модели такие строки есть,
    # а номера машины среди них нет (машина неизвестна заводу или номер не указан), детали других номеров той же модели
    # показываются как «вероятно — есть на зав. № …, сверьте». У известных машин чужие детали по-прежнему исключаются.
    point = lambda a: bool(a.serial_from) and _key(a.serial_from) == _key(a.serial_to)   # noqa: E731
    mkey = _key(machine.serial) if (machine.serial or "").strip() else None
    known = mkey is not None and any(point(a) and _key(a.serial_from) == mkey for _p, a in rows)
    best: dict[str, dict] = {}
    seen_on: dict[str, set] = {}
    for p, a in rows:
        if a.status == "not_applicable":
            continue
        rng = serial_in_range(machine.serial, a.serial_from, a.serial_to)
        status = a.status
        if point(a) and not known:
            if mkey is not None and _key(a.serial_from) == mkey:
                pass
            else:
                rng, status = None, ("probable" if a.status in ("confirmed", "replaced") else a.status)
                seen_on.setdefault(p.id, set()).add(a.serial_from)
        if rng is False:
            continue
        if q and q.lower() not in f"{p.article} {p.name_ru} {a.assembly}".lower():
            continue
        row = {"id": p.id, "article": p.article, "name_ru": p.name_ru, "assembly": a.assembly, "status": status,
               "status_title": STATUSES.get(status, status), "serial_check": rng is None and bool(a.serial_from or a.serial_to),
               "serial_range": " — ".join(x for x in (a.serial_from, a.serial_to) if x) if not point(a) else a.serial_from,
               "stock_total": sum((s.qty or 0) - (s.reserved or 0) for s in p.stock)}
        cur = best.get(p.id)
        if cur is None or ORDER.get(status, 5) < ORDER.get(cur["status"], 5):
            best[p.id] = row
    for pid, r in best.items():
        r["seen_on"] = sorted(seen_on.get(pid, ()), key=_key) if r["status"] == "probable" and pid in seen_on else []
        if r["seen_on"]:
            r["serial_range"] = ", ".join(r["seen_on"])
    out = sorted(best.values(), key=lambda x: (ORDER.get(x["status"], 5), x["assembly"], x["article"]))
    return out if limit is None else out[:limit]


def machine_parts_page(db, machine, model_text: str, q: str = "", limit: int = 100, offset: int = 0) -> dict:
    """D-327: постраничный подбор — у машин PAUS по 900–2000 деталей. total — всего найдено, by_status — сколько по статусам."""
    rows = parts_for_machine(db, machine, model_text, q, limit=None)
    limit, offset = max(1, min(int(limit or 100), 500)), max(0, int(offset or 0))
    by: dict[str, int] = {}
    for r in rows:
        by[r["status"]] = by.get(r["status"], 0) + 1
    return {"items": rows[offset:offset + limit], "total": len(rows), "offset": offset, "limit": limit, "by_status": by}
