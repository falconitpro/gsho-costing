"""Локальные составные подсказки и проверка технического перевода."""

import re
from types import SimpleNamespace

from . import tech_language as lang
from . import technical_case as tc

PARTS = {
    "машина должна быть оборудована": "设备应配备",
    "машина должна иметь": "设备应具有",
    "необходимо предусмотреть": "须设置",
    "должна быть предусмотрена": "应配备",
    "предусмотреть": "应设置",
    "наличие": "应配备",
    "обязательное наличие": "必须配备",
    "системой пожаротушения": "灭火系统",
    "система пожаротушения": "灭火系统",
    "система автоматического пожаротушения": "自动灭火系统",
    "системой автоматического пожаротушения": "自动灭火系统",
    "дистанционным радиоуправлением": "无线遥控装置",
    "дистанционное радиоуправление": "无线遥控",
    "радиоуправление": "无线遥控",
    "радиоуправлением": "无线遥控装置",
    "зарядная станция": "充电站",
    "зарядной станцией": "充电站",
    "входит в комплект поставки": "包含在供货范围内",
    "в комплекте поставки": "随设备提供",
    "в комплект поставки входит": "供货范围包括",
    "с возможностью": "可",
    "включая": "包括",
    "с указанием": "注明",
    "производителя": "制造商",
    "модели": "型号",
    "тип и модель": "类型及型号",
    "указать тип": "请注明类型",
    "на русском языке": "俄文版",
    "руководство по эксплуатации": "使用说明书",
    "каталог запасных частей": "备件目录",
    "техническая документация": "技术文件",
    "температура окружающей среды": "环境温度",
    "диапазон рабочих температур": "工作温度范围",
    "при температуре": "温度为",
    "время зарядки": "充电时间",
    "время заряда": "充电时间",
    "тяговая батарея": "动力电池",
    "емкость батареи": "电池容量",
    "полная масса": "总质量",
    "номинальная мощность": "额定功率",
    "мощность": "功率",
    "напряжение": "电压",
    "высота": "高度",
    "грузоподъемность": "额定载荷",
    "скорость движения": "行驶速度",
    "без груза": "空载",
    "с грузом": "满载",
    "под нагрузкой": "负载下",
    "при полной нагрузке": "满载时",
    "жидкостным охлаждением": "液冷",
    "с жидкостным охлаждением": "配液冷",
    "защита от": "防护：",
    "перегрузки": "过载",
    "перегрева": "过热",
    "короткого замыкания": "短路",
    "кабина оператора": "驾驶室",
    "с кондиционером": "配空调",
    "отопителем": "暖风装置",
    "принудительное охлаждение": "强制冷却",
    "указать значение": "请注明数值",
    "или эквивалент": "或同等产品",
    "или аналог": "或同等产品",
    "и": "及",
    "или": "或",
    "от": "从",
    "до": "至",
}
WORDS = {**lang.TERMS, **lang.PHRASES, **PARTS}
PATTERN = re.compile(
    r"(?<!\w)(?:"
    + "|".join(map(re.escape, sorted(WORDS, key=len, reverse=True)))
    + r")(?!\w)",
    re.I,
)
UNIT = re.compile(
    r"(?<=\d)\s*("
    + "|".join(map(re.escape, sorted(lang.UNITS, key=len, reverse=True)))
    + r")(?!\w)",
    re.I,
)


def units(text):
    text = UNIT.sub(lambda m: " " + lang.UNITS[lang.norm(m[1])], text)
    return re.findall(
        r"(?<=\d)\s*(kWh|kW|mm|cm|kg|km/h|MPa|Ah|Hz|V|A|W|t|m³|m|s|h|min|rpm|N·m|L|°C|台|dB\(A\))(?![a-zA-Z])",
        text.replace("°С", "°C"),
    )


def safe(src, dst):
    return (
        lang.valid(src, dst)
        and units(src) == units(dst)
        and not tc.profiles.supplier_only(dst)
    )


def propose(src):
    if not src or not lang.RU.search(src) or len(src) > 4000:
        return ""
    text = lang.canonical(src).replace("°С", "°C")
    text = UNIT.sub(lambda m: " " + lang.UNITS[lang.norm(m[1])], text)
    text = PATTERN.sub(lambda m: WORDS.get(lang.norm(m[0]), m[0]), text)
    return text if lang.CN.search(text) and safe(src, text) else ""


def submit(s, items, user):
    tc.check(
        items and len({i.key for i in items}) == len(items), "Повтор строки перевода"
    )
    for i in items:
        r = s["rows"].get(i.key)
        tc.check(
            r and not r.get("internal") and not r.get("blocked"),
            "Проверьте назначение строки",
        )
        name, value = i.name.strip(), i.value.strip()
        tc.check(name or value, "Пустой перевод")
        for src, dst in ((r["name"], name), (r["requirement"], value)):
            tc.check(
                not dst or (src and lang.CN.search(dst) and safe(src, dst)),
                "Сверьте числа, знаки сравнения и единицы: "
                + r["name"]
                + ". Сохраняйте международное обозначение единицы.",
            )
        tc.check(not r.get("translation"), "Перевод уже на проверке", 409)
        r.pop("returned_translation", None)
        r["translation"] = {
            "name": name,
            "value": value,
            "author": user.display_name,
            "key": i.key,
        }


def resolve(db, s, body, user):
    tc.check(body.keys and len(set(body.keys)) == len(body.keys), "Выберите переводы")
    items = []
    for k in body.keys:
        row = s["rows"].get(k, {})
        candidate = row.get("translation")
        tc.check(candidate, "Перевод изменился", 409)
        items.append(SimpleNamespace(**candidate, remember=False))
        row.pop("translation")
    if body.kind == "approve":
        tc.check(body.terms, "Подтвердите сверку технического смысла")
        lang.edit(db, s, SimpleNamespace(items=items), user)
    else:
        tc.check(body.kind == "return", "Неизвестное решение")
        for i in items:
            s["rows"][i.key]["returned_translation"] = {
                "name": i.name,
                "value": i.value,
                "note": body.note,
            }
