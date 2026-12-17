"""Пилот Б: версионный состав опросника. Не применяет шаблон к сделке."""
from io import BytesIO
from hashlib import sha256
from json import dumps, loads
from pathlib import Path
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

VERSION = "pilot-1"
PROFILES = {"lhd-bev": ("ПДМ на АКБ", "lhd"), "truck-bev": ("Шахтный самосвал на АКБ", "truck")}
PROFILES.update({"lhd-diesel": ("Дизельная ПДМ", "lhd"), "truck-diesel": ("Дизельный шахтный самосвал", "truck")})
DIESEL = [
    ("diesel.model", "Изготовитель и модель дизеля", "柴油机制造商和型号", ""),
    ("diesel.power", "Номинальная мощность", "额定功率", "кВт"),
    ("diesel.rpm", "Частота вращения при номинальной мощности", "额定功率转速", "об/мин"),
    ("diesel.torque", "Максимальный крутящий момент и частота вращения", "最大扭矩和转速", "Н·м"),
    ("diesel.tank", "Ёмкость топливного бака", "燃油箱容积", "л"),
    ("diesel.fuel", "Расход топлива с указанием рабочего цикла", "注明工况的燃油消耗量", "л/ч"),
    ("diesel.cool", "Система охлаждения", "冷却系统", ""),
    ("exhaust.class", "Экологический класс и подтверждающий документ", "排放标准和证明文件", ""),
    ("exhaust.filter", "Система очистки выхлопа и фильтрации частиц", "尾气净化和颗粒过滤系统", ""),
    ("exhaust.air", "Требуемый расход вентиляционного воздуха", "所需通风量", "м³/мин"),
    ("trans.model", "Тип и модель трансмиссии", "传动系统类型和型号", ""),
    ("trans.gears", "Количество передач вперёд и назад", "前进及后退挡位数", ""),
]
# Самостоятельный пилотный словарь. Никаких ответов заводов и данных клиентов.
DICTIONARY = loads(Path(__file__).with_name("tech_profile_v1.json").read_text(encoding="utf-8"))
SECTIONS = {"common": "Общие характеристики", "axles": "Мосты", "traction": "Тяговые электродвигатели",
            "battery": "Тяговая АКБ", "aux": "Вспомогательные электродвигатели", "charger": "Зарядная станция",
            "efficiency": "КПД электрических компонентов", "lhd": "Ковш и погрузочное оборудование", "truck": "Кузов и разгрузка"}
FAMILY = {
    "lhd": [("raised", "Высота с поднятым ковшом", "铲斗举升状态下的高度", "мм"), ("volume", "Вместимость ковша", "铲斗容积", "м³"),
            ("lift_lower", "Время подъёма / опускания ковша", "铲斗举升 / 下降时间", "с"), ("breakout", "Вырывное усилие", "掘起力", "кН")],
    "truck": [("raised", "Высота с поднятым кузовом", "车厢举升状态下的高度", "мм"), ("volume", "Вместимость кузова", "车厢容积", "м³"),
              ("lift_lower", "Время подъёма / опускания кузова", "车厢举升 / 下降时间", "с"), ("method", "Способ разгрузки кузова", "车厢卸载方式", "")]}


SECTIONS.update(diesel="Двигатель", exhaust="Выхлоп и вентиляция", trans="Трансмиссия")
CONFIG = loads(Path(__file__).with_name("tech_modules.json").read_text(encoding="utf-8"))
for code, (label, family_code, *_) in CONFIG["profiles"].items():
    PROFILES[code] = (label, family_code)
for code, (label, *items) in CONFIG["modules"].items():
    SECTIONS[code] = label
    FAMILY[code] = items

# Только для новых сборок. Открытые опросники проверяются по сохранённому снимку.
FAMILY["common"] = [*FAMILY.get("common", []),
    ("inner_turn", "Внутренний радиус поворота", "内转弯半径", "мм"),
    ("transport", "Габариты и масса крупнейшего транспортного места", "最大运输件的尺寸和质量", ""),
    ("docs", "Эксплуатационные документы и язык поставки", "操作维护文件及其语言", ""),
    ("maintenance", "Регламент и интервалы обслуживания", "维护保养要求及周期", "")]
FAMILY["lhd"].append(("suspension", "Тип подвески ковша", "铲斗悬挂型式", ""))
FAMILY["truck"].append(("density", "Расчётная насыпная плотность материала", "设计物料堆积密度", "т/м³"))
FAMILY["drill"].append(("flush", "Способ промывки или продувки шпура", "炮孔冲洗或吹扫方式", ""))
FAMILY["cable"].append(("section", "Тип и сечение питающего кабеля", "供电电缆类型及截面积", ""))


def supplier_only(text: str) -> bool:
    label = " ".join(text.casefold().split())
    return any(term in label for term in ("статус поставщика", "инн поставщика", "реквизиты поставщика", "supplier status", "供应商身份"))


