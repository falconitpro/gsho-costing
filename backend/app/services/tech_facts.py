"""Read-only facts for the calculation desk. No approvals or propagation to source rows."""

import json
import re
from collections import defaultdict
from decimal import Decimal

from . import tech_archive as arc
from . import technical_case as tc
from .tech_evidence import issue
from .tech_matching import preview
from .tech_quality import diagnose

UNITS = {
    "кг": ("кг", "kg"),
    "т": ("т", "тн", "t"),
    "кВт": ("квт", "kw"),
    "В": ("в", "v"),
    "А": ("а", "a"),
    "кВт·ч": ("квт·ч", "kwh", "квтч"),
    "А·ч": ("а·ч", "ah", "ач"),
    "мин": ("мин", "min"),
    "ч": ("ч", "h"),
    "шт": ("шт", "pcs"),
    "об/мин": ("об/мин", "r/min", "rpm"),
    "мм": ("мм", "mm"),
    "IP": ("ip",),
    "км/ч": ("км/ч", "km/h"),
    "с": ("с", "s"),
}
ALIASES = {alias: k for k, items in UNITS.items() for alias in items}


def unit(raw):
    raw = arc.norm(raw).lower().strip(".")
    if raw in ("", "-", "—"):
        return ""
    if raw in ALIASES:
        return ALIASES[raw]
    parts = re.split(r"\s+/\s+", raw)
    units = {ALIASES.get(x.strip(".")) for x in parts}
    return units.pop() if len(units) == 1 and None not in units else None


def normalize(value, target):
    """Only exact scalar conversions. Never infer a mode from dimensions alone."""
    m = re.fullmatch(
        r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d{1,14})([.,]\d{1,8})?\s*([^\d]+)", value
    )
    if not m:
        return ""
    src = unit(m[3])
    if not src or not target:
        return ""
    n = Decimal("".join(m[1].split()) + (m[2] or "").replace(",", "."))
    if target != src:
        factor = {("т", "кг"): 1000, ("ч", "мин"): 60}
        if (src, target) in factor:
            n *= factor[src, target]
        elif (target, src) in factor:
            n /= factor[target, src]
            if n.as_tuple().exponent < -10:
                return ""
        else:
            return ""
    return format(n.normalize(), "f").replace(".", ",") + " " + target


def clean(s):
    return arc.norm(s).casefold().replace("ё", "е").strip(" ;.")


def concept(r):
    name = clean(r["name"])
    section = clean(r.get("section"))
    text = section + " " + name
    if name in {
        "номинальная полезная нагрузка",
        "грузоподъемность",
        "номинальная грузоподъемность",
        "payload",
    }:
        return "payload"
    if name in {
        "полная масса",
        "масса машины при номинальной загрузке",
        "полная эксплуатационная масса, тн",
    }:
        return "loaded"
    if name in {"масса машины без груза с установленной акб", "снаряженная масса"}:
        return "curb"
    if re.search("тяговая акб|тяговой батареи", text):
        if name in {"номинальное напряжение батареи", "номинальное напряжение блока"}:
            return "battery.voltage"
        if name in {"номинальная емкость по заряду", "номинальная емкость блока"}:
            return "battery.charge"
        if name in {
            "полная номинальная энергия батареи",
            "общая номинальная энергия аккумуляторного блока",
        }:
            return "battery.energy"
    if "зарядная стан" in section and name in {
        "номинальная мощность на выходе станции",
        "номинальная выходная мощность",
    }:
        return "station.output"
    if re.search(
        "тяговые (электродвигатели|моторы)|тяговый электрический двигатель", text
    ) and (
        name == "номинальная частота вращения"
        or clean(r.get("requirement")) == "номинальные обороты. указать"
    ):
        return "traction.rpm"
    if name in {"степень защиты, не ниже", "степень защиты электрооборудования"}:
        return "protection"
    if name == "указатели поворота":
        return "turn"
    if ("вспомогательн" in text or "моторы всп" in text) and (
        name == "тип охлаждения"
        or clean(r.get("requirement")) == "жидкостное охлаждение"
    ):
        return "aux.cooling"
    return ""


