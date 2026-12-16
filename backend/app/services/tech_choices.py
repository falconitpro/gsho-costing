"""Read-only decision cards. No model prompt, approval or write to the snapshot."""

import re
from collections import Counter

from . import tech_archive, tech_resolution
from . import technical_case as tc


class Traced:
    """Count gateway results separately from accepted classifications and cache hits."""

    def __init__(self, factory, trace, name):
        self.factory, self.trace, self.name = factory, trace, name
        self.timeout = None

    def stage(self, name):
        self.name = name
        return self

    def complete_json(self, *args, **kwargs):
        from .ai_gateway import AiBlocked, Metered
        from .tech_validation import strict_json

        log = self.trace.setdefault(
            self.name, {"attempts": 0, "replies": 0, "blocked": 0, "errors": 0}
        )
        log["attempts"] += 1
        try:
            gateway = self.factory()
            if isinstance(gateway, Metered):
                # Exactly one metered request; the pilot owns all recovery.
                if self.timeout is not None:
                    gateway._inner.timeout = min(gateway._inner.timeout, self.timeout)
                system, user = args
                response = gateway.complete(
                    system + "\nОтвечай строго одним JSON без пояснений.",
                    user,
                    **kwargs,
                )
            else:
                from ..adapters.llm import LLMBadAnswer

                try:
                    result = gateway.complete_json(*args, **kwargs)
                except ValueError:
                    raise LLMBadAnswer("JSON_INVALID") from None
        except AiBlocked:
            log["blocked"] += 1
            raise
        except Exception:
            log["errors"] += 1
            raise
        log["replies"] += 1
        return strict_json(response.text) if isinstance(gateway, Metered) else result


PAIR = re.compile(
    r"(\d{1,3}(?: \d{3})?|\d{4,6})\s*кг\s*(\()?\s*с\s+акб\s+(\d{1,4}(?:[.,]\d+)?)\s*квт[·⋅ ]?ч(?(2)\))",
    re.IGNORECASE,
)


def bundle(rows, decisions):
    """Only combine two complete source cells with explicitly labelled alternatives."""
    roles = {"common.payload": "payload", "common.curb_mass": "mass"}
    groups = {}
    docs = set()
    keys = {}
    facts = {}
    for d in decisions:
        members = d["members"]
        markers = roles.keys() & set(members)
        if not markers or d["kind"] != "conflict":
            continue
        if (
            len(markers) != 1
            or len(set(members)) != 2
            or len(members) != 2
            or d["resolved"]
        ):
            return
        role = roles[markers.pop()]
        if role in groups:
            return
        groups[role] = members
        cells = set()
        values = {}
        for key in members:
            r = rows.get(key, {})
            a = r.get("answer") or {}
            loc = tech_archive.location(a.get("file"))
            if (
                not loc
                or a.get("confirmation") == "Нет / 否"
                or any(
                    r.get(k)
                    for k in (
                        "internal",
                        "blocked",
                        "decision",
                        "dependency_review",
                        "follow_call",
                        "derived",
                        "warning",
                        "cross",
                    )
                )
            ):
                return
            if key not in roles and tc.norm(r.get("name", "")) != (
                "снаряженная масса" if role == "mass" else "грузоподъемность"
            ):
                return
            cells.add(loc)
            docs.add((loc[0], loc[1], a.get("round"), a.get("upload")))
            keys[key] = role
            for part in (a.get("value") or "").split(";"):
                m = PAIR.fullmatch(" ".join(part.split()))
                if not m:
                    return
                kg = int(m[1].replace(" ", ""))
                capacity = str(float(m[3].replace(",", "."))).removesuffix(".0")
                if (
                    not kg
                    or float(capacity) <= 0
                    or values.setdefault(capacity, kg) != kg
                ):
                    return
        if len(cells) != 1 or len(values) < 2:
            return
        facts[role] = values
    if (
        len(groups) != 2
        or len(docs) != 1
        or facts["mass"].keys() != facts["payload"].keys()
    ):
        return
    variants = tech_resolution.configurations(rows)
    if {v["battery"] for v in variants} != set(facts["mass"]):
        return
    options = []
    for v in variants:
        b = v["battery"]
        if any(v[k] != facts[k][b] for k in facts):
            return
        edits = []
        for key, role in keys.items():
            unit = rows[key].get("unit")
            if unit not in ("кг", "т"):
                return
            value = (
                str(v[role])
                if unit == "кг"
                else f"{v[role] / 1000:g}".replace(".", ",")
            )
            edits.append({"key": key, "proposal": f"{value} {unit} (АКБ {b} кВт·ч)"})
        options.append({**v, "edits": edits})
    return {"members": list(keys), "options": options}


