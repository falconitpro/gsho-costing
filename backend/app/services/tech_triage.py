"""Разбор прежних записей. Не меняет ни ТЗ, ни решение по ответу."""

import re
from .technical_case import norm


def incomplete(req, value):
    a, b = norm(value), norm(req)
    if a in {"n/a", "n.a", "不适用", "не применимо", "неприменимо"}:
        return "Применимость", "Почему пункт неприменим? Укажите вариант исполнения."
    if re.fullmatch(r"ука(?:зать|жите)(?: (?:значение|количество|тип|марку|модель))?|待定|待确认|请填写|tbc", a):
        return "Вместо ответа инструкция", "Запросите фактическое значение вместо инструкции."
    if a in {"да", "есть", "yes", "是", "有", "подтверждено", "符合"} and re.search(r"указать.{0,20}количество|数量", b):
        return "Нет количества", "Укажите количество на одну машину и распределение по местам установки."
    if a in {"подтверждено", "符合要求", "满足要求", "待提供"} and b not in {"да", "есть"}:
        return "Нет конкретного ответа", "Запросите исполнение и значения по каждому условию."


def advice(name, req, value, unit):
    a, b = norm(value), norm(req)
    if not a or not b:
        return "review", "Источник", "Сверьте исходное обозначение и номер строки."
    if a in {
        "соответствует",
        "符合",
        "complies",
        "подтверждаем",
        "будет указано",
        "уточняется",
        "нет данных",
        "н/д",
        "tbd",
        "не указано",
        "по запросу",
        "неизвестно",
        "-",
        "—",
    }:
        if b in {"нет", "не соответствует", "no", "否"} or re.search(
            r"запрещ|не допуска|исключить|отсутств", b
        ):
            return (
                "review",
                "Запрет или исключение",
                "Условие отрицательное. Выясните, что именно подтверждает изготовитель.",
            )
        if (
            re.search(r"количеств|число|штук|комплектност", norm(name) + " " + b)
            or re.fullmatch(r"\d+\s*(?:шт|ед)?", b)
            and norm(unit) in {"", "шт", "ед"}
        ):
            ask = (
                "Укажите количество на одну машину и распределение по местам установки."
            )
        elif re.search(
            r"сертифик|безопасн|взрыв|тормоз|защит|rops|fops", norm(name) + " " + b
        ):
            ask = "Уточните исполнение и приложите подтверждающий документ. Проверьте применимость к этой модели."
        elif re.search(r"\d", b):
            ask = "Дайте фактические значения и гарантированные пределы с единицами по каждому условию."
        else:
            ask = "Опишите исполнение по каждому пункту требования и отдельно перечислите исключения."
        return "clarify", "Нет конкретного ответа", ask
    if (
        b
        in {
            "предложение поставщика",
            "по предложению завода",
            "указать марку",
            "указать модель",
            "указать тип",
            "указать производителя",
        }
        and a not in {"да", "нет", "-", "—", "по запросу"}
        and a != b
    ):
        return (
            "fact",
            "Без заданного предела",
            "Клиент просит назвать вариант. Подтвердите конкретное исполнение у завода.",
        )
    if (
        a == b
        and re.fullmatch(r"(?=.*[a-zа-я])(?=.*\d)[а-яa-z0-9 .()/-]{2,100}", a)
        and not re.search(r"\b(или|либо|до|от|не|менее|более|указать)\b", a)
        and not unit.strip()
    ):
        return (
            "similar",
            "Одинаковая запись",
            "Обозначения совпали буквально, но завод должен подтвердить модель и исполнение.",
        )
    if re.search(r"\b(?:или|либо)\b", b):
        choices = re.split(r"\s+(?:или|либо)\s+", b)
        if (
            len(choices) == 2
            and a in choices
            and all(
                re.fullmatch(r"[а-яa-z-]+(?: [а-яa-z-]+){0,2}", c)
                and not re.search(r"\b(?:без|не|кроме|при|с|и)\b", c)
                for c in choices
            )
        ):
            return (
                "similar",
                "Указан один вариант",
                "Вариант дословно есть в перечне. Подтвердите применимость у завода.",
            )
        return (
            "review",
            "Альтернативы",
            "Сверьте выбранный вариант с перечнем и общими условиями. Не объединяйте разные исполнения.",
        )
    if re.search(r"\d", a) and re.search(r"\d", b):
        return (
            "review",
            "Числа и состав",
            "Сверьте размерность, границы и число значений. Совпадения одного числа недостаточно.",
        )
    if re.search(r"кроме|однако|но |без |не |исключ", a):
        return (
            "review",
            "Оговорка",
            "Проверьте исключение в описании. При расхождении передайте отклонение КД или ЗГД.",
        )
    return (
        "review",
        "Описание исполнения",
        "Сопоставьте функцию, состав и условия работы. При нехватке данных запросите описание или чертёж.",
    )


