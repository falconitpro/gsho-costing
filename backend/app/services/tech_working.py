"""Рабочая проекция. Не меняет исходные строки, статусы, цены и допуск к документам."""

import re
from collections import Counter, defaultdict

from . import tech_evidence
from . import technical_case as tc
from .tech_composite import usable
from .tech_matching import preview


def family(value):
    text = tc.norm(value)
    lhd = re.search(r"\b(?:пдм|lhd|погрузочно[- ]доставочная машина)\b", text)
    truck = re.search(r"\b(?:самосвал|dump truck|haul truck)\b", text)
    if bool(lhd) == bool(truck):
        return ""
    return "ПДМ" if lhd else "Самосвал"


def compare_type(before, after, model):
    """Отдельно проверять модель и привод, даже при совпадении семейства."""
    group = family(before)
    if (
        not group
        or group != family(after)
        or re.search(r"[/;?]|\bили\b", after, re.IGNORECASE)
    ):
        return ""

    def drive(s):
        return {
            k
            for k, v in [
                ("АКБ", r"\bакб\b|аккумулятор|\bbev\b"),
                ("ДВС", r"дизел|\bдвс\b"),
                ("кабель", r"кабел"),
            ]
            if re.search(v, s, re.IGNORECASE)
        }

    a, b = drive(before), drive(after)
    if len(a | b) > 1:
        return ""

    def clean(s):
        return re.sub(r"\s+", "", s).casefold()

    codes = re.findall(
        r"\b[a-z]{1,10}[- ]?\d{2,6}[a-z0-9]*\b", before + " " + after, re.IGNORECASE
    )
    if any(clean(v) != clean(model) for v in codes):
        return ""
    return (
        group
        + " · совпадает только тип. "
        + (
            "Привод в описании совпадает; проверить исполнение."
            if a and b
            else "Привод требует проверки."
        )
    )


def interpret(name, value, unit):
    if "генератор" in name.lower() and re.search(
        r"преобразовател|dc\s*/\s*dc", value, re.IGNORECASE
    ):
        return "Преобразователь не равен генератору. Уточнить назначение и ток."
    m = re.fullmatch(r"(?:±|\+/-)\s*(\d+(?:[.,]\d+)?)\s*(°|мм|%)", value.strip())
    if m and unit in ("", m[2]):
        return f"Диапазон от −{m[1]} до +{m[1]} {m[2]}. Проверить оба направления."
    m = re.fullmatch(
        r"(длительный|кратковременный)\s+подъ[её]м\s+(\d+(?:[.,]\d+)?)\s*(°|%)",
        value.strip(),
        re.IGNORECASE,
    )
    if m:
        return f"{m[2]}{m[3]} · {m[1].lower()} режим. Сверить загрузку и единицу."
    m = re.fullmatch(
        r"(?:от\s+)?(\d+(?:[.,]\d+)?)\s*(?:–|—|-|до)\s*(\d+(?:[.,]\d+)?)\s*(мм|м³|кг|°|%)",
        value.strip(),
    )
    if m:
        return f"Границы: {m[1]} и {m[2]} {m[3]}. Запросить гарантированное значение."
    return ""


def editions(rows):
    """Связь только внутри подписанной пары кг и кВт·ч; не комбинировать разные ответы."""
    data = defaultdict(lambda: defaultdict(set))
    for r in rows.values():
        a = r.get("answer") or {}
        if (
            not a.get("file")
            or not a.get("value")
            or any(
                r.get(k)
                for k in ("internal", "blocked", "dependency_review", "follow_call")
            )
            or a.get("confirmation") == "Нет / 否"
            or (r.get("decision") or {}).get("kind")
            in ("reject", "local", "alternative")
        ):
            continue
        name = tc.norm(r.get("name", ""))
        kind = (
            "mass"
            if name == "снаряженная масса"
            else "payload"
            if r.get("key") == "common.payload"
            or name in ("грузоподъемность", "номинальная полезная нагрузка")
            else ""
        )
        if not kind:
            continue
        for m in re.finditer(
            r"(?<![\d.,–—+\-])(\d{1,6}(?:[ \xa0\u202f]\d{3})?)\s*кг\s*\(?\s*(?:с|в комплекте с)\s+(?:акб|аккумуляторной батареей)\s+(\d{1,4}(?:[.,]\d+)?)\s*квт[·⋅ ]?ч\b",
            a["value"] + "\n" + (a.get("evidence") or ""),
            re.IGNORECASE,
        ):
            kg = int("".join(m[1].split()))
            if 0 < kg < 1000000 and float(m[2].replace(",", ".")) > 0:
                item = data[str(float(m[2].replace(",", "."))).removesuffix(".0")]
                item[kind].add(kg)
                item["sources"].add(a["file"])
                item["documents"].add(
                    (a.get("upload"), a["file"].split(" · ")[0], a.get("round"))
                )
    return [
        {
            "battery": b,
            "mass": sorted(v["mass"]),
            "payload": sorted(v["payload"]),
            "sources": sorted(v["sources"]),
            "mixed": len(v["documents"]) > 1,
        }
        for b, v in sorted(data.items(), key=lambda t: float(t[0]))
    ]


