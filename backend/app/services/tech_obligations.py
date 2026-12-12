"""Внутренний контроль обязательств. Не меняет маршрут, ответ и допуск к выпуску."""
from datetime import date, datetime, timezone, timedelta

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import technical_case as tc


TEAMS = ["Продажи", "Технический отдел", "Логистика", "Сервис", "Закупки", "Юридический отдел"]
STATES = {"open": "К исполнению", "work": "В работе", "wait": "Ждём уточнения", "done": "Исполнено"}
# Основная категория и предлагаемое подразделение. Совпадение двух тем требует сверки.
RULES = {
    "identity": ("Изготовитель и происхождение", 0, ("завод-изготовитель", "страна производства", "страна происхождения",
        "торговая марка", "производственная площадка", "адрес завода", "изготовитель машины", "бренд машины")),
    "supplier": ("Обязательства поставщика", 0, ("статус поставщика", "реквизиты поставщика", "инн поставщика",
        "supplier status", "供应商身份", "обучени", "шефмонтаж", "пусконалад", "ввод в эксплуатац", "инструктаж")),
    "commercial": ("Коммерческие условия", 0, ("срок постав", "условия постав", "условие постав", "условия оплат",
        "отсрочка платеж", "порядок расчет", "цена", "стоимость", "предоплат", "срок предоставления кп", "ндс")),
    "warranty": ("Гарантия и сервис", 3, ("гарант", "сервисн", "реагирования", "техническое обслужив", "ремонтопригод")),
    "transport": ("Транспортирование", 2, ("клети", "клеть", "шахтному стволу", "транспортирован", "габариты груза",
        "упаковк", "отгрузк", "доставк", "перевозк", "разборка для спуска")),
    "conditions": ("Условия эксплуатации", 1, ("выработ", "тоннел", "туннел", "влажност", "запылен", "температурный режим",
        "температур окружающ", "температура окружающ", "условия эксплуатац", "высота над уровнем моря", "климатическ")),
    "documents": ("Документация и разрешения", 5, ("сертификат", "деклараци", "разрешен", "руководство по",
        "документац", "инструкци", "паспорт машины", "каталог", "тр тс", "тр еаэс")),
    "spares": ("ЗИП и расходные материалы", 4, ("зип", "запасн", "расходн", "запчаст", "ремкомплект", "запасных частей")),
    "safety": ("Системы безопасности", 1, ("пожаротуш", "пожарной безопас", "аварийн", "блокиров", "сигнализ",
        "сигнал заднего", "защита оператора", "безопасност", "метан", "rops", "fops", "тормоз",
        "выключатель массы", "указатели поворота", "стоп-сигнал", "искрогасител", "ограничитель подъема",
        "гидрозам", "зеркала заднего вида", "система позиционирования", "проблесковый маяч",
        "выключатель \"массы\"", "контроля изоляции")),
    "equipment": ("Комплектация", 4, ("комплектац", "комплектност", "огнетушител", "инструмент", "дополнительное оборуд",
        "камер", "видеонаблюден", "кондиционер", "освещен", "фонар", "фары", "аптечк", "противооткат",
        "отопител", "розетк", "домкрат", "пульт дистанционного", "панель приборов", "кресла оператора",
        "диагностическое оборудование", "оборудование для контроля веса")),
    "technical": ("Характеристики машины", 1, ("длина", "ширина", "высота", "габарит", "масса", "грузоподъем",
        "мощност", "ковш", "кузов", "радиус", "клиренс", "нагрузк", "скорост", "двигател", "дизел", "акб",
        "батаре", "заряд", "тягов", "напряжен", "момент", "привод", "расход топлив", "шины", "типоразмер", "мост",
        "гидравл", "трансмис", "колес", "кабин", "шасси", "рама", "передач", "угол", "уклон", "давлен",
        "тип шин", "производитель шин", "смазк", "нейтрализац", "объем", "гидронасос", "сочленен",
        "уровень шума", "переключени", "гидротрансформатор", "электропровод", "количество мест", "генератор",
        "год выпуска", "экологический класс", "колея", "электрооборудован", "наддув", "вибрац", "гидромасл",
        "наработка на отказ", "цилиндр", "шумоизоляц", "инвертор", "защита штока", "аккумуляторн", "гидробак",
        "ячейк", "ячеек", "полезная энергия", "емкость блока", "окно soc", "ток разряда", "c-rate",
        "lfp", "bms", "частота вращения", "рекуперац", "мотор", "терморегулирован", "класс изоляции",
        "степень защиты", "температурный диапазон", "телеметри", "интерфейс оператора", "удаленный мониторинг",
        "сила подъема", "усилие отрыва", "дорожный просвет", "лакокрасочное покрытие", "назначенный ресурс")),
    "other": ("Требуется разбор", 0, ()),
}
CATEGORIES = {k: v[0] for k, v in RULES.items()}


