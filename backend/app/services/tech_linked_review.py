"""Связи одной карты. Не меняем условия, решения и исходные ответы."""

import re
from collections import defaultdict

from .tech_evidence import issue
from .tech_exception_review import interval, normal
from .tech_interpret import suggestion

# Only unqualified aliases. Explicit method/conditions must agree in the source.
FAMILIES = {
    "ковш": ("объем ковша", "вместимость ковша", "емкость ковша"),
    "кузов": ("объем кузова", "вместимость кузова", "емкость кузова"),
    "просвет": (
        "дорожный просвет",
        "минимальный просвет под машиной",
        "клиренс",
        "минимальный дорожный просвет",
    ),
    "нагрузка": (
        "номинальная полезная нагрузка",
        "номинальная грузоподъемность",
        "грузоподъемность",
    ),
    "ширина": ("габаритная ширина машины", "ширина машины"),
    "длина": ("габаритная длина машины", "длина машины"),
    "высота": ("габаритная высота машины", "высота машины"),
}
UNITS = {"ковш": "объём", "кузов": "объём", "нагрузка": "масса"}
KNOWN = {name: family for family, names in FAMILIES.items() for name in names}
TEMP = re.compile(
    r"(?:от\s*)?([+-]?\d{1,3})\s*(?:°\s*[сc])?\s*(?:до|…|–|—|-|\.\.)\s*([+-]?\d{1,3})(?![\d.,]\d)",
    re.IGNORECASE,
)


def usable(row):
    return not any(
        row.get(k)
        for k in (
            "internal",
            "blocked",
            "dependency_review",
            "derived",
            "translation",
            "follow_call",
        )
    )


def clean(value):
    return normal(value).casefold().replace("ё", "е").replace("м³", "м3")


def identity(row):
    src = row.get("source") or {}
    if not src.get("file") or not src.get("quote") or not usable(row):
        return None
    name = clean(row.get("name"))
    family = KNOWN.get(name)
    if not family:
        return None
    quote = clean(src["quote"])
    # Preserve SAE, heaped/struck, load, options, units and every number.
    if len(quote) > 600 or not any(alias in quote for alias in FAMILIES[family]):
        return None
    quote = re.sub(r"\s*([|,():;])\s*", r"\1", quote)
    quote = re.sub(r"(?<=\d),(?=\d)", ".", quote)
    bound = interval(row.get("requirement", ""), row.get("unit") or "")
    if not bound or bound[0] != UNITS.get(family, "длина"):
        return None
    # A copied label alone is not evidence. Verify the numeric limit in the quote.
    limits = re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", quote)
    if len(limits) != 1:
        return None
    suffix = re.findall(r"(?<![а-яa-z])(?:м3|мм|см|кг|т|м)(?!\w)", quote)
    if len(suffix) != 1:
        return None
    point = interval(limits[0], suffix[0])
    if not point or point[0] != bound[0] or point[1] not in bound[1:3]:
        return None
    if re.search(r"не менее|≥|>=", quote) and (point[1] != bound[1] or not bound[3]):
        return None
    if re.search(r"не более|≤|<=", quote) and (point[1] != bound[2] or not bound[4]):
        return None
    return family, quote, bound


def safe_number(row):
    a = row.get("answer") or {}
    val = normal(a.get("value"))
    if (
        not usable(row)
        or issue(row)
        or row.get("critical")
        or row.get("proposal_draft")
        or re.search(
            r"\b(?:нет|без|не|no|not|peak|пик\w*)\b|否|不|с шапкой|под нож",
            clean(a.get("evidence")),
        )
        or row.get("decision")
        or a.get("confirmation") == "Нет / 否"
        or a.get("origin") not in ("draft", "xlsx")
        or not a.get("file")
        or not re.fullmatch(
            r"\d{1,6}(?:[.,]\d{1,3})?\s*(?:мм|см|м|т|кг|м³|м3|кВт|В|А|км/ч|°|%)", val
        )
    ):
        return ""
    return val


