"""Оформление не меняет ключи, подпись шаблона и порядок колонок ответа."""
from math import ceil
from openpyxl.styles import Protection
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def format_rfq(book, model, follow):
    ws = book.active
    ws.protection.sheet = True
    ws.protection.autoFilter = False
    ws.protection.formatRows = False
    for validation in ws.data_validations.dataValidation:
        validation.showErrorMessage = True
        validation.error = "Выберите Да или Нет из списка / 请从列表选择是或否"
    ready = 'AND(OR(LEN(TRIM(H3))>0,AND(LEN(TRIM(K3))>0,LEFT(L3,12)="Если K верно")),LEN(TRIM(I3))>0,J3="Да / 是")'
    for formula, color in [(ready, "D5F2E5"), ('COUNTA(H3:J3)>0', "FFF1CC")]:
        ws.conditional_formatting.add(f"H3:J{ws.max_row}", FormulaRule(
            formula=[formula], stopIfTrue=True, fill=PatternFill("solid", fgColor=color)))
    last = ws.max_row
    summary = book.create_sheet("Готовность 进度")
    summary.column_dimensions["A"].width = 58
    summary.column_dimensions["B"].width = 20
    summary.sheet_view.showGridLines = False
    summary.protection.sheet = True
    summary.append(["Берг-Хаус · Заполнение / 填写进度", "Строк / 行数"])
    summary.append(["Всего / 合计", last - 2])
    summary.append(["Без ответа / 未填写", f"=COUNTBLANK('Опросник'!H3:H{last})"])
    summary.append(["Подтверждено с основанием / 已确认且有依据",
                    f"""=COUNTIFS('Опросник'!H3:H{last},"<>",'Опросник'!I3:I{last},"<>",'Опросник'!J3:J{last},"Да / 是")"""])
    summary.append(["Осталось подтвердить / 待确认", "=B2-B4"])
    for line in summary:
        summary.row_dimensions[line[0].row].height = 30
        for c in line:
            c.font = Font(name="Arial", bold=True, color="FFFFFF" if c.row == 1 else "173654")
            c.fill = PatternFill("solid", fgColor="173654" if c.row == 1 else "EDF4FB")
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    ws.column_dimensions["A"].hidden = True
    ws.freeze_panes = "D3"
    ws.print_title_rows = "1:2"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A3
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws["E1"].number_format = ";;;"
    ws["F1"] = ("Уточнения / 补充问题" if follow else "Полный запрос / 完整询价") + " · " + str(model)
    ws["H1"] = "Заполните H, I, J / 请填写 H、I、J 列"
    ws["K1"] = "Подсказки не являются ответом / 预填值须重新确认"
    bold = Font(name="Arial", bold=True, color="173654", size=10)
    normal = Font(name="Arial", color="24374A", size=10)
    wrap = Alignment(wrap_text=True, vertical="center")
    colors = {color: PatternFill("solid", fgColor=color)
              for color in ("E7ECF3", "FFFFFF", "F8FAFC", "E5F3FF", "EEF2F7", "173654")}
    for row in ws.iter_rows(min_row=1, max_row=2, max_col=12):
        for cell in row:
            cell.fill = colors["173654" if cell.row == 2 and 8 <= cell.column <= 10 else "E7ECF3"]
            cell.alignment = wrap
            cell.font = Font(name="Arial", bold=True, color="FFFFFF", size=10) if cell.fill == colors["173654"] else bold
    for i, row in enumerate(ws.iter_rows(min_row=3, max_col=12), 3):
        lines = 2
        for cell in row:
            col = cell.column
            if 8 <= col <= 10:
                cell.protection = Protection(locked=False)
            cell.font = bold if col == 3 else normal
            cell.fill = colors["E5F3FF" if 8 <= col <= 10 else "EEF2F7" if col > 10 else "FFFFFF" if i % 2 else "F8FAFC"]
            cell.alignment = wrap
            if col != 1 and cell.value:
                width = ws.column_dimensions[get_column_letter(col)].width * (.48 if col == 4 else .83)
                lines = max(lines, sum(max(1, ceil(len(line)/width)) for line in str(cell.value).splitlines()))
        ws.row_dimensions[i].height = min(405, 16 * lines + 8)
    guide = book.create_sheet("Инструкция 说明")
    guide.sheet_view.showGridLines = False
    guide.column_dimensions["A"].width = 22
    guide.column_dimensions["B"].width = 72
    guide.column_dimensions["C"].width = 60
    for i, line in enumerate([
        ("Берг-Хаус", "Как заполнить опросник", "填写说明"),
        ("H", "Укажите фактическое значение для каждой строки. Если оно отличается от требования, укажите именно значение завода.", "请逐项填写实际参数。如与客户要求不同，请填写工厂实际值。"),
        ("I", "Укажите источник: документ, чертёж, страницу или пояснение.", "请注明依据：文件、图纸、页码或说明。"),
        ("J", "Подтвердите каждое значение отдельно, в том числе совпадающее с подсказкой. Если не подтверждено, выберите «Нет».", "请逐项确认，包括与预填值一致的项目。如未确认，请选择“否”。"),
        ("K · L", "Проверьте предварительные значения и уточняющие вопросы. Ответ вносите в H, не меняйте K и L.", "请核对预填值及补充问题。在 H 列填写答复，请勿修改 K 和 L 列。"),
        ("Excel", "Верните этот файл в формате XLSX. Не меняйте единицы, названия и состав строк. Не вставляйте формулы.", "请以 XLSX 格式返回原文件。请勿更改单位、名称或增删行。请勿使用公式。"),
    ], 1):
        guide.append(line)
        guide.row_dimensions[i].height = 60
        for cell in guide[i]:
            cell.font = bold if i == 1 or cell.column == 1 else normal
            cell.fill = colors["E7ECF3" if i == 1 else "FFFFFF" if i % 2 else "F8FAFC"]
            cell.alignment = wrap
