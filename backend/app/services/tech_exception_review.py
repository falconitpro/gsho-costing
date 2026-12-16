"""Локальная проверка. Не меняет исходные строки, визы, допуски и кэш."""

import re
from collections import Counter

from .tech_bounds import region
from .tech_semantics import TIPS, question_context


def normal(text):
    return " ".join((text or "").replace("−", "-").replace("ё", "е").split()).strip(
        " ;."
    )


def interval(text, unit=""):
    text = normal(text)
    if len(text) > 180 or sum(c.isdigit() for c in text) > 24:
        return None
    text = re.sub(r"(?<=\d)\s*[-—]\s*(?=\d)", "–", text)
    text = re.sub(
        r"^(не ниже|не меньше|at least|不少于)\s*", "≥", text, flags=re.IGNORECASE
    )
    text = re.sub(
        r"^(не выше|не больше|at most|不超过)\s*", "≤", text, flags=re.IGNORECASE
    )
    # Дополнительные размерности ограничены советом; не меняют условия выпуска.
    suffixes = {
        "мкм": ("микрон", 1),
        "µm": ("микрон", 1),
        "μm": ("микрон", 1),
        "ч": ("время", 60),
        "мин": ("время", 1),
        "min": ("время", 1),
        "h": ("время", 60),
    }
    for suffix in sorted(suffixes, key=len, reverse=True):
        if text.endswith(suffix) and re.search(r"\d\s*$", text[: -len(suffix)]):
            kind, scale = suffixes[suffix]
            if unit and suffixes.get(unit, ("",))[0] != kind:
                return None
            span = region(text[: -len(suffix)].strip(), "")
            if span and not span[0]:
                return (kind, span[1] * scale, span[2] * scale, *span[3:])
            return None
    if unit in suffixes:
        return interval(text + " " + unit) if re.search(r"\d$", text) else None
    return region(text, unit)


def boundary(req, val, unit):
    # Только один предел в конце условия, без альтернатив и других чисел.
    m = re.fullmatch(
        r"[^0-9<>≥≤;:]{1,110}?,\s*((?:не более|не менее|≥|≤)\s*\d[^;]*)",
        req,
        re.IGNORECASE,
    )
    if m and not re.search(r"\b(?:или|кроме|если)\b", req, re.IGNORECASE):
        req = m[1]
    a, b = interval(req, unit), interval(val, unit)
    if not a or not b or not a[0] or a[0] != b[0]:
        return ""
    _, lo, hi, left, right = a
    _, start, end, inc_l, inc_r = b
    if (
        end < lo
        or start > hi
        or end == lo
        and not (inc_r and left)
        or start == hi
        and not (inc_l and right)
    ):
        return "outside"
    if (start > lo or start == lo and (left or not inc_l)) and (
        end < hi or end == hi and (right or not inc_r)
    ):
        return "inside"
    return "overlap"


def clauses(req):
    parts = [
        s.strip()
        for s in re.split(r"[;\n]+|(?<=[а-яА-Я%])\.\s+(?=[А-Я])", req)
        if s.strip()
    ]
    if 1 < len(parts) <= 24 and not re.search(
        r"\b(?:или|либо|вариант\w*)\b", req, re.IGNORECASE
    ):
        return parts
    return []


def conditions(req):
    parts = clauses(req)
    if parts:
        return parts
    checks = []
    for pattern, label in [
        (r"остаточн|сохранен\w* емкост", "Остаточная ёмкость после циклов"),
        (r"цикл", "Количество и глубина циклов"),
        (r"влажност", "Допустимая влажность"),
        (r"температур\w* окружающ", "Температура окружающей среды"),
        (r"обводнен|шахтн\w* вод", "Контакт с водой"),
        (r"коррози|агрессивност", "Коррозионная стойкость"),
        (r"пыл", "Пылезащита"),
        (r"абразивн", "Абразивность"),
        (r"насыпн", "Насыпная плотность"),
        (r"размер.*куска", "Предельный размер куска"),
    ]:
        if re.search(pattern, normal(req).casefold()):
            checks.append(label)
    return checks if len(checks) > 1 else []


