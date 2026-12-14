from types import SimpleNamespace

import pytest
from app.services.client_request import build_items
from app.services.tech_assembly import change
from app.services.tech_params_service import apply_form_rows
from app.services.tech_quality import diagnose, question
from fastapi import HTTPException


@pytest.mark.parametrize(
    "row,expected",
    [
        ({"state": "diff", "name": "Цвет"}, "minor"),
        ({"state": "diff", "name": "Цвет", "required": True}, "major"),
        ({"state": "diff", "name": "Цвет", "requirement": "строго по ТЗ"}, "major"),
        ({"state": "diff", "name": "Высота", "critical": True}, "major"),
        ({"state": "diff", "name": "Защита кабины"}, "major"),
        ({"state": "diff", "name": "Фильтр"}, "assess"),
        ({"state": "diff", "name": "Фильтр", "offer": True}, None),
        ({"state": "diff", "decision": {"kind": "alternative"}}, "factory"),
        ({"state": "internal"}, None),
        ({"state": "verify"}, "factory"),
        ({"state": "match", "key": "x"}, "accept"),
        ({"state": "similar"}, None),
        (
            {"state": "review", "quality": [{"field": "value", "reason": "Ноль"}]},
            "source",
        ),
    ],
)
def test_priority(row, expected):
    result = question(row)
    assert (result[0] if result else None) == expected


def test_zero():
    assert diagnose(
        {"name": "Радиус поворота внутренний", "unit": "мм", "value": 0}, True
    )
    assert not diagnose(
        {"name": "Температура эксплуатации", "unit": "°C", "value": 0}, True
    )
    req = {"name": "Температура", "requirement": 0}
    items, conflicts, _, _ = build_items(
        {
            "items": [{"client_text": "ПДМ", "requirements": [req]}],
            "conflicts": [{"text": "Климат"}],
        },
        [],
        [],
    )
    assert (
        items[0]["requirements"][0]["value"] == "0" and conflicts[0]["text"] == "Климат"
    )
    r = SimpleNamespace(code="1", value_ru="", translation_status="none")
    assert (
        apply_form_rows(
            SimpleNamespace(tech_param_rows=[r]),
            [{"code": "1", "requirement": 0, "value": 0}],
            None,
            True,
        )
        == 1
    )
    assert r.customer_requirement_ru == r.value_ru == "0"


def test_metadata_invalidates_all_factories():
    key = "position.1"
    proof = {"answer": {"value": "0"}, "decision": {"kind": "accept"}}
    row = dict(name="10.8", zh="旧", requirement="600", unit="", **proof)
    rival = {key: dict(**proof, hint="100")}
    s = {
        "profile": "lhd-bev",
        "edition": 1,
        "rows": {key: row},
        "rivals": {"f": {"values": rival}},
    }

    def edit(field, value):
        return SimpleNamespace(field=field, key=key, value=value)

    for name in ("Кузов", "Статус поставщика", "10.9"):
        with pytest.raises(HTTPException):
            change(s, [edit("name", name)], "M", False)
    edits = change(s, [edit("name", "Масса станции"), edit("unit", "кг")], "M", False)
    assert [(e["before"], e["after"]) for e in edits] == [
        ("10.8", "Масса станции"),
        ("", "кг"),
    ]
    assert not row["zh"] and not row.get("answer") and not row.get("decision")
    assert s["edition"] == 2 and rival[key] == {"hint": "100"}
    with pytest.raises(HTTPException):
        change(s, [edit("name", "Колея")], "M", False)
