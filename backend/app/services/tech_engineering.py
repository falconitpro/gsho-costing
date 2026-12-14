"""Rules for one machine. No assumed site limits or inferred factory confirmations."""

import re
from json import loads
from pathlib import Path
from decimal import Decimal
from collections import defaultdict

from .tech_consistency import checks, domain
from .tech_intake import LEXICON
from .tech_phrases import TERMS

ENGLISH = loads(Path(__file__).with_name("tech_terms_en.json").read_text(encoding="utf-8"))

# Name, unit, bilingual question, applicable drive, matching source, comparison direction.
LIMITS = {
    "charge_window": (
        "Доступное окно зарядки", "мин", "Время зарядки до требуемого уровня за доступный перерыв",
        "在可用休息时间内充至要求电量所需时间", "bev", r"окно (?:для )?зарядки|доступное время (?:для )?зарядки", 1,
    ),
    "fuel_window": (
        "Перерыв на заправку", "мин", "Необходимое время заправки топливом на смену",
        "每班所需燃油加注时间", "diesel", r"перерыв на заправку|доступное время (?:для )?заправки топливом", 1,
    ),
    "lift_load": (
        "Допустимая нагрузка на пол клети", "т/м²", "Максимальная нагрузка на пол клети при спуске",
        "下井时罐笼底板最大单位面积载荷", "", r"нагрузк.{1,6}на пол клети", 1,
    ),
    "width": (
        "Ширина выработки",
        "мм",
        "Необходимая ширина выработки с учётом зазоров",
        "含安全间隙的最小巷道宽度",
        "",
        r"ширин",
        1,
    ),
    "height": (
        "Высота выработки",
        "мм",
        "Необходимая высота выработки с учётом зазоров",
        "含安全间隙的最小巷道高度",
        "",
        r"высот",
        1,
    ),
    "grade": (
        "Уклон маршрута",
        "%",
        "Допустимый уклон с грузом на маршруте заказчика",
        "客户路线满载允许坡度",
        "",
        r"уклон|угол наклона",
        -1,
    ),
    "heat": (
        "Температура в тупиковой выработке",
        "°C",
        "Допустимая максимальная температура воздуха при работе в тупике",
        "独头巷道作业允许最高环境温度",
        "",
        r"температур.{0,20}тупиков",
        -1,
    ),
    "lift_width": (
        "Ширина клети",
        "мм",
        "Максимальная ширина транспортного места для спуска",
        "下井运输单件最大宽度",
        "",
        r"ширин",
        1,
    ),
    "lift_height": (
        "Высота клети",
        "мм",
        "Максимальная высота транспортного места для спуска",
        "下井运输单件最大高度",
        "",
        r"высот",
        1,
    ),
    "lift_length": (
        "Длина клети",
        "мм",
        "Максимальная длина транспортного места для спуска",
        "下井运输单件最大长度",
        "",
        r"длин",
        1,
    ),
    "lift_mass": (
        "Грузоподъёмность клети",
        "т",
        "Максимальная масса одного места для спуска с оснасткой",
        "含工装下井单件最大重量",
        "",
        r"масс|грузоподъем|вес",
        1,
    ),
    "power": (
        "Доступная мощность сети",
        "кВт",
        "Максимальная входная мощность станции от сети",
        "充电站最大电网输入功率",
        "bev",
        r"(?:выделенн|доступн|разрешенн|лимит).{0,25}мощност.{0,30}(?:сети|подстанц|подключен)",
        1,
    ),
    "air": (
        "Доступная вентиляция",
        "м³/с",
        "Необходимый расход воздуха для одной машины на объекте",
        "现场单台设备所需通风量",
        "diesel",
        r"(?:доступн|фактическ).{0,24}(?:расход воздуха|вентиляци|подача воздуха)",
        1,
    ),
}
SCALES = {
    "мин": {"мин": 1, "min": 1, "分钟": 1, "ч": 60, "h": 60, "小时": 60},
    "т/м²": {"т/м²": 1, "т/м2": 1, "кг/м²": Decimal("0.001")},
    "мм": {"мм": 1, "mm": 1, "м": 1000, "m": 1000, "см": 10, "毫米": 1},
    "т": {"кг": Decimal("0.001"), "kg": Decimal("0.001"), "т": 1, "t": 1, "吨": 1},
    "кВт": {"квт": 1, "kw": 1, "мвт": 1000, "千瓦": 1},
    "м³/с": {"м³/с": 1, "м3/с": 1, "m³/s": 1},
    "%": {"%": 1},
    "°C": {"°с": 1, "°c": 1},
}


def number(value, fallback, unit):
    """Do not silently convert angles to percentages, ranges to points, or kVA to kW."""
    m = re.fullmatch(r"\+?(\d{1,9}(?:[.,]\d{1,4})?)\s*(\S*)", str(value or "").strip())
    if not m:
        return None
    factor = SCALES[unit].get((m[2] or fallback or "").lower())
    if not factor:
        return None
    value = Decimal(m[1].replace(",", ".")) * factor
    return value if value > 0 or unit == "%" else None