def diagnose(x, row):
    name, req, val = (normal(x.get(k)) for k in ("name", "requirement", "value"))
    unit = normal(x.get("unit") or row.get("unit"))
    context = (name + " " + req).lower()
    answer = val.lower()
    disputed = "различаются" in (x.get("semantic") or "")
    flag = x.get("kind") == "diff"
    if not val:
        return (
            (
                "Нет ответа",
                "Запросите конкретное значение и единицу для выбранного исполнения.",
            )
            if disputed or flag
            else None
        )
    if "рем" in context and "точечн" in answer and (flag or "точечн" in context):
        return (
            "Вариант",
            "Сверьте тип крепления и применимость альтернативы. Другой тип сам по себе не доказывает ухудшение.",
        )
    if (
        "вариант" in context
        and ("кпп" in context or "коробка передач" in context)
        and "ступен" in answer
    ):
        return (
            "Риск",
            "Сопоставьте схему привода и число передач с каждым допустимым вариантом отдельно.",
        )
    if re.search(r"опци|вариант|\bили\b|по заказу", answer):
        option = re.search(
            r"опци\w*\s+(\d+(?:[.,]\d+)?\s*[–-]\s*\d+(?:[.,]\d+)?\s*(?:м³|м3|m³|m3))$",
            val,
            re.IGNORECASE,
        )
        if option and ("кузов" in context or "ковш" in context):
            target = interval(req, unit or "м³")
            span = interval(option[1], unit or "м³")
            if (
                span
                and target
                and target[0] == span[0]
                and target[1].is_finite()
                and target[3]
                and span[1] <= target[1] <= span[2]
            ):
                return (
                    "Вариант",
                    f"Запросите исполнение {target[1]:f} м³, цену и срок. Опция не входит в базу автоматически.",
                )
        if disputed or flag:
            return (
                "Вариант",
                "Разделите базу и опцию. Подтвердите выбранное исполнение, цену и срок.",
            )
    bound = boundary(req, val, unit) if req and len(req) < 250 else ""
    if bound == "outside":
        return (
            "Риск",
            "Диапазоны не пересекаются. Сверьте базу измерения и запросите исполнение по ТЗ.",
        )
    if bound == "overlap":
        return (
            "Режим",
            "Только часть диапазона удовлетворяет ТЗ. Запросите гарантированный предел.",
        )
    if flag:
        return (
            "Риск",
            "Проверьте отклонение и последствия для заказчика. Не заменяйте исходный ответ.",
        )
    if not disputed:
        return None
    if "условия эксплуатации" in context and len(conditions(req)) > 1:
        return (
            "Состав",
            "Проверьте каждый фактор среды отдельно. Назначение машины не подтверждает рабочие пределы.",
        )
    if "столкновен" in context:
        return (
            "Состав",
            "Уточните обнаружение людей и техники, зону предупреждения и состав базового исполнения.",
        )
    if "температур" in context:
        return (
            "Режим",
            "Сопоставьте крайние температуры с условиями объекта отдельно для хранения, запуска и работы.",
        )
    if "цикл" in context and "цикл" in answer:
        return (
            "Состав",
            "Уточните глубину разряда, число полных циклов, остаточную ёмкость и метод испытания.",
        )
    if "автономн" in context and "охлажд" in answer:
        return (
            "Состав",
            "Уточните автономность контура: тип теплоносителя её не подтверждает.",
        )
    if "рекуперац" in context and "энерг" in context:
        return (
            "Режим",
            "Уточните энергию, мощность, ток и длительность отдельно. Амперы не равны кВт·ч.",
        )
    if "soc" in context and "энерг" in context:
        return "Состав", "Разнесите окно SOC в процентах и полезную энергию в кВт·ч."
    if "заряд" in context and ("мин" in answer or "soc" in context):
        return (
            "Режим",
            "Сверьте начальный и конечный SOC, температуру и мощность станции до сравнения времени.",
        )
    if "панель" in context or "диспле" in answer:
        return (
            "Состав",
            "Перечислите постоянно отображаемые параметры. Тип дисплея не подтверждает их перечень.",
        )
    if "фар" in context and "led" in answer:
        return (
            "Состав",
            "Сверьте расположение, количество, мощность каждой фары и переключение света.",
        )
    if "разъем" in context or "протокол" in context:
        return (
            "Состав",
            "Назовите отдельно физический разъём, стандарт связи и редакцию протокола с обеих сторон.",
        )
    if bound == "inside" or (req and req.casefold() == val.casefold() and len(req) > 4):
        return (
            "Сверка",
            "Значения сопоставимы. Сверьте узел, условия и подтверждение завода; это не допуск.",
        )
    if x.get("kind") == "mode" or re.search(r"мощност|момент|ток\b", context):
        return (
            "Режим",
            "Проверьте узел, длительность, номинал и пик. Не суммируйте без подтверждения.",
        )
    if x.get("kind") == "partial" or clauses(req):
        return (
            "Состав",
            "Подтвердите каждое условие отдельно, включая комплектацию и ограничения.",
        )
    return "Сверка", "Сверьте исходную ячейку, единицы и привязку к характеристике."


