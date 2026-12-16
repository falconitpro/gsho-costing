"""Rebuild a preview from source at each request. Only the API commits it."""

import re
from copy import deepcopy
from decimal import Decimal

from . import tech_engineering as eng
from . import tech_language as lang
from . import technical_case as tc
from .tech_compare import sync
from .tech_preflight import issues
from .tech_quality import SCALAR, UNITS, diagnose, placeholder

SCALES = (
    {"мм": 1, "см": 10, "м": 1000},
    {"кг": 1, "т": 1000},
    {"Вт": 1, "кВт": 1000, "МВт": 1000000},
    {"л": 1, "м³": 1000, "м3": 1000},
)


def suggestion(value, unit):
    """Only explicit exact quantities. Never complete a missing unit or brand."""
    if not value or len(value) > 140:
        return ""
    m = re.fullmatch(
        r"(не менее |не более |[≈≤≥=<>]{1,2} *)?(\d{1,12}(?:[.,]\d{1,8})?) *(\S+)",
        " ".join(value.split()),
    )
    if not m or m[3] == unit:
        return ""
    for scale in SCALES:
        if unit in scale and m[3] in scale:
            v = Decimal(m[2].replace(",", ".")) * scale[m[3]] / scale[unit]
            if v > 0:
                return (
                    (m[1] or "")
                    + format(v.normalize(), "f").replace(".", ",")
                    + " "
                    + unit
                )
    return ""


def inputs(pos):
    old = {x["id"]: x for x in tc.source(pos)}
    result = []
    for r in sorted(pos.tech_param_rows, key=lambda x: (x.no, x.id)):
        value = tc.known(r)
        req = (r.customer_requirement_ru or "").strip() or (
            r.customer_requirement_zh or ""
        ).strip()
        if not (value or req or r.required):
            continue
        x = old.get(r.id) or {
            "id": r.id,
            "name_zh": r.name_zh,
            "section": r.section,
            "unit": r.unit,
            "ref": {
                k: v
                for k, v in (r.source_ref or {}).items()
                if k in ("file", "sheet", "page", "quote", "key")
            },
        }
        name = r.name_ru.strip() or r.name_zh.strip() or "Без названия"
        local = (
            r.local_ru
            or tc.office_only(name)
            or tc.profiles.supplier_only(
                f"{r.section} {name} {r.name_zh} {req} {value}"
            )
        )
        x.update(
            name_ru=name,
            customer_requirement_ru=req,
            required=bool(r.required or (value and not req)),
            value=value,
            local_ru=bool(local),
            no=r.no,
        )
        result.append(x)
    return result


def editable(row):
    return not any(row.get(k) for k in ("internal", "blocked", "derived"))


def repairable(r, key):
    return editable(r) and key.startswith(("position.", "custom."))


def change(s, items, by, fresh):
    changes = []
    seen = set()
    for item in items:
        k = item.key
        r = s["rows"].get(k)
        field = item.field
        tc.check(
            r and editable(r) and (k, field) not in seen,
            "Строка недоступна или выбрана повторно",
        )
        seen.add((k, field))
        before = r.get(field) or ""
        after = item.value.strip()
        metadata = field in ("name", "unit")
        if metadata:
            tc.check(repairable(r, k), "Поле профиля нельзя изменить")
            if field == "name":
                tc.check(
                    placeholder(before)
                    and not placeholder(after)
                    and len(after) <= 512,
                    "Восстановите название по оригиналу ТЗ",
                )
                check = tc.profiles.preview(
                    s["profile"],
                    [
                        {
                            "id": k,
                            "name_ru": after,
                            "section": r.get("section"),
                            "required": True,
                            "customer_requirement_ru": r.get("requirement"),
                        }
                    ],
                )
                tc.check(
                    not check["excluded"], "Название не соответствует профилю машины"
                )
                r["zh"] = ""
            else:
                tc.check(
                    len(after) <= 64
                    and after not in ("-", "—")
                    and after[:1] not in ("=", "+", "@", "-")
                    and not any(c in after for c in "\r\n\t"),
                    "Проверьте единицу измерения",
                )
            for bid in s.get("rivals", {}).values():
                old = bid["values"].get(k)
                if old is not None:
                    bid["values"][k] = {a: v for a, v in old.items() if a == "hint"}
        else:
            tc.check(
                field == "requirement"
                or (
                    field == "hint"
                    and fresh
                    and not k.startswith("id.")
                    and k != "common.model"
                ),
                "Подсказку можно уточнить только при сборке, реквизиты меняются в настройках",
            )
        tc.check(
            (metadata or before.strip()) and after and before != after,
            "Укажите новое значение существующего поля",
        )
        tc.check(
            not tc.profiles.supplier_only(after) and not tc.office_only(after),
            "Служебные сведения остаются внутри БХ",
        )
        changes.append(
            {
                "key": k,
                "field": field,
                "name": r["name"],
                "before": before,
                "after": after,
            }
        )
        r[field] = after
        r["corrected_by"] = by
        for attr in (
            "answer",
            "decision",
            "previous",
            "tracking",
            "checked",
            "translation",
            "returned_translation",
            "requirement_zh",
            "passport",
        ):
            r.pop(attr, None)
    if changes and not fresh:
        s["edition"] += 1
    return changes


