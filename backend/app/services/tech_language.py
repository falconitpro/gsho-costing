"""Только локальные термины. Не вызывает адаптеры перевода."""

import json
import re
from pathlib import Path

from sqlalchemy import select

from ..models import Glossary
from .tech_preflight import norm

TERMS = {
    norm(k): v
    for k, v in json.loads(
        Path(__file__).with_name("tech_terms_zh.json").read_text()
    ).items()
}
TERMS.update(
    {
        "длина": "长度",
        "ширина": "宽度",
        "грузоподъемность": "额定载荷",
        "объем кузова": "车厢容积",
        "дорожный просвет": "离地间隙",
        "радиус поворота внешний": "外转弯半径",
        "тип двигателя": "发动机类型",
        "модель двигателя": "发动机型号",
        "производитель двигателя": "发动机制造商",
        "мощность двигателя": "发动机功率",
    }
)
PHRASES = {
    "есть": "已配备",
    "опция": "选配",
    "отсутствует": "未配备",
    "учтен выше": "已在上文列入",
    "соответствует": "符合要求",
    "жидкостное охлаждение": "液冷",
    "воздушное охлаждение": "风冷",
    "жидкостное охлаждение, жидкостный подогрев": "液冷、液体加热",
    "электронное управление": "电子控制",
    "одноступенчатая": "单级",
    "закрытая, с кондиционером и отопителем": "封闭式，配空调和暖风装置",
    "согласовывается с заказчиком": "与客户协商确定",
    "да, по согласованию с заказчиком": "是，须与客户协商",
    "функции требуют уточнения": "功能需进一步确认",
    "да, оранжевый": "是，橙色",
    "зависит от конкретных условий эксплуатации": "视具体工况而定",
    "зависит от фактических условий эксплуатации": "视实际工况而定",
    "литий-железо-фосфатный (lfp)": "磷酸铁锂（LFP）",
    "насос с переменной подачей": "变量泵",
    "указать, кг": "请填写，kg",
    "электродинамическое торможение (двигателем)": "电动力制动（电机）",
    "двухточечный втягивающийся": "两点式可收卷",
    "видеорегистратор с системой кругового обзора": "带全景系统的行车记录仪",
    "указать (полная эксплуатационная масса)": "请填写（整机工作质量）",
    "да, датчики контроля давления в шинах": "是，配胎压监测传感器",
    "да, автоматическая (указать производителя)": "是，自动式（请注明制造商）",
    "да, выключатель «массы» доступный с уровня земли": "是，在地面即可操作电源总开关",
    "да, на русском языке, каждая единица груза": "是，每件货物均使用俄文",
    "указать": "请填写",
    "указать заводом": "请厂家填写",
    "наличие": "请确认是否配备",
    "да": "是",
    "нет": "否",
    "китай": "中国",
    "в наличии": "已配备",
    "обязательно": "必须配备",
    "не требуется": "无需配备",
    "предусмотрено": "已配置",
    "указать производителем": "请制造商填写",
    "указать фактическое значение": "请填写实际值",
}
UNITS = {
    "н·м": "N·m",
    "а·ч": "Ah",
    "с": "s",
    "дб(а)": "dB(A)",
    "вт": "W",
    "мм": "mm",
    "см": "cm",
    "м": "m",
    "кг": "kg",
    "т": "t",
    "квт": "kW",
    "квт·ч": "kWh",
    "квтч": "kWh",
    "в": "V",
    "а": "A",
    "км/ч": "km/h",
    "л": "L",
    "м³": "m³",
    "ч": "h",
    "мин": "min",
    "шт": "台",
    "мпа": "MPa",
    "гц": "Hz",
    "об/мин": "rpm",
}
SIGNS = {
    "не менее": "≥",
    "не более": "≤",
    "не выше": "≤",
    "не ниже": "≥",
    "более": ">",
    "менее": "<",
}
RU = re.compile(r"[а-яё]", re.IGNORECASE)
CN = re.compile(r"[\u3400-\u9fff]")


def numbers(text):
    return re.findall(r"\d+(?:[.,]\d+)?|[+−±≈%°≤≥<>=-]", text.replace("−", "-"))


def canonical(text):
    for term, sign in SIGNS.items():
        text = re.sub(r"\b" + term + r"\b", sign, text, flags=re.IGNORECASE)
    return text


def valid(src, dst):
    return bool(dst and not RU.search(dst) and numbers(canonical(src)) == numbers(dst))


