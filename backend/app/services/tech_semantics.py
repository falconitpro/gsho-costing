"""Closed vocabulary only. Never put excerpts, numbers, IDs, filenames or model prose on the wire."""

import re
import json
from . import technical_case as tc

TERMS = {
    "нагрузка": "грузопод|полезная нагрузка",
    "масса": "масс|вес машины",
    "батарея": "акб|батаре|电池",
    "энергия": "энерги|квт[· ]?ч",
    "напряжение": "напряж|伏特",
    "ёмкость": "ёмкост|емкост|а[· ]ч",
    "окно заряда": "soc|уровень заряда",
    "время": "минут|мин\\b|час|длительност",
    "заряд": "заряд|充电",
    "ток": "\\bток",
    "кпд": "кпд|коэффициент полезн",
    "доля или процент": "%|процент|доля",
    "мощность": "мощност|квт",
    "тяга": "тягов|привод",
    "двигатель": "мотор|двигател",
    "суммарно": "суммар|общая мощность",
    "на единицу": "одного|на один|каждого",
    "пиковая": "пик|макс",
    "номинальная": "номинал|продолжительн",
    "скорость": "скорост",
    "с грузом": "груж|с грузом",
    "порожний": "порож|без груза",
    "клиренс": "просвет|клиренс",
    "кузов": "кузов",
    "объём": "объем|объём|вместимост",
    "высота": "высот",
    "шарнир": "шарнир",
    "кромка": "кромк",
    "безопасность": "безопас|пожар|тормоз",
    "ремень": "ремень|ремн",
    "втягивающийся": "втягива",
    "генератор": "генератор",
    "преобразователь": "преобразоват|dc/dc",
    "тип": "\\bтип\\b",
    "изготовитель": "изготовител|производител",
    "модель": "модель|марка",
    "стандарт": "стандарт|базов",
    "опция": "опци|选配|optional",
    "нет": "отсутств|\\bнет\\b|не входит",
    "да": "^да$|^есть$|соответствует",
    "уточнение": "согласован|зависит|уточн",
    "не менее": "не менее|≥",
    "не более": "не более|≤",
    "диапазон": "диапазон|\\d\\s*[–…]\\s*\\d",
    "единицы": "единиц|формат excel",
    "условие": "комментарий завода|при условии|ограничен",
}
RULES = [(term, re.compile(pattern, re.I)) for term, pattern in TERMS.items()]
TIPS = [
    (
        "Уточнить базу измерения",
        "Укажите точку измерения и условия испытания.",
        "请说明测量位置和试验条件。",
    ),
    (
        "Разделить исполнения",
        "Представьте отдельные параметры каждого исполнения.",
        "请分别提供各配置的参数。",
    ),
    (
        "Сверить режим",
        "Уточните номинальный и пиковый режимы, длительность и нагрузку.",
        "请注明额定及峰值工况、持续时间和负载。",
    ),
    (
        "Проверить единицы",
        "Укажите единицы и метод пересчёта.",
        "请注明单位及换算方法。",
    ),
    (
        "Проверить состав",
        "Уточните, что входит в базовую поставку, а что является опцией.",
        "请区分标配和选配。",
    ),
    (
        "Запросить доказательство",
        "Приложите паспорт или протокол испытаний.",
        "请附技术资料或试验报告。",
    ),
    (
        "Не сопоставлять",
        "Укажите характеристику именно запрошенного узла.",
        "请提供所要求部件的具体参数。",
    ),
]


def terms(value):
    return [label for label, pattern in RULES if pattern.search((value or "")[:1800])][
        :10
    ]


def context(row):
    a = row.get("answer") or {}
    return [
        terms(row.get("name")),
        terms(row.get("requirement")),
        terms(a.get("value")),
        terms(a.get("evidence")),
    ]


def request_terms(model, pack, second, tags):
    from .tech_validation import tagged_choices

    prompt = (
        "Независимый инженерный контроль: найди риск неверного сопоставления. "
        if second
        else "Сравни технический смысл требования и ответа. "
    ) + (
        "Для каждого набора [узел,требование,ответ,примечание,необязательные темы архивных подсказок] выбери самое важное уточнение. Подсказка не факт. Не делай выводов о соответствии. "
        "Коды уточнений: "
        + json.dumps(dict(enumerate(t[0] for t in TIPS)), ensure_ascii=False)
        + '. Вход — объект: метка → набор. Верни только JSON {"choices":[["метка",код]]}. '
        + f"Скопируй каждую из {len(tags)} меток ровно один раз. Код — целое число из списка."
        + " Не добавляй новые метки, текст или оценки соответствия."
    )
    raw = model.complete_json(
        prompt,
        json.dumps(dict(zip(tags, pack, strict=True)), ensure_ascii=False),
        max_tokens=1200,
    )
    return tagged_choices(raw, tags, len(TIPS))


