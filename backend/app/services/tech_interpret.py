"""Read-only engineering suggestions, never answers or approval decisions."""

import re
from decimal import Decimal

from .tech_matching import preview


def source(row):
    a = row.get("answer") or {}
    path = (a.get("file") or "").split(" · ")
    return (
        path[0].strip(),
        a.get("round"),
        (a.get("origin"), a.get("upload")),
        path[1] if len(path) > 2 else "",
    )


def document(row):
    name, rnd, (_, upload), _ = source(row)
    if name and upload:
        return f"{name} · загрузка {upload[:8]}"
    return (name + (f" · раунд {rnd}" if rnd is not None else "")) if name else ""


def number(text, suffix):
    found = re.fullmatch(
        r"(\d{1,6}(?:[.,]\d{1,3})?)\s*(?:" + suffix + ")?", text.strip(), re.IGNORECASE
    )
    return Decimal(found[1].replace(",", ".")) if found else None


def fmt(value):
    return format(value.normalize(), "f").replace(".", ",")


def suggestion(row, rows):
    a = row.get("answer") or {}
    v = a.get("value", "")
    if (
        not v
        or not row.get("requirement")
        or row.get("internal")
        or row.get("blocked")
        or a.get("confirmation") == "Нет / 否"
    ):
        return None
    name = row.get("name", "").lower()
    req = row["requirement"].strip().lower()
    if (
        name.startswith("тяговый электрический двигатель")
        and re.match(r"номинальная мощность\s*[-–—:]\s*", req)
        and req.endswith(("квт", "kw"))
        and not row.get("unit")
    ):
        row = dict(row, unit="кВт")
        req = re.sub(r"^номинальная мощность\s*[-–—:]\s*", "", req)
        name = "мощность тягового двигателя"
    minimum = re.fullmatch(r"(?:не менее|не ниже|≥|>=)\s*(.+)", req)
    if not minimum:
        return None
    if row.get("key") == "truck.volume" or "вместимость кузова" in name:
        target = number(minimum[1], "м[³3]")
        base = number(v, "м[³3]")
        evidence = a.get("evidence") or ""
        spans = re.findall(
            r"опционально доступны кузова объ[её]мом от\s*(\d+(?:[.,]\d+)?)\s*до\s*(\d+(?:[.,]\d+)?)\s*\[?м[³3]",
            evidence,
            re.IGNORECASE,
        )
        if target and base and base < target and len(spans) == 1:
            lo, hi = (Decimal(t.replace(",", ".")) for t in spans[0])
            if lo <= target <= hi:
                return {
                    "kind": "option",
                    "title": "Возможна другая комплектация",
                    "text": f"Базовый кузов {fmt(base)} м³. Варианты {fmt(lo)}–{fmt(hi)} м³. Уточнить объём, цену и влияние на грузоподъёмность.",
                    "question": f"Подтвердите кузов {fmt(target)} м³, цену и грузоподъёмность этой комплектации.",
                    "proposal": fmt(target) + " м³",
                }
    if not re.search(
        r"мощность тягов(?:ого двигателя|ых (?:электро)?двигателей)|мощность тягового электродвигателя",
        name,
    ):
        return None
    if re.search(r"одного|каждого|пиков|суммарн|общая", name + " " + req) or row.get(
        "unit"
    ) not in (
        "кВт",
        "kW",
    ):
        return None
    target = number(minimum[1], "кВт|kW")
    explicit = re.fullmatch(
        r"(?:тяговые двигатели|牵引电机)\s*[:：]?\s*([2-9]|1[0-6])\s*(?:шт\.?|台)\s*[;；,，]\s*"
        r"(?:номинальная мощность каждого|单台额定功率)\s*[:：]?\s*(\d{1,5}(?:[.,]\d{1,3})?)\s*(?:кВт|kW|千瓦)"
        r"(?:\s*[;；,，]\s*(?:пиковая мощность каждого|单台峰值功率)\s*[:：]?\s*(\d{1,5}(?:[.,]\d{1,3})?)\s*(?:кВт|kW|千瓦))?",
        v.strip(),re.I)
    if explicit and target:
        nominal=number(explicit[2],"кВт")
        peak=number(explicit[3],"кВт") if explicit[3] else None
        if not nominal or (peak is not None and peak<nominal):
            return None
        total=int(explicit[1])*nominal
        extra=f" Пик одного: {fmt(peak)} кВт, в расчёт не включён." if peak else ""
        return dict(kind="power", title="Номинал одного и всего привода",
                    text=f"По номиналу: {explicit[1]} × {fmt(nominal)} = {fmt(total)} кВт. ТЗ: {fmt(target)} кВт.{extra} Сумма расчётная, не подтверждение.",
                    question="Подтвердите номинальную мощность всего привода при одновременной работе.")
    combined = re.fullmatch(r"Количество на машине:\s*([2-9]|1[0-6])(?:, интегрированы в КП)?;\s*Номинальная мощность:\s*(\d+(?:[.,]\d+)?)\s*кВт",v,re.I)
    if combined and target:
        power = number(combined[2],"кВт")
        if power:
            total = power * int(combined[1])
            return dict(kind="power",title="Уточнить базу сравнения",
                text=f"Если номинал дан на один двигатель: {combined[1]} × {fmt(power)} = {fmt(total)} кВт. ТЗ: {fmt(target)} кВт. Расчёт не является гарантией.",
                question="Подтвердите номинальную мощность всего привода при совместной работе.")
    power = number(v, "кВт|kW")
    if not target or not power or power >= target:
        return None
    message = "Проверьте, указана мощность одного двигателя или привода в целом."
    qty = rows.get("traction.count", {})
    qa = qty.get("answer") or {}
    count = re.fullmatch(
        r"([2-9]|1[0-6])(?:\s*шт\.?)?(?:,\s*интегрированы в КП)?",
        qa.get("value", "").strip(),
        re.IGNORECASE,
    )
    if (
        count
        and source(row)[0]
        and source(qty) == source(row)
        and not qty.get("blocked")
        and not qty.get("internal")
        and qa.get("confirmation") != "Нет / 否"
        and not re.search(r"суммарн|общая", name)
    ):
        total = power * int(count[1])
        delta = total - target
        message = (
            f"Если указана мощность одного: {count[1]} × {fmt(power)} = {fmt(total)} кВт. "
            f"Разница с ТЗ при суммировании: {fmt(delta)} кВт. Это расчёт, не подтверждённая мощность привода."
        )
    return {
        "kind": "power",
        "title": "Уточнить базу сравнения",
        "text": message,
        "question": "Подтвердите номинальную мощность каждого тягового двигателя и всего привода при одновременной работе.",
    }