def brief(d, index):
    group = [index[k] for k in d["members"] if k in index]
    if not group:
        return
    x = next((i for i in group if i.get("requirement") and i.get("value")), group[0])
    if not x.get("value"):
        return
    high = d.get("risk") == "high" or any(i.get("risk") == "high" for i in group)
    delta = d.get("delta") or ""
    req = x.get("requirement") or "сверить с ТЗ"
    name = d["title"]
    evidence = tc.norm(" ".join([name, req, *[i.get("name", "") for i in group]]))
    if re.search(r"ремн|ремень|безопас|тормоз|пожар|аварийн|rops|fops", evidence):
        level = "Высокий риск · безопасность"
        action = "Не считать замену равноценной. Сверить конструкцию, документы и обязательность исполнения."
    elif re.search(r"не допуска|обязател|строго|только ", evidence):
        level = "Высокий риск · условие ТЗ"
        action = "Проверить обязательность условия и запросить вариант без отклонения до оценки альтернативы."
    elif high:
        level = "Высокий риск · применимость"
        action = "Сначала проверить условия эксплуатации и запросить исполнение по ТЗ."
    elif delta:
        level = "Ниже минимума ТЗ"
        action = "Сравнить влияние на рабочий цикл и тендерный балл с ценой и сроком варианта по ТЗ."
    else:
        level = "Нужна оценка"
        action = "Уточнить единицы, условия сравнения и обязательность требования. Процент отклонения не определён."
    text = f"{name}. По ТЗ: {req}. Вариант завода: {x['value']}."
    if delta:
        text += " Отклонение: " + delta.replace(".", ",") + "."
    semantic = next(
        (
            i.get("semantic")
            for i in group
            if "различаются" in (i.get("semantic") or "")
        ),
        x.get("semantic"),
    )
    from .tech_semantics import TIPS

    disputed = "различаются" in (semantic or "") or any(
        i.get("semantic") == "Две проверки ИИ: Не сопоставлять" for i in group
    )
    if disputed:
        action = "Сначала проверить сопоставление вручную. " + action
    tip = next(
        (ru for title, ru, _ in TIPS if semantic == "Две проверки ИИ: " + title), ""
    )
    review = [x.get("commercial"), x.get("check")] if x.get("ai") else []
    return {
        "level": level,
        "delta": delta,
        "recommendation": action,
        "offer": ""
        if disputed or not x.get("requirement")
        else text
        + (
            " Отличие требует отдельной оценки применимости."
            if level.startswith("Высокий")
            else " Предлагается как вариант с отклонением от ТЗ."
        ),
        "request": f"{name}: подтвердите возможность исполнения по ТЗ ({req}), изменение цены и срока. "
        + (x.get("specific") or "").split(" / ")[0]
        + (" " + tip if tip else ""),
        "review": " ".join(filter(None, [*review, semantic])),
        "confirmed": all(i.get("confirmed") for i in group),
    }


def project(data, rows, read_fields):
    decisions = data.get("decisions", [])
    index = {i["key"]: i for i in data.get("items", [])}
    data["decisions"] = [
        {**d, "brief": brief(d, index)}
        if d["kind"] == "diff" and not d["resolved"]
        else d
        for d in decisions
    ]
    pack = bundle(rows, decisions)
    if not pack:
        return
    members = set(pack["members"])
    if any(k not in index or index[k]["kind"] != "conflict" for k in members):
        return
    checked = set()
    for field in read_fields():
        fact = field.get("fact") or {}
        links = {link["key"] for link in fact.get("links", [])}
        if not links & members:
            continue
        if (
            field["state"] == "conflict"
            or len(links) != 2
            or not links <= members
            or not fact.get("variantSource")
        ):
            return
        checked.update(links)
    if checked != members:
        return
    data["choice"] = pack
    data["decisions"] = [
        d
        for d in data["decisions"]
        if not (d["kind"] == "conflict" and set(d["members"]) <= members)
    ]
    ask = "Подтвердите нагрузку и снаряжённую массу отдельно для каждой АКБ. / 请按电池配置分别确认有效载荷和整车质量。"
    data["items"] = [
        {
            **x,
            "kind": "partial",
            "route": "detail",
            "label": "Выбрать АКБ",
            "technical": "Значения относятся к разным АКБ. Сверьте исполнение и автономность.",
            "question": ask if x.get("question") else "",
        }
        if x["key"] in members
        else x
        for x in data["items"]
    ]
    data["packets"] = [
        {**p, "route": "detail", "question": ask, "specifics": [], "suggestions": []}
        if p["keys"] and set(p["keys"]) <= members
        else p
        for p in data.get("packets", [])
    ]
    data["counts"] = dict(Counter(x["kind"] for x in data["items"]))
    data["streams"] = dict(Counter(x["route"] for x in data["items"]))
