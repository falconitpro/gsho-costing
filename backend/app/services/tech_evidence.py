"""Read-only evidence checks shared by intake, confirmation, comparison and export."""

import re


def risk(row):
    a = row.get("answer") or {}
    value = a.get("value") or ""
    text = (value + " " + (a.get("evidence") or "")).casefold()
    if "формат excel" in text or re.search(r"(?<![\d.,])0[.,]\d+\s*%", value):
        return "Проверьте коэффициент и проценты по оригиналу"
    if "сверить точку измерения по схеме" in text:
        return "Проверьте размеры по схеме и таблице, уточните точку измерения"
    if re.search(
        r"зависит от|завис[яи]т от|уточн|не определ|неизвест|по согласован|по запросу|при условии|опци[яион]|вариант|аналог|не подтвержд|не входит|под заказ|по заказу|возможно|[?]|\b(?:или|tbd|tbc|optional|depends|unknown)\b|待定|选配|另议",
        text,
    ):
        return "Ответ с условием или без конкретного значения"
    if re.search(
        r"конфликт источников|разные методики|проверить методику|сверить точку", text
    ):
        return "Сверьте источники и методику"
    if row.get("dependency_review"):
        return "Изменилось исполнение. Сверьте зависимое значение"
    if "примечания и проверки:" in text or "комментарий завода:" in text:
        return "Есть примечание к ответу. Сверьте его отдельно"
    return ""


def method(row):
    a = row.get("answer") or {}
    name = row.get("name", "").lower()
    req = row.get("requirement", "").lower()
    v = (a.get("value") or "").lower()
    if not v:
        return ""
    if (
        "высот" in name
        and "шарнир" in name + req
        and "шарнир" not in v + (a.get("evidence") or "").lower()
    ):
        return "Уточните высоту именно по шарниру, а не до кромки ковша"
    if (
        "час" in req
        and "работ" in req
        and re.search(r"квт[·⋅ ]?ч|а·ч", v)
        and "час" not in v
    ):
        return "Энергия и ёмкость не доказывают автономность. Запросите цикл, нагрузку и часы работы"
    if (
        "заряд" in req
        and "80%" in req.replace(" ", "")
        and "80%" not in v.replace(" ", "")
    ):
        return "Уточните время до 80% при одинаковом начальном заряде, температуре и мощности"
    if (
        "вырыв" in name
        and re.search("ковш|стрел", name)
        and not re.search("ковш|стрел", v + (a.get("evidence") or "").lower())
    ):
        return "Уточните усилия отдельно для поворота ковша и подъёма стрелы"
    if "основное и дополнительное сиденье" in req and re.fullmatch(r"1\s*шт\.?", v):
        return "Одно место не подтверждает наличие дополнительного сиденья"
    if "пожаротуш" in name and "акб" in v and "машин" not in v:
        return "Уточните зоны защиты машины помимо АКБ"
    return ""


def issue(row):
    return method(row) or risk(row)


def route(row):
    if row.get("internal"):
        return ""
    if row.get("offer"):
        return "ready"
    if (
        row.get("blocked")
        or row.get("proposal_draft")
        or row.get("state") in ("diff", "review")
        or row.get("decision", {}).get("kind") in ("local", "reject")
    ):
        return "resolve"
    if (
        row.get("follow_call")
        or not (row.get("answer") or {}).get("value")
        or row.get("decision", {}).get("kind") == "alternative"
    ):
        return "ask"
    return (
        "checkLink"
        if not row.get("answer", {}).get("confirmed") or row.get("insight")
        else "resolve"
    )


def confirmation_only(row):
    from .tech_composite import usable
    from .tech_matching import preview

    a = row.get("answer") or {}
    if (
        row.get("follow_call")
        or row.get("critical")
        or issue(row)
        or a.get("confirmation") == "Нет / 否"
    ):
        return False
    if row.get("decision", {}).get("kind") == "director":
        return True
    if row.get("decision"):
        return False
    if not a.get("value"):
        return bool(row.get("hint") and not row.get("requirement"))
    return usable(a["value"]) and (
        not row.get("requirement") or (preview(row) or {}).get("result") == "match"
    )


