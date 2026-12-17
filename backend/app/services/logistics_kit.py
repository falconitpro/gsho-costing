"""Машина и ЗИП одним комплектом (этап 4 логистики, решение владельца от 17.12.2026).

В 95 % поставок машина и комплект ЗИП едут по одному контракту и оформляются одной строкой ДТ: код и ставки — машины,
стоимость ЗИП входит в таможенную стоимость, утилизационный сбор и сертификация у ЗИП не считаются.
`logistics.kit_with` у позиции ЗИП: id позиции-машины — в комплекте; "separate" — оформляется отдельно;
ключа нет — по умолчанию: позиция ЗИП идёт в комплекте с первой машиной сделки (того же завода, если есть).
"""
from __future__ import annotations

import re
from typing import Optional

SEPARATE = "separate"
_ZIP = re.compile(r"(^|[^a-zа-я])(зип|zip)([^a-zа-я]|$)|запасн|spare", re.I)


def is_zip(p) -> bool:
    text = " ".join(str(x or "") for x in (getattr(p, "machine_type", ""), getattr(p, "model", ""), getattr(p, "designation", "")))
    return bool(_ZIP.search(text))


def kit_parent(p, positions) -> Optional[object]:
    """Позиция-машина, с которой позиция оформляется одним комплектом, или None."""
    lg = p.logistics or {}
    val = lg.get("kit_with")
    machines = [m for m in positions if m.id != p.id and not is_zip(m)]
    if val == SEPARATE or (val is None and not is_zip(p)):
        return None
    if val:
        return next((m for m in machines if m.id == val), None)
    same = [m for m in machines if m.factory_id and m.factory_id == p.factory_id]
    return (same or machines or [None])[0]
