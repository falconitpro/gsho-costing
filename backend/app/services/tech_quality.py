"""Read-only diagnostics. Never infer approval or change a snapshot."""

import re
from decimal import Decimal

from .tech_preflight import norm

DIMENSIONS = {
    "длина": "мм см м mm cm m 毫米 米",
    "масса": "т кг t kg 吨 千克",
    "объём": "м³ м3 л m³ m3 l",
    "мощность": "Вт кВт МВт мВт W kW MW kw квт 千瓦",
    "энергия": "кВт·ч кВтч кВт*ч kWh kW·h kwh квтч квт·ч",
    "заряд": "Ач А·ч А*ч Ah A·h",
    "напряжение": "В кВ V kV 伏",
    "ток": "А A мА mA",
    "давление": "Па кПа МПа бар Pa kPa MPa bar",
    "скорость": "км/ч м/с km/h m/s",
    "угол": "° град град. градусов градуса градус",
    "температура": "°C °С ℃",
    "доля": "%",
    "момент": "Н·м Нм Nm N·m",
}
UNITS = {u: kind for kind, units in DIMENSIONS.items() for u in units.split()}
NAMES = {
    "длина": "ширина|высота|длина|колея|ширина колеи|колея колес|колея передних колес|колея задних колес|клиренс|дорожный просвет|радиус поворота|колесная база|轨距",
    "масса": "масса|грузоподъемность|полезная нагрузка|полная масса|снаряженная масса|масса без груза",
    "мощность": "мощность|номинальная мощность|мощность двигателя|пиковая мощность|мощность зарядного устройства",
    "энергия": "энергия акб|запас энергии|полная энергия акб|доступная энергия акб",
    "объём": "объем ковша|вместимость ковша|объем кузова",
    "напряжение": "напряжение|номинальное напряжение|напряжение акб|напряжение бортовой сети",
    "ток": "ток|ток заряда|зарядный ток",
    "давление": "давление|рабочее давление|давление в гидросистеме",
    "скорость": "скорость движения|максимальная скорость",
    "температура": "температура эксплуатации|рабочая температура",
    "доля": "кпд|коэффициент полезного действия",
    "момент": "крутящий момент|максимальный крутящий момент",
}
EXPECTED = {n: kind for kind, names in NAMES.items() for n in names.split("|")}
EXPECTED.update(
    {
        "радиус поворота внутренний": "длина",
        "радиус поворота внешний": "длина",
        "внутренний радиус поворота": "длина",
        "внешний радиус поворота": "длина",
        "масса зарядной станции": "масса",
    }
)
IDENTITY = {
    "бренд",
    "марка",
    "торговая марка",
    "бренд оборудования",
    "изготовитель",
    "завод-изготовитель",
    "производитель",
    "страна производства",
    "品牌",
}
NUMBER = r"[+−-]?(?:\d{1,3}(?: \d{3})+|\d+)(?:[.,]\d+)?"
SCALAR = re.compile(
    rf"(?:(не менее|не более|от|до|[≈≤≥<>=]+) *)?({NUMBER}) *([^\d\s]+[³3]?)?",
    re.IGNORECASE,
)
INTERVAL = re.compile(
    rf"(?:от )?({NUMBER}) *(?:до|–|…|—|-) *({NUMBER}) *([^\d\s]+[³3]?)?", re.IGNORECASE
)


def number(raw):
    return Decimal(raw.replace(" ", "").replace(",", ".").replace("−", "-"))


def batch_risks(rows, keys):
    from .tech_consistency import checks
    from .tech_preflight import issues

    selected = set(keys)
    flagged = set(issues(rows)) | set(checks(rows)) | set(checks(rows, answers=True))
    return selected & flagged or {
        key
        for key in selected
        if key in rows and any(n["field"] != "hint" for n in diagnose(rows[key]))
    }


