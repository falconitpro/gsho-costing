"""Локальная сверка ТЗ. Не переписывает первичные данные сделки."""

import json
import re
from collections import defaultdict
from hashlib import sha256


def norm(text):
    return " ".join((text or "").lower().replace("ё", "е").split())


def suggest(text):
    text = norm(text)
    lhd = re.search(r"\bпдм\b|погрузочно[- ]доставоч|\blhd\b", text)
    truck = re.search(r"самосвал|\btruck\b", text)
    bev = re.search(r"\bакб\b|аккумуляторн|\bbev\b|тягов.{0,5} батаре", text)
    diesel = re.search(r"дизел|\bdiesel\b", text)
    if lhd and not truck and not (diesel or bev) and "кабельн" in text:
        return "lhd-cable"
    if not (lhd or truck):
        if "персонал" in text and bool(diesel) != bool(bev):
            return "personnel-diesel" if diesel else "personnel-bev"
        matches = [code for term, code in (
            ("проходческ", "drill-face"), ("очистн", "drill-long"), ("анкерн", "drill-bolt"),
        ) if term in text and "буров" in text]
        if len(matches) == 1:
            return matches[0]
    if bool(lhd) == bool(truck) or bool(bev) == bool(diesel):
        return ""
    return ("lhd" if lhd else "truck") + ("-bev" if bev else "-diesel")


ALIASES = {
    "бренд": "торговая марка",
    "колея колес": "колея",
    "ширина колеи": "колея",
    "грузоподъемность машины": "грузоподъемность",
    "г/п": "грузоподъемность",
}


def _same_kind(a, b):
    from .offers_service import _UNITS
    kinds = {k.casefold().replace("·", ""): v[0] for k, v in _UNITS.items()}
    x, y = (kinds.get(u.casefold().replace("·", "")) for u in (a, b))
    return bool(x) and x == y


def issues(rows):
    groups = defaultdict(list)
    result = {}
    shown = {}
    contexts = {}
    for key, row in rows.items():
        value = norm(row["requirement"])
        if row.get("internal") or not value:
            continue
        name = norm(row["name"])
        name = ALIASES.get(name, name)
        unit = norm(row.get("unit"))
        # Однозначные признаки машины проверяем и между разделами разных документов.
        scope = (
            ""
            if name
            in {
                "торговая марка",
                "грузоподъемность",
                "год выпуска",
                "страна производства",
            }
            else norm(row.get("section"))
        )
        contexts[key] = (scope, name)
        groups[contexts[key]].append((key, value, unit))
        if name == "торговая марка" and re.fullmatch(r"[\d .,]+", value):
            result[key] = "Вместо марки указано только число"
        if unit in {"мм", "см", "м"} and re.search(
            r"\bугол\b|°(?![сc])|\bградус|\b(?:кг|квт|квтч|мпа)\b", value
        ):
            result[key] = (
                "Размер указан в "
                + unit
                + ", но в требовании другая физическая величина"
            )
        if unit in {"кг", "т", "квт", "°"} and re.search(r"\d\s*мм\b", value):
            result[key] = "Проверьте единицу: " + unit + " и мм"
        measured = re.fullmatch(
            r"(?:не менее|не более|[≈≤≥=<>])?\s*[\d., ]+\s*(мм|м|кг|т|квт|квт·ч|квтч|мпа|в|а)",
            value,
        )
        if (
            measured
            and unit in {"мм", "м", "кг", "т", "квт", "квтч", "квт·ч", "мпа", "в", "а"}
            and measured[1].replace("·", "") != unit.replace("·", "")
        ):
            result[key] = (
                f"Единица поля: {unit}, в тексте: {measured[1]}. Проверьте пересчёт"
            )
            if _same_kind(measured[1], unit):
                # Условие клиента не переписывается. Для единиц одной величины показываем готовый пересчёт.
                from .tech_intake import measurement
                ready = measurement(row["requirement"], row.get("unit") or "")
                if ready.startswith("В единицах карты"):
                    shown[key] = f"Единица поля: {unit}, в тексте: {measured[1]}. {ready}. Сверьте пересчёт"
    for (_, name), group in groups.items():
        if len(group) > 1:
            # Объединённая ячейка с названием узла часто охватывает разные условия.
            # Для свободного текста ловим совпадающие фразы, а не весь раздел.
            if name not in {
                "торговая марка",
                "грузоподъемность",
                "год выпуска",
                "страна производства",
                "модель машины",
                "колея",
            } and not any(
                unit not in {"", "—", "-"} or re.fullmatch(r"[<>=≤≥±≈+\d., -]+", val)
                for _, val, unit in group
            ):
                seen = {}
                for key, val, _ in group:
                    if val in seen:
                        result.setdefault(key, "Возможный дубль")
                        result.setdefault(seen[val], "Возможный дубль")
                    seen[val] = key
                continue
            reason = (
                "Возможный дубль"
                if len({x[1:] for x in group}) == 1
                else "Разные требования к одному параметру"
            )
            for key, _, _ in group:
                result.setdefault(key, reason)
    from .tech_consistency import checks

    related = checks(rows)
    for key, (message, _) in related.items():
        result.setdefault(key, message)
    pending = {}
    for key, reason in result.items():
        row = rows[key]
        context = groups[contexts[key]]
        if key in related:
            context = context + [
                (k, norm(rows[k]["requirement"]), norm(rows[k].get("unit")))
                for k in related[key][1]
            ]
        stamp = sha256(
            json.dumps([reason, sorted(context)], ensure_ascii=False).encode()
        ).hexdigest()
        if row.get("checked", {}).get("stamp") != stamp:   # отпечаток — по прежнему тексту: отмеченные проверки не всплывают заново
            pending[key] = {"reason": shown.get(key, reason), "stamp": stamp}
    return pending


