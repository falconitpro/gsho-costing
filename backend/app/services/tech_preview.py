"""Read legacy values without creating rows, a revision, a request or a decision."""

import re
from . import technical_case as tc
from .tech_preflight import issues
from .tech_quality import diagnose, question
from .tech_bounds import compare
from .tech_triage import explain


def interpret(value, requirement, unit):
    """Только маршрутизация прежних записей. Не даёт допуска действующей карте."""
    a,b = tc.norm(value),tc.norm(requirement)
    if b == "указать количество":
        if re.fullmatch(r"\d+\s*(?:шт|штук|ед)?", a) and int(re.match(r"\d+",a)[0]) > 0:
            return "fact","Запрошено количество. Подтвердите число и комплектность."
        return "unknown","Уточните общее количество и распределение по машине."
    if a=="соответствует":
        if b=="да":
            return "match","Предварительное совпадение. Запросите явное подтверждение наличия."
        return "unknown","Запросите фактическое значение вместо общей отметки «Соответствует»."
    if re.fullmatch(r"\d{1,2}\s*[xх×]\s*\d{1,2}",a) and re.sub(r"\s*[xх×]\s*","×",a)==re.sub(r"\s*[xх×]\s*","×",b):
        return "match","Совпадает обозначение. Подтвердите исполнение."
    if re.fullmatch(r"тип [a-zа-я]+[a-zа-я0-9 .-]*\d[a-zа-я0-9 .-]*",b) and a==b[4:]:
        return "match","Сверьте точную маркировку с изготовителем."
    if a==b and re.fullmatch(r"±\d{1,3}(?:[,.]\d+)?°",a) and unit in ("", "°"):
        return "match","Проверьте угол в обоих направлениях."
    return compare(value,requirement,unit)


def preview(pos):
    rows = {}
    for r in sorted(pos.tech_param_rows, key=lambda x: (x.no, x.id)):
        req = r.customer_requirement_ru.strip() or r.customer_requirement_zh.strip()
        value = r.value_ru.strip() or r.value_zh.strip()
        if not (req or value or r.required):
            continue
        name = r.name_ru.strip() or r.name_zh.strip() or "Без названия"
        internal = bool(
            r.local_ru
            or tc.office_only(name)
            or tc.profiles.supplier_only(
                f"{r.section} {name} {r.name_zh} {req} {value}"
            )
        )
        ref = r.source_ref or {}
        rows[r.id] = {
            "no": r.no,
            "required": bool(r.required),
            "name": name,
            "section": r.section,
            "unit": r.unit,
            "requirement": req,
            "value": value,
            "internal": internal,
            "origin": r.source,
            "source": " · ".join(
                str(ref[k]) for k in ("file", "sheet", "page", "key") if ref.get(k)
            ),
            "machine": r.translation_status == "machine",
        }
    flags = issues(rows)
    for key, row in rows.items():
        row["quality"] = diagnose(
            {**row, "warning": flags.get(key, {}).get("reason")}, preview=True
        )
        if row.pop("internal"):
            state = "internal"
        elif key in flags or row["machine"] or row["quality"]:
            row["originConflict"] = True
            state = "review"
            row["reason"] = flags.get(key, {}).get("reason") or (
                "Проверьте машинный перевод"
                if row["machine"]
                else row["quality"][0]["reason"]
            )
        elif not row["value"]:
            state = "missing" if row["requirement"] else "empty"
        elif not row["requirement"]:
            state = "fact"
        else:
            result, reason = interpret(row["value"], row["requirement"], row["unit"])
            if result=="fact" and tc.norm(row["value"]) in {"соответствует","符合","complies","подтверждаем","будет указано"}:
                result, reason="unknown",""
            state = {"match": "similar", "mismatch": "diff", "fact":"fact"}.get(result, "review")
            if reason:
                row["reason"] = reason
        row["state"] = state
        explain(row)
        row["question"] = ("factory",row["reason"]) if row["state"]=="clarify" else question(row)
    return list(rows.values())
