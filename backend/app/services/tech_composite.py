"""Сборка из подписанных фактов одного документа. Не создаёт подтверждения."""

import re
from collections import defaultdict

from .technical_case import norm

AXLES = (
    "производитель переднего моста",
    "модель переднего моста",
    "производитель заднего моста",
    "модель заднего моста",
)
BRAKES = ("тип рабочего тормоза", "тип стояночного тормоза", "тип аварийного тормоза")
# Ключ профиля либо условие по названию и началу текста. Особые условия всегда проверяет человек.
RULES = [
    ("axles.model", AXLES),
    ("common.brakes", BRAKES),
    (
        "common.ambient",
        ("мин. температура окружающей среды", "макс. температура окружающей среды"),
    ),
    (
        ("кабина оператора", "закрытого типа"),
        ("тип кабины", "кондиционер", "отопитель", "rops / fops"),
    ),
    ("traction.model", ("модель электродвигателя", "тип мотора")),
    (
        ("внешняя система быстрой зарядки", "устройство зарядной станции мощностью"),
        ("модель станции", "номинальная выходная мощность"),
    ),
    (
        ("внешняя система быстрой зарядки", "степень защиты"),
        ("модель станции", "степень защиты станции"),
    ),
    (
        ("внешняя система быстрой зарядки", "габарит"),
        ("модель станции", "габариты станции"),
    ),
    (("мосты", "kessler"), AXLES),
    (("автошины", ""), ("типоразмер шин", "тип шин")),
    (
        ("приводной механизм", "вариант 1"),
        (
            "производитель коробки передач",
            "модель коробки передач",
            "тип коробки передач",
            "число передач вперед",
            "число передач назад",
        ),
    ),
    (
        ("гидравлическая систем", "насосы"),
        ("тип гидронасосов", "производитель гидронасосов"),
    ),
    (
        ("тормозная система", "многодисков"),
        ("тип рабочего тормоза", "принудительное охлаждение тормозов"),
    ),
    (("стоп-огни и габаритные", ""), ("стоп-сигналы", "габаритные фонари")),
    (
        ("тяговый электрический двигатель", "номинальная мощность"),
        ("количество на машине", "номинальная мощность"),
    ),
    (
        ("аккумуляторная батарея", "емкость аккумуляторной батареи"),
        (
            "номинальная емкость блока",
            "общая номинальная энергия аккумуляторного блока",
        ),
    ),
    (
        ("система пожаротушения", ""),
        ("тип системы пожаротушения", "производитель системы пожаротушения"),
    ),
]
LABELS = {part for _, parts in RULES for part in parts}


def label(name):
    return norm(re.split(r"\s*\(", name.split(": ")[-1], maxsplit=1)[0])


def usable(value):
    return bool(value.strip()) and not re.search(
        r"^(?:[—–/.-]+|нет|да|есть|нет данных|отсутствует|n/?a|не указан[оа]?|уточняется)$|[?]|уточнить|по запросу|опци|или же",
        norm(value),
    )


def format_parts(parts, values):
    if parts == AXLES:
        return f"Передний мост: {values[0]} {values[1]}; задний мост: {values[2]} {values[3]}"
    return "; ".join(f"{p.capitalize()}: {v}" for p, v in zip(parts, values))


def collect(items, rows, issues=None):
    facts = defaultdict(list)
    occupied = {x.get("key") for x in items}
    for x in items:
        file = x.get("file") or ""
        if not file or any(
            x.get(j)
            for j in (
                "templateKey",
                "internal",
                "fromScan",
                "inferred",
                "chineseOnly",
                "conflict",
            )
        ):
            continue
        name = label(x.get("name", ""))
        if "зарядная станция" in norm(
            " ".join((x.get("component") or "", x.get("name", ""), file))
        ):
            name = {
                "модель": "модель станции",
                "степень защиты": "степень защиты станции",
                "габариты": "габариты станции",
            }.get(name, name)
        elif name in (
            "модель станции",
            "степень защиты станции",
            "габариты станции",
            "номинальная выходная мощность",
        ):
            continue
        if name not in LABELS:
            continue
        if name in (
            "тип мотора",
            "модель электродвигателя",
            "количество на машине",
            "номинальная мощность",
        ) and "тяговые моторы" not in norm(x.get("component", "") + " " + file):
            continue
        facts[name].append(x)
    output = []
    for target, parts in RULES:
        if isinstance(target, str):
            keys = [target] if target in rows else []
        else:
            keys = [
                k
                for k, r in rows.items()
                if k.startswith("custom.")
                and norm(r["name"]).startswith(target[0])
                and r.get("requirement")
                and norm(r["requirement"]).startswith(target[1])
                and not (target[0] == "автошины" and "датчик" in norm(r["requirement"]))
            ]
        if len(keys) != 1 or keys[0] in occupied:
            continue
        key = keys[0]
        row = rows[key]
        if any(
            row.get(j) for j in ("internal", "blocked", "answer", "decision", "derived")
        ):
            continue
        if any(len(facts[p]) != 1 for p in parts):
            if issues is not None and any(facts[p] for p in parts):
                issues[key] = "; ".join(
                    ("Несколько ответов: " if facts[p] else "Не найдено: ") + p
                    for p in parts
                    if len(facts[p]) != 1
                )
            continue
        group = [facts[p][0] for p in parts]
        if len({tuple(i["file"].split(" · ")[:2]) for i in group}) != 1:
            if issues is not None:
                issues[key] = "Разные документы или листы. Сверьте исполнение."
            continue
        values = [i["value"].strip() for i in group]
        if not all(usable(v) for v in values) and parts == AXLES:
            if issues is not None:
                issues[key] = "Проверьте марки и модели обоих мостов"
            continue
        caveat = any(not usable(v) for v in values) or any(
            i.get("note") or i.get("clarification") for i in group
        )
        source = "; ".join(dict.fromkeys(i["file"] for i in group))
        quote = "; ".join(
            (i.get("quote") or i["name"] + ": " + i["value"])
            + (" · " + i["note"] if i.get("note") else "")
            for i in group
        )
        value = format_parts(parts, values)
        if len(source) > 500 or max(len(value), len(quote)) > 4000:
            continue
        output.append(
            {
                "key": key,
                "name": row["name"],
                "method": "composite",
                "value": value,
                "file": source,
                "quote": quote,
                "chosen": False,
                "explanation": f"Собрано из {len(parts)} строк. "
                + (
                    "Есть оговорки или неполные данные. Сверьте состав."
                    if caveat
                    else "Сверьте с условием и оригиналом."
                ),
                "clarification": "Проверьте комплектность и условия поставки"
                if caveat
                else "",
            }
        )
        occupied.add(key)
    return output