def summary(pos, source):
    rows = {
        r["id"]: {
            "name": r["name_ru"],
            "unit": r["unit"],
            "requirement": r["customer_requirement_ru"],
            "section": r["section"],
            "internal": r["local_ru"],
        }
        for r in source
    }
    title = " ".join([pos.machine_type or "", pos.model or "", pos.designation or ""])
    from .tech_profiles import PROFILES
    chosen = (getattr(pos, "tech_params", None) or {}).get("_profile", "")   # исполнение из подтверждённого запроса клиента
    chosen = chosen if chosen in PROFILES else ""
    descriptions = [
        re.split(
            r";|для работы с|для погрузки в|в сочетании с|совместно с",
            norm(r["requirement"]),
        )[0]
        for r in rows.values()
        if norm(r["name"]) in {"тип машины", "тип техники", "исполнение"}
    ]
    return {
        "profile": chosen or suggest(title) or suggest(" ".join([title, *descriptions])),
        "count": sum(bool(norm(r["requirement"])) for r in rows.values()),
        "warnings": [
            {
                "name": rows[k]["name"],
                "value": rows[k]["requirement"],
                "reason": v["reason"],
            }
            for k, v in issues(rows).items()
        ],
    }


def review(s, items, by):
    from . import technical_case as tc

    pending = issues(s["rows"])
    tc.check(
        items and len({i.key for i in items}) == len(items),
        "Выберите строки без повторов",
    )
    changed = False
    for item in items:
        tc.check(item.key in pending, "Обновите список замечаний", 409)
        r = s["rows"][item.key]
        value = item.value.strip()
        tc.check(value and not r.get("blocked"), "Сначала разберите конфликт профиля")
        if value == r["requirement"].strip():
            r["checked"] = dict(**pending[item.key], by=by)
            continue
        tc.check(
            not tc.profiles.supplier_only(value),
            "Статус поставщика остаётся внутри Берг-Хаус",
        )
        test = tc.profiles.preview(
            s["profile"],
            [
                {
                    "id": item.key,
                    "name_ru": r["name"],
                    "required": True,
                    "customer_requirement_ru": value,
                }
            ],
        )
        tc.check(not test["blocking"], "Требование не соответствует профилю")
        from .tech_matching import convert
        prior = r.get("answer") or {}
        keep_draft = (prior.get("origin")=="draft" and not prior.get("confirmed") and not r.get("decision")
                      and convert(r["requirement"].strip(),r.get("unit"))==value)
        r["requirement"] = value
        r.pop("translation", None)
        r.pop("returned_translation", None)
        r["corrected_by"] = by
        for field in (
            "answer",
            "decision",
            "tracking",
            "previous",
            "checked",
            "requirement_zh",
        ):
            r.pop(field, None)
        if keep_draft:
            r["answer"] = prior
        changed = True
    if changed:
        s["edition"] += 1