def proof_counts(s):
    rows = list(s["rows"].values())
    for bid in s.get("rivals", {}).values():
        rows.extend(bid["values"].values())
    return [sum(bool(r.get(k)) for r in rows) for k in ("answer", "decision")]


def propose(db, pos, cmd, prior, user):
    fresh = cmd.mode == "setup"
    raw = inputs(pos)
    if fresh:
        s = tc.setup(db, pos, cmd, prior, inputs=raw)
        origins = {"position." + x.id: (getattr(x, "source_ref", None) or {}).get("prefill") or {}
                   for x in pos.tech_param_rows}
        for key, row in s["rows"].items():
            if not row.get("hint"):
                continue
            if key.startswith("id."):
                row["manual_by"] = user.display_name
            else:
                for source_key in [key, *row.get("legacy", [])]:
                    info = origins.get(source_key, {})
                    if info.get("value") == row["hint"]:
                        row["hint_origin"] = info.get("origin") or "Выбранная модель"
                        break
    else:
        tc.check(prior, "Сначала соберите карту")
        s = deepcopy(prior)
    initial = {k: r.get("hint", "") for k, r in s["rows"].items()}
    changes = change(s, cmd.edits, user.display_name, fresh)
    eng.extend(s)
    lang.freeze(db, s)
    sync(s)
    before = proof_counts(prior) if prior else [0, 0]
    after = proof_counts(s)
    pending = issues(s["rows"])
    sources = {"position." + r["id"]: r for r in raw}
    codes = {"position." + r.id: r.code for r in pos.tech_param_rows}
    names = {}
    if any(placeholder(r["name"]) for r in s["rows"].values()):
        from .tech_params_service import _general_fields

        for f in _general_fields():
            if f.get("code") and f.get("name"):
                names.setdefault(f["code"], set()).add(f["name"])
    used = {}
    lines = []
    for key, r in s["rows"].items():
        ids = [i for i in [key, *r.get("legacy", [])] if i in sources]
        used.update({i: key for i in ids})
        req = r["requirement"]
        hint = r.get("hint", "")
        unit = r["unit"]
        can = editable(r)
        notes = diagnose({**r, "warning": pending.get(key, {}).get("reason")})
        custom = repairable(r, key)
        can_name = custom and placeholder(r["name"])
        candidates = names.get(codes.get(key), set()) if can_name else set()
        scalar = SCALAR.fullmatch(req.strip()) if len(req) <= 140 else None
        suffix = scalar[3] if scalar else ""
        line = {
            "key": key,
            "name": r["name"],
            "section": r["section"],
            "unit": unit,
            "requirement": req,
            "hint": hint,
            "numbers": [sources[i]["no"] for i in ids],
            "source": (r.get("source") or {}).get("file", ""),
            "route": "internal"
            if r.get("internal")
            else "blocked"
            if r.get("blocked")
            else "request",
            "reason": r.get("reason")
            or " ".join(dict.fromkeys(n["reason"] for n in notes)),
            "editable": can and bool(req.strip()),
            "canName": can_name,
            "nameProposal": next(iter(candidates)) if len(candidates) == 1 else "",
            "canUnit": custom,
            "unitProposal": suffix
            if custom
            and unit in ("", "-", "—")
            and suffix in UNITS
            and not any(n["group"] == "units" for n in notes)
            else "",
            "canHint": fresh
            and can
            and bool(hint)
            and not key.startswith("id.")
            and key != "common.model",
            "suggestion": suggestion(req, unit) if can else "",
        }
        lines.append(line)
    omitted = []
    if fresh:
        for key, x in sources.items():
            target = used.get(key, "")
            if not target or (x["value"] and initial.get(target) != x["value"]):
                omitted.append(
                    {
                        "no": x["no"],
                        "name": x["name_ru"],
                        "value": x["value"],
                        "replacement": initial.get(target, ""),
                        "reason": "Модель из позиции"
                        if target == "common.model"
                        else "Реквизиты изготовителя из настроек запроса"
                        if target.startswith("id.")
                        else "Объединено с полем карты"
                        if target
                        else "Не относится к исполнению",
                    }
                )
    numbers = {line["key"]: line["numbers"] for line in lines}
    for item in changes:
        item["numbers"] = numbers[item["key"]]
    s["assembly"] = {
        "revision": cmd.revision + 1,
        "changes": changes,
        "omitted": omitted,
    }
    # Bind the full rebuilt snapshot, including factory defaults and source values.
    token = tc.digest(
        [
            pos.id,
            user.id,
            cmd.revision,
            cmd.mode,
            raw,
            {k: v for k, v in s.items() if k != "series"},
        ]
    )
    return s, {
        "token": token,
        "rows": lines,
        "changes": changes,
        "omitted": omitted,
        "recipient": s["recipient_name"],
        "profile": tc.profiles.PROFILES[s["profile"]][0],
        "lostAnswers": before[0] - after[0],
        "lostDecisions": before[1] - after[1],
        "sourceCount": len(raw),
        "warnings": len(pending),
    }
