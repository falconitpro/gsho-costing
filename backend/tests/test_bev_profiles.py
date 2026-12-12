from copy import deepcopy
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.services.tech_profiles import preview, review, workbook


@pytest.mark.parametrize("profile", ["lhd-diesel", "truck-diesel"])
def test_diesel_isolation_and_reconfirmation(profile):
    data = preview(profile, [dict(id="x", name_ru="Статус поставщика", customer_requirement_ru="секрет"),
                             dict(id="y", name_ru="Тяговая АКБ", required=True, customer_requirement_ru="300 кВт·ч")])
    assert len(data["blocking"]) == 1
    keys = [f["key"] for f in data["fields"]]
    assert "diesel.power" in keys and "position.x" not in keys
    assert not any(k.startswith(("battery.", "traction.", "charger.")) for k in keys)
    data = preview(profile, [])
    wb = load_workbook(BytesIO(workbook(data, "pilot")))
    ws = wb.active
    ws["H3"] = "Модель"
    ws["I3"] = "Паспорт"
    for flag, count in [("Да / 是", 1), ("Нет / 否", 0), (None, 0)]:
        ws["J3"] = flag
        if flag is None:
            ws.delete_cols(10)
        buf = BytesIO()
        wb.save(buf)
        result = review(buf.getvalue(), data, "pilot")
        assert result["answered"] == 1 and result["confirmed"] == count


@pytest.mark.parametrize("profile,family,other", [("lhd-bev", "lhd", "truck"), ("truck-bev", "truck", "lhd")])
def test_pilot_cycle(profile, family, other):
    rows = [dict(id="abc", name_ru="Условие", customer_requirement_ru="=123", required=True, value_ru="чужой ответ"),
            dict(id="def", name_ru="Внутренняя опция", customer_requirement_ru="Внутреннее требование", local_ru=True),
            dict(id="ghi", name_ru="Без значения", required=True)]
    before = deepcopy(rows)
    data = preview(profile, rows)
    keys = [x["key"] for x in data["fields"]]
    assert len(keys) == len(set(keys)) and f"{family}.volume" in keys and not any(k.startswith(other + ".") for k in keys)
    assert {"battery.capacity", "battery.energy", "charger.scope", "axles.ratio", "traction.power"} <= set(keys)
    assert data["excluded"][0]["key"] == "position.def" and "position.def" not in keys
    raw = workbook(data, "pos1")
    wb = load_workbook(BytesIO(raw))
    ws = wb.active
    assert not any(t in str(c.value) for r in ws for c in r for t in ("дизель", "чужой ответ", "Внутреннее требование"))
    assert review(raw, data, "pos1")["missing_required"] == ["Условие", "Без значения"]
    row_no = keys.index("position.abc") + 3
    assert ws.cell(row_no, 6).data_type == "s"
    ws.cell(row_no, 8, 0)
    ws.cell(row_no, 9, "Паспорт, стр. 8")
    # Меняем порядок готовых строк, не опираясь на видимый номер.
    for col in range(1, 10):
        a, b = ws.cell(3, col), ws.cell(4, col)
        a.value, b.value = b.value, a.value
    buf = BytesIO(); wb.save(buf)
    result = review(buf.getvalue(), data, "pos1")
    assert result["answered"] == 1 and result["missing_required"] == ["Без значения"]
    assert next(r for r in result["rows"] if r["key"] == "position.abc")["value"] == "0"
    assert rows == before
    with pytest.raises(ValueError):
        review(buf.getvalue(), data, "pos2")
    with pytest.raises(ValueError):
        review(buf.getvalue(), preview(profile, rows[:-1]), "pos1")
    for column, value in [(1, keys[0]), (6, "новое требование"), (8, "=1+2")]:
        fresh = load_workbook(BytesIO(raw)); fresh.active.cell(row_no, column).value = value
        out = BytesIO(); fresh.save(out)
        with pytest.raises(ValueError):
            review(out.getvalue(), data, "pos1")


def test_conflict_names_rows_and_ignores_empty_template_rows():
    rows = [dict(id="e1", section="Двигатель (дизель)", name_ru="Модель двигателя", required=True),
            dict(id="b1", section="Общие", name_ru="Высота с поднятым кузовом / ковшом", required=True, customer_requirement_ru="не более 5500 мм"),
            dict(id="x1", section="Двигатель (дизель)", name_ru="Экологический класс", customer_requirement_ru="Stage V"),
            dict(id="k1", section="Кузов", name_ru="Объём кузова", required=True, customer_requirement_ru="не менее 20 м3")]
    lhd = preview("lhd-bev", rows)
    assert lhd["blocking"] == ["Кузов → Объём кузова: «не менее 20 м3»"]          # только обязательное требование клиента
    assert "position.b1" in [f["key"] for f in lhd["fields"]]                       # «кузов / ковш» — общее поле
    reasons = {f["key"]: f["reason"] for f in lhd["excluded"]}
    assert reasons["position.e1"].startswith("Не относится") and "position.x1" in reasons
    truck = preview("truck-bev", rows)
    assert truck["blocking"] == [] and "position.k1" in [f["key"] for f in truck["fields"]]


def test_review_survives_resave_and_shows_all_rows():
    rows = [dict(id="w1", section="Габариты", name_ru="Ширина", unit="мм", customer_requirement_ru="2500", required=True)]
    data = preview("lhd-bev", rows)
    wb = load_workbook(BytesIO(workbook(data, "pos1")))
    ws = wb.active
    ws.title = "Sheet1"                                   # переименовали при пересохранении
    keys = [f["key"] for f in data["fields"]]
    row_no = keys.index("position.w1") + 3
    ws.cell(row_no, 6).value = 2500.0                      # текст «2500» стал числом
    ws.cell(row_no, 3).value = "  Ширина "                 # лишние пробелы
    ws.cell(row_no, 8).value = 2480.0
    ws.cell(row_no, 9).value = "Паспорт, с. 3"
    ws.cell(3, 8).value = "WJL-14"
    buf = BytesIO(); wb.save(buf)
    result = review(buf.getvalue(), data, "pos1")
    assert result["answered"] == 2 and len(result["rows"]) == len(keys)
    row = next(r for r in result["rows"] if r["key"] == "position.w1")
    assert row["value"] == "2480" and row["requirement"] == "2500" and row["evidence"] == "Паспорт, с. 3" and row["section"]
    assert result["missing_required"] == []
