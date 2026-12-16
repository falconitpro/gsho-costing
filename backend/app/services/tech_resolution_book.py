"""The only additions to the supplier workbook are safe, static prompts and row numbers."""

from io import BytesIO
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from . import technical_case as tc
from .tech_resolution import REQUEST


def page(book, title, headers, widths, records):
    sheet = book.create_sheet(title)
    for i, line in enumerate([headers, *records], 1):
        for j, value in enumerate(line, 1):
            cell = sheet.cell(i, j)
            tc.put(cell, str(value) if value is not None else "")
            cell.font = Font(
                name="Arial",
                size=10,
                bold=i == 1,
                color="FFFFFF" if i == 1 else "173654",
            )
            cell.fill = PatternFill(
                "solid",
                fgColor="173654" if i == 1 else "EDF4F9" if i % 2 == 0 else "FFFFFF",
            )
        sheet.row_dimensions[i].height = (
            36
            if i == 1
            else min(
                390,
                32
                + 16
                * max(
                    (
                        len(str(v)) // max(1, w - 5) + str(v).count("\n")
                        for v, w in zip(line, widths, strict=True)
                    ),
                    default=1,
                ),
            )
        )
    for j, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(j)].width = width
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.sheet_view.showGridLines = False


def factory(snapshot, pid, result):
    book = load_workbook(BytesIO(tc.rfq(snapshot, pid, True)))
    form = book["Опросник"]
    coords = {form.cell(i, 1).value: i for i in range(3, form.max_row + 1)}
    records = []
    covered = set()
    prompts = {
        "Риск": "Проверьте предел и условия измерения. / 请核对限值和测量条件。",
        "Вариант": "Разделите базу и опции, укажите цену и срок. / 请区分标配与选配并注明价格和交期。",
        "Режим": "Укажите режим, нагрузку и длительность. / 请注明工况、负载及持续时间。",
        "Состав": "Подтвердите каждый пункт отдельно. / 请逐项确认。",
        "Сверка": "Приведите ссылку на паспорт. / 请提供技术资料依据。",
        "Нет ответа": "Укажите значение и единицу. / 请提供数值及单位。",
    }
    extra = {
        r["key"]: prompts[r["category"]]
        for r in result.get("reviewDesk", {}).get("items", [])
        if r["category"] in prompts and not r["approved"]
    }
    for packet in result["packets"]:
        keys = list(
            dict.fromkeys(k for k in packet["keys"] if k in coords and k not in covered)
        )
        if not keys:
            continue
        covered.update(keys)
        for start in range(0, len(keys), 8):
            chunk = keys[start : start + 8]
            records.append(
                [
                    packet["title"],
                    ", ".join(str(coords[k]) for k in chunk),
                    "\n".join(
                        [
                            packet["question"],
                            *packet["specifics"],
                            *packet.get("suggestions", []),
                            *(f"{coords[k]}: {extra[k]}" for k in chunk if k in extra),
                        ]
                    ),
                ]
            )
    remaining = {}
    for key, n in coords.items():
        if key not in covered:
            if key in extra:
                records.append(["Сверка / 核对", str(n), extra[key]])
                continue
            kind = "confirm" if form.cell(n, 11).value else "fill"
            remaining.setdefault(kind, []).append(str(n))
    for kind, indices in remaining.items():
        records.append(["Сверка / 核对", ", ".join(indices), " / ".join(REQUEST[kind])])
    page(
        book,
        "Уточнения 补充",
        [
            "Раздел / 分组",
            "Строки при выгрузке, не сортировать / 导出时行号，请勿排序",
            "Ответьте по каждой строке на листе «Опросник» / 请在问卷中逐行作答",
        ],
        [34, 48, 85],
        records,
    )
    return tc.save(book)


def internal(result, revision):
    book = Workbook()
    book.remove(book.active)
    items = sorted(
        result["items"], key=lambda x: (x["section"], x["name"], x["number"])
    )
    duplicates = duplicate_numbers(result)
    for title, subset in [
        (
            "Проект КП",
            [x for x in items if x["draft"] and x["number"] not in duplicates],
        ),
        ("Все основания", items),
        (
            "Для договора",
            [x for x in items if x["contract"] and x["offer"] and x["confirmed"]],
        ),
        ("Изменения", [x for x in items if x["previous"]]),
    ]:
        page(
            book,
            title,
            [
                f"Внутренний проект v{revision} · не выпуск",
                "Раздел",
                "Параметр",
                "Ед.",
                "ТЗ",
                "Предыдущий ответ",
                "Факт завода",
                "Подтверждение",
                "Предлагаем в КП" if title != "Для договора" else "По решению",
                "Контроль",
                "Источник",
            ],
            [24, 26, 40, 11, 36, 28, 34, 22, 34, 32, 46],
            [
                [
                    x["number"],
                    x["section"],
                    x["name"],
                    x["unit"],
                    x["requirement"],
                    x["previous"],
                    x["value"],
                    x["confidence"],
                    x["draft"],
                    x["label"] + " · " + (x["warning"] or "Сверить перед выпуском"),
                    x["source"],
                ]
                for x in subset
            ],
        )
    review = result.get("reviewDesk", {}).get("items", [])
    if review:
        index = {x["key"]: x for x in items}
        page(
            book,
            "Проверить перед КП",
            [
                "Строка",
                "Причина",
                "Кому",
                "Основание",
                "Вопросы ИИ",
                "Условия по отдельности",
                "Источник ТЗ",
                "Источник ответа",
                "Черновик · не допуск",
                "Дозапрос · на проверку",
            ],
            [12, 18, 22, 66, 38, 48, 34, 34, 38, 68],
            [
                [
                    index[r["key"]]["number"],
                    r["category"],
                    r["owner"],
                    r["basis"],
                    "\n".join(r["tips"])
                    or ("Разные подсказки" if r["disputed"] else ""),
                    "\n".join(r["parts"]),
                    r["request"] or "Сверить ТЗ",
                    r["source"] or ("Предварительно: "+r["preliminary"]["value"]+" · "+r["preliminary"]["file"] if r.get("preliminary") else "Нет ссылки"),
                    r["proposal"]
                    if index[r["key"]]["number"] not in duplicates
                    else "",
                    "" if r["approved"] else r["question"],
                ]
                for r in review
            ],
        )
    page(
        book,
        "Контроль",
        ["Внутренний контроль", "Замечание"],
        [30, 95],
        [
            [label, line]
            for label, key in [
                ("Инженерная сверка", "notes"),
                ("Источник и условия", "audit"),
                ("Архив", "archive"),
            ]
            for line in result.get(key, [])
        ],
    )
    return tc.save(book)


def duplicate_numbers(result):
    return {n for group in result.get("specification", []) for n in group["duplicates"]}
