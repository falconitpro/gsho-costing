from app.services import tech_review as review, technical_case as tc, tech_intake as ti


def test_review_suggests_not_selects():
    rows = {"camera": {"name": "Количество камер обзора"}, "blocked": {"name": "Количество камер обзора", "blocked": True},
            "bus": {"name": "Напряжение бортовой сети"}, "temp": {"name": "Мин. температура окружающей среды"},
            "common.width": {"name": "Ширина машины"}, "tyre": {"name": "Типоразмер шин"}}
    items = ti.proposals(tc.classify([("ТЗ", text) for text in [
        "Камера заднего вида: обязательно", "Ширина клети: 3200 мм", "Охладитель трансмиссии при температуре окружающей среды: есть",
        "Статус поставщика: дилер", "Шины: специальные", "Измерение напряжения бортовой сети: есть"]], rows), rows)
    review.review(items, rows)
    assert all(not i["key"] for i in items)
    assert [x["key"] for x in items[0]["suggestions"]] == ["camera"]
    assert items[1]["route"].startswith("Условия объекта")
    assert not any(i.get("suggestions") for i in items[1:4])
    assert items[4]["suggestions"][0]["key"] == "tyre"
    assert items[5]["suggestions"][0]["key"] == "bus"


def test_scan_preserves_evidence_and_requires_choice():
    fragment = {"name": "Фрагмент 2", "file": "тз.pdf · стр. 7 · OCR",
                "value": "| Ширина | MM | не более 2100 |\nширина клети: 3000 мм\nКлиренс: 200\nСтраница: 7\nБез чисел"}
    rows = {"common.width": {"name": "Ширина", "unit": "мм"}, "common.clearance": {"name": "Клиренс", "unit": "мм"}}
    a, b, c = review.scan_lines(fragment, rows)
    assert a["file"].endswith("стр. 7 · OCR · Фрагмент 2 · строка 1")
    assert a["quote"] == fragment["value"].splitlines()[0] and a["value"] == "не более 2100 MM"
    assert all(not x["key"] and x["method"] == "scan" for x in (a, b, c))
    assert a["suggestions"][0]["key"] == "common.width" and not b.get("suggestions")
    assert c["value"] == "200" and "не указана" in c["suggestions"][0]["measurement"]