def dependencies(before, after):
    """Only invalidate dependent decisions, never edit a previous revision."""
    if before.get("series") != after.get("series") or before.get(
        "recipient"
    ) != after.get("recipient"):
        return
    old, rows = before["rows"], after["rows"]

    def value(r):
        return (r.get("decision") or {}).get("final") or (r.get("answer") or {}).get(
            "value", ""
        )

    for key in ("battery.energy", "battery.pack", "truck.volume", "common.payload"):
        previous = old.get(key, {})
        if (
            not value(previous)
            or key not in rows
            or value(previous) == value(rows[key])
        ):
            continue
        for k, r in rows.items():
            if k == key or r.get("internal") or r.get("blocked") or k not in old:
                continue
            if k not in (
                "common.payload",
                "truck.volume",
                "battery.energy",
                "battery.pack",
                "battery.mass",
            ) and not re.search(
                r"полная (?:эксплуатационная )?масса|автономност|продолжительность работы|время заряд",
                r["name"],
                re.IGNORECASE,
            ):
                continue
            if r.get("decision") and old[k].get("decision") == r["decision"]:
                r["dependency_review"] = {"key": key, "previous": r.pop("decision")}


def incompatible(source, target):
    """Reject an unsupported measurement point even if a model suggested it."""
    left, right = source.casefold(), target.casefold()
    for first, second in (
        ("номинальн", "пиков"),
        ("внутренн", "наружн"),
        ("кромк", "шарнир"),
        ("тяговое усилие", "вырывное усилие"),
        ("подъем стрелы", "поворот ковша"),
    ):
        if (first in left and second in right) or (second in left and first in right):
            return True
    return "высот" in right and "шарнир" in right and "шарнир" not in left


PARTIAL = (
    (
        "макс. преодолеваемый уклон, груженый",
        "допустимый продольный уклон",
        "",
        "Уточните длительность подъёма с грузом и уклон в градусах.",
    ),
    (
        "время заряда 15→100",
        "аккумуляторная батарея",
        "полная зарядка",
        "Сверить начальный заряд и мощность станции.",
    ),
    (
        "время заряда 15→95",
        "аккумуляторная батарея",
        "быстрая зарядка",
        "Разные методики: требуется время до 80% с указанием начального уровня.",
    ),
    (
        "терморегулирование",
        "аккумуляторная батарея",
        "автономная система охлаждения",
        "Уточните автономность системы охлаждения.",
    ),
    (
        "тип системы пожаротушения",
        "аккумуляторная батарея",
        "автономная система пожаротушения",
        "Уточните автономность и границы защиты АКБ.",
    ),
    (
        "количество мест",
        "кабина оператора",
        "основное и дополнительное сиденье",
        "Сверить число мест и дополнительное сиденье.",
    ),
    (
        "расположение кресла оператора",
        "кабина оператора",
        "боковое расположение",
        "Проверить обзор и управление в обоих направлениях.",
    ),
    (
        "тип кресла оператора",
        "кабина оператора",
        "сиденье регулируемое",
        "Запросите модель и регулировки кресла.",
    ),
    (
        "входное напряжение / частота",
        "внешняя система быстрой зарядки",
        "класс напряжения",
        "Согласуйте ввод и схему питания с учётом мощности.",
    ),
    (
        "запасное колесо в сборе",
        "запасной колесный диск",
        "",
        "Уточните комплектацию и включение в цену.",
    ),
    (
        "огнетушители",
        "углекислотные огнетушители",
        "",
        "Уточните тип, массу, количество и крепления.",
    ),
    (
        "световая сигнализация (проблесковый маяк)",
        "проблесковый маячок",
        "",
        "Подтвердите цвет маяка.",
    ),
    (
        "фары головного света",
        "фары led",
        "",
        "Проверить мощность, количество и режимы света.",
    ),
)


