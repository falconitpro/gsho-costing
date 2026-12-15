"""Локальная нормализация и предварительная сверка. Не выдаёт подтверждений."""

import re
from decimal import Decimal

from .offers_service import _UNITS
from .tech_bounds import BOUND, compare, region


def norm(s):
    return " ".join(s.lower().replace("ё", "е").split()).strip(" .:")


def number(d):
    return (
        format(d, "f").rstrip("0").rstrip(".")
        if "." in format(d, "f")
        else format(d, "f")
    )


def convert(value, unit):
    m = BOUND.fullmatch(value)
    if not m or m[3] not in _UNITS or unit not in _UNITS or unit == m[3]:
        return value
    src, dst = _UNITS[m[3]], _UNITS[unit]
    if src[0] != dst[0] or len(m[2]) > 18:
        return value
    result = Decimal(m[2].replace(" ", "").replace(",", ".")) * src[1] / dst[1]
    return ((m[1] or "") + " " + number(result).replace(".", ",") + " " + unit).strip()


LIMIT = re.compile(
    r"(не менее|не более|не ниже|не выше|≥|≤)\s*,?\s*(мм|тн?|кг|°|º|м3|м³|км/час|км/ч|сек\.?|кВт|кН)$",
    re.IGNORECASE,
)
FIELDS = {
    "общая длина (транспортная)": "common.length",
    "ширина максимальная": "common.width",
    "максимальная ширина": "common.width",
    "высота с кабиной": "common.height",
    "радиус поворота (внешний)": "common.turn",
    "радиус поворота (внутренний)": "common.inner_turn",
    "дорожный просвет": "common.clearance",
    "клиренс": "common.clearance",
    "номинальная грузоподъемность": "common.payload",
    "высота подъема кузова": "truck.raised",
    "объем кузова (по sae)": "truck.volume",
    "объем ковша (по sae)": "lhd.volume",
}


def requirements(items, rows):
    from collections import Counter

    names = Counter(norm(x["name"]) for x in items)
    for x in items:
        if x.get("internal") or x.get("fromScan") or " | " not in x["quote"]:
            continue
        title, value = x["quote"].split(" | ", 1)
        m = LIMIT.search(title.strip())
        if m and re.fullmatch(r"\d+(?:[.,]\d+)?", value.strip()):
            u = {"тн": "т", "º": "°", "м3": "м³", "км/час": "км/ч", "сек.": "с"}.get(
                m[2], m[2]
            )
            x["value"] = f"{m[1]} {value.strip()} {u}"
            key = FIELDS.get(norm(title[: m.start()]).rstrip(","))
            row = rows.get(key)
            if row and not any(row.get(f) for f in ("internal", "blocked", "derived")):
                x.update(
                    key=key, method="limit", value=convert(x["value"], row.get("unit"))
                )
                x.pop("measurement", None)
        if len(title) > 512:
            x.update(key="", name=title[:100] + "…", value=x["quote"], method="long")
        if names[norm(title)] > 1 and "табл." in x["file"] and not x.get("key"):
            suffix = x["file"].split(" · ")[-1].split(" → ")[0]
            x["name"] = title[:470] + " · ТЗ " + suffix
        if not x.get("key"):
            same = [
                k
                for k, r in rows.items()
                if k.startswith("custom.")
                and not any(r.get(f) for f in ("blocked", "internal", "derived"))
                and norm(r["name"]) == norm(x["name"])
                and norm(r.get("requirement") or "") == norm(x["value"])
            ]
            if len(same) == 1:
                x.update(key=same[0], method="exact")


# Названия, которые без раздела опасно связывать с полями других узлов.
COMPONENTS = {
    "тяговые моторы": {
        "номинальная мощность": "traction.power",
        "модель электродвигателя": "traction.model",
        "количество на машине": "traction.count",
        "пиковая мощность / допустимая длительность": "traction.peak",
    },
    "зарядная станция": {
        "модель": "charger.model",
        "номинальная выходная мощность": "charger.power",
        "диапазон выходного напряжения": "charger.voltage",
        "макс. выходной ток": "charger.current",
        "стандарт разъема / протокол связи": "charger.interface",
    },
    "тяговая акб": {
        "химия (lfp и т. п.)": "battery.chemistry",
        "макс. длительный ток разряда / c-rate": "battery.discharge",
        "терморегулирование (подогрев / охлаждение)": "battery.cooling",
        "ресурс в циклах до 80 % soh / при dod": "battery.life",
        "модель батарейного блока": "battery.pack",
        "номинальное напряжение блока": "battery.voltage",
        "номинальная емкость блока": "battery.capacity",
        "масса акб": "battery.mass",
        "общая номинальная энергия аккумуляторного блока": "battery.energy",
    },
}


def section(text):
    return re.sub(r"^\d+[.)]?\s*", "", norm(text.split(" / ")[0]))