def evidence(req, value):
    """Фрагменты показываем для сверки, не считаем разницу чисел отклонением."""

    def fragments(text):
        return list(
            dict.fromkeys(
                re.findall(
                    r"(?<!\w)[+−-]?\d+(?:[.,]\d+)?(?:\s?(?:мм|см|м³|кг|кВт|шт|км/ч|°С|°C|%|°|т|м)(?!\w))?",
                    text[:2000],
                )
            )
        )[:8]

    before, after = fragments(req), fragments(value)
    if before and before != after:
        return (
            "Числа в ТЗ: "
            + ", ".join(before)
            + " · в записи: "
            + (", ".join(after) or "не найдены")
        )
    return ""


def explain(row):
    if row["state"] in {"review", "fact", "similar"} and not (
        row["machine"] or row["quality"] or row.get("originConflict")
    ):
        gap = incomplete(row["requirement"], row["value"])
        if gap:
            negative = re.search(r"запрещ|не допуска|исключить|отсутств|^(нет|no|否)$", norm(row["requirement"]))
            row.update(state="review" if negative else "clarify", category=gap[0], reason=gap[1])
            if negative:
                row.update(category="Запрет или исключение", reason="Сверьте отрицательное условие с источником.")
            return
    if row["state"] == "review":
        if row["machine"] or row["quality"] or row.get("originConflict"):
            row["category"] = "Источник и перевод"
        elif row.get("reason") and not row["reason"].startswith(
            ("Запросите фактическое значение", "Ответ не содержит")
        ):
            row["category"] = "Пределы и единицы"
        else:
            row["state"], row["category"], row["reason"] = advice(
                row["name"], row["requirement"], row["value"], row["unit"]
            )
    if row["state"] in {"clarify", "review"}:
        row["evidence"] = evidence(row["requirement"], row["value"])


def blueprint(pos, intake, previous):
    from .tech_assembly import inputs
    from .tech_profiles import preview

    profile = intake["profile"]
    picked = (getattr(pos, "tech_params", None) or {}).get("_pick") or {}
    raw = inputs(pos)
    data = preview(profile, raw) if profile else None
    lines = (
        data["fields"]
        if data
        else [
            dict(
                key="position." + r["id"],
                name=r["name_ru"],
                section=r["section"],
                unit=r["unit"],
                requirement=r["customer_requirement_ru"],
            )
            for r in raw
            if not r["local_ru"]
        ]
    )
    excluded = data["excluded"] if data else []
    prior = (previous or {}).get("rows", {})
    from .tech_engineering import limits, LIMITS
    lookup = {r["id"]: r for r in raw}
    conditions = limits({r["key"]: dict(r, section=lookup.get(r["key"].removeprefix("position."), {}).get("section") or r["section"])
                         for r in lines}, profile) if profile else {}
    return {
        "conditions": [{"label": LIMITS[k][0], "question": LIMITS[k][2],
                        "values": [f"{value} {unit}".strip() for _, value, unit in sources]}
                       for k, sources in conditions.items()],
        "source": len(raw),
        "hints": sum(bool(r.get("value")) for r in raw),
        "parameters": sum(not r["key"].startswith("position.") for r in lines),
        "external": sum(r["key"].startswith("position.") for r in lines),
        "excluded": [{"name": r["name"], "reason": r["reason"]} for r in excluded],
        "prefilled": sum(bool((getattr(r, "source_ref", None) or {}).get("prefill")) for r in getattr(pos, "tech_param_rows", None) or []),
        "prefillOrigin": picked.get("origin", ""),
        "makerChoice": {k: picked.get(k) or "" for k in ("factory_id", "factory", "trademark")}
            if picked.get("factory_id") and picked.get("model") == getattr(pos, "model", None) else None,
        "priorAnswers": sum(bool(r.get("answer")) for r in prior.values()),
        "priorDecisions": sum(bool(r.get("decision")) for r in prior.values()),
        "fields": [
            {
                "name": r["name"],
                "section": r["section"],
                "unit": r["unit"],
                "requirement": r["requirement"],
            }
            for r in lines
        ],
    }