def links(items, rows):
    """A candidate can support a profile and a client row, never two measurement points."""
    assembled = {
        x["key"] for x in items if x.get("method") == "composite" and x.get("key")
    }
    for x in items:
        key = x.get("key")
        name = x.get("name", "").casefold().replace("ё", "е")
        if (
            key
            and "высот" in name
            and "шарнир" in rows.get(key, {}).get("name", "").lower()
            and "шарнир" not in name
        ):
            x.update(
                key="",
                note="Сверить точку измерения: по шарниру или по кромке. "
                + (x.get("note") or ""),
            )
        if (
            x.get("internal")
            or x.get("fromScan")
            or x.get("templateKey")
            or (x.get("relatedKey") and x["relatedKey"] not in assembled)
        ):
            continue
        if (
            x.get("value", "").strip() in {"", "/", "-", "—"}
            or x.get("method") == "composite"
        ):
            continue
        from .tech_matching import norm

        for src, subject, condition, note in PARTIAL:
            if not name.startswith(src):
                continue
            choices = [
                k
                for k, r in rows.items()
                if (k.startswith("custom.") or k == "common.grade")
                and r.get("requirement")
                and norm(r["name"]).startswith(subject)
                and norm(r["requirement"]).startswith(condition)
                and not any(
                    r.get(i)
                    for i in ("decision", "answer", "blocked", "internal", "derived")
                )
            ]
            if (
                len(choices) == 1
                and sum(norm(y.get("name") or "").startswith(src) for y in items) == 1
                and not any(
                    choices[0] in (y.get("key"), y.get("relatedKey")) for y in items
                )
            ):
                x.update(relatedKey=choices[0], relatedNote=note)
        for source, target, unit in [
            (
                r"полная масса|gross (?:vehicle |operating )?weight|整机总质量",
                r"полная эксплуатационная масса",
                r"кг|kg|т|t",
            ),
            (
                r"радиус поворота внутренний|внутренний радиус поворота|inner turning radius|内转弯半径",
                r"(?:радиус поворота .?внутренний|внутренний радиус поворота)",
                r"мм|mm|м|m",
            ),
        ]:
            if not re.fullmatch(source, name) or not re.fullmatch(
                r"[\d .,]+(?:" + unit + ")", x.get("value", ""), re.IGNORECASE
            ):
                continue
            choices = [
                k
                for k, r in rows.items()
                if k.startswith("custom.")
                and r.get("requirement")
                and re.match(target, r["name"], re.IGNORECASE)
                and not any(
                    r.get(i)
                    for i in ("decision", "answer", "blocked", "internal", "derived")
                )
            ]
            if len(choices) == 1 and not any(
                choices[0] in (y.get("key"), y.get("relatedKey")) for y in items
            ):
                x.update(
                    relatedKey=choices[0],
                    relatedNote="Проверить методику и условия измерения.",
                )


def advisory(row, rows):
    req = row.get("requirement", "").lower().replace("−", "-")
    climate = re.search(
        r"температур[^.\n]{0,70}?от\s*([+-]?\d+)\s*до\s*([+-]?\d+)", req
    )
    if climate:
        a = rows.get("common.ambient", {}).get("answer") or {}
        pair = re.findall(
            r"([+\-]?\d+)\s*°[сc]", a.get("value", "").lower().replace("−", "-")
        )
        if len(pair) == 2 and int(pair[0]) <= int(pair[1]):
            narrow = int(pair[0]) > int(climate[1]) or int(pair[1]) < int(climate[2])
            return {
                "kind": "climate",
                "title": "Диапазон уже ТЗ"
                if narrow
                else "Сверить условия эксплуатации",
                "text": f"ТЗ: {climate[1]}…{climate[2]} °C. Ответ: {pair[0]}…{pair[1]} °C. Остальные условия проверяются отдельно.",
                "question": "Подтвердите климатическое исполнение, защиту от влаги, пыли и коррозии.",
            }
    if "класс напряжения" in req or ("напряжен" in req and "свыше" in req):
        facts = [
            r
            for r in rows.values()
            if not r.get("internal") and not r.get("blocked") and r.get("answer")
        ]
        parts = [
            r["name"] + ": " + r["answer"]["value"]
            for r in facts
            if r["key"] == "charger.power"
            or r["name"]
            .lower()
            .startswith(("номинальная выходная мощность", "входное напряжение"))
        ]
        if row.get("answer"):
            parts.append("Ввод: " + row["answer"]["value"])
        if parts:
            return {
                "kind": "grid",
                "title": "Согласовать питание станции",
                "text": "; ".join(dict.fromkeys(parts))[:550],
                "question": "Подтвердите ввод с учётом порога мощности, нейтраль, преобразователь, разъёмы, число машин и границы поставки.",
            }
    if "ccs2" in req and re.search(
        "gb/?t", (row.get("answer") or {}).get("value", ""), re.IGNORECASE
    ):
        return {
            "kind": "interface",
            "title": "Разные разъёмы",
            "text": "GB/T не доказывает совместимость с CCS2.",
            "question": "Подтвердите разъём и протокол для этого исполнения.",
        }
    reason = issue(row)
    if reason:
        return {
            "kind": "method",
            "title": "Проверить основание",
            "text": reason,
            "question": reason + ". Подтвердите значение и условия.",
        }
    return None
