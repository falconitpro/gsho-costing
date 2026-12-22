"""Экспорт реестра использует те же фильтры и видимость. Формулы из реквизитов не исполняются."""
from io import BytesIO

from openpyxl import load_workbook


def test_registry_excel_format():
    from app.api.legal_contracts import contracts_xlsx

    response = contracts_xlsx({"items": [{
        "number": "Д-1", "cp_name": "=1+1", "subject": "Поставка\x01", "amount": 1250.25,
        "currency": "RUB", "pending": ["Юрист"], "exec": {"overdue": 2}, "has_scan": False,
    }]})
    sheet = load_workbook(BytesIO(response.body)).active
    hdr = {cell.value: cell.column for cell in sheet[1]}
    assert sheet.cell(2, hdr["Контрагент"]).value == "=1+1"
    assert sheet.cell(2, hdr["Контрагент"]).data_type == "s"
    assert sheet.cell(2, hdr["Предмет"]).value == "Поставка"
    assert sheet.cell(2, hdr["Сумма"]).value == 1250.25
    assert sheet.cell(2, hdr["Просрочено обязательств"]).value == 2
    assert sheet.cell(2, hdr["Ожидает"]).value == "Юрист"
    assert sheet.freeze_panes == "C2"
    assert sheet.auto_filter.ref == sheet.dimensions
    assert response.headers["cache-control"] == "no-store"
    empty = load_workbook(BytesIO(contracts_xlsx({"items": []}).body)).active
    assert empty.max_row == 1

