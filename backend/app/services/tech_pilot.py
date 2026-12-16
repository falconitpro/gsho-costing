"""Review only. Neither the model nor the local analysis can write to a technical row."""

import json
import re
from collections import Counter, defaultdict
from . import (
    technical_case as tc,
    tech_archive as arc,
    tech_working,
    tech_matching,
    tech_neighbors,
)

TOPICS = {
    "safety": "ремн|безопас|тормоз|аварийн|пожар|rops|fops",
    "space": "клиренс|просвет|габарит|высота|ширина",
    "output": "скорост|объ[её]м|вместим|грузопод|масса",
    "energy": "батаре|акб|заряд|soc|кпд",
    "drive": "двигател|мотор|тягов|мост",
}
IMPACT = {
    "safety": "Безопасность: запросить исполнение и подтверждающие документы.",
    "space": "Проверить проходимость по профилю выработки и допуски под нагрузкой.",
    "output": "Сопоставить выработку за смену и стоимость перевозки.",
    "energy": "Проверить запас хода, время простоя и совместимость станции.",
    "drive": "Сопоставить тягу и нагрев в рабочем цикле.",
    "other": "Сверить обязательность по ТЗ и влияние на комплект поставки.",
}
QUESTIONS = [
    ("Подтвердите фактическое исполнение и единицы.", "请确认实际配置和单位。"),
    ("Укажите режим, нагрузку и длительность.", "请说明工况、负载及持续时间。"),
    (
        "Уточните базовую комплектацию, опцию, доплату и срок.",
        "请说明标准配置、选配、差价和交期。",
    ),
    ("Предложите вариант по ТЗ и опишите отличия.", "请提供符合要求的方案并说明差异。"),
    (
        "Сверьте противоречивые данные и укажите верную редакцию.",
        "请核对矛盾数据并注明正确版本。",
    ),
    (
        "Подтвердите соответствие и приложите протокол испытаний.",
        "请确认符合性并提供试验报告。",
    ),
]
COMMERCIAL = [
    "Пересчитать цену и срок альтернативы.",
    "Оценить влияние на тендерный балл и раскрыть отличие в КП.",
    "Сопоставить расходы за срок эксплуатации.",
    "Уточнить границы поставки до фиксации цены.",
]
CHECKS = [
    "Сопоставить с оригиналом",
    "Уточнить единицы",
    "Проверить режим",
    "Разделить опции",
    "Проверить доказательства соответствия",
]
LANES = {
    "diff": "Отклонение",
    "conflict": "Противоречие",
    "partial": "Неполный ответ",
    "mode": "Режим или диапазон",
    "word": "Формулировка",
    "missing": "Нет ответа",
    "fact": "Сверка источника",
    "ready": "Допущено в КП",
}


def explain(name, value):
    s = " ".join(value.replace("−", "-").split())
    if re.fullmatch(r"0[.,]\d+\s*%", s):
        return "Не умножать на 100 автоматически. Уточнить: доля или процент?"
    m = re.fullmatch(
        r"(?:от )?([+-]?\d+(?:[.,]\d+)?)\s*(?:–|—|-|до)\s*([+-]?\d+(?: \d{3})?(?:[.,]\d+)?)\s*([а-яА-Я°%·]*)",
        s,
    )
    if m:
        return (
            f"Нижняя граница: {m[1]}; верхняя: {m[2]} {m[3]}. Сверить единицы и режим."
        )
    if re.search(r"\d\s*/\s*\d| / ", s):
        return "Составной ответ. Сверить отдельно: " + "; ".join(
            re.split(r"\s*/\s*", s)[:6]
        )
    return tech_working.interpret(name, s, "")