def embedded(text):
    text = text.lower().replace("\u00a0", " ")
    for section in text.split(";"):
        if re.search(r"размеры выработок\s*:", section) and not re.search(
            "машин|клет|габарит", section
        ):
            for key, word in (("width", "ширина"), ("height", "высота")):
                for m in re.finditer(
                    rf"\b{word}\s*[:=]?\s*(\d{{1,6}}(?: \d{{3}})?(?:[.,]\d+)?)\s*(мм|м|см)\b(?=\s*(?:,|$))",
                    section,
                ):
                    yield key, m[1].replace(" ", "") + " " + m[2]
        if "температур" in section:
            for m in re.finditer(
                r"в тупиковых выработках[^;,]{0,36}\bдо\s*\+?(\d{1,2})\s*°[сc]\b",
                section,
            ):
                yield "heat", m[1] + " °C"


def limits(rows, profile):
    found = defaultdict(list)
    for key, r in rows.items():
        if (
            key.startswith("site.")
            or r.get("blocked")
            or r.get("internal")
            or not r.get("requirement")
        ):
            continue
        label = (
            (" ".join([r.get("section") or "", r["name"]])).lower().replace("ё", "е")
        )
        embedded_keys = set()
        for kind, value in embedded(r["requirement"]):
            found[kind].append((key, value, ""))
            embedded_keys.add(kind)
        cage = bool(re.search(r"клет[ьи]|шахтн.{0,6}ствол", label))
        tunnel = bool(re.search(r"выработ|штрек|тоннел|пандус|уклон маршрута", label))
        for kind, (_, _, _, _, drive, pattern, _) in LIMITS.items():
            if drive and not profile.endswith(drive):
                continue
            if not drive and not (
                cage if kind.startswith("lift_") else tunnel and not cage
            ):
                continue
            if (
                kind not in embedded_keys
                and re.search(pattern, label)
                and not re.search(
                    r"зазор|высот[аы] над уровнем|ширина машины|высота машины", label
                )
            ):
                found[kind].append((key, r["requirement"], r.get("unit", "")))
    return found


def extend(s):
    rows = s["rows"]
    found = limits(rows, s["profile"])
    for key, r in list(rows.items()):
        if key.startswith("site.") and r.get("derived") and key[5:] not in found:
            del rows[key]
            for rival in s.get("rivals", {}).values():
                rival["values"].pop(key, None)
    for kind, origins in found.items():
        label, unit, name, zh, *_ = LIMITS[kind]
        key = "site." + kind
        rows.setdefault(
            key,
            dict(
                key=key,
                name=name,
                zh=zh,
                unit=unit,
                section="Совместимость с объектом",
                requirement="",
                original="",
                hint="",
                source={},
                required=True,
                derived=label,
            ),
        )
        row = rows[key]
        context = [
            [k, value, u, rows[k]["requirement"]] for k, value, u in sorted(origins)
        ]
        if context != row.get("context"):
            for attr in ("answer", "decision", "previous", "hint", "passport"):
                row.pop(attr, None)
            row.update(context=context, hint="")
            for rival in s.get("rivals", {}).values():
                rival["values"].pop(key, None)


def site_status(row, value):
    kind = row["key"][5:]
    _, unit, _, _, _, _, direction = LIMITS[kind]
    context = row.get("context", [])
    if len(context) != 1:
        return "review"
    limit = number(context[0][1], context[0][2], unit)
    actual = number(value, unit, unit)
    if limit is None or actual is None:
        return "review"
    return "diff" if (limit - actual) * direction < 0 else "match"


def rank(results, rows):
    """Never combine values from different builds. Identical model and maker for prefill."""
    variants = defaultdict(set)
    for p in results:
        if p["same"]:
            for key, v in p["values"].items():
                variants[key].add(" ".join(v["value"].split()).casefold())
    for p in results:
        safe = []
        matches = diff = 0
        for key, v in p["values"].items():
            r = rows[key]
            if r.get("requirement"):
                matches += int(v["compare"] == "match" and v["eligible"])
                diff += int(v["compare"] == "diff")
            if (
                p["same"]
                and len(variants[key]) == 1
                and p.get("compatible", True)
                and v["eligible"]
                and v["compare"] in {"fact", "match"}
                and v["prior"] in {"fact", "match"}
                and v["decision"] == "accept"
                and v.get("evidence")
                and not r.get("critical")
                and not r.get("hint")
                and not r.get("decision")
                and not r.get("answer")
                and not key.startswith("site.")
            ):
                safe.append(key)
        p.update(matches=matches, differences=diff, safe=safe,
                 conflicts=[k for k in p["values"] if p["same"] and len(variants[k]) > 1])
    return sorted(
        results,
        key=lambda p: (not p["same"], p["differences"], -p["matches"], -len(p["safe"])),
    )