def classify(name, value, key="", section=""):
    label = tc.norm(name)
    full = label + " " + tc.norm(value)
    if tc.profiles.supplier_only(full):
        return "supplier", "Сведения поставщика", False
    if key.startswith("id."):
        return "identity", "Реквизит изготовителя", False
    context = tc.norm(section or "")
    for code in ("transport", "conditions", "warranty", "commercial"):
        reason = next((word for word in RULES[code][2] if word in context), "")
        if reason and (label in ("ширина", "высота", "длина", "масса", "вес", "параметр", "габариты", "срок")
                       or label.startswith("условие строки") or not any(c.isalpha() for c in label)):
            return code, "Раздел: " + reason, False
    for text in (label, full):
        hits = {code: next((w for w in words if w in text), "") for code, (_, _, words) in RULES.items()}
        found = [code for code, match in hits.items() if match]
        if found:
            code = found[0]
            return code, hits[code], len(set(found) - {"technical"}) > 1
    if key and not key.startswith(("position.", "custom.", "id.")):
        return "technical", "Поле профиля", False
    return "other", "", True


def describe(row):
    code, reason, ambiguous = classify(row["name"], row["requirement"], row["key"], row.get("section"))
    saved = row.get("tracking") or {}
    category = saved.get("category", code)
    due = saved.get("due", "")
    stage = saved.get("stage", "open")
    today = datetime.now(timezone(timedelta(hours=3))).date().isoformat()
    return dict(category=category, team=saved.get("team") or TEAMS[RULES[category][1]], assignedTeam=bool(saved.get("team")),
                assignee_id=saved.get("assignee_id", ""), assignee=saved.get("assignee", ""), due=due, stage=stage, note=saved.get("note", ""),
                by=saved.get("by", ""), at=saved.get("at", ""), reason=reason, suggested=code,
                review=category == "other" or (ambiguous and not saved.get("category")),
                late=bool(due and due < today and stage != "done"))


def update(row, patch, author):
    tc.check(row and row.get("requirement"), "Не найдено требование")
    saved = dict(row.get("tracking") or {})
    values = {k: v.strip() for k, v in patch.items() if v is not None}
    tc.check(values and set(values) <= {"category", "team", "stage", "assignee", "assignee_id", "due", "note"}, "Нет изменений")
    for key, allowed in (("category", CATEGORIES), ("team", TEAMS), ("stage", STATES)):
        if key in values:
            tc.check(values[key] in allowed, "Проверьте категорию, отдел и статус")
    if values.get("due"):
        try:
            values["due"] = date.fromisoformat(values["due"]).isoformat()
        except ValueError:
            tc.check(False, "Некорректная дата")
    if "assignee" in values and "assignee_id" not in values:
        tc.check(not saved.get("assignee_id"), "Измените назначение через список сотрудников")
    saved.update(values)
    tc.check(not saved.get("assignee_id") or saved.get("due"), "Укажите срок исполнения задачи")
    saved.update(by=author, at=datetime.now(timezone.utc).isoformat())
    row["tracking"] = saved


def workbook(cases, number):
    book = Workbook()
    ws = book.active
    ws.title = "Обязательства"
    ws.merge_cells("A1:S1")
    tc.put(ws["A1"], "БЕРГ-ХАУС   /   " + number + "   /   ВНУТРЕННИЙ РЕЕСТР ОБЯЗАТЕЛЬСТВ   ·   НЕ ДЛЯ ОТПРАВКИ")
    ws.append(["Позиция", "Версия", "Категория", "Проверить", "Требование", "Значение", "Отдел", "Исполнитель",
               "Срок (МСК)", "Исполнение", "Маршрут", "Сверка", "КП", "Договор", "Источник", "Цитата", "Комментарий", "Изменил", "Ед. карты"])
    for idx, (pos, rev) in enumerate(cases, 1):
        approved = tc.options(pos)
        for row in rev.snapshot["rows"].values():
            if not row["requirement"]:
                continue
            info = describe(row)
            r = tc.view(row, approved)
            src = row.get("source") or {}
            cells = [f"{idx} · {pos.model}", str(rev.revision), CATEGORIES[info["category"]], "Да" if info["review"] else "",
                     row["name"], row["requirement"], info["team"] + ("" if info["assignedTeam"] else " (предложено)"),
                     info["assignee"], info["due"],
                     STATES[info["stage"]] + (" · просрочено" if info["late"] else ""),
                     "Внутри БХ" if r.get("internal") else "Блокировка" if r.get("blocked") else "Завод",
                     r["label"], "Да" if r["offer"] else "Нет", "Да" if r["contract"] else "Нет",
                     " · ".join(str(src[k]) for k in ("file", "sheet", "page", "position") if src.get(k)),
                     src.get("quote") or row.get("original") or "", info["note"], info["by"], row["unit"]]
            line = ws.max_row + 1
            for col, v in enumerate(cells, 1):
                cell = ws.cell(line, col)
                tc.put(cell, str(v))
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                if line % 2:
                    cell.fill = PatternFill("solid", fgColor="EEF4FA")
                if col == 12 and r["state"] == "diff":
                    cell.font = Font(color="AE2433", bold=True)
    for line in (1, 2):
        ws.row_dimensions[line].height = 26
        for cell in ws[line]:
            cell.fill = PatternFill("solid", fgColor="17334F")
            cell.font = Font(color="FFFFFF", bold=True)
    for col, width in enumerate([24, 10, 28, 14, 36, 44, 24, 24, 16, 24, 18, 20, 10, 12, 32, 48, 38, 24, 14], 1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = "C3"
    ws.auto_filter.ref = f"A2:S{ws.max_row}"
    return tc.save(book)
