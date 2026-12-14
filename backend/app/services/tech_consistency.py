"""Checks for a single machine only. Do not mix requirements, answers or hints."""

import re
from decimal import Decimal

UNITS = {
    "мм": {"мм":1,"mm":1,"миллиметр":1,"毫米":1,"м":1000,"m":1000,"см":10,"cm":10},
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


POSITIVE = {
    "common.width",
    "common.height",
    "common.length",
    "common.turn",
    "common.inner_turn",
    "truck.density",
    "common.payload",
    "common.gross_mass",
    "common.curb_mass",
    "lhd.volume",
    "truck.volume",
    "battery.energy",
    "battery.usable",
    "battery.voltage",
    "battery.capacity",
    "traction.power",
    "traction.peak",
    "charger.power",
    "diesel.power",
}


def domain(key):
    if key.startswith("efficiency."):
        return "КПД от 0 до 100 %"
    return "Значение больше нуля" if key in POSITIVE else ""


def checks(rows, answers=False):
    result = {}
    for keys, unit, message in (
        (("common.inner_turn","common.turn"),"мм","Внутренний радиус больше наружного. Проверьте точки измерения и исполнение."),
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
    for key, row in rows.items():
        rule = domain(key)
        if not rule or row.get("internal") or row.get("blocked"):
            continue
        answer = row.get("answer") or {}
        if answers and not answer.get("confirmed"):
            continue
        raw = answer.get("value") if answers else row.get("requirement")
        match = re.fullmatch(
            r"([−-]?\d{1,12}(?:[.,]\d{1,6})?)\s*(\S*)", str(raw or "").strip()
        )
        if not match or (
            match[2] and match[2].lower() != (row.get("unit") or "").lower()
        ):
            continue
        value = Decimal(match[1].replace(",", ".").replace("−", "-"))
        if (key in POSITIVE and value <= 0) or (
            key.startswith("efficiency.") and not 0 <= value <= 100
        ):
            result[key] = (rule, (key,))
    return result