def placeholder(name):
    return norm(name).strip(" :") in {"", "без названия", "-", "—"} or bool(
        re.fullmatch(
            r"(?:(?:условие(?: строки)?|параметр|строка)\s*№?\s*)?\d+(?:\.\d+)*\.?",
            norm(name),
        )
    )


def question(row):
    """One next action per row. Never changes approval or release eligibility."""
    state = row["state"]
    decision = (row.get("decision") or {}).get("kind")
    if state == "internal" or decision == "reject" or row.get("offer"):
        return None
    if decision == "alternative":
        return ("factory", "Запрошен другой вариант исполнения")
    if decision == "local" and not row.get("offer"):
        return ("check", "Проверьте согласование дооснащения")
    notes = [
        n
        for n in row.get("quality", [])
        if n["field"] != "hint" or not row.get("answer")
    ]
    if state == "blocked":
        return ("source", "Параметр не соответствует профилю машины")
    if row.get("cross") or row.get("clientCheck"):
        return ("source", row.get("cross") or row["clientCheck"])
    if notes:
        return ("source", notes[0]["reason"])
    if state == "diff":
        name = norm(row["name"])
        context = next((advice for pattern, advice in (
            ("поплавков|плавающ.*подвес|подвес.*ковш", "Запросите подтверждение типа подвески ковша и чертёж. Если исполнения нет, вынесите альтернативу на решение КД или ЗГД."),
            ("ширин|высот|длин|радиус|габарит", "Сверьте габарит с клетью, проходом и запасом для манёвра."),
            ("грузоподъем|ковш|кузов", "Сверьте объём, плотность груза и допустимую нагрузку."),
            ("масса|вес", "Проверьте ограничения подъёма и перевозки."),
            ("акб|батаре|энерги|напряжени|заряд", "Проверьте совместимость зарядки и длительность смены."),
        ) if re.search(pattern, name)), "")
        hard = (
            row.get("critical")
            or row.get("required")
            or re.search(
                r"обязательн|не допуска|строго|безопасн|тормоз|защит|габарит|грузоподъем|радиус|ропс|rops|fops",
                name + " " + norm(row.get("requirement")),
            )
        )
        if hard or context:
            return ("major", context or "Критичный параметр или обязательное условие ТЗ")
        if name in {"цвет", "цвет окраски", "цвет машины", "цвет кабины"}:
            return (
                "minor",
                "Различие в оформлении. Проверьте требования к окраске и маркировке",
            )
        return ("assess", "Сравните влияние на эксплуатацию и условия закупки")
    if state in {"missing", "verify", "empty"}:
        return (
            "factory",
            "Нужно подтверждение завода" if state == "verify" else "Запросить значение",
        )
    if state == "review":
        if (row.get("answer") or {}).get("value") and row.get("requirement"):
            from .tech_bounds import compare
            _, explanation = compare(row["answer"]["value"], row["requirement"], row.get("unit",""))
            from .tech_triage import advice
            route, _, tip = advice(row.get("name",""), row["requirement"], row["answer"]["value"], row.get("unit",""))
            if route == "clarify":
                return ("factory", tip)
            return ("check", explanation or tip)
        return ("check", row.get("reason") or "Сопоставьте формулировки вручную")
    if state in {"match", "fact"} and "key" in row:
        return ("accept", "Ответ подтверждён заводом, решение ещё не принято")
    return None


