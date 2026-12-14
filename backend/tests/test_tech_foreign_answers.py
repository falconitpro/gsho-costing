from app.services.tech_sources import table


HEADER = ["№", "Параметр", "参数", "Ед. изм.\n单位", "Требования заказчика\n客户要求",
          "Требования заказчика (кит.)\n客户要求 （中文）", "Значение (кит.)\n数值（中文）",
          "Значение (рус.)\n数值（俄文）", "Комментарий / документ\n备注 / 文件编号"]


def test_other_form_keeps_source_and_separates_values():
    rows = [["Инструкция"], HEADER, ["Общие сведения"],
            ["1", "Ширина", "宽度", "мм / mm", "2500", "2500", 2600, "2 600", "с кабиной"],
            ["2", "Мощность", "功率", "кВт / kW", "100", "100", 0, None],
            ["3", "Высота", "高度", "мм / mm", "2800", "2800", None, None, "уточним"]]
    meta = {}
    lines, errors = table(rows, "Лист", False, meta)
    assert [v for _, v in lines] == ["Ширина | 2 600 мм", "Мощность | 0 кВт"]
    assert "B4 → H4" in lines[0][0] and "B5 → G5" in lines[1][0]
    assert meta[lines[0][0]] == dict(original="2600", note="с кабиной", chineseOnly=False, sameNumber=False)
    assert meta[lines[1][0]]["chineseOnly"]
    assert len(errors) == 1 and "уточним" in errors[0]["reason"]
    assert [v for _, v in table(rows, "Лист", True)[0]] == [
        "Ширина | 2500 мм", "Мощность | 100 кВт", "Высота | 2800 мм"]


def test_reordered_columns_and_ambiguity():
    row = ["1", "Ширина", "宽度", "мм", "2500", "2500", "2600", "2600", ""]
    assert table([HEADER[::-1], row[::-1]], "Лист", False)[0][0][1] == "Ширина | 2600 мм"
    for extra in [HEADER[7], "Ответ завода", "Ключ / 编码"]:
        lines, errors = table([HEADER + [extra], row + ["2300"]], "Лист", False)
        assert not lines and errors


def test_no_substitution_for_missing_factory_value():
    lines, errors = table([HEADER, ["1", "Ширина", "宽度", "мм", "2500", "2500"]], "Лист", False)
    assert not lines and "Пустых значений: 1" in errors[0]["reason"]
