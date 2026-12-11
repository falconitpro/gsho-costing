"""Пилот Б: версионный состав опросника. Не применяет шаблон к сделке."""
from io import BytesIO
from hashlib import sha256
from json import dumps, loads
from pathlib import Path
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

VERSION = "pilot-1"
PROFILES = {"lhd-bev": ("ПДМ на АКБ", "lhd"), "truck-bev": ("Шахтный самосвал на АКБ", "truck")}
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


def preview(profile: str, rows: list[dict]) -> dict:
    title, family = PROFILES[profile]
    fields, excluded = [], []
    library = list(DICTIONARY)
    library += [(f"{family}.{k}", ru, zh, u) for k, ru, zh, u in FAMILY[family]]
    library += [("common.model", "Модель машины", "设备型号", ""), ("battery.swap", "Способ замены АКБ", "电池更换方式", ""),
                ("charger.scope", "Входит ли станция в поставку машины", "充电站是否包含在供货范围内", "")]
    for module in ("common", family, "axles", "traction", "battery", "aux", "efficiency", "charger"):
        for key, ru, zh, unit in library:
            if key.partition(".")[0] == module:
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
        own, alien = ("ковш", "кузов") if family == "lhd" else ("кузов", "ковш")
        conflict = any(word in identity for word in ("дизель", "двс", "выхлоп", "diesel", "柴油", "尾气"))
        conflict |= alien in identity and own not in identity  # «кузов / ковш» относится к обеим машинам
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


def workbook(data: dict, position_id: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Опросник"
    ws.append([data["title"], data["profile"], data["version"], "Пилот / 试用版", token(data, position_id)])
    ws.append(["Ключ / 编码", "Раздел / 分组", "Параметр", "参数", "Ед. / 单位", "Требование заказчика / 客户要求",
               "Обяз. / 必填", "Ответ завода / 供应商答复", "Источник / 依据"])
    for f in data["fields"]:
        ws.append([f["key"], f["section"], f["name"], f["zh"], f["unit"], f["requirement"], "Да / 是" if f["required"] else "", "", ""])
        for cell in ws[ws.max_row]:
            cell.data_type = "s"  # исходный текст, в том числе начинающийся с «=», не формула
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for col, width in enumerate((48, 34, 52, 36, 12, 60, 14, 42, 30), 1):
        ws.column_dimensions[get_column_letter(col)].width = width
    for c in ws[2]:
        c.fill = PatternFill("solid", fgColor="24374A")
        c.font = Font(bold=True, color="FFFFFF")
    ws.freeze_panes = "C3"
    ws.auto_filter.ref = f"A2:I{ws.max_row}"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def review(content: bytes, data: dict, position_id: str) -> dict:
    """Проверка копии ответа по ключам. Не сохраняет значения и не подтверждает соответствие."""
    with ZipFile(BytesIO(content)) as archive:
        parts = archive.infolist()
        if len(parts) > 160 or sum(p.file_size for p in parts) > 12_000_000:
            raise ValueError("Слишком большой файл")
    wb = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    try:
        ws = wb["Опросник"]
        rows = ws.iter_rows(max_col=9)
        first = next(rows)
        if first[4].value != token(data, position_id):
            raise ValueError("Другая позиция, профиль или версия требований. Скачайте актуальный опросник.")
        expected = {f["key"]: f for f in data["fields"]}
        seen, result = set(), []
        next(rows)
        for i, row in enumerate(rows):
            if i > len(expected) + 32:
                raise ValueError("В ответе лишние строки")
            if all(c.value is None for c in row):
                continue
            key = row[0].value
            if key not in expected or key in seen:
                raise ValueError("Неизвестный или повторный ключ характеристики")
            seen.add(key)
            f = expected[key]
            labels = [f["section"], f["name"], f["zh"], f["unit"], f["requirement"], "Да / 是" if f["required"] else ""]
            if any((c.value or "") != v for c, v in zip(row[1:7], labels)):
                raise ValueError("Изменены поля шаблона или исходное требование")
            if any(c.data_type in ("f", "e") for c in row[7:]):
                raise ValueError("Вместо формулы или ошибки укажите исходное значение текстом или числом")
            val, evidence = ["" if c.value is None else str(c.value).strip() for c in row[7:]]
            result.append(dict(key=key, name=f["name"], value=val, evidence=evidence, required=f["required"]))
        if seen != set(expected):
            raise ValueError("В ответе отсутствуют строки опросника")
        return dict(rows=result, answered=sum(bool(r["value"]) for r in result),
                    missing_required=[r["name"] for r in result if r["required"] and not r["value"]])
    finally:
        wb.close()
