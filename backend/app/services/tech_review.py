"""Локальный поиск вариантов для проверки. Не заполняет ни ключ, ни ответ."""
import re
from collections import defaultdict
from . import technical_case as tc
from .tech_intake import eligible, measurement, proposals
from .tech_phrases import extract, enumerated

SITE = re.compile(r"клет[ьи]|выработ|тоннел|стволу|габариты груза|^объект$|условия эксплуатации|штрек|пандус|проезда|габариты прохода")
GENERIC = set("должен должна должно должны имеется имеет быть налич предусмотр оборудован система систем машины машин оборудован тип значен предлож требов установ допуска предусм исполн поставк поставщ менее более количест обеспеч параметр строк услови".split())


# Кандидаты только для сравнения с текстом, никогда не готовая привязка.
RELATED = {
    "полезная мощность двигателя": ("номинальная мощность",),
    "полноприводная": ("колесная формула", "тип и модель трансмиссии"),
    "переключение передач под нагрузкой": ("количество передач", "тип коробки передач"),
    "рабочий тормоз": ("тип рабочего тормоза", "способ рабочего"),
    "система автоматической активации тормоза": ("способ рабочего",),
    "вибродемпфирование кабины": ("уровень вибрации",),
    "ручной насос для заполн": ("насос ручной",),
    "автономная система пожаротушения": ("тип системы пожаротушения", "огнетушители"),
    "запасные шины": ("запасное колесо",),
    "системой проверки функци": ("тип стояночного тормоза",),
    "комплект инструмента": ("перечень прочего дополнительного",),
    "комплект специального инструмента": ("перечень прочего дополнительного",),
    "комплект расходных материалов": ("перечень прочего дополнительного",),
    "шины": ("типоразмер шин", "тип шин"),
    "освещение": ("тип освещения", "фонари рабочего освещения"),
    "выхлопная система": ("система очистки выхлопа",),
    "электрическая система": ("напряжение бортовой сети",),
    "камера заднего": ("количество камер обзора",),
    "звуковым и визуальным сигналом заднего": ("звуковая сигнализация заднего",),
}


def terms(text):
    return {w[:6] for w in re.findall(r"[а-яa-z]{4,}", tc.norm(text))
            if not any(w.startswith(stop) for stop in GENERIC)}


def review(items, rows):
    index = defaultdict(set)
    labels = {}
    for key, row in rows.items():
        if not eligible(key, row):
            continue
        labels[key] = terms(row["name"])
        for word in labels[key]:
            index[word].add(key)
    for item in items:
        if item.get("internal") or item.get("key"):
            continue
        name = tc.norm(item["name"])
        if SITE.search(name):
            item["route"] = "Условия объекта · не габариты машины"
            continue
        source = item["value"] if "условие строки" in name else name
        normalized = tc.norm(source)
        aliases = next((a for start, a in RELATED.items() if normalized.startswith(start)), ())
        if normalized.startswith("системой проверки функци") and "стояночного тормоза" not in normalized:
            aliases = ()
        close = [k for k in labels if aliases and tc.norm(rows[k]["name"]).startswith(aliases)]
        if close:
            item["suggestions"] = [option(k, rows[k], item["value"], "Смежная тема · проверьте смысл") for k in close[:3]]
            continue
        words = terms(source)
        if not words or len(words) > 28:
            item["route"] = "Проверьте контекст или разделите условие"
            continue
        matches = []
        for key in set().union(*(index[w] for w in words)):
            label = labels[key]
            if "темпер" in label and "окружа" in label and not words <= (label | {"рабоча", "воздух", "диапаз"}):
                continue
            overlap = words & label
            if len(overlap) < 2 or len(overlap) * 2 < min(len(words), len(label)):
                continue
            score = len(overlap) / len(words | label)
            if score >= .54 and len(words) <= len(label) + 2:
                matches.append((-score, key))
        if matches:
            item["suggestions"] = [option(key, rows[key], item["value"], "Похожее название")
                                   for _, key in sorted(matches)[:3]]
        else:
            item["route"] = "Отдельное условие или выбор вручную"


def option(key, row, value, reason):
    return {"key": key, "reason": reason, "measurement": measurement(value, row.get("unit", ""))}


def scan_lines(fragment, rows):
    """Оставляем оригинальную цитату с OCR-ошибками, в том числе в единицах."""
    output = []
    def pieces():
        for n, raw in enumerate(fragment["value"].splitlines(), 1):
            parts = enumerated(raw)
            for i, part in enumerate(parts, 1):
                yield str(n) + (f" · часть {i}" if len(parts)>1 else ""), raw, part
    for n, original, part in pieces():
        text = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", part.strip(" |_."))
        if not 5 <= len(text) <= 512 or not re.search(r"[а-яА-ЯёЁa-zA-Z]{3}|[\u3400-\u9fff]{2}", text):
            continue
        text=text.replace("：",":")
        cells = [part.strip() for part in text.split("|") if part.strip()]
        pair = extract(text)
        if pair:
            name, value = pair
        elif len(cells) == 3 and re.search(r"\d", cells[-1]) and len(cells[1]) <= 12:
            name, unit, value = cells
            value = value + " " + unit
        else:
            parts = re.split(r"\s*(?:[:|]|\s[—–]\s)\s*|\s+(?=(?:не более|не менее|≥|≤|от |до )\s*\d)", text, maxsplit=1, flags=re.I)
            if len(parts) != 2:
                continue
            name, value = parts
        if not re.search(r"[а-яА-ЯёЁa-zA-Z]{3}|[\u3400-\u9fff]{2}", name) or not re.search(r"\d", value) or re.match(r"^(стр\.|лист|раздел|страниц|таблиц|инн|телефон|тел\.|дата)", name, re.I):
            continue
        where = f'{fragment["file"]} · {fragment["name"]} · строка {n}'
        item = tc.classify([(where, name + " | " + value)], rows)[0]
        item["quote"] = original
        if not SITE.search(tc.norm(name)):
            proposals([item], rows)
        else:
            item["key"] = ""
        key = item["key"]
        item.update(method="scan", key="", value=value)
        if key:
            item["suggestions"] = [option(key, rows[key], value, "Скан · сверьте цифры и единицу")]
        item.pop("measurement", None)
        output.append(item)
        if len(output) == 40:
            break
    return output
