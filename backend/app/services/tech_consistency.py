"""Checks for a single machine only. Do not mix requirements, answers or hints."""

import re
from decimal import Decimal

UNITS = {
    "т": {"т": 1000, "кг": 1, "kg": 1, "t": 1000, "吨": 1000},
    "кВт": {"квт": 1, "kw": 1, "千瓦": 1},
    "кВт·ч": {"квт·ч": 1, "квтч": 1, "kwh": 1},
}


def scalar(row, unit, answers):
    if not row or row.get("internal") or row.get("blocked"):
        return None
    if answers:
        answer = row.get("answer") or {}
        if not answer.get("confirmed"):
            return None
        raw = answer.get("value")
    else:
        raw = row.get("requirement")
    text = str(raw or "").lower().strip().replace("\u00a0", " ")
    m = re.fullmatch(r"(\d{1,12}(?:[.,]\d{1,6})?)\s*([a-zа-я·吨千瓦]*)", text)
    if not m:
        return None
    scale = UNITS[unit].get(m[2] or (row.get("unit") or "").lower())
    if scale:
        return Decimal(m[1].replace(",", ".")) * scale


def checks(rows, answers=False):
    result = {}
    for keys, unit, message in (
        (
            ("battery.usable", "battery.energy"),
            "кВт·ч",
            "Доступная энергия АКБ выше полной",
        ),
        (
            ("traction.power", "traction.peak"),
            "кВт",
            "Длительная мощность двигателя выше пиковой",
        ),
        (("common.curb_mass", "common.gross_mass"), "т", "Масса без груза выше полной"),
        (
            ("common.payload", "common.gross_mass"),
            "т",
            "Полезная нагрузка выше полной массы",
        ),
        (
            ("common.curb_mass", "common.payload", "common.gross_mass"),
            "т",
            "Масса без груза и полезная нагрузка в сумме не дают полную массу",
        ),
    ):
        values = [scalar(rows.get(k), unit, answers) for k in keys]
        if None in values:
            continue
        if len(keys) == 2:
            inconsistent = values[0] > values[1]
        else:
            # Ignore ordinary rounding (1% or 50 kg), not incompatible estimates.
            inconsistent = abs(values[0] + values[1] - values[2]) > max(
                50, values[2] / 100
            )
        if inconsistent:
            for key in keys:
                result.setdefault(key, (message, keys))
    return result