def engineering(rows):
    groups = defaultdict(dict)
    for k, r in rows.items():
        a = r.get("answer") or {}
        if (
            not a.get("file")
            or not a.get("value")
            or any(
                r.get(flag)
                for flag in ("internal", "blocked", "dependency_review", "follow_call")
            )
            or a.get("confirmation") == "Нет / 否"
        ):
            continue
        groups[
            (
                a.get("upload"),
                a["file"].split(" · ")[0],
                a.get("round"),
                a.get("edition"),
            )
        ][k] = a["value"].strip()
    notes = []
    for e in tech_working.editions(rows):
        if not e["mixed"] and len(e["mass"]) == len(e["payload"]) == 1:
            notes.append(
                f"АКБ {e['battery']} кВт·ч: {e['mass'][0]} + {e['payload'][0]} = {sum(e['mass'] + e['payload'])} кг. Сверить полную массу этого исполнения."
            )
    for (_, file, _, _), g in groups.items():
        from .tech_consistency import checks

        constrained = {
            k: {"requirement": v, "unit": rows[k].get("unit", "")} for k, v in g.items()
        }
        for message in dict.fromkeys(v[0] for v in checks(constrained).values()):
            notes.append(file + " · " + message)

        def n(key, unit):
            m = re.fullmatch(
                r"(\d{1,7}(?:[.,]\d{1,5})?)\s*" + unit, g.get(key, ""), re.I
            )
            return float(m[1].replace(",", ".")) if m else None

        def note(text):
            notes.append(file + " · " + text)

        u, ah, e, p = (
            n("battery.voltage", "В"),
            n("battery.capacity", "А[· ]?ч"),
            n("battery.energy", "кВт[· ]?ч"),
            n("charger.power", "кВт"),
        )
        if u and ah and e:
            note(
                f"{u:g} В × {ah:g} А·ч / 1000 = {u * ah / 1000:.3f} кВт·ч; указано {e:g}. Уточнить номинал и округление, это не автоматическая ошибка."
            )
        soc = re.fullmatch(
            r"(\d+)–(\d+)\s*%(?: \(рекомендуемое окно\))?", g.get("battery.soc", "")
        )
        if soc and e:
            lo, hi = map(int, soc.groups())
            note(
                f"Окно SOC {lo}–{hi} %: ориентир {e * (hi - lo) / 100:g} кВт·ч без потерь, не паспортная полезная энергия."
                if lo < hi <= 100
                else "Проверить границы SOC."
            )
        charge = re.fullmatch(
            r"(\d+)→(\d+)\s*%:\s*(\d+) мин при максимальной мощности станции",
            g.get("charger.duration", ""),
        )
        if charge and p and e:
            lo, hi, minutes = map(int, charge.groups())
            if lo < hi <= 100 and minutes:
                if e * (hi - lo) * 0.6 / minutes > p:
                    note(
                        "Средняя расчётная мощность выше номинала станции. Сверить энергию, интервал SOC, время и количество подключений."
                    )
                note(
                    f"Заряд {lo}–{hi} %: средняя мощность без потерь {e * (hi - lo) * 0.6 / minutes:.1f} кВт при номинале станции {p:g} кВт. Проверить кривую заряда."
                )
        if g.get("traction.count") and g.get("traction.power"):
            note(
                "Тяговые двигатели: "
                + g["traction.count"]
                + "; "
                + g["traction.power"]
                + ". Уточнить, на один или суммарно. Не умножать без подтверждения."
            )
    return notes


def review(r, linked=None):
    a = r.get("answer") or {}
    v = a.get("value") or ""
    req = r.get("requirement") or ""
    d = r.get("decision") or {}
    name = r["name"]
    topic = next((t for t, p in TOPICS.items() if re.search(p, name, re.I)), "other")
    cmp = (tech_matching.preview(r) or {}).get("result")
    detail = explain(name, v)
    lane = (linked or {}).get("lane")
    if (
        lane == "diff"
        or cmp == "mismatch"
        or d.get("deviation")
        or d.get("kind") == "offer"
        or r.get("state") == "diff"
    ):
        kind = "diff"
    elif (
        lane == "conflict"
        or r.get("dependency_review")
        or a.get("confirmation") == "Нет / 否"
    ):
        kind = "conflict"
    elif r.get("offer"):
        kind = "ready"
    elif not v:
        kind = "missing"
    elif (
        lane == "ask"
        or cmp == "variants"
        or re.search(
            r"опци|зависит|уточн|согласов|или |назначенн|учт[её]н выше|соответствует|^есть$|^да$",
            v,
            re.I,
        )
    ):
        kind = "partial"
    elif detail:
        kind = "mode"
    elif req and cmp not in ("match", "fact"):
        kind = "word"
    else:
        kind = "fact"
    risk = (
        "high"
        if r.get("critical") or topic in ("safety", "space")
        else "medium"
        if topic != "other" or req
        else "unknown"
    )
    options = {
        "diff": [3, 5, 1],
        "conflict": [4],
        "mode": [1, 0],
        "partial": [2, 5, 0],
        "missing": [0, 1, 5],
        "word": [0, 5],
        "fact": [0, 5],
        "ready": [0],
    }[kind]
    if re.search("опци", v, re.I) and kind == "partial":
        options = [2]
    return kind, topic, risk, options, detail