def preview(profile: str, rows: list[dict]) -> dict:
    title, family = PROFILES[profile]
    fields, excluded = [], []
    library = list(DICTIONARY)
    library += [("common.model", "Модель машины", "设备型号", ""), ("battery.swap", "Способ замены АКБ", "电池更换方式", ""),
                ("charger.scope", "Входит ли станция в поставку машины", "充电站是否包含在供货范围内", "")]
    diesel = profile.endswith("-diesel")
    power = ("diesel", "exhaust", "trans") if diesel else ("traction", "battery", "aux", "efficiency", "charger")
    if diesel:
        library += DIESEL
    modules = CONFIG["profiles"].get(profile, [title, family, "axles", *power])[1:]
    for module in ("common", *modules):
        library.extend((f"{module}.{k}", ru, zh, u) for k, ru, zh, u in FAMILY.get(module, []))
        for key, ru, zh, unit in library:
            if key.partition(".")[0] == module:
                if family in {"station", "device", "pack"} or family == "special":
                    if module == "common" and key not in {"common.model", "common.ambient", "common.docs", "common.maintenance", "common.transport"}:
                        continue
                    if key == "charger.scope":
                        continue
                if "battery" not in modules and key == "common.curb_mass":
                    ru, zh = "Масса машины без груза", "空载整车质量"
                fields.append(dict(key=key, section=SECTIONS[module], name=ru, zh=zh, unit=unit,
                                   requirement="", required=False))
    for r in rows:
        req = r.get("customer_requirement_ru") or ""
        if not req.strip() and not r.get("required"):
            continue
        # Не приписываем требование библиотечному полю по имени или номеру.
        item = dict(key=f"position.{r['id']}", section="Требования позиции", name=r.get("name_ru") or "Без названия",
                    zh=r.get("name_zh") or "", unit=r.get("unit") or "", requirement=req, required=bool(r.get("required")))
        identity = (str(r.get("section") or "") + " " + item["name"]).casefold()
        if supplier_only(" ".join([identity, req, item["zh"], r.get("customer_requirement_zh") or ""])):
            item.update(origin=r.get("section") or "", reason="Внутренние сведения о поставщике", blocking=False)
            excluded.append(item)
            continue
        own, alien = ("ковш", "кузов") if family == "lhd" else ("кузов", "ковш")
        words = ("тяговая акб", "тяговой акб", "зарядная станция", "тяговая батарея", "动力电池", "充电站", "акб тяговая") if diesel else ("дизель", "двс", "выхлоп", "diesel", "柴油", "尾气")
        conflict = (diesel or profile.endswith("-bev")) and any(word in identity for word in words)
        conflict |= family in {"lhd", "truck"} and alien in identity and own not in identity
        if r.get("local_ru") or conflict:
            item["origin"] = str(r.get("section") or "")  # раздел в таблице позиции: где искать строку
        if r.get("local_ru"):
            item.update(reason="Реализуется в РФ", blocking=False)
            excluded.append(item)
        elif conflict:
            # Пустая строка шаблона не является требованием клиента: её просто не спрашиваем.
            blocking = bool(req.strip()) and item["required"]
            item.update(blocking=blocking, reason="Обязательное требование клиента не подходит к профилю: решите, как с ним поступить"
                        if blocking else "Требование клиента не подходит к профилю, в запрос не входит" if req.strip()
                        else "Не относится к профилю, в запрос не входит")
            excluded.append(item)
        else:
            fields.append(item)
    return dict(profile=profile, title=title, version=VERSION, fields=fields, excluded=excluded,
                blocking=[(f"{f['origin']} → " if f["origin"] else "") + f"{f['name']}: «{f['requirement']}»"
                          for f in excluded if f["blocking"]])