def diagnose(row, preview=False):
    if row.get("internal") or row.get("state") == "internal":
        return []
    notes = []

    def add(group, field, reason, action):
        notes.append(
            {"group": group, "field": field, "reason": reason, "action": action}
        )

    name = norm(row.get("name")).strip(" :")
    unit = (row.get("unit") or "").strip()
    kind = UNITS.get(unit)
    expected = EXPECTED.get(name) or EXPECTED.get(
        re.sub(r" (машины|оборудования)$", "", name)
    )
    target = expected or kind
    if expected and kind and expected != kind:
        add(
            "units",
            "unit",
            f"Для поля ожидается {expected}, задана единица «{unit}» ({kind}).",
            "Сверьте заголовок столбца и единицу поля.",
        )
    if placeholder(name):
        add(
            "source",
            "name",
            "Нет названия параметра или вместо него указан номер.",
            "Найдите заголовок строки в оригинале.",
        )
    fields = ["requirement", "value"] if preview else ["requirement", "hint", "answer"]
    for field in fields:
        raw = row.get(field)
        if field == "answer":
            raw = (raw or {}).get("value")
        text = " ".join(str("" if raw is None else raw).split())
        if not text or len(text) > 512:
            continue
        if target and re.search(r"(?<=\d)[ОOоoIlІ](?=\d)|\d[.,]{2,}\d", text):
            add("source", field, "Возможная ошибка распознавания числа.", "Сверьте символ и разделитель с оригиналом.")
            continue
        if target and text in UNITS:
            add("source", field, "Вместо значения указана единица.", "Проверьте смещение соседних столбцов.")
            continue
        if text.startswith("=") and re.search(r"[A-Za-z]+\d+|\(", text):
            add("source", field, "Вместо результата получена формула.", "Сверьте вычисленное значение в оригинале.")
            continue
        if text.lower() in {
            "#н/д",
            "#n/a",
            "#ref!",
            "#ссылка!",
            "#знач!",
            "#value!",
            "#div/0!",
            "#дел/0!",
        }:
            add(
                "source",
                field,
                "Ошибка формулы вместо значения.",
                "Проверьте исходную ячейку Excel.",
            )
            continue
        if name in IDENTITY and re.fullmatch(r"[\d., ]+", text):
            add(
                "meaning",
                field,
                "Вместо названия указано только число.",
                "Сверьте название с оригиналом и проверьте соседние столбцы.",
            )
            continue
        if not target:
            continue
        text = re.sub(r"° +([CС])\b", r"°\1", text)
        interval = INTERVAL.fullmatch(text)
        scalar = SCALAR.fullmatch(text)
        if not interval and not scalar:
            if (
                target == "длина"
                and re.search(r"\bугол наклона\b", text, re.IGNORECASE)
                and not re.search(r"\d\s*(?:мм|см|м)\b", text, re.IGNORECASE)
            ):
                add(
                    "meaning",
                    field,
                    "Вместо размера описан угол наклона.",
                    "Найдите линейный размер в ТЗ. Угол проверьте отдельно.",
                )
            continue
        suffix = (interval or scalar)[3]
        actual = UNITS.get(suffix)
        if actual and actual != target:
            add(
                "units",
                field,
                f"Ожидается {target}, указано «{suffix}» ({actual}).",
                "Проверьте привязку строки. Не пересчитывайте разные физические величины.",
            )
            continue
        if suffix and not actual:
            continue
        if not suffix and unit in {"", "-", "—"} and expected:
            add(
                "units",
                field,
                "Не указана единица измерения.",
                "Уточните единицу по заголовку или примечанию ТЗ.",
            )
        if interval and number(interval[1]) > number(interval[2]):
            add(
                "range",
                field,
                "Нижняя граница выше верхней.",
                "Сверьте порядок границ и знаки чисел.",
            )
        if scalar and not scalar[1] and expected:
            value = number(scalar[2])
            if (expected in {"длина", "объём", "масса"} and value <= 0) or (
                name == "кпд" and not 0 <= value <= 100
            ):
                add(
                    "range",
                    field,
                    "Проверьте диапазон: "
                    + (
                        "0–100 %."
                        if name == "кпд"
                        else "размер, масса или объём должны быть положительными."
                    ),
                    "Сверьте знак и десятичный разделитель.",
                )
    for field, message in (
        ("requirement", row.get("warning") or row.get("clientCheck")),
        ("answer", row.get("cross")),
    ):
        if message and not any(n["field"] == field for n in notes):
            add(
                "source",
                field,
                message,
                "Сопоставьте с оригиналом и связанными строками.",
            )
    return notes