def stored(s, issues=None):
    items = list(s.get("supplemental", []))
    for k, r in s["rows"].items():
        a = r.get("answer") or {}
        if (
            not a.get("value")
            or r.get("internal")
            or r.get("blocked")
            or r.get("decision")
            or a.get("confirmation") == "Нет / 否"
        ):
            continue
        items.append(
            {
                "key": k,
                "name": r["name"],
                "value": a["value"],
                "file": a.get("file"),
                "quote": a.get("evidence"),
            }
        )
    return collect(items, s["rows"], issues)


def designation(row):
    """Ранее записанный ответ из четырёх частей распознаётся без повторного импорта."""
    if row.get("key") != "axles.model":
        return ""
    a = row.get("answer") or {}
    value = a.get("value", "")
    if not a.get("file") or a.get("confirmation") == "Нет / 否":
        return ""
    chunks = [x.strip().partition(":") for x in value.split(";")]
    if (
        len(chunks) == 4
        and tuple(label(x[0]) for x in chunks) == AXLES
        and all(usable(x[2]) for x in chunks)
    ):
        return format_parts(AXLES, [x[2].strip() for x in chunks])
    return ""


def concise(row):
    """Lossless short labels for known, complete tuples only."""
    a=row.get("answer") or {}
    if not a.get("file") or a.get("confirmation")=="Нет / 否":
        return ""
    value=a.get("value","")
    parts=[s.strip().partition(":") for s in value.split(";")]
    if not all(sep and usable(v) and len(v)<120 for _,sep,v in parts):
        return ""
    labels=tuple(norm(k) for k,_,_ in parts)
    values=[v.strip() for _,_,v in parts]
    if labels==AXLES and row.get("key")=="axles.model":
        if values[:2]==values[2:]:
            return f"Передний и задний мосты: {values[0]} {values[1]}"
        return format_parts(AXLES,values)
    if labels==BRAKES and row.get("key")=="common.brakes":
        return f"Рабочий тормоз: {values[0]}; стояночный: {values[1]}; аварийный: {values[2]}"
    if labels==("мин. температура окружающей среды","макс. температура окружающей среды") and row.get("key")=="common.ambient":
        return f"Минимум: {values[0]}; максимум: {values[1]}"
    if labels==("модель электродвигателя","тип мотора") and row.get("key")=="traction.model":
        return f"Модель: {values[0]}; тип: {values[1]}"
    return ""


def fast(row):
    """Только предложение для явной сверки специалистом, никогда не команда на выпуск."""
    from . import technical_case as tc
    from .tech_matching import preview
    from .tech_evidence import issue
    if issue(row):
        return False

    a = row.get("answer") or {}
    if (
        tc.status(row) != "verify"
        or row.get("proposal_draft")
        or row.get("decision")
        or row.get("derived")
        or row.get("critical")
        or not a.get("file")
        or a.get("confirmation") == "Нет / 否"
        or a.get("origin") != "draft"
        or re.search(
            r"опци|по заказу|уточн|комментарий завода|по запросу|вариант|не подтвержд|[?]",
            a.get("evidence") or "",
            re.IGNORECASE,
        )
        or row["key"].startswith(("id.", "custom."))
        or row["key"] == "common.model"
    ):
        return False
    if (preview(row) or {}).get("result") == "match":
        return bool(
            row.get("unit")
            and re.fullmatch(r"[+\-−]?\d[\d\s.,]*[^\d\s]*", a["value"].replace(" ", ""))
        )
    if row["key"] != "axles.model" or row.get("requirement"):
        return False
    value = designation(row) or a["value"]
    return bool(
        re.fullmatch(
            r"Передний мост: [\w.-]+ [\w.-]+; задний мост: [\w.-]+ [\w.-]+", value
        )
        and all(
            usable(p) for p in value.replace(";", "").split() if not p.endswith(":")
        )
    )


def verify(s, cmd, by):
    from . import technical_case as tc
    from .tech_quality import batch_risks

    rows = s["rows"]
    tc.check(
        cmd.terms and 0 < len(cmd.keys) == len(set(cmd.keys)) <= 100,
        "Отметьте сверенные с оригиналом строки",
    )
    tc.check(
        all(k in rows and fast(rows[k]) for k in cmd.keys)
        and not batch_risks(rows, cmd.keys),
        "Нужна отдельная проверка. Обновите карту",
        409,
    )
    for k in cmd.keys:
        a = rows[k]["answer"]
        a.update(
            confirmed=True,
            checked_by=by,
            origin="manual_check",
            evidence=a.get("evidence") or a["file"],
        )
        tc.check(
            tc.status(rows[k]) in ("match", "fact"), "Проверьте условие отдельно", 409
        )
    tc.decide(s, cmd, by, False)
