from openpyxl import Workbook
from app.services import (
    tech_sources as src,
    tech_translation as tr,
    technical_case as tc,
)


def test_sheet(tmp_path):
    book = Workbook()
    sheet = book.active
    sheet.append(["Параметр", "Ед. изм.", "Требование заказчика", "Ответ завода"])
    sheet.append(["Ширина", "мм", 2300, None])
    sheet["A310"] = "Высота"
    sheet["C310"] = "≤ 2500 мм"
    sheet["D310"] = "2480 mm"
    path = tmp_path / "a.xlsx"
    book.save(path)
    a, _ = src.office(path, path.name, True)
    b, errors = src.office(path, path.name, False)
    assert a[0][1] == "Ширина | 2300 мм" and "C310" in a[-1][0]
    assert len(b) == 1 and "D310" in b[0][0] and "2480" in b[0][1] and errors


def test_ambiguity():
    lines, errors = src.table(
        [["项目", "实际值", "工厂回复"], ["宽度", "2000", "3000"]], "test", False
    )
    assert errors and not lines


def test_provenance():
    lines, original = src.prepare(
        [("1", "От: test"), ("2", "Ширина: 2500 мм; Высота: 2400 мм")]
    )
    items = tc.classify(lines, {})
    src.annotate(items, original, {})
    assert (
        len(items) == 2
        and items[0]["quote"] == items[1]["quote"]
        and items[0]["confidence"] == "low"
    )


def test_local_zh():
    assert tr.propose(
        "Машина должна быть оборудована системой автоматического пожаротушения"
    )
    assert tr.safe("мощность не менее 20 кВт", "功率≥20 kW")
    for value in ("功率≤20 kW", "功率≥21 kW", "功率≥20 kg"):
        assert not tr.safe("мощность не менее 20 кВт", value)


def test_chinese_scan_spacing():
    from app.services.tech_review import scan_lines

    rows = {
        "common.length": dict(
            name="Длина", key="common.length", unit="мм", requirement="≤ 9000 мм"
        ),
        "common.height": dict(
            name="Высота", key="common.height", unit="мм", requirement="≤ 2100 мм"
        ),
    }
    fragment = dict(
        file="OCR", name="Скан", value="整 车 长 度 : 8800 mm\n高 度 : 2200 mm"
    )
    items = scan_lines(fragment, rows)
    src.factory(items, rows)
    assert [x["comparison"] for x in items] == ["match", "mismatch"]
    assert items[0]["quote"] == "整 车 长 度 : 8800 mm"
