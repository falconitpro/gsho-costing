"""Подтверждение конкретного перечня предзаполненных полей. Без допуска к КП."""

from collections import defaultdict

from openpyxl.styles import Alignment, Font, PatternFill, Protection
from openpyxl.worksheet.datavalidation import DataValidation

TITLE = "Группы 分组"
YES = "Подтверждаю / 确认"


def groups(data):
    from .tech_evidence import issue
    from .tech_matching import preview

    by_section = defaultdict(list)
    for f in data["fields"]:
        candidate = dict(f, answer={"value": f.get("hint") or ""})
        if (
            f.get("confirm_hint")
            and f.get("hint")
            and "проверьте методику" not in f.get("question", "").lower()
            and not issue(candidate)
            and (
                not f.get("requirement")
                or (preview(candidate) or {}).get("result") == "match"
            )
            and not f["key"].startswith(("id.", "site."))
            and f["key"] != "common.model"
            and len(str(f["hint"])) <= 180
        ):
            by_section[f["section"]].append(f)
    return [
        fields[i : i + 15]
        for fields in by_section.values()
        for i in range(0, len(fields), 15)
        if len(fields) - i >= 2
    ]


def layout(data, token):
    yield (
        [
            "Группа / 组",
            "Параметр / 参数",
            "Значение K / 预填值",
            "Ед. / 单位",
            "Основание / 依据",
            "Подтверждение / 确认",
            token,
        ],
        None,
    )
    for n, block in enumerate(groups(data), 1):
        for f in block:
            yield (
                [
                    str(n),
                    f["name"] + " / " + (f["zh"] or ""),
                    f["hint"],
                    f["unit"],
                    "",
                    "",
                    f["key"],
                ],
                None,
            )
        yield (
            [
                str(n),
                block[0]["section"],
                str(len(block)) + " строк / 项",
                "",
                "",
                "",
                "group:" + str(n),
            ],
            block,
        )


def append(book, data, token):
    if not groups(data):
        return
    sheet = book.create_sheet(TITLE)
    sheet.protection.sheet = True
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "B2"
    for col, width in zip("ABCDEFG", [12, 48, 36, 13, 28, 28, 14]):
        sheet.column_dimensions[col].width = width
    sheet.column_dimensions["G"].hidden = True
    validation = DataValidation(
        type="list", formula1=f'"{YES}"', allow_blank=True, showErrorMessage=True
    )
    sheet.add_data_validation(validation)
    for i, (values, block) in enumerate(layout(data, token), 1):
        sheet.row_dimensions[i].height = 60 if not block else 44
        for j, v in enumerate(values, 1):
            cell = sheet.cell(i, j, str(v or ""))
            cell.data_type = "s"
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            editable = bool(block and j in (5, 6))
            cell.protection = Protection(locked=not editable)
            cell.fill = PatternFill(
                "solid",
                fgColor="173654"
                if i == 1
                else "D5F2E5"
                if editable
                else "E7ECF3"
                if block
                else "F8FAFC",
            )
            cell.font = Font(
                name="Arial",
                size=10,
                bold=bool(block or i == 1),
                color="FFFFFF" if i == 1 else "173654",
            )
        if block:
            validation.add(sheet.cell(i, 6))
    note = "Подтверждайте только проверенные значения K выше строки группы. Укажите основание в E и выберите подтверждение в F. Любая запись в H–J опросника исключает строку из группы."
    zh = "仅确认本组上方已核对的 K 列预填值。在 E 列填写依据，在 F 列确认。问卷 H 至 J 任一栏已填写的项目不参加分组确认。"
    from openpyxl.comments import Comment

    sheet["F1"].comment = Comment(note + "\n" + zh, "Берг-Хаус")
    guide = book["Инструкция 说明"]
    guide.append([TITLE, note, zh])
    guide.row_dimensions[guide.max_row].height = 105
    for cell in guide[guide.max_row]:
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    book["Готовность 进度"].append(
        ["Группы учитываются при загрузке / 分组确认导入时统计"]
    )


def read(book, data, token, by_key):
    if TITLE not in book.sheetnames:
        return {}
    sheet = book[TITLE]
    expected = list(layout(data, token))
    rows = sheet.iter_rows(max_col=7, max_row=len(expected) + 1)
    result = {}
    for i, (values, block) in enumerate(expected, 1):
        cells = next(rows, ())
        if len(cells) != 7 or any(c.data_type in ("f", "e") for c in cells):
            raise ValueError(
                f"Группы, строка {i}: недопустимая формула или неполная строка"
            )
        raw = ["" if c.value is None else str(c.value) for c in cells]
        if any(
            raw[j] != str(v or "")
            for j, v in enumerate(values)
            if not block or j not in (4, 5)
        ):
            raise ValueError(f"Группы, строка {i}: изменён состав или значение")
        if not block or not raw[5].strip():
            continue
        proof = raw[4].strip()
        if (
            raw[5] != YES
            or not proof
            or len(proof) > 3500
            or not any(c.isalnum() for c in proof)
        ):
            raise ValueError(f"Группы, строка {i}: проверьте отметку и основание")
        for f in block:
            k = f["key"]
            if not any(by_key[k]):
                by_key[k] = ["", proof, "Да / 是"]
                result[k] = values[0]
    if any(c.value is not None for c in next(rows, ())):
        raise ValueError("В списке групп лишние строки")
    return result