def annotate(fields, rows, archive):
    for f in fields:
        if f.get("state") not in ("review", "conflict"):
            continue
        r = rows.get(f.get("row"))
        if not r or r.get("internal") or r.get("blocked"):
            f["analysis"] = "Реквизиты или связь с расчётом · " + f["reason"]
            continue
        kind, _, _, _, detail = review(r, f.get("fact"))
        a = r.get("answer") or {}
        loc = arc.location(a.get("file"))
        if loc and loc[0] in archive and f["after"] == a.get("value"):
            _, proof, why = arc.verify_cell(r, archive, loc)
            if proof and proof["kind"] == "archive":
                f["cellVerified"] = True
            elif why:
                detail = why
        f["analysis"] = LANES[kind] + (" · " + detail if detail else "")
        lane = (f.get("fact") or {}).get("lane")
        if (
            f.get("cellVerified")
            and lane not in ("diff", "conflict", "existing")
            and kind not in ("diff", "conflict")
            and f["state"] == "review"
        ):
            v = f["after"].lower()
            purpose = (
                "Комплектность и опции"
                if "опци" in v
                else "Запросить конкретное исполнение"
                if v in ("да", "есть", "соответствует")
                else LANES[kind]
            )
            f["reviewGroup"] = (
                (r.get("section") or "Прочие параметры") + " · " + purpose
            )


def request_codes(llm, batch):
    prompt = 'Проведи независимую проверку строк спецификации. Вход: категория, узел, риск, наличие требования, подтверждение, разрешённые вопросы. Верни только JSON {"rows":[[индекс,вопрос,коммерция,контроль]]}, одна запись на строку с нуля. Вопросы: 0 факт, 1 режим, 2 опция, 3 альтернатива, 4 конфликт, 5 протокол. Коммерция: 0 цена и срок, 1 тендер, 2 эксплуатация, 3 комплект. Контроль: 0 источник, 1 единицы, 2 режим, 3 опции, 4 доказательство. Не утверждай значения.'
    prompt += (
        " Первое поле каждой входной записи — её явный индекс i, далее перечисленные признаки."
        " Скопируй i без изменения. Второе число ответа выбирай исключительно из последнего массива этой записи."
        " Не пропускай и не дублируй индексы. Все четыре поля — целые числа, не строки."
        f" Ожидается записей: {len(batch)}."
    )
    return llm.complete_json(
        prompt, json.dumps([[i, *row] for i, row in enumerate(batch)]), max_tokens=1800
    )


