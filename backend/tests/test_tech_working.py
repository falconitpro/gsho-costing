"""Синтетические проверки предварительной оценки."""

from copy import deepcopy

import pytest
from fastapi import HTTPException

from app.services import tech_working as w


def test_type_is_not_an_approval():
    assert "Привод требует" in w.compare_type(
        "Погрузочно-доставочная машина на АКБ", "ПДМ (LHD) ZX120", "ZX120"
    )
    assert w.compare_type(
        "Шахтный самосвал на АКБ", "Рудничный самосвал XX142", "XX 142"
    )
    for v in [
        "Дизельная ПДМ",
        "Самосвал",
        "LHD или ПДМ",
        "ПДМ ZX310",
        "ПДМ / самосвал",
    ]:
        assert not w.compare_type("ПДМ на АКБ", v, "ZX120")


def test_interpretation_retains_conditions():
    assert "−7" in w.interpret("Угол", "±7°", "°")
    assert "режим" in w.interpret("Уклон", "Длительный подъём 11°", "°")
    assert "Границы" in w.interpret("Кузов", "от 15 до 18 м³", "м³")
    assert "не равен" in w.interpret("Ток генератора", "DC/DC: 90 А", "А")
    assert not w.interpret("Ток", "90 А", "А")


def test_editions_no_cross_fill():
    def row(name, value):
        return {"name": name, "answer": {"file": "test.xlsx · A1", "value": value}}

    rows = {
        "a": row(
            "Снаряжённая масса",
            "21 000 кг (с АКБ 300 кВт·ч); 19 000 кг с АКБ 200 кВт·ч",
        ),
        "b": row("Грузоподъёмность", "11 000 кг с АКБ 300 кВт·ч"),
        "c": row("Полная масса", "32 000 кг с АКБ 300 кВт·ч"),
    }
    original = deepcopy(rows)
    opts = w.editions(rows)
    assert rows == original and len(opts) == 2
    assert opts[0]["payload"] == [] and opts[1]["payload"] == [11000]
    other = deepcopy(rows)
    other["b"]["answer"]["file"] = "other.xlsx · F1"
    with pytest.raises(HTTPException):
        w.trial_weight({"editions": w.editions(other), "allowEdition": True}, "300")
    plan = {"editions": opts, "allowEdition": True}
    assert w.trial_weight(plan, "300") == 21000 and w.trial_weight(plan, "200") == 19000
    for invalid in [dict(plan, allowEdition=False), dict(plan, editions=[])]:
        with pytest.raises(HTTPException):
            w.trial_weight(invalid, "300")
    rows["z"] = row("Снаряженная масса", "23 000 кг с АКБ 300,0 кВт·ч")
    with pytest.raises(HTTPException):
        w.trial_weight(dict(plan, editions=w.editions(rows)), "300")


def test_draft_is_not_confirmation():
    a = {
        "file": "test.xlsx · A1",
        "value": "17 мм",
        "evidence": "Ширина | 17 мм",
        "upload": "doc",
        "origin": "draft",
        "confirmed": False,
    }
    field = {"after": "17 мм", "reason": "Черновик · подтвердить источник"}
    r = {"answer": a, "requirement": "не менее 16 мм", "unit": "мм", "name": "Ширина"}
    assert w.qualify(r, field)
    for change in [
        {"critical": True},
        {"internal": True},
        {"blocked": True},
        {"requirement": "не менее 19 мм"},
        {"decision": {"kind": "reject"}},
        {"answer": dict(a, evidence="117 мм")},
        {"answer": dict(a, upload="")},
    ]:
        assert not w.qualify({**r, **change}, field)
    for raw in ["Учтён выше", "Соответствует", "Опция", "уточнить", "5–6 мм", "A / Б"]:
        assert not w.qualify(
            dict(r, requirement="", answer=dict(a, value=raw, evidence=raw)),
            dict(field, after=raw),
        )
    assert not a["confirmed"]
