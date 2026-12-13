from copy import deepcopy
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.tech_quality import batch_risks, diagnose
from app.services.technical_case import decide


@pytest.mark.parametrize(
    ("name", "unit", "value", "group"),
    [
        ("Бренд", "", "400", "meaning"),
        ("Колея", "мм", "≈10 (угол наклона оси в вертикальной плоскости)", "meaning"),
        ("Колея", "", "10°", "units"),
        ("Грузоподъёмность", "т", "2 400 мм", "units"),
        ("Масса", "", "600", "units"),
        ("Высота", "мм", "от 2500 до 2400 мм", "range"),
        ("КПД", "%", "101 %", "range"),
        ("Мощность двигателя", "кВт", "430 кВт·ч", "units"),
        ("Ширина", "мм", "−3,2 м", "range"),
        ("Ширина", "мм", "0", "range"),
        ("Температура эксплуатации", "°C", "от +40 до -10 °C", "range"),
        ("Тип кабины", "", "#ССЫЛКА!", "source"),
        ("Энергия АКБ", "кВт·ч", "320 А·ч", "units"),
        ("Давление", "МПа", "50 В", "units"),
        ("轨距", "毫米", "22 千瓦", "units"),
    ],
)
def test_detect(name, unit, value, group):
    row = {"name": name, "unit": unit, "requirement": value, "value": value}
    before = deepcopy(row)
    notes = diagnose(row, preview=True)
    assert [(n["field"], n["group"]) for n in notes] == [
        ("requirement", group),
        ("value", group),
    ]
    assert all(n["reason"] and n["action"] for n in notes)
    assert row == before
    assert not diagnose({**row, "internal": True}, preview=True)


@pytest.mark.parametrize(
    ("name", "unit", "value"),
    [
        ("Температура эксплуатации", "°С", "от -35 до +40 ° С"),
        ("Ширина", "мм", "2,4 м"),
        ("Ширина", "мм", "2 400 мм"),
        ("Грузоподъёмность", "т", "14 000 кг"),
        ("Мощность", "кВт", "200000 Вт"),
        ("Модель машины", "", "400"),
        ("Бренд", "", "3M"),
        ("Бренд", "", "CAT 400"),
        ("Угол поворота", "°", "45°"),
        ("Объём ковша", "м³", "3 м3"),
        ("Колея", "мм", "2200 мм при угле 10°"),
        ("Длина", "мм", "1" * 4000),
        ("КПД", "%", "100 %"),
    ],
)
def test_valid(name, unit, value):
    assert not diagnose(
        {
            "name": name,
            "unit": unit,
            "requirement": value,
            "answer": {"value": value},
            "hint": value,
        }
    )


def test_bad_field_and_batch():
    assert (
        diagnose({"name": "Колея", "unit": "°", "requirement": "2100 мм"})[0]["field"]
        == "unit"
    )
    rows = {
        "brand": {
            "name": "Бренд",
            "requirement": "400",
            "answer": {"value": "400", "confirmed": True},
        },
        "model": {
            "name": "Модель",
            "requirement": "X",
            "hint": "#REF!",
            "answer": {"value": "X", "confirmed": True},
        },
    }
    before = deepcopy(rows)
    assert batch_risks(rows, ["brand", "model"]) == {"brand"}
    assert [n["field"] for n in diagnose(rows["model"])] == ["hint"]
    assert not batch_risks(rows, ["model"])
    with pytest.raises(HTTPException) as exc:
        decide(
            {"rows": rows}, SimpleNamespace(keys=list(rows), kind="accept"), "A", False
        )
    assert exc.value.status_code == 409
    assert rows == before