def split(name, value):
    """The order comes from explicit labels, not a guess based on magnitude."""
    n = clean(name)
    m = re.fullmatch(r"(\d+)\s*,\s*(интегрированы в .+)", value, re.IGNORECASE)
    if m and "количество" in n:
        return [("Количество", m[1]), ("Установка", m[2])]
    m = re.fullmatch(r"(\d+(?:[.,]\d+)? кВт)\s*/\s*(\d+ с)", value)
    if m and re.search("пиковая мощность.*длительност", n):
        return [("Пиковая мощность", m[1]), ("Длительность", m[2])]
    m = re.fullmatch(r"(\d+)\s*/\s*(\d+) кВт", value)
    if m and re.search("номинальная / пиковая мощность", n):
        return [
            ("Номинальная мощность", m[1] + " кВт"),
            ("Пиковая мощность", m[2] + " кВт"),
        ]
    m = re.fullmatch(r"(\d+ А)\s*/\s*(\d+C)", value)
    if m and "c-rate" in n:
        return [("Ток", m[1]), ("C-rate", m[2])]
    m = re.fullmatch(r"(LED), (\d+ шт\.) (на .+)", value, re.IGNORECASE)
    if m and "фар" in n:
        return [("Тип", m[1]), ("Количество", m[2]), ("Расположение", m[3])]
    m = re.fullmatch(r"(\d+ В) / ([\d–-]+ Гц) / (.+)", value)
    if m and "напряжение / частота / фазы" in n:
        return [("Напряжение", m[1]), ("Частота", m[2]), ("Сеть", m[3])]
    return []


def model_code(value):
    # Only typography at the letter-to-digit boundary, never suffixes or separators.
    return re.sub(r"(?<=[a-zа-яё]) +(?=[0-9])", "", value.strip().casefold())


def clarification(group):
    """Two representations of ONE cell. Still require verification, never transfer."""
    if len(group) != 2 or any(
        r.get(k)
        for r in group
        for k in (
            "internal",
            "blocked",
            "decision",
            "dependency_review",
            "follow_call",
            "requirement",
            "warning",
            "cross",
        )
    ):
        return ""
    answers = [r.get("answer") or {} for r in group]
    if any(not a.get("value") or a.get("confirmation") == "Нет / 否" for a in answers):
        return ""
    cells = {
        (arc.location(a.get("file")), a.get("round"), a.get("upload")) for a in answers
    }
    if len(cells) != 1 or not next(iter(cells))[0]:
        return ""
    for i, r in enumerate(group):
        other = group[1 - i]
        v, w = answers[i]["value"].strip(), answers[1 - i]["value"].strip()
        if r["key"] == "common.model" and clean(other["name"]) == "тип машины":
            label = re.fullmatch(
                r"(?:пдм\s*\(lhd\)|пдм|шахтный самосвал|самосвал|lhd)\s+(.+)", w, re.I
            )
            if (
                label
                and re.fullmatch(r"[A-Za-zА-Яа-я0-9.-]+(?: [A-Za-zА-Яа-я0-9.-]+)*", v)
                and re.search(r"\d", v)
                and model_code(v) == model_code(label[1])
                and not other.get("proposal_draft")
                and (
                    not r.get("proposal_draft")
                    or model_code((r["proposal_draft"].get("value") or ""))
                    == model_code(v)
                )
            ):
                return "Обозначение модели совпадает. Сверьте тип машины и исполнение с заводом."
        if (
            r["key"] == "battery.soc"
            and not any(x.get("proposal_draft") for x in group)
            and r.get("unit") == "%"
            and "окно soc" in clean(other["name"])
            and "%" in (other.get("unit") or "")
        ):
            pattern = r"(\d{1,3})\s*[-–—]\s*(\d{1,3})"
            a = re.fullmatch(pattern + r"\s*%(?:\s*\(рекомендуемое окно\))?", v, re.I)
            b = re.fullmatch(pattern + r"\s*%?", w)
            if (
                a
                and b
                and a.groups() == b.groups()
                and 0 <= int(a[1]) < int(a[2]) <= 100
            ):
                return "Границы SOC совпадают. Уточните единицы, рабочий режим и отдельно полезную энергию в кВт·ч."
    return ""