def exceptions(stored, rows):
    from .tech_linked_review import plan

    linked = plan({"items": stored.get("items", [])}, rows)
    return {
        x["key"]
        for x in stored.get("items", [])
        if x["key"] in rows and (x["key"] in linked or diagnose(x, rows[x["key"]]))
    }


def review(data, rows, cache, routes):
    from .tech_linked_review import plan

    linked = plan(data, rows)
    drafts = {k: v for g in data["linkedReview"] for k, v in g["drafts"].items()}
    items = []
    for x in data["items"]:
        r = rows.get(x["key"])
        if not r or r.get("internal") or r.get("blocked"):
            continue
        finding = linked.get(x["key"]) or diagnose(x, r)
        if finding and finding[0] == "Сверка":
            finding = diagnose(x, r) or finding
        if not finding:
            continue
        title, reason = finding
        disputed = "различаются" in (x.get("semantic") or "")
        tips = x.get("tipPair", [])
        if disputed and not tips and cache and routes is not None:
            code, _ = question_context(x, r, routes)
            pair = cache.get(code)
            if (
                isinstance(pair, list)
                and len(pair) == 2
                and pair[0] != pair[1]
                and all(type(v) is int and 0 <= v < len(TIPS) for v in pair)
            ):
                tips = [TIPS[i][0] for i in pair]
        a = r.get("answer") or {}
        req = x.get("requirement") or ""
        val = x.get("value") or ""
        source = a.get("file") or ""
        request = (r.get("source") or {}).get("file") or ""
        owner = (
            "Решение уже отражено"
            if x.get("offer")
            else "КД / ЗГД"
            if title in ("Риск", "Вариант")
            else "Сверка БХ"
            if a.get("confirmed")
            else "Завод"
        )
        name = x.get("name", "")
        question = (
            f"{name}: подтвердите исполнение"
            + (f" по условию «{req}»" if req else "")
            + ". "
        )
        if val:
            question += f"В ответе указано «{val}». "
        question += reason
        items.append(
            {
                "key": x["key"],
                "preliminary": drafts.get(x["key"]),
                "category": title,
                "origin": x.get("origin") if source else None,
                "reason": reason,
                "disputed": disputed,
                "tips": tips,
                "parts": conditions(req),
                "priority": "Первоочередная проверка"
                if title == "Риск" or x.get("risk") == "high"
                else "Обычная проверка",
                "source": source,
                "request": request,
                "owner": owner,
                "question": question,
                "approved": bool(x.get("offer")),
                "proposal": x.get("draft", "")
                if source
                and not r.get("dependency_review")
                and a.get("confirmation") != "Нет / 否"
                else "",
                "basis": f"{name}: ТЗ — {req or 'не задано'}; ответ — {val or 'не получен'}. {reason}",
            }
        )
    order = ["Риск", "Нет ответа", "Вариант", "Состав", "Режим", "Сверка"]
    items.sort(key=lambda i: (i["approved"], order.index(i["category"])))
    data["reviewDesk"] = {
        "items": items,
        "counts": dict(Counter(i["category"] for i in items)),
    }