def build(rows, old, provider=None, context="", links=None, recovery=None):
    from .tech_release import proposal_value
    from .tech_validation import Recovery, validate, timed

    recovery = recovery or Recovery()

    neighbors = tech_neighbors.cross_links(rows)
    notes = engineering(rows)
    records = []
    pending = {}
    cache = {}
    for k, r in rows.items():
        if r.get("internal") or r.get("blocked"):
            continue
        kind, topic, risk, opts, detail = review(r, (links or {}).get(k))
        a = r.get("answer") or {}
        v = a.get("value", "")
        req = r.get("requirement", "")
        flags = [kind, topic, risk, bool(req), bool(a.get("confirmed")), opts]
        stamp = tc.digest([context, flags, "v1"])
        if provider:
            if (
                stamp in old
                and isinstance(old[stamp], list)
                and validate({"rows": [[0, *old[stamp]]]}, [flags], "codes").good
            ):
                cache[stamp] = old[stamp]
            else:
                pending[stamp] = flags
        records.append((k, r, stamp, flags, detail, v, req, a))
    reused = len(cache)
    cached = set(cache)
    if provider:
        cache.update(
            recovery.run(
                "codes",
                pending,
                reused,
                lambda batch, timeout: request_codes(timed(provider(), timeout), batch),
            )
        )
    failed = len(cache) != reused + len(pending)
    recovery.report["outcome"] = (
        "local"
        if not provider
        else "complete"
        if not failed
        else "partial"
        if cache
        else "fallback"
    )
    items = []
    for k, r, stamp, (
        kind,
        topic,
        risk,
        _,
        confirmed,
        opts,
    ), detail, v, req, a in records:
        q, c, t = cache.get(
            stamp, [opts[0], 1 if kind == "diff" else 3, 2 if kind == "mode" else 0]
        )
        question = (
            " / ".join(QUESTIONS[q])
            if tc.needs_follow_up(r) or (kind == "diff" and not r.get("decision"))
            else ""
        )
        offer = proposal_value(r) if r.get("offer") else ""
        draft = offer or (
            v
            if kind in ("fact", "mode", "word", "diff")
            and not r.get("decision")
            and not r.get("dependency_review")
            and a.get("confirmation") != "Нет / 否"
            else ""
        )
        items.append(
            dict(
                key=k,
                name=r["name"],
                zh=r.get("zh", ""),
                section=r.get("section", ""),
                kind=kind,
                label=LANES[kind],
                risk=risk,
                ai=stamp in cache,
                aiOrigin="cache"
                if stamp in cached
                else "model"
                if stamp in cache
                else "local",
                source=a.get("file") or (r.get("source") or {}).get("file", ""),
                requirement=req,
                value=v,
                confirmed=confirmed,
                question=question,
                detail=detail,
                technical=IMPACT[topic],
                commercial=COMMERCIAL[c],
                check=CHECKS[t],
                related=neighbors.get(k),
                draft=draft,
                offer=bool(offer),
                warning="Нет подтверждения"
                if not confirmed
                else "Проверить отличие"
                if kind == "diff"
                else "Нет допуска"
                if not offer
                else "",
            )
        )
    items.sort(key=lambda x: (list(LANES).index(x["kind"]), x["risk"] != "high"))
    return dict(
        items=items,
        audit=audit_draft(rows, items),
        cache=cache,
        reused=reused,
        newGroups=len(cache) - reused,
        pendingGroups=len(pending) - (len(cache) - reused),
        failed=failed,
        validation=recovery.report,
        notes=notes,
        counts=dict(Counter(x["kind"] for x in items)),
        ai=sum(x["ai"] for x in items),
    )


def audit_draft(rows, items):
    """Second pass over rendered proposals, independent of model classifications."""
    from .tech_release import proposal_value
    from .tech_evidence import risk

    issues = []
    index = {x["key"]: x for x in items}
    for k, r in rows.items():
        if r.get("internal") or r.get("blocked"):
            continue
        x = index.get(k)
        a = r.get("answer") or {}
        reason = ""
        if not x:
            reason = "Пропуск в черновике"
        elif r.get("offer") and x["draft"] != proposal_value(r):
            reason = "Не совпадает с решением"
        elif x["draft"] and not r.get("offer") and x["draft"] != a.get("value"):
            reason = "Нет основания в ответе"
        elif x["draft"] and (r.get("dependency_review") or risk(r)):
            reason = "Нужна сверка источника или условий"
        elif x["draft"] and not x["source"]:
            reason = "Не указан источник"
        elif x["draft"] and not a.get("confirmed") and not x["warning"]:
            reason = "Не отмечено отсутствие подтверждения"
        if reason:
            issues.append(r["name"] + " · " + reason)
    return issues