def token(data: dict, position_id: str) -> str:
    return sha256(dumps([position_id, data], ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def bilingual(f):
    return f["requirement"] + ("\n" + f["requirement_zh"] if f.get("requirement_zh") else "")


def workbook(data: dict, position_id: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Опросник"
    ws.append([data["title"], data["profile"], data["version"], "Пилот / 试用版", token(data, position_id)])
    ws.append(["Ключ / 编码", "Раздел / 分组", "Параметр", "参数", "Ед. / 单位", "Требование заказчика / 客户要求",
               "Обяз. / 必填", "Ответ завода / 供应商答复", "Источник / 依据", "Подтверждаю / 确认"])
    for f in data["fields"]:
        ws.append([f["key"], f["section"], f["name"], f["zh"], f["unit"], bilingual(f), "Да / 是" if f["required"] else "", "", ""])
        for cell in ws[ws.max_row]:
            cell.data_type = "s"  # исходный текст, в том числе начинающийся с «=», не формула
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    confirmation = DataValidation(type="list", formula1='"Да / 是,Нет / 否"', allow_blank=True)
    ws.add_data_validation(confirmation)
    confirmation.add(f"J3:J{ws.max_row}")
    for row in ws.iter_rows(min_row=3, min_col=8, max_col=10):
        for cell in row:
            cell.fill = PatternFill("solid", fgColor="EDF4FB")
    for col, width in enumerate((48, 34, 52, 36, 12, 60, 14, 42, 30, 24), 1):
        ws.column_dimensions[get_column_letter(col)].width = width
    for c in ws[2]:
        c.fill = PatternFill("solid", fgColor="24374A")
        c.font = Font(bold=True, color="FFFFFF")
    ws.freeze_panes = "C3"
    ws.auto_filter.ref = f"A2:J{ws.max_row}"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _text(value) -> str:
    """Подпись шаблона после пересохранения в Excel, WPS или Numbers: без лишних пробелов, 2500.0 → 2500."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return " ".join(str(value if value is not None else "").split())


def _answer(value) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return "" if value is None else str(value).strip()


def review(content: bytes, data: dict, position_id: str) -> dict:
    """Проверка копии ответа по ключам. Не сохраняет значения и не подтверждает соответствие."""
    with ZipFile(BytesIO(content)) as archive:
        parts = archive.infolist()
        if len(parts) > 160 or sum(p.file_size for p in parts) > 12_000_000:
            raise ValueError("Слишком большой файл")
    wb = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    try:
        expected_token = token(data, position_id)
        # Лист могли переименовать при пересохранении: ищем по метке опросника в E1.
        sheets = [wb["Опросник"]] if "Опросник" in wb.sheetnames else []
        sheets += [s for s in wb.worksheets if s.title != "Опросник"][:10]
        ws = None
        for sheet in sheets:
            head = next(sheet.iter_rows(max_col=9, max_row=1), None)
            if head and len(head) > 4 and _text(head[4].value) == expected_token:
                ws = sheet
                break
        if ws is None:
            raise ValueError("Файл не от этого опросника: другая позиция, профиль или требования менялись после скачивания. "
                             "Скачайте актуальный опросник.")
        rows = ws.iter_rows(min_row=3, max_col=12)
        expected = {f["key"]: f for f in data["fields"]}
        seen, by_key = set(), {}
        for i, row in enumerate(rows):
            if i > len(expected) + 32:
                raise ValueError("В ответе лишние строки")
            if all(c.value is None for c in row):
                continue
            key = _text(row[0].value)
            if key not in expected or key in seen:
                raise ValueError(f"Строка {i + 3}: неизвестный или повторный ключ характеристики")
            seen.add(key)
            f = expected[key]
            if data.get("series") and any(_text(c.value) != _text(f[k]) for c, k in zip(row[10:12], ("hint", "question"))):
                raise ValueError(f"Строка {i + 3}: изменена подсказка или вопрос")
            labels = [f["section"], f["name"], f["zh"], f["unit"], bilingual(f), "Да / 是" if f["required"] else ""]
            if any(_text(c.value) != _text(v) for c, v in zip(row[1:7], labels)):
                raise ValueError(f"Строка {i + 3} «{f['name']}»: изменены поля шаблона или исходное требование")
            if any(c.data_type in ("f", "e") for c in row[7:10]):
                raise ValueError(f"Строка {i + 3} «{f['name']}»: вместо формулы или ошибки укажите значение текстом или числом")
            by_key[key] = [_answer(c.value) for c in row[7:10]]
            if by_key[key][2] not in ("", "Да / 是", "Нет / 否"):
                raise ValueError(f"Строка {i + 3}: выберите подтверждение из списка")
        if seen != set(expected):
            lost = [expected[k]["name"] for k in expected if k not in seen]
            raise ValueError("В ответе отсутствуют строки опросника: " + "; ".join(lost[:5]) + ("…" if len(lost) > 5 else ""))
        from .tech_rfq_groups import read
        supplier_groups=read(wb,data,expected_token,by_key)
        result = [dict(key=f["key"], section=f["section"], name=f["name"], unit=f["unit"], requirement=f["requirement"],
                       required=f["required"], value=by_key[f["key"]][0], evidence=by_key[f["key"]][1]) for f in data["fields"]]
        for r in result:
            r["confirmation"] = by_key[r["key"]][2]
            if r["key"] in supplier_groups:
                r["supplier_group"]=supplier_groups[r["key"]]
            f=expected[r["key"]]
            if not r["value"] and f.get("confirm_hint") and r["evidence"] and r["confirmation"]=="Да / 是":
                r["value"]=f["hint"]
            r["confirmed"] = bool(r["value"] and r["evidence"] and r["confirmation"] == "Да / 是")
        return dict(rows=result, answered=sum(bool(r["value"]) for r in result), confirmed=sum(r["confirmed"] for r in result),
                    missing_required=[r["name"] for r in result if r["required"] and not r["value"]])
    finally:
        wb.close()