def auto(value):
    key = norm(value)
    if key in PHRASES:
        return PHRASES[key]
    if not RU.search(value):
        return ""
    converted = canonical(value)
    for source, dest in (
        ("включая контроллер", "含控制器"),
        ("с кабиной", "含驾驶室"),
        ("или аналог", "或同等产品"),
        ("батарейный пакет", "电池包"),
        ("ток преобразователя", "转换器电流"),
        ("встроенные", "内置式"),
    ):
        converted = re.sub(
            r"(?<!\w)" + source + r"(?!\w)", dest, converted, flags=re.IGNORECASE
        )
    converted = re.sub(
        r"^от\s+([−+\d.,-]+)\s+до\s+([−+\d.,-]+)$",
        r"\1 至 \2",
        converted,
        flags=re.IGNORECASE,
    )
    converted = re.sub(
        r"(?<=\d)\s*("
        + "|".join(map(re.escape, sorted(UNITS, key=len, reverse=True)))
        + r")(?!\w)",
        lambda m: " " + UNITS[norm(m[1])],
        converted,
        flags=re.IGNORECASE,
    )
    if not RU.search(converted):
        return converted
    m = re.fullmatch(r"([<>≤≥≈=±+−\d.,%° /×–:-]+)\s*([а-я³·/]+)?", canonical(key))
    if m and m[2] in UNITS:
        return m[1].strip() + " " + UNITS[m[2]]
    if m and not m[2]:
        return m[1].strip()
    return ""


def translate(row):
    src = row["requirement"]
    name = row.get("zh") or TERMS.get(norm(row["name"]), "")
    value = row.get("requirement_zh") or auto(src)
    return name if CN.search(name) and not RU.search(name) else "", value if valid(
        src, value
    ) else ""


def freeze(db, s):
    terms = {
        (g.kind, norm(g.term_ru)): g.term_zh
        for g in db.scalars(select(Glossary).where(Glossary.status == "confirmed"))
    }
    for r in s["rows"].values():
        if r.get("internal"):
            continue
        name, value = translate(r)
        src = r["requirement"]
        label = terms.get(("param", norm(r["name"])), "")
        if not r.get("zh") and CN.search(label) and valid(r["name"], label):
            name = label
        if name:
            r["zh"] = name
        if not r.get("requirement_zh") and RU.search(src):
            candidate = terms.get(("value", norm(src))) or terms.get(
                ("phrase", norm(src))
            )
            if candidate and CN.search(candidate) and valid(src, candidate):
                value = candidate
        if value:
            r["requirement_zh"] = value


def edit(db, s, body, user):
    from . import technical_case as tc

    tc.check(
        body.items and len({i.key for i in body.items}) == len(body.items),
        "Выберите строки без повторов",
    )
    for item in body.items:
        r = s["rows"].get(item.key)
        tc.check(r and not r.get("internal"), "Нет внешней строки")
        name, value = item.name.strip(), item.value.strip()
        tc.check(name or value, "Укажите перевод")
        if name:
            tc.check(
                CN.search(name) and valid(r["name"], name),
                "Проверьте китайское название и числа",
            )
            r["zh"] = name
        if value:
            tc.check(
                r["requirement"]
                and CN.search(value)
                and valid(r["requirement"], value),
                "Проверьте перевод: сохраните числа, знаки сравнения, допуски и проценты",
            )
            r["requirement_zh"] = value
        r["translated_by"] = user.display_name
        r.pop("translation",None)
        r.pop("returned_translation",None)
        for field in ("answer", "previous", "decision", "tracking"):
            r.pop(field, None)
        for bid in s.get("rivals", {}).values():
            fields = bid["values"].get(item.key, {})
            bid["values"][item.key] = {k: v for k, v in fields.items() if k == "hint"}
        if item.remember:
            tc.check(
                body.terms and name and len(r["name"]) <= 512,
                "Подтвердите добавление термина",
            )
            known = db.scalar(
                select(Glossary).where(
                    Glossary.kind == "param", Glossary.term_ru == r["name"]
                )
            )
            tc.check(
                not known or (known.term_zh == name and known.status == "confirmed"),
                "Термин уже существует. Проверьте глоссарий.",
                409,
            )
            if not known:
                db.add(
                    Glossary(
                        term_ru=r["name"],
                        term_zh=name,
                        kind="param",
                        status="confirmed",
                        changed_by=user.id,
                    )
                )
    s["edition"] += 1
