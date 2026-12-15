"""Position-local facts and decisions. Never infer approval from a shared source."""

import re
from collections import defaultdict, Counter
from . import technical_case as tc, tech_archive as arc, tech_working, tech_evidence

AREAS = [
    (
        "Безопасность",
        "安全",
        "безопас|тормоз|ремн|пожар|кабин|оператор|аварий|сигнализ|rops|fops",
    ),
    (
        "Размеры и проходимость",
        "尺寸与通过性",
        "клиренс|просвет|ширин|длин|высот|габарит|радиус|уклон|угол",
    ),
    (
        "Масса и производительность",
        "质量与性能",
        "грузопод|нагрузк|масса|скорост|кузов|ковш|цикл",
    ),
    (
        "Зарядная станция",
        "充电站",
        "зарядн.*станц|станци|разъ[её]м|питающ|сетев|частот.*сети",
    ),
    ("Батарея и заряд", "电池与充电", "батар|акб|soc|soh|заряд|энерги|ёмкост"),
    (
        "Привод и трансмиссия",
        "驱动与传动",
        "мотор|двигател|момент|мост|передач|трансмисс|тягов|привод|шин|колес|колёс",
    ),
    (
        "Электрика и управление",
        "电气与控制",
        "инвертор|контрол|электр|напряж|ток|датчик|телеметр|освещ|кпд",
    ),
    (
        "Гидравлика и оборудование",
        "液压与工作装置",
        "гидр|насос|цилиндр|давлен|масл|смазк",
    ),
    (
        "Идентификация и комплектность",
        "设备与供货范围",
        "завод|модель|производ|изготовит|марк|тип машины|комплект|документ|зип",
    ),
    ("Прочие условия", "其他要求", ".*"),
]

REQUEST = {
    "diff": (
        "Предложите исполнение по ТЗ либо укажите отличие и условия альтернативы.",
        "请提供符合要求的方案，或说明差异及替代条件。",
    ),
    "conflict": (
        "Сверьте противоречивые сведения и укажите действующее исполнение.",
        "请核对矛盾数据并注明实际配置。",
    ),
    "option": (
        "Разделите стандартное оснащение и опции. Укажите доплаты и сроки.",
        "请区分标配和选配，并说明差价和交期。",
    ),
    "mode": (
        "Уточните режим, единицы, нагрузку и длительность измерений.",
        "请说明工况、单位、负载和测量时长。",
    ),
    "detail": (
        "Укажите конкретные параметры вместо общего подтверждения.",
        "请提供具体参数，不能仅说明符合要求。",
    ),
    "apply": (
        "Подтвердите применимость узла или объясните его отсутствие.",
        "请确认部件是否适用，或说明缺失原因。",
    ),
    "fill": (
        "Заполните пустые поля или объясните неприменимость.",
        "请填写空白项或说明不适用的原因。",
    ),
    "confirm": (
        "Подтвердите или исправьте каждое предварительное значение.",
        "请逐项确认或更正预填值。",
    ),
    "done": ("Есть подтверждение", "已确认"),
}


def area(x):
    for text in (x["name"], x["section"]):
        for i, (_, _, pattern) in enumerate(AREAS[:-1]):
            if re.search(pattern, text, re.I):
                return i
    return len(AREAS) - 1


def stream(x, r):
    kind = x["kind"]
    if kind in ("diff", "conflict"):
        return kind
    if x["confirmed"] and not tc.needs_follow_up(r) and kind not in ("partial", "word"):
        return "done"
    if re.search(r"опци|под заказ|опцион|选配|optional", x["value"], re.I):
        return "option"
    if re.search(
        "гидротрансформатор|генератор|бортовое зарядное|двс|выхлоп|дизел",
        x["name"],
        re.I,
    ) and (
        not x["value"] or re.search("отсутств|не примен|преобразоват", x["value"], re.I)
    ):
        return "apply"
    if not x["value"]:
        return "fill"
    if kind == "mode":
        return "mode"
    if kind in ("partial", "word") or r.get("follow_call") or tech_evidence.issue(r):
        return "detail"
    return "confirm"


