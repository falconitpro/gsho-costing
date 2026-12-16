"""Synthetic only: no customer files or model calls."""

from copy import deepcopy
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.services import tech_exception_review as er
from app.services import tech_sources, tech_semantics, tech_resolution_book, tech_intake
from tests.test_tech_resolution import sample


@pytest.mark.parametrize(
    ("req", "val", "unit", "verdict"),
    [
        ("Фильтрация на входе, не более 6 мкм", "9–15 мкм", "мкм", "outside"),
        ("не более 6 мкм", "5-12 µm", "", "overlap"),
        ("не более 6 мкм", "6 µm", "", "inside"),
        ("не ниже 2 т", "2099 kg", "кг", "inside"),
        ("не выше 2 ч", "130 мин", "", "outside"),
        ("<2 ч", "120 мин", "", "outside"),
        ("не более 2 ч", "20→90 %: 80 мин", "", ""),
        ("не менее 8 °", "14 %", "", ""),
        ("не менее 8", "14", "", ""),
        ("тип А или Б, не более 4 мкм", "10 мкм", "", ""),
        ("не менее 5 м³", "6000 л", "", "inside"),
        ("от 1 до 2 м", "3 м", "", "outside"),
        ("≤ 3 м", "1-2 м", "кг", ""),
        ("≥ 70 В", "85 А", "", ""),
        ("≤ 5 мкм", "-", "", ""),
    ],
)
def test_bounds(req, val, unit, verdict):
    assert er.boundary(req, val, unit) == verdict


def test_split_without_alternative():
    assert len(er.conditions("Датчик давления; Дисплей; Сигнализация")) == 3
    assert not er.conditions("Вариант первый; вариант второй")
    assert len(er.conditions("Влажность воздуха и абразивность материала")) == 2


def test_option_and_belt_do_not_approve():
    x = {
        "name": "Объём кузова",
        "requirement": "не менее 16,5",
        "value": "15 м³; опция 14–18 м³",
        "kind": "diff",
    }
    category, reason = er.diagnose(x, {})
    assert category == "Вариант" and "16.5 м³" in reason
    x["requirement"] = "не менее 19"
    assert "19 м³" not in er.diagnose(x, {})[1]
    x.update(name="Ремень", value="Двухточечный", requirement="Трёхточечный")
    assert er.diagnose(x, {})[0] == "Вариант"


def test_prior_pairs_private_read_only():
    result, rows = sample()
    first = result["items"][0]
    row = rows[first["key"]]
    first["semantic"] = "Выводы ИИ различаются. Проверить вручную."
    code, _ = tech_semantics.question_context(first, row, ["synthetic"])
    cache = {code: [2, 4]}
    snapshot = deepcopy((result, rows, cache))
    report = dict(result)
    er.review(report, rows, cache, ["synthetic"])
    entry = report["reviewDesk"]["items"][0]
    assert entry["tips"] == [tech_semantics.TIPS[i][0] for i in [2, 4]]
    assert entry["owner"] == "КД / ЗГД" and not entry["approved"]
    assert (result, rows, cache) == snapshot
    for pair in [[True, 6], [-2, 1], [2, 2], [0, 100], None]:
        er.review(report, rows, {code: pair}, ["synthetic"])
        assert not report["reviewDesk"]["items"][0]["tips"]
    er.review(report, rows, cache, ["other"])
    assert not report["reviewDesk"]["items"][0]["tips"]


def test_file_to_review_and_specification():
    data, rows = sample()
    details = {}
    lines, errors = tech_sources.table(
        [
            ["Factory remarks", "Factory response", "Параметр", "ТЗ", "Note"],
            ["под нагрузкой", "527 мм", "Минимальный просвет", "600 мм", "уточнить"],
            ["см. приложение", "", "Ширина", "400 мм", ""],
        ],
        "Test",
        False,
        details,
    )
    assert lines == [("Test · C2 → B2", "Минимальный просвет | 527 мм")]
    assert details[lines[0][0]]["note"] == "под нагрузкой · уточнить"
    assert (
        len(errors) == 1
        and "A3" in errors[0]["reason"]
        and "Ширина" in errors[0]["reason"]
    )
    rows["a"]["answer"]["file"] = lines[0][0]
    rows["a"]["source"] = {"file": "=C3"}
    rows["b"]["answer"].pop("file")
    rows["c"]["answer"]["confirmation"] = "Нет / 否"
    er.review(data, rows, {}, None)
    results = {e["key"]: e for e in data["reviewDesk"]["items"]}
    assert results["a"]["source"] == lines[0][0]
    assert not results["b"]["proposal"] and not results["c"]["proposal"]
    book = load_workbook(BytesIO(tech_resolution_book.internal(data, 5)))
    assert book["Проверить перед КП"].max_row == 4
    assert all(c.data_type != "f" for sheet in book for line in sheet for c in line)


def test_large_factory_export_contains_no_internal_review(monkeypatch):
    from openpyxl import Workbook

    wb = Workbook()
    form = wb.active
    form.title = "Опросник"
    keys = [str(i) for i in range(640)]
    for n, key in enumerate(keys, 3):
        form.cell(n, 1, key)
    raw = BytesIO()
    wb.save(raw)
    monkeypatch.setattr(tech_resolution_book.tc, "rfq", lambda *_: raw.getvalue())
    packet = dict(title="Test", question="?", specifics=[], keys=keys)
    reviews = [
        dict(key=k, category="Вариант", approved=False, basis="INTERNAL-ONLY")
        for k in keys
    ]
    data = dict(packets=[packet], reviewDesk=dict(items=reviews))
    workbook = load_workbook(BytesIO(tech_resolution_book.factory({}, "test", data)))
    records = list(workbook["Уточнения 补充"].iter_rows(min_row=2, values_only=True))
    assert len(records) == 80
    assert all(
        "INTERNAL-ONLY" not in question and len(question) < 1000
        for _, _, question in records
    )
    assert [int(i) for _, numbers, _ in records for i in numbers.split(", ")] == list(
        range(3, 643)
    )


def test_alias_not_cross_profile():
    for name, expected in [
        ("铲斗容积", "lhd.volume"),
        ("dump body capacity", "truck.volume"),
    ]:
        item = {"name": name, "key": "", "value": "11 м³", "quote": name}
        rows = {k: {"name": k} for k in ("truck.volume", "lhd.volume")}
        tech_intake.proposals([item], rows)
        assert item["key"] == expected
        del rows[expected]
        item["key"] = ""
        tech_intake.proposals([item], rows)
        assert not item["key"]