def duplicate_sets(rows):
    buckets = defaultdict(list)
    for k, r in rows.items():
        ident = identity(r)
        if ident:
            buckets[ident].append(k)
    for (family, quote, bound), keys in buckets.items():
        if (
            len(keys) < 2
            or len({rows[k]["source"]["file"].split(" · ")[0] for k in keys}) < 2
        ):
            continue
        present = [k for k in keys if rows[k].get("answer")]
        values = {safe_number(rows[k]) for k in present}
        drafts = {}
        documents = {
            (
                rows[k]["answer"].get("upload"),
                rows[k]["answer"].get("round"),
                (rows[k]["answer"].get("file") or "").split(" · ")[0],
            )
            for k in present
        }
        conflict = len(values) > 1 or "" in values or len(documents) > 1
        if values and not conflict:
            value = next(iter(values))
            measure = interval(value, rows[present[0]].get("unit", ""))
            if measure and measure[0] == bound[0]:
                for k in keys:
                    r = rows[k]
                    if interval(value, r.get("unit", "")) and not any(
                        r.get(x)
                        for x in (
                            "answer",
                            "decision",
                            "hint",
                            "critical",
                            "proposal_draft",
                        )
                    ):
                        drafts[k] = {
                            "value": value,
                            "fromKey": present[0],
                            "file": rows[present[0]]["answer"]["file"],
                        }
        yield {
            "kind": "duplicate",
            "members": keys,
            "title": rows[keys[0]]["name"],
            "reason": "Ответы отличаются или требуют отдельной проверки. Перенос исключён."
            if conflict
            else "Совпали цитата и предел из разных документов. Сверьте метод SAE и исполнение. Подтверждение нужно по каждой строке."
            if "sae" in quote
            else "Совпали цитата и предел из разных документов. Подтверждение нужно по каждой строке.",
            "drafts": drafts,
            "conflict": conflict,
        }


def alternatives(rows):
    groups = defaultdict(lambda: defaultdict(list))
    for k, r in rows.items():
        if not usable(r) or "приводн" not in clean(r.get("name")):
            continue
        req = clean(r.get("requirement"))
        variant = re.match(r"вариант\s*№?\s*([12])\b", req)
        src = (r.get("source") or {}).get("file", "")
        if not variant or not src or not re.search("коробк[аиуой]+ передач|кпп", req):
            continue
        groups[
            (
                src.split(" · ")[0],
                r.get("section"),
                re.split(r"\s*·\s*тз", clean(r["name"]))[0],
            )
        ][variant[1]].append(k)
    for pair in groups.values():
        if len(pair["1"]) == len(pair["2"]) == 1:
            yield {
                "kind": "choice",
                "members": pair["1"] + pair["2"],
                "title": "Исполнение привода",
                "reason": "Варианты ТЗ альтернативны. Сопоставьте одну предлагаемую схему с каждым вариантом. Уточните число передач и назначение редуктора. Не суммируйте отклонения.",
                "drafts": {},
                "conflict": False,
            }


def engineering(rows):
    limits = set()
    for r in rows.values():
        if not usable(r):
            continue
        req = clean(r.get("requirement"))
        for m in re.finditer(
            r"температур[аы] окружающ(?:ей среды|его воздуха)\s*[:–]?\s*", req
        ):
            span = TEMP.match(req, m.end())
            if span and re.match(
                r"\s*(?:°\s*[cс]|градус\w* по цельсию)", req[span.end() :]
            ):
                limits.add(tuple(map(int, span.groups())))
    for k, r in rows.items():
        a = r.get("answer") or {}
        if not usable(r) or not a.get("value") or a.get("confirmation") == "Нет / 否":
            continue
        name = clean(r.get("name"))
        if "тягов" in name:
            hint = suggestion(r, rows)
            if hint and hint["kind"] == "power":
                yield k, ("Режим", hint["text"] + " " + hint["question"])
        if len(limits) != 1 or not re.search(
            r"рабочий температурный диапазон|температур[аы] эксплуатации|рабочая температура",
            name,
        ):
            continue
        if r.get("unit") and clean(r["unit"]) not in ("°с", "°c", "℃"):
            continue
        val = clean(a["value"])
        uncertain = not r.get("unit") and not re.search(r"°\s*[cс]$", val)
        span = TEMP.fullmatch(re.sub(r"\s*°\s*[cс]$", "", val))
        if not span:
            continue
        lo, hi = next(iter(limits))
        x, y = map(int, span.groups())
        if not (-100 <= lo < hi <= 150 and -100 <= x < y <= 150):
            continue
        gaps = []
        if x > lo:
            gaps.append(f"нижняя граница выше на {x - lo} °C")
        if y < hi:
            gaps.append(f"верхняя граница ниже на {hi - y} °C")
        if gaps:
            yield (
                k,
                (
                    "Режим" if uncertain else "Риск",
                    ("Уточните единицу. Если ответ в °C: " if uncertain else "")
                    + f"условия объекта {lo}…{hi} °C, ответ {x}…{y} °C: "
                    + ", ".join(gaps)
                    + ". Проверьте применимость к узлу, запуску и работе. Это не заключение по всей машине.",
                ),
            )