def advice(x):
    t = tc.norm(x["name"] + " " + x["requirement"])
    for pattern, ru, zh, impact in [
        (
            "клиренс|просвет",
            "Уточните точку измерения, загрузку и вариант увеличения просвета.",
            "请说明测量点、载荷和提高离地间隙的方案。",
            "Сопоставить с профилем выработки и риском контакта с дорогой.",
        ),
        (
            "кузов",
            "Уточните геометрическую вместимость, объём с шапкой и доступную опцию.",
            "请确认平装、堆装容积及选配方案。",
            "Проверить плотность материала, объём рейса и доплату за кузов.",
        ),
        (
            "скорост",
            "Укажите скорость при заданной загрузке, уклоне и покрытии.",
            "请说明规定载荷、坡度和路面条件下的车速。",
            "Пересчитать длительность рейса, не приравнивать скорость к выработке.",
        ),
        (
            "ремень|ремн",
            "Подтвердите число точек, втягивающий механизм и наличие требуемого варианта.",
            "请确认固定点数、卷收机构及指定型号的可用性。",
            "Проверить обязательность конструкции. Не считать другой тип равноценным автоматически.",
        ),
        (
            "soc|энергия батареи",
            "Разделите полную и полезную энергию, укажите рабочее окно SOC.",
            "请分别说明总能量、可用能量和工作SOC范围。",
            "Проверить автономность в заданном цикле.",
        ),
        (
            "грузопод|снаряженная масса|полезная нагрузка",
            "Укажите массу и нагрузку отдельно по каждому варианту АКБ.",
            "请按电池配置分别列出整车质量和有效载荷。",
            "Не переносить грузоподъёмность между разными АКБ.",
        ),
        (
            "кпд",
            "Подтвердите единицу КПД: доля или процент, и режим измерения.",
            "请确认效率为小数还是百分比，并注明工况。",
            "Не менять масштаб без подтверждения.",
        ),
        (
            "тягов.*двигател|мощность.*двигател",
            "Разделите мощность одного двигателя и суммарную, номинал и пик.",
            "请区分单机与总功率、额定与峰值功率。",
            "Уточнить длительность пика и тепловой режим.",
        ),
    ]:
        if re.search(pattern, t):
            return ru + " / " + zh, impact
    return "", x["technical"]


def delta(x, r):
    unit = (r.get("unit") or "").strip()
    m = re.fullmatch(
        r"\s*(?:не менее|≥|>=)\s*(\d+(?:[.,]\d+)?)\s*(мм|км/ч|м³|кг|т)?\s*",
        x["requirement"],
        re.I,
    )
    n = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*(мм|км/ч|м³|кг|т)\s*", x["value"])
    if not m or not n or (m[2] or unit) != n[2]:
        return ""
    a, b = float(m[1].replace(",", ".")), float(n[1].replace(",", "."))
    return f"{b - a:+g} {n[2]} ({(b - a) * 100 / a:+.2f} %)" if 0 < b < a < 1e12 else ""


def configurations(rows):
    result = []
    limits = set()
    for k, r in rows.items():
        if (
            r.get("internal")
            or r.get("blocked")
            or not (
                k == "common.payload"
                or "грузопод" in tc.norm(r["name"])
                or "полезная нагрузка" in tc.norm(r["name"])
            )
        ):
            continue
        m = re.fullmatch(
            r"(?:не менее|≥|>=)\s*(\d{1,3}(?: \d{3})?|\d{4,6})\s*(кг|т)?",
            tc.norm(r.get("requirement") or ""),
        )
        if m and (m[2] or r.get("unit")) in ("кг", "т"):
            limits.add(
                int(m[1].replace(" ", "")) * (1000 if (m[2] or r["unit"]) == "т" else 1)
            )
    for e in tech_working.editions(rows):
        if e["mixed"] or len(e["mass"]) != 1 or len(e["payload"]) != 1:
            continue
        mass, payload = e["mass"][0], e["payload"][0]
        limit = next(iter(limits)) if len(limits) == 1 else None
        result.append(
            dict(
                battery=e["battery"],
                mass=mass,
                payload=payload,
                total=mass + payload,
                limit=limit,
                delta=payload - limit if limit else None,
                sources=e["sources"],
            )
        )
    return result