def classify(group, name, value, parts):
    text = clean(
        " ".join(r["name"] + " " + (r.get("requirement") or "") for r in group)
    )
    v = clean(value)
    if "двухточеч" in text and "трехточеч" in v:
        return (
            "diff",
            "Вместо двухточечного ремня предложен трёхточечный. Уточнить механизм втягивания.",
        )
    if any((preview(r) or {}).get("result") == "mismatch" for r in group):
        return (
            "diff",
            "Сравните ответ с ограничением ТЗ. Не переносить через соседнюю строку.",
        )
    if any(r.get("decision") for r in group):
        return (
            "existing",
            "Есть решение по отдельному требованию. Оно сохранено только в своей строке.",
        )
    note = clarification(group)
    if note:
        return "ask", note
    if v == "есть" and all(
        clean(r["answer"]["value"])
        in ("есть", clean(name) + ": есть (без детализации)")
        for r in group
    ):
        if "уровня земли" in text:
            return "ask", "Подтвердите доступ к выключателю массы с уровня земли."
        if "мая" in text and "оранж" in text:
            return "ask", "Подтвердите цвет проблескового маяка."
        if "огнетушител" in text:
            return (
                "ask",
                "Укажите количество, массу, тип огнетушителей и места крепления.",
            )
    if (
        "время заряда" in text
        and re.fullmatch(r"\d+ мин", v)
        and all(
            clean(r["answer"]["value"])
            in (v, "15→100 %: " + v + " при максимальной мощности станции")
            for r in group
        )
        and "15→100 %" in text
    ):
        return "ask", "Уточните мощность станции и применимость интервала заряда к ТЗ."
    if len({arc.norm(r["answer"]["value"]) for r in group}) > 1 and not all(
        arc.norm(r["answer"]["value"]) == arc.norm(value)
        or clean(r["answer"]["value"]) in {clean(x[1]) for x in parts}
        for r in group
    ):
        return (
            "conflict",
            "По одному источнику записаны разные значения. Сверьте версии.",
        )
    for pattern, missing, question in [
        (
            "фар.*вт",
            "вт",
            "Уточните мощность каждой фары и наличие переключения дальнего и ближнего света.",
        ),
        ("мая.*оранж", "оранж", "Подтвердите цвет проблескового маяка."),
        (
            "огнетушител",
            "кг",
            "Укажите количество, массу, тип огнетушителей и места крепления.",
        ),
        (
            "уровня земли",
            "земл",
            "Подтвердите доступ к выключателю массы с уровня земли.",
        ),
        (
            "автономн.*охлажд|охлажд.*автономн",
            "автономн",
            "Подтвердите автономность системы охлаждения.",
        ),
        ("стальная рам", "стал", "Уточните материал рамы и исполнение конструкции."),
        ("род тока", "ток", "Уточните род тока двигателя."),
        ("принудительн", "принудительн", "Подтвердите принудительную циркуляцию."),
        (
            "съемного типа",
            "съемн",
            "Уточните, относится ли масса к съёмной батарее в сборе.",
        ),
        (
            "время заряда",
            "квт",
            "Уточните начальный и конечный SOC и мощность станции для указанного времени.",
        ),
        (
            "глубину разряда",
            "dod",
            "Укажите глубину разряда и остаточную ёмкость при заявленном ресурсе.",
        ),
        (
            "несгораемой",
            "несгораем",
            "Подтвердите огнестойкость, маслостойкость и водонепроницаемость оболочки.",
        ),
        (
            "дисплее",
            "отображ",
            "Перечислите постоянно отображаемые на дисплее параметры.",
        ),
        ("уклон", "%", "Уточните единицу уклона, нагрузку и режим движения."),
    ]:
        if re.search(pattern, text) and missing not in v:
            return "ask", question
    if parts:
        return "suggest", "Проверьте разнесение составного ответа по характеристикам."
    if "продолжительная мощность" in text and "номинальная мощность" in text:
        return (
            "ask",
            "Подтвердите длительную мощность одного двигателя и суммарную мощность привода.",
        )
    if "диапазон" in text or re.search(r"\d[–-]\d", v):
        return "suggest", "Сверить границы диапазона и режим измерения."
    return "suggest", "Сравните назначение узла, условия и формулировку требования."