def batch_reason(row):
    from .tech_composite import usable
    from .tech_evidence import issue
    if issue(row):
        return issue(row)

    a = row.get("answer") or {}
    v = a.get("value", "")
    if row.get("blocked") or row.get("internal") or row.get("derived"):
        return "Служебная строка"
    if a.get("confirmed"):
        return "Уже подтверждено"
    if not v or not v.strip() or a.get("confirmation") == "Нет / 否":
        return "Нет однозначного ответа"
    if (
        row.get("decision")
        or row.get("proposal_draft")
        or row.get("critical")
        or row.get("follow_call")
    ):
        return "Требуется отдельное решение"
    if (
        row.get("warning")
        or row.get("cross")
        or row.get("clientCheck")
        or row.get("missingParts")
        or any(i["field"] != "hint" for i in row.get("quality", []))
    ):
        return "Проверить исходные данные"
    if (
        not usable(v) and v.casefold() not in {"да", "нет", "есть", "отсутствует"}
    ) or re.search(
        r"опцион|вариант|по запросу|уточнит|не подтвержд|\?|\bили\b|комментарий завода|\btbd\b|н/д",
        v + " " + (a.get("evidence") or ""),
        re.IGNORECASE,
    ):
        return "Есть оговорки"
    result = (row.get("preliminary") or preview(row) or {}).get("result")
    if result in ("variants", "unknown") or row.get("insight"):
        return "Неоднозначное исполнение"
    return ""