def glossary(row):
    key = row["key"]
    group = key.split(".")[0]
    why = (
        "Подтверждение изготовителя и происхождения"
        if group == "id"
        else "Условия объекта: " + row["derived"]
        if row.get("derived")
        else "Прямое требование заказчика"
        if row.get("requirement")
        else "Проверка предварительного значения"
        if row.get("hint")
        else "Обязательная характеристика исполнения: " + row.get("section", "")
    )
    aliases = list(dict.fromkeys((*LEXICON.get(key, ()), *TERMS.get(key, ()))))
    return dict(
        why=why,
        aliases=aliases,
        units=list(SCALES.get(row.get("unit"), {})),
        rule=domain(key),
    )


def search_terms():
    return [list(dict.fromkeys((r["name"],r["zh"],r["en"],*r["aliases"]))) for r in handbook()]


def handbook():
    from .tech_profiles import PROFILES, preview

    catalog = {}
    for profile in PROFILES:
        for row in preview(profile, [])["fields"]:
            identity = (row["key"], row["name"], row["unit"])
            entry = catalog.setdefault(
                identity,
                dict(
                    code=row["key"],
                    en=ENGLISH.get(row["key"], ""),
                    revision="pilot-1",
                    name=row["name"],
                    zh=row["zh"],
                    section=row["section"],
                    unit=row["unit"],
                    profiles=[],
                    **glossary(row),
                ),
            )
            entry["profiles"].append(profile)
    return list(catalog.values())


def site_report(s):
    out = []
    rows = s["rows"]
    for kind, sources in limits(rows, s["profile"]).items():
        label, unit, name, _, _, _, direction = LIMITS[kind]
        key = "site." + kind
        target = rows.get(key, {})
        a = target.get("answer") or {}
        raw = (
            a.get("value", "")
            if a.get("confirmed")
            and not (target.get("internal") or target.get("blocked"))
            else ""
        )
        actual = number(raw, target.get("unit"), unit)
        for origin, requirement, source_unit in sources:
            r = rows[origin]
            limit = number(requirement, source_unit, unit)
            delta = None
            if len(sources) > 1:
                state = "Несколько условий · уточните участок"
            elif limit is None:
                state = "Сверьте ограничение и единицы"
            elif not target:
                state = "Нужен дополнительный вопрос заводу"
            elif not raw:
                state = "Нет подтверждения завода"
            elif actual is None:
                state = "Проверьте единицу и диапазон ответа"
            else:
                delta = (limit - actual) * direction
                state = (
                    "Превышение ограничения"
                    if delta < 0
                    else "В пределах указанного условия"
                )
            out.append(
                dict(
                    label=label,
                    source=r["name"],
                    limit=requirement,
                    unit=unit,
                    sourceUnit=source_unit,
                    question=name,
                    actual=raw,
                    state=state,
                    keys=[origin] + ([key] if target else []),
                    margin=None if delta is None else format(delta, "f"),
                    risk=delta is not None and delta < 0,
                )
            )
    return out


def conclusion(s, rows):
    site = site_report(s)
    external = [r for r in rows if not r.get("internal")]
    groups = []

    def add(title, advice, keys):
        if keys:
            groups.append(
                dict(title=title, advice=advice, keys=list(dict.fromkeys(keys)))
            )

    add(
        "Ограничения объекта",
        "Запросите другое исполнение или уточните условия объекта.",
        [k for x in site if x["risk"] for k in x["keys"]],
    )
    add(
        "Взаимные противоречия",
        "Сверьте связанные значения с заводом.",
        list(checks(s["rows"], True)),
    )
    add(
        "Критичные без решения",
        "Приоритетная проверка КД или ЗГД.",
        [r["key"] for r in external if r.get("critical") and not r.get("offer")],
    )
    add(
        "Отклонения без решения",
        "Выберите альтернативу, предложение с отклонением или урегулирование.",
        [r["key"] for r in external if r["state"] == "diff" and not r.get("decision")],
    )
    add(
        "Только для КП",
        "Не переносить в договор без отдельного решения.",
        [r["key"] for r in external if r["offer"] and not r["contract"]],
    )
    add(
        "Не проверены условия объекта",
        "Уточните исходные условия или запросите подтверждение.",
        [k for x in site if x["margin"] is None for k in x["keys"]],
    )
    add(
        "Нет подтверждения",
        "Запросите фактические значения и источник.",
        [r["key"] for r in external if not (r.get("answer") or {}).get("confirmed")],
    )
    add(
        "Есть ответ без решения",
        "Сопоставьте ответ с ТЗ перед выпуском.",
        [
            r["key"]
            for r in external
            if (r.get("answer") or {}).get("confirmed")
            and not r["offer"]
            and r["state"] != "diff"
        ],
    )
    return dict(
        site=site,
        groups=groups,
        total=len(external),
        confirmed=sum(bool((r.get("answer") or {}).get("confirmed")) for r in external),
        offer=sum(bool(r["offer"]) for r in external),
        contract=sum(bool(r["contract"]) for r in external),
    )