def exact(group, value, risks):
    kinds = {concept(r) for r in group}
    if len(kinds) != 1 or "" in kinds:
        return False
    kind = kinds.pop()
    target = {
        "payload": "кг",
        "curb": "кг",
        "loaded": "кг",
        "battery.voltage": "В",
        "battery.charge": "А·ч",
        "battery.energy": "кВт·ч",
        "traction.rpm": "об/мин",
        "station.output": "кВт",
    }.get(kind)
    if target and not normalize(value, target):
        return False
    for r in group:
        a = r["answer"]
        if (
            arc.norm(a.get("value")) != arc.norm(value)
            or r["key"] in risks
            or issue(r)
            or a.get("origin") != "draft"
            or a.get("confirmation") == "Нет / 否"
            or a.get("confirmed")
            or any(
                r.get(k)
                for k in (
                    "internal",
                    "critical",
                    "derived",
                    "decision",
                    "blocked",
                    "follow_call",
                    "dependency_review",
                    "proposal_draft",
                )
            )
            or any(n["field"] != "hint" for n in diagnose(r))
        ):
            return False
        req = clean(r.get("requirement"))
        u = unit(r.get("unit"))
        if target:
            if u is None or (u and not normalize(value, u)):
                return False
            if (
                req
                and not (
                    kind == "traction.rpm" and req == "номинальные обороты. указать"
                )
                and (preview(r) or {}).get("result") not in ("fact", "match")
            ):
                return False
        elif kind == "protection":
            if (
                u not in ("", "IP")
                or not re.fullmatch("IP[0-6][0-9]", value)
                or req not in ("", clean(value), "не ниже " + clean(value))
            ):
                return False
        elif kind == "turn":
            if (
                u not in ("", "шт")
                or req not in ("", "да")
                or not re.fullmatch(r"[1-9]\d*, встроенные", value)
            ):
                return False
        elif kind == "aux.cooling":
            if (
                u
                or clean(value) != "жидкостное охлаждение"
                or req not in ("", clean(value))
            ):
                return False
        else:
            return False
    return True