# Только явно перечисленные смысловые связи; не подменяют подтверждение составного требования.
RELATED = {
    "номинальная мощность": ("тяговый электрический двигатель", "номинальная мощность"),
    "угол складывания рамы": ("угол поворота рамы", ""),
    "макс. скорость, груженый": ("скорость движения с грузом макс", ""),
    "тип шасси": ("рама", ""),
    "количество на машине": (
        "тяговый электрический двигатель",
        "количество двигателей",
    ),
    "номинальная частота вращения": (
        "тяговый электрический двигатель",
        "номинальные обороты",
    ),
    "тип мотора": ("тяговый электрический двигатель", "тип двигателя"),
    "тип охлаждения": ("тяговый электрический двигатель", "тип охлаждения"),
    "ресурс в циклах до 80 % soh": ("аккумуляторная батарея", "ресурс"),
    "масса акб": ("аккумуляторная батарея", "масса аккумуляторной батареи"),
    "система контроля давления в шинах": ("автошины", "датчики контроля давления"),
    "централизованная система смазки": ("система смазки", ""),
    "ремни безопасности": ("кабина оператора", "ремень безопасности"),
    "зеркала заднего вида": ("кабина оператора", "зеркала заднего вида"),
    "пульт дистанционного управления": (
        "радио дистанционное управление",
        "радиоуправление",
    ),
    "бортовая система взвешивания груза": ("оборудование для контроля веса", ""),
    "система предотвращения столкновений": ("система предотвращения столкновений", ""),
    "напряжение бортовой сети": ("напряжение бортовой сети", ""),
    "степень защиты электрооборудования": ("степень защиты, не ниже", ""),
    "указатели поворота": ("указатели поворота", ""),
    "противооткатные упоры": ("упоры противооткатные", ""),
    "стоп-сигналы": ("стоп-огни и габаритные огни", ""),
    "тип системы пожаротушения": ("система пожаротушения", ""),
    "выключатель массы": ('выключатель "массы"', ""),
}


def related(items, rows):
    candidates = [
        (k, norm(r["name"]), norm(r.get("requirement", "")))
        for k, r in rows.items()
        if k.startswith("custom.")
        and r.get("requirement")
        and not any(
            r.get(j) for j in ("answer", "decision", "internal", "blocked", "derived")
        )
    ]
    occupied = {x.get("key") for x in items}
    proposals = {}
    for x in items:
        if (
            x.get("internal")
            or x.get("templateKey")
            or x.get("inferred")
            or x.get("fromScan")
            or x.get("value") in ("/", "—", "-")
        ):
            continue
        name = norm(x.get("name", "")).split(": ")[-1]
        body = rows.get("truck.volume")
        if (body and body.get("requirement") and "truck.volume" not in occupied
                and not any(body.get(j) for j in ("answer","decision","internal","blocked","derived"))
                and not x.get("key") and name == "номинальный объем ковша"
                and re.fullmatch(r"\d+(?:[.,]\d+)?\s*м[³3]", x.get("value",""))
                and "доступны кузова объемом" in norm(x.get("note") or "")):
            proposals.setdefault("truck.volume", []).append(x)
            continue
        rule = next(
            (
                pair
                for key, pair in RELATED.items()
                if name == key or name.startswith(key + " ")
            ),
            None,
        )
        if not rule:
            continue
        prefix, condition = rule
        if (
            prefix.startswith("тяговый")
            and section(x.get("component", "")) != "тяговые моторы"
        ):
            continue
        matches = [
            k
            for k, n, v in candidates
            if n.startswith(prefix) and v.startswith(condition)
        ]
        if len(matches) == 1 and matches[0] not in occupied:
            proposals.setdefault(matches[0], []).append(x)
    for key, sources in proposals.items():
        if len(sources) == 1:
            sources[0]["relatedKey"] = key


def component(x, rows, choices):
    part = section(x.get("component", ""))
    name = norm(x["name"]).split(": ")[-1]
    if not part:
        return None
    scoped = [k for k in choices if section(rows[k].get("section", "")) == part]
    if len(scoped) == 1 and (len(choices) > 1 or part in COMPONENTS or "мотор" in part):
        return scoped[0]
    target = COMPONENTS.get(part, {}).get(name)
    if (
        target in rows
        and not rows[target].get("blocked")
        and not rows[target].get("internal")
    ):
        return target
    if (
        part in COMPONENTS
        or re.search("мотор|двигател|насос|акб|станци|батаре|инвертор", part)
    ) and name in {
        "модель",
        "тип",
        "мощность",
        "номинальная мощность",
        "тип охлаждения",
        "степень защиты",
        "номинальное напряжение / ток",
        "кпд",
        "габариты",
        "масса",
        "производитель",
    }:
        return ""
    return None


def preview(row):
    a = row.get("answer") or {}
    v, req, u = a.get("value", ""), row.get("requirement", ""), row.get("unit", "")
    if row.get("internal") or row.get("blocked") or not v or not req:
        return None
    from .tech_evidence import method
    if reason := method(row):
        return {"result":"unknown","reason":reason}
    if "тягов" in row.get("name", "").lower():
        from .tech_interpret import suggestion
        if (suggestion(row, {}) or {}).get("kind") == "power":
            return {"result": "unknown", "reason": "Уточнить базу сравнения"}
    if row.get("key") == "common.payload":
        pairs = re.findall(
            r"(\d[\d \u00a0]*?)\s*кг\s*(?:\(|с)[^;()\n\d]{0,72}?(\d+(?:[.,]\d+)?)\s*кВт[·⋅ ]?ч",
            v + "\n" + (a.get("evidence") or ""),
            re.IGNORECASE,
        )
        variants = {}
        for mass, energy in pairs:
            mass = "".join(mass.split()) + " кг"
            variants[(energy, mass)] = {
                "battery": energy + " кВт·ч",
                "value": mass,
                "result": compare(mass, req, u)[0],
            }
        if len(variants) > 1:
            return {
                "result": "variants",
                "variants": list(variants.values()),
                "reason": "Уточнить исполнение АКБ и нагрузку вместе",
            }
    kind, why = compare(v, req, u)
    if kind == "mismatch":
        x, y = region(" ".join(v.split()), u), region(" ".join(req.split()), u)
        if x and y and x[0] == y[0] and x[1] == x[2] and u in _UNITS:
            if y[1] <= x[1] <= y[2]:
                return {"result": kind, "reason": why}
            diff = x[1] - (y[1] if x[1] < y[1] else y[2])
            why = (
                ("+" if diff > 0 else "−") + number(abs(diff) / _UNITS[u][1]) + " " + u
            )
    return {"result": kind, "reason": why}