def resolve(result, rows, linked, previous=None):
    facts = defaultdict(list)
    questions = defaultdict(list)
    index = {}
    specifications = {}
    previous = previous or {}
    for i, x in enumerate(result["items"], 1):
        k = x["key"]
        r = rows[k]
        a = r.get("answer") or {}
        loc = arc.location(a.get("file"))
        origin = (linked.get(k) or {}).get("id") or (
            tc.digest([loc, a.get("upload"), a.get("round")]) if loc else k
        )
        route = stream(x, r)
        hint, impact = advice(x)
        old = (previous.get(k) or {}).get("answer") or {}
        change = (
            old.get("value", "")
            if old.get("value") and old.get("value") != x["value"]
            else ""
        )
        x.update(
            number=i,
            route=route,
            unit=r.get("unit") or "",
            contract=bool(r.get("contract")),
            previous=change,
            origin=origin,
            area=area(x),
            specific=hint,
            technical=impact,
            delta=delta(x, r) if x["kind"] == "diff" else "",
            confidence="Завод подтвердил"
            if x["confirmed"]
            else "Ячейка указана"
            if loc
            else "Есть источник"
            if a.get("file")
            else "Проверить основание",
        )
        if x["draft"]:
            identity = (
                origin,
                tc.norm(x["name"]),
                tc.norm(x["section"]),
                tc.norm(x["unit"]),
                tc.norm(x["requirement"]),
                tc.norm(x["draft"]),
                x["kind"],
                x["confirmed"],
                x["offer"],
                x["contract"],
            )
            if identity in specifications:
                specifications[identity]["duplicates"].append(i)
            else:
                specifications[identity] = dict(key=k, duplicates=[])
        if route in ("diff", "conflict"):
            facts[(route, origin)].append(x)
        index[k] = x
        follow = tc.needs_follow_up(r)
        if follow and route not in ("done", "fill", "confirm"):
            task = "detail" if route == "mode" else route
            questions[
                (
                    task,
                    origin
                    if route in ("diff", "conflict")
                    else -1
                    if route in ("option", "apply")
                    else x["area"],
                )
            ].append(x)
        x["question"] = " / ".join(REQUEST[route]) if follow and route != "done" else ""
    decisions = []
    for (kind, _), group in facts.items():
        head = next((x for x in group if x["specific"]), group[0])
        decisions.append(
            dict(
                kind=kind,
                title=head["name"],
                members=[x["key"] for x in group],
                risk="high"
                if any(x["risk"] == "high" for x in group)
                else head["risk"],
                impact=head["technical"],
                delta=next((x["delta"] for x in group if x["delta"]), ""),
                resolved=all(x["offer"] for x in group),
            )
        )
    packets = []
    for (route, _), group in questions.items():
        title, zh, _ = AREAS[group[0]["area"]]
        specifics = list(dict.fromkeys(x["specific"] for x in group if x["specific"]))
        if route == "option":
            title, zh = "Опции по машине", "整机选配"
        if route == "apply":
            title, zh = "Применимость", "适用性"
        if any(x["route"] == "mode" for x in group):
            specifics.insert(0, " / ".join(REQUEST["mode"]))
        packets.append(
            dict(
                route=route,
                title=title + " / " + zh,
                question=" / ".join(REQUEST[route]),
                specifics=specifics,
                keys=[x["key"] for x in group],
            )
        )
    result.update(
        specification=list(specifications.values()),
        decisions=decisions,
        packets=packets,
        streams=dict(Counter(x["route"] for x in index.values())),
        configurations=configurations(rows),
        format=2,
    )