def enrich(fields, s, archive, risks, blocked, eligible):
    """Project after the legacy pass. Never write to the snapshot or to official fields."""
    from .tech_working import qualify

    grouped = arc.addresses(s["rows"])
    targets = defaultdict(list)
    for f in fields[3:]:
        loc = arc.location(f.get("source"))
        if loc and f.get("row") and f.get("after"):
            targets[loc].append(f)
    for loc, items in targets.items():
        group = grouped[loc]
        if (
            not group
            or len(group) > 60
            or any(r.get("internal") or not r["answer"].get("value") for r in group)
        ):
            for item in items:
                if item["state"] in ("draft", "working", "review"):
                    item.update(
                        state="review",
                        reason="Сверить состав и доступность данных источника",
                    )
                    item.pop("workId", None)
            continue
        entry = archive.get(loc[0])
        versions = {r["answer"].get("upload") or "" for r in group}
        source = next(
            (r for r in group if " → " in r["answer"]["file"].split(" · ")[2]), group[0]
        )
        value = source["answer"]["value"]
        name = source["name"]
        parts = split(name, value)
        lane, reason = classify(group, name, value, parts)
        if len(group) < 2 and not parts and lane != "diff":
            continue
        proof = None
        if len(versions) > 1 or isinstance(entry, str):
            lane, reason = (
                "conflict",
                entry
                if isinstance(entry, str)
                else "Разные версии загрузки. Сверьте оригиналы.",
            )
        elif entry and not any(versions) and not any(r.get("decision") for r in group):
            for r in [source] + [
                x for x in group if x is not source and x["answer"].get("evidence")
            ]:
                if r["answer"]["value"] != value:
                    continue
                _, proof, why = arc.verify_cell(r, archive, loc)
                if why:
                    if lane not in ("diff", "existing"):
                        lane, reason = "conflict", why
                    break
        if (
            len(group) > 1
            and not entry
            and not any(versions)
            and lane not in ("diff", "existing")
        ):
            lane, reason = "conflict", "Нужен оригинал для сверки связанных строк."
        if any(f["state"] == "conflict" for f in items):
            lane, reason = (
                "conflict",
                "В расчёте уже другое значение. Сверьте с оригиналом.",
            )
        if (
            any((preview(r) or {}).get("result") == "mismatch" for r in group)
            and lane != "diff"
        ):
            lane, reason = "diff", "Отклонение от ТЗ. " + reason
        if (
            any(
                r.get("blocked")
                or r.get("dependency_review")
                or r.get("follow_call")
                or r["key"] in risks
                or r["answer"].get("confirmation") == "Нет / 否"
                for r in group
            )
            and lane == "suggest"
        ):
            lane, reason = (
                "conflict",
                "Проверьте зависимость от исполнения, единицы и ограничения связанных строк.",
            )
        key = tc.digest(
            [
                s.get("recipient"),
                s.get("profile"),
                s.get("model"),
                s.get("edition"),
                loc,
                sorted(versions),
                entry[0] if isinstance(entry, tuple) else "",
                sorted(tc.digest(r) for r in group),
            ]
        )
        info = {
            "id": key,
            "name": name,
            "value": value,
            "parts": parts,
            "lane": lane,
            "reason": reason,
            "links": [
                {
                    "name": r["name"],
                    "key": r["key"],
                    "section": r.get("section", ""),
                    "requirement": r.get("requirement", ""),
                    "value": r["answer"]["value"],
                    "converted": normalize(r["answer"]["value"], unit(r.get("unit"))),
                    "decision": (r.get("decision") or {}).get("kind", ""),
                    "confirmed": bool(r["answer"].get("confirmed")),
                }
                for r in group
            ],
        }
        if (
            isinstance(entry, tuple)
            and not any(versions)
            and len(group) == 2
            and lane == "conflict"
            and not any(f["state"] == "conflict" for f in items)
        ):
            hits = entry[1].get(loc, [])
            if (
                len(hits) == 1
                and reason
                in (
                    "Проверить формулу, примечание или язык оригинала",
                    "По одному источнику записаны разные значения. Сверьте версии.",
                )
                and any(
                    r["key"] in ("common.payload", "common.curb_mass")
                    and arc.norm(r["answer"]["value"])
                    == arc.norm(hits[0][1].partition(" | ")[2])
                    for r in group
                )
            ):
                info["variantSource"] = True
        if parts and key in s.get("_fact_notes", {}):
            info["saved"] = s["_fact_notes"][key]
        safe = (
            not blocked
            and lane == "suggest"
            and not parts
            and proof
            and len(group) > 1
            and concept({**source, "name": entry[1][loc][0][1].partition(" | ")[0]})
            == concept(source)
            and exact(group, value, risks)
            and all(f["row"] in eligible and f["after"] == value for f in items)
        )
        for f in items:
            if (
                f["state"] in ("draft", "working")
                and (lane in ("conflict", "diff", "ask", "existing") or parts)
            ) or (
                f["state"] == "fill"
                and (
                    lane in ("diff", "conflict")
                    or (lane == "ask" and clarification(group))
                )
            ):
                f["state"] = "review"
                f.pop("workId", None)
            if safe and f["state"] == "review":
                row = s["rows"][f["row"]]
                copy = {
                    **row,
                    "answer": {
                        **row["answer"],
                        "evidence": source["answer"].get("evidence")
                        or entry[1][loc][0][1],
                    },
                }
                if qualify(
                    copy, {**f, "reason": "Черновик · подтвердить источник"}, proof
                ):
                    f["proof"] = {**proof, "links": len(group)}
                    f["workId"] = tc.digest([key, f["key"], f["after"]])
                    f["state"] = (
                        "working"
                        if s.get("_work_set", {}).get(f["key"]) == f["workId"]
                        else "draft"
                    )
                    f["reason"] = (
                        "Для оценки по проверенному оригиналу. Не подтверждение завода."
                    )
            if f["state"] == "review" and (
                f["reason"]
                in (
                    "Проверить связанные требования по одной ячейке",
                    "Один источник связан с несколькими полями",
                )
                or lane in ("diff", "ask", "conflict", "existing")
                or parts
            ):
                f["reason"] = reason
            f["fact"] = info
        if lane not in ("diff", "conflict", "ask", "existing") and all(
            f["state"] in ("draft", "working", "same", "fill") for f in items
        ):
            info.update(
                lane="ready",
                reason="Значение доступно. Подтверждения и решения проверяются отдельно.",
            )