def call(model, pack, second):
    response = request_terms(model, pack, second, [f"G{i}" for i in range(len(pack))])
    if response.violations:
        raise ValueError()
    return list(response.good.values())


def question_context(x, row, routing):
    data = context(row)
    if x.get("leads"):
        data.append([terms(l["name"]) for l in x["leads"][:3]])
    return "context:" + tc.digest([routing, data, "keyed-v3"]), data


def analyze(result, rows, provider, routing, recovery=None, carry=None):
    from .tech_validation import Recovery, integer, timed

    recovery = recovery or Recovery()
    result["validation"] = recovery.report
    pending = {}
    cache = result["cache"]
    keys = {}
    carry = carry or {}
    partial = carry.get("first", {})
    postponed = {k: i for i, k in enumerate(carry.get("postponed", []))}
    tags = {}
    for x in result["items"]:
        if x["route"] in ("done", "confirm") or (
            x["route"] == "fill" and not x.get("leads")
        ):
            continue
        code, data = question_context(x, rows[x["key"]], routing)
        if not any(data):
            continue
        tags.setdefault(code, len(tags))
        keys[x["key"]] = code
        pair = cache.get(code)
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not all(integer(v, len(TIPS)) for v in pair)
        ):
            cache.pop(code, None)
            pending[code] = data
    reused = len(set(keys.values())) - len(pending)
    # A page includes both new first passes and unfinished second passes.
    # Previously unattempted groups go first so a repeated defect cannot starve the tail.
    ordered = sorted(pending, key=lambda k: postponed.get(k, -1))
    page = ordered[:128]
    held = {k: partial[k] for k in page if integer(partial.get(k), len(TIPS))}
    payloads = {k: (tags[k], data) for k, data in pending.items()}

    def request(pack, timeout, second):
        prefix = "B" if second else "A"
        labels = [prefix + str(tag) for tag, _ in pack]
        return request_terms(
            timed(provider(second), timeout), [data for _, data in pack], second, labels
        )

    first = recovery.run(
        "terms",
        {k: payloads[k] for k in ordered if k not in held},
        reused + len(held),
        lambda pack, timeout: request(pack, timeout, False),
        cap=128 - len(held),
    )
    first.update(held)
    second = recovery.run(
        "second",
        {k: payloads[k] for k in first},
        reused,
        lambda pack, timeout: request(pack, timeout, True),
    )
    cache.update({k: [first[k], v] for k, v in second.items()})
    unfinished = {
        k: partial[k] for k in ordered[128:] if integer(partial.get(k), len(TIPS))
    }
    unfinished.update({k: v for k, v in first.items() if k not in second})
    result["_carry"] = dict(
        first=unfinished, postponed=ordered[128:] + [k for k in page if k not in second]
    )
    result["page"] = dict(
        groups=len(page),
        waiting=max(0, len(ordered) - len(page)),
        resumed=len(held),
        awaitingSecond=len(unfinished),
    )
    if len(second) != len(pending):
        result["failed"] = True
    recovery.report["outcome"] = (
        "complete"
        if not result.get("failed")
        else "partial"
        if result.get("ai") or second or reused or first
        else "fallback"
    )
    accepted = contested = 0
    bykey = {}
    for x in result["items"]:
        x.pop("semantic", None)
        x.pop("semanticOrigin", None)
        x.pop("tipPair", None)
        pair = cache.get(keys.get(x["key"]))
        if not pair:
            continue
        x["semanticOrigin"] = "model" if keys[x["key"]] in pending else "cache"
        if pair[0] != pair[1]:
            x["tipPair"] = [TIPS[i][0] for i in pair]
            x["semantic"] = "Выводы ИИ различаются. Проверить вручную."
            contested += 1
        else:
            tip, ru, zh = TIPS[pair[0]]
            x["semantic"] = "Две проверки ИИ: " + tip
            bykey[x["key"]] = ru + " / " + zh
            accepted += 1
    for packet in result["packets"]:
        packet["suggestions"] = list(
            dict.fromkeys(bykey[k] for k in packet["keys"] if k in bykey)
        )
    current = set(keys.values())
    for k in list(cache):
        if k.startswith("context:") and k not in current:
            del cache[k]
    result["semanticStats"] = dict(
        accepted=accepted, contested=contested, skipped=len(keys) - accepted - contested
    )
    result["semanticGroups"] = dict(
        fresh=sum(k in cache and k in pending for k in current),
        reused=sum(k in cache and k not in pending for k in current),
        missing=sum(k not in cache for k in current),
    )