def links(rows):
    return [*duplicate_sets(rows), *alternatives(rows)]


def hints(rows):
    return {k: v for g in duplicate_sets(rows) for k, v in g["drafts"].items()}


def different_subject(left, right):
    """Общее место или условие измерения не означает общий объект."""
    for pattern in (
        r"шум|звуковое давление", r"вибрац", r"двигател", r"выключатель\W+масс",
        r"с шапкой|с горкой", r"под нож|без шапки", r"окружающ", r"кузов", r"ковш",
    ):
        if bool(re.search(pattern, left)) != bool(re.search(pattern, right)):
            return True
    return False


def related_sources(rows):
    """Только навигация по карте. Не используем сходство как доказательство."""
    from .tech_evidence import PARTIAL
    from .tech_neighbors import Index, incompatible
    from .tech_review import SITE, terms
    names = {}
    for key, row in rows.items():
        a = row.get("answer") or {}
        if (usable(row) and not issue(row) and not row.get("decision") and not row.get("proposal_draft")
                and a.get("file") and a.get("value") and a.get("confirmation")!="Нет / 否"
                and a.get("origin") in ("draft","xlsx","manual_check") and not key.startswith("id.")):
            names[key] = clean(row["name"])
    if not names:
        return {}
    index = Index(names)
    signed = [(k,subject,condition,note) for src,subject,condition,note in PARTIAL
              for k,name in names.items() if name.startswith(src)]
    result = {}
    for key, row in rows.items():
        if not usable(row) or row.get("answer") or row.get("decision") or key.startswith("id."):
            continue
        title = re.sub(r"\s*·\s*тз\s*\d+$","",clean(row["name"]))
        req = clean(row.get("requirement"))
        if SITE.search(title) or not title:
            continue
        matches = {k:note for k,subject,condition,note in signed
                   if title.startswith(subject) and req.startswith(condition)}
        if not matches and len(terms(title))>=2:
            for score, k in index.rank(title)[:3]:
                if score<0.64:
                    break
                if different_subject(names[k],title) or incompatible(names[k],title) or len(terms(title)&terms(names[k]))<2:
                    continue
                if names[k]==title and rows[k].get("section")!=row.get("section"):
                    continue
                matches[k]="Сходное название. Проверьте узел, единицы и режим измерения."
        if 0<len(matches)<=3:
            result[key]=[dict(key=k,note=note) for k,note in matches.items()]
    return result


def draft_links(snapshot, keys, author):
    """Значения берём заново из снимка, а не из запроса браузера."""
    from .technical_case import check
    rows = snapshot["rows"]
    found = hints(rows)
    check(0 < len(keys) <= 100 and len(set(keys)) == len(keys)
          and all(k in found and not rows[k].get("previous") for k in keys),
          "Связь изменилась. Сверьте источники заново", 409)
    for k in keys:
        item = found[k]
        source = rows[item["fromKey"]]["answer"]
        rows[k]["answer"] = dict(value=item["value"], file=item["file"],
            evidence=source.get("evidence") or "", origin="linked_draft",
            linked_from=item["fromKey"], by=author, confirmed=False)


def invalidate_links(before, after):
    """При замене источника снять только неизменённую производную подсказку."""
    for key, row in after["rows"].items():
        answer = row.get("answer") or {}
        src = answer.get("linked_from")
        if not src or answer.get("confirmed") or answer != before["rows"].get(key,{}).get("answer"):
            continue
        old, new = before["rows"].get(src, {}), after["rows"].get(src, {})
        if any(old.get(field)!=new.get(field) for field in ("answer","requirement","unit","source")):
            row["previous"] = row.pop("answer")
            if row.get("decision"):
                row["dependency_review"] = dict(key=src,previous=row.pop("decision"))


def plan(data, rows):
    index = {x["key"]: x for x in data["items"]}
    bundles = [g for g in links(rows) if all(k in index for k in g["members"])]
    findings = {k: v for k, v in engineering(rows) if k in index}
    for g in bundles:
        for k in g["members"]:
            if g["kind"] == "choice":
                findings[k] = ("Вариант", g["reason"])
            else:
                findings.setdefault(k, ("Сверка", g["reason"]))
    data["linkedReview"] = bundles
    return findings