def qualify(r, field, proof=None):
    a = r.get("answer") or {}
    value = field["after"].strip()
    if (
        field["reason"] != "Черновик · подтвердить источник"
        or not a.get("file")
        or not (a.get("upload") or proof)
        or not a.get("evidence")
        or a.get("origin") != "draft"
    ):
        return False
    if (
        any(
            r.get(k)
            for k in (
                "decision",
                "derived",
                "critical",
                "blocked",
                "internal",
                "follow_call",
                "dependency_review",
                "proposal_draft",
            )
        )
        or a.get("confirmation") == "Нет / 否"
    ):
        return False
    if (
        not usable(value)
        or tech_evidence.issue(r)
        or re.search(
            r"[\n;?±]|\b(?:кроме|либо|от|до|зависит|при|без|не|выше|ниже|включая|уточнить)\b|\d\s*[-–…]\s*\d|^(?:соответствует|стандартно|см\.|по тз|н/д|предусмотрено)(?:\s|$)|\s/\s",
            value,
            re.IGNORECASE,
        )
    ):
        return False
    if not tc.norm(value) or not re.search(
        r"(?<!\w)" + re.escape(tc.norm(value)) + r"(?!\w)", tc.norm(a["evidence"])
    ):
        return False
    return not r.get("requirement") or (preview(r) or {}).get("result") in (
        "match",
        "fact",
    )


def reservation(name, value, seat_question):
    if seat_question and re.search(r"(количество|число) (посадочных )?мест", name, re.I):
        return "Сверить число мест и нерешённые требования к сиденьям"
    if re.search(r"согласов|согласу|назначенн|на усмотрение|по выбору|будет определ|подлежит|в зависимости|и (?:пр\.|т\. ?[дп]\.|прочее)|etc\.|to be agreed|subject to", value, re.I):
        return "Уточнить у завода условие или неполный ответ"
    if re.search(r"\d\s*/\s*\d", value) and "/" not in name:
        return "Проверить варианты значения и исполнение"
    return ""


def project(fields, s, blocked, archive=None):
    from . import tech_archive
    from .tech_consistency import checks
    from .tech_preflight import issues
    from .tech_quality import diagnose

    rows = s["rows"]
    seat_question = any(
        re.search(r"сиден|кресл|посадочн\w* мест", r.get("requirement") or "", re.I)
        and not r.get("offer") and not r.get("internal")
        for r in rows.values()
    )
    addresses=tech_archive.addresses(rows)
    # Проверяем совместимость чисел как набора ограничений, не выставляя подтверждений.
    numerical = {
        k: {**r, "requirement": (r.get("answer") or {}).get("value", "")}
        for k, r in rows.items()
    }
    risks = set(issues(rows)) | set(checks(rows)) | set(checks(numerical))
    used = Counter(f.get("row") for f in fields[3:])
    seen = Counter((r.get("answer") or {}).get("file") for r in rows.values())
    saved = s.get("_work_set") or {}
    eligible=set()
    for f in fields[3:]:
        r = rows.get(f["row"], {})
        if f.get("typeOnly"):
            continue
        tip = interpret(f["title"], f["after"], r.get("unit", ""))
        if tip and f["state"] not in ("empty", "same"):
            f["reason"] = tip
            if f["state"] == "fill":
                f["state"] = "review"
        if f["state"] == "review" and f["reason"] == "Черновик · подтвердить источник":
            if reason := reservation(f["title"], f["after"], seat_question):
                f["reason"] = reason
            elif f["row"] in risks or any(n["field"] != "hint" for n in diagnose(r)):
                f["reason"] = "Сверить единицы и связанные характеристики"
            elif seen[f["source"]] > 1 or used[f["row"]] > 1:
                f["reason"] = "Один источник связан с несколькими полями"
            elif tech_evidence.issue(r):
                f["reason"] = tech_evidence.issue(r)
            elif (preview(r) or {}).get("result") in (
                "mismatch",
                "unknown",
                "variants",
            ):
                f["reason"] = "Сопоставить с ТЗ и проверить исполнение"
        if (
            blocked
            or f["state"] != "review"
            or not f["row"]
            or used[f["row"]] != 1
            or seen[f["source"]] != 1
            or f["reason"]!="Черновик · подтвердить источник"
        ):
            continue
        proof=None
        eligible.add(f["row"])
        if not (r.get("answer") or {}).get("upload"):
            r,proof,why=tech_archive.recover(r,archive or {},addresses,risks)
            if why:
                f["reason"]=why
                continue
            f["proof"]=proof
        if not qualify(r,f,proof):
            f["reason"]="Проверить условие, связь с ТЗ или основание ответа"
            continue
        stamp = tc.digest(
            [
                s["recipient"],
                s.get("profile"),
                s.get("model"),
                s.get("edition"),
                f,
                r["answer"],
                r.get("requirement"),
                r.get("unit"),
            ]
        )
        f["workId"] = stamp
        f["state"] = "working" if saved.get(f["key"]) == stamp else "draft"
        f["reason"] = "Только для оценки. Завод не подтверждал."
    from .tech_facts import enrich
    enrich(fields,s,archive or {},risks,blocked,eligible)
    from .tech_pilot import annotate
    annotate(fields,rows,archive or {})
    return editions(rows)


def trial_weight(plan, battery):
    if not battery:
        return None
    option = next((x for x in plan["editions"] if x["battery"] == battery), None)
    tc.check(
        plan["allowEdition"]
        and option
        and not option.get("mixed")
        and len(option["mass"]) == 1
        and len(option["payload"]) <= 1,
        "Исполнение недоступно или есть расхождения. Повторите сверку",
        409,
    )
    return option["mass"][0]