def recommend(llm, parts, links=()):
    """Only fixed role identifiers leave the CRM. Model can select indices, not supply facts."""
    roles = [
        "Количество",
        "Установка",
        "Пиковая мощность",
        "Длительность",
        "Номинальная мощность",
        "Ток",
        "C-rate",
        "Тип",
        "Расположение",
        "Напряжение",
        "Частота",
        "Сеть",
    ]
    ids = [roles.index(label) for label, _ in parts]
    patterns = [
        "количеств|число",
        "установк|интегр",
        "пиков",
        "длительн",
        "номинальн",
        "ток",
        "c-rate",
        "тип",
        "располож",
        "напряжен",
        "частот",
        "фаз|сети",
    ]
    targets = [
        [
            i
            for i, pattern in enumerate(patterns)
            if re.search(pattern, clean(l["name"] + " " + (l.get("requirement") or "")))
        ]
        for l in links
    ]
    result = llm.complete_json(
        "Сопоставь роли частей ответа и требований. Справочник: "
        + json.dumps(roles, ensure_ascii=False)
        + '. parts — коды ролей, targets — наборы кодов для каждой строки. Используй индексы с нуля. Верни JSON {"order":[индексы частей в порядке проверки],"mapping":[[индекс части, индекс строки]],"check":"mode" или "mount" или "network"}. Пропускай неоднозначные связи. Не добавляй значения.',
        json.dumps({"parts": ids, "targets": targets}),
        max_tokens=400,
    )
    tc.check(isinstance(result, dict), "Нет рекомендации")
    order = result.get("order")
    tips = {
        "mode": "Сверьте режим, длительность и единицы.",
        "mount": "Сверьте количество и место установки.",
        "network": "Сверьте параметры подключения и число фаз.",
    }
    tc.check(
        isinstance(order, list)
        and all(type(i) is int for i in order)
        and sorted(order) == list(range(len(parts)))
        and isinstance(result.get("check"), str)
        and result["check"] in tips,
        "Неоднозначная рекомендация",
    )
    mapping = result.get("mapping", [])
    tc.check(
        isinstance(mapping, list) and len(mapping) <= len(targets),
        "Проверьте связи вручную",
    )
    seen = set()
    for pair in mapping:
        tc.check(
            isinstance(pair, list)
            and len(pair) == 2
            and all(type(i) is int for i in pair),
            "Некорректная связь",
        )
        i, j = pair
        tc.check(
            0 <= i < len(ids)
            and 0 <= j < len(targets)
            and j not in seen
            and set(ids).intersection(targets[j]) == {ids[i]},
            "Неоднозначная связь",
        )
        seen.add(j)
    return {"order": order, "tip": tips[result["check"]], "mapping": mapping}
