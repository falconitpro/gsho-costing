from copy import deepcopy
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.services.tech_profiles import preview, review, workbook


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
