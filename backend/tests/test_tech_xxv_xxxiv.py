"""Проверки без внешней модели и без клиентских файлов."""

from io import BytesIO
from types import SimpleNamespace

import pytest
from app.services import tech_ai_draft as ai
from app.services import tech_matching as m
from app.services import tech_sources as src
from app.services import technical_case as tc
from fastapi import HTTPException
from openpyxl import load_workbook


def sample(**changes):
    return dict(
        {
            "key": "common.clearance",
            "name": "Дорожный просвет",
            "section": "Габариты",
            "unit": "мм",
            "requirement": "не менее 440 мм",
            "answer": {"value": "400 мм", "confirmed": False, "file": "A.xlsx · H25"},
        },
        **changes,
    )


def test_related_only_unambiguous():
    rows = {
        "custom.a": {
            "name": "Кабина оператора",
            "requirement": "Ремень безопасности обязателен",
        }
    }
    x = {"name": "Ремни безопасности", "value": "есть", "key": "cab.belt"}
    m.related([x, x.copy()], rows)
    assert "relatedKey" not in x
    m.related([x], rows)
    assert x.pop("relatedKey") == "custom.a" and x["key"] == "cab.belt"
    rows["custom.a"]["answer"] = {"value": "нет"}
    m.related([x], rows)
    assert "relatedKey" not in x


def test_repeat_document():
    x = {
        "key": "",
        "name": "Условие",
        "value": "А",
        "quote": "Условие | А",
        "file": "X.doc · табл. 1",
    }
    m.requirements([x], {"custom.a": {"name": "Условие", "requirement": "А"}})
    assert x["key"] == "custom.a"


def test_earlier_follow_up():
    row = sample(zh="离地间隙")
    state = {
        "profile": "lhd-bev",
        "model": "Q",
        "qty": 1,
        "recipient_name": "Plant",
        "series": "s",
        "edition": 1,
        "round": 1,
        "rows": {row["key"]: row},
    }
    book = load_workbook(BytesIO(tc.rfq(state, "p", True)))
    ws = book.active
    old = tc.questionnaire(state, True, prior=True)
    assert old["fields"][0]["question"] != ws["L3"].value
    ws["L3"] = old["fields"][0]["question"]
    ws["E1"] = tc.profiles.token(old, "p")
    ws["H3"], ws["I3"], ws["J3"] = "420", "Паспорт", "Да / 是"
    assert tc.inspect(state, "p", True, tc.save(book))[0]["answer"]["confirmed"]


def test_limits():
    data = [
        ["№", "Технические характеристики", "Параметры, требуемые заказчику"],
        ["", "Общие параметры", "Общие параметры"],
        ["", "Дорожный просвет, не менее  мм", 440],
        ["", "Номинальная грузоподъёмность, не менее тн", 45],
    ]
    lines, errors = src.table(data, "a.doc · табл. 1", True)
    assert not errors and len(lines) == 2
    rows = {
        "common.clearance": sample(),
        "common.payload": sample(name="Нагрузка", unit="кг"),
    }
    items = tc.classify(lines, rows)
    m.requirements(items, rows)
    assert [(x["key"], x["value"]) for x in items] == [
        ("common.clearance", "не менее 440 мм"),
        ("common.payload", "не менее 45000 кг"),
    ]
    assert "тн" in items[1]["quote"] and "C4" in items[1]["file"]
    assert m.convert("не менее 15 °", "%") == "не менее 15 °"


def test_preview_does_not_approve():
    row = sample()
    r = tc.view(row)
    assert r["state"] == "verify" and r["preliminary"] == {
        "result": "mismatch",
        "reason": "−40 мм",
    }
    assert (
        not r["offer"]
        and not r["contract"]
        and "точку замера" in tc.clarification(row)[1]
    )
    assert (
        tc.view(sample(answer={"value": "0,44 м"}))["preliminary"]["result"] == "match"
    )
    assert m.preview(sample(internal=True)) is None
    assert m.preview(sample(blocked=True)) is None


def test_package_choices_not_mixed():
    r = sample(
        key="common.payload",
        requirement="не менее 45000 кг",
        unit="кг",
        answer={
            "value": "43 500 кг (с АКБ 564 кВт·ч)",
            "evidence": "45 000 кг (в комплекте с аккумуляторной батареей 420 кВт·ч)",
        },
    )
    assert [(x["battery"], x["result"]) for x in m.preview(r)["variants"]] == [
        ("564 кВт·ч", "mismatch"),
        ("420 кВт·ч", "match"),
    ]
    assert "Разделите" in tc.clarification(r)[1]


def test_motor_is_not_station():
    rows = {
        k: sample(key=k, unit="кВт", name=n, requirement="", answer={})
        for k, n in [
            ("traction.power", "Продолжительная мощность одного двигателя"),
            ("charger.power", "Номинальная мощность на выходе станции"),
        ]
    }
    items = tc.classify(
        [
            (
                "a · B20 → H20 · 11. Тяговые моторы / 牵引电机",
                "Номинальная мощность | 200 кВт",
            ),
            (
                "a · B21 → H21 · 15. Зарядная станция / 充电站",
                "Номинальная выходная мощность | 360 кВт",
            ),
        ],
        rows,
    )
    src.factory(items, rows)
    assert [i["key"] for i in items] == ["traction.power", "charger.power"]
    src.factory(items[:1], {"charger.power": rows["charger.power"]})
    assert not items[0]["key"]


class Model:
    def __init__(self, data):
        self.result = data

    def complete_json(self, prompt, data, **kw):
        assert all(
            v not in data
            for v in ("hello@example.org", "440 мм", "400 мм", "A.xlsx", "АО «Завод»")
        )
        return self.result


def test_suggestion_never_invents_values():
    items = [
        SimpleNamespace(name=n, component="", internal=False, key="", value="400 мм")
        for n in ["Клиренс", "hello@example.org"]
    ]
    rows = {
        "common.clearance": sample(answer={}),
        "private": sample(internal=True, name="АО «Завод»"),
    }
    result = ai.suggest(
        Model(
            {
                "links": [
                    {"source": 0, "field": 0, "name": "Клиренс", "value": "999"},
                    {"source": True, "field": 0, "name": "Клиренс"},
                ]
            }
        ),
        items,
        rows,
        "factory",
    )
    assert result == [{"index": 0, "key": "common.clearance"}]
    assert (
        ai.suggest(
            Model({"links": [{"source": 0, "field": 0, "name": "Выдумка"}]}),
            items,
            rows,
            "factory",
        )
        == []
    )


def test_only_local_numbers_and_decisions():
    row = tc.view(sample())
    result = ai.advice(
        Model(
            {
                "factory": "Поставим 999 мм?",
                "tip": "Запросите схему измерений.",
                "comment": "Всё согласовано",
            }
        ),
        row,
    )
    assert result["ai"] == ["tip"] and "999" not in str(result)
    assert (
        result["source"] == "A.xlsx · H25"
        and "точку замера" in result["texts"]["factory"]
    )
    with pytest.raises(HTTPException):
        ai.advice(Model({"tip": "Поставляем безусловно"}), row)
    qs = ai.questions(
        Model({"questions": [[0, "evidence"], [99, "option"]]}),
        [row, sample(internal=True)],
    )
    assert len(qs) == 1 and "точку замера" in qs[0]["question"]


def test_unconfirmed_not_in_spec():
    pending = tc.view(sample())
    approved = tc.view(
        sample(
            key="x",
            name="Высота",
            requirement="не более 450 мм",
            answer={"value": "440 мм", "confirmed": True},
            decision={"kind": "accept"},
        )
    )
    rows, order = ai.organize(
        Model({"groups": [[1, 1], [0, 0], [0, 1], [99, 3]]}), [pending, approved]
    )
    assert order == {"x": 1}
    content, a, b = ai.workbook(rows, order, 3)
    book = load_workbook(BytesIO(content))
    assert (a, b) == (1, 1)
    assert (
        book.active["D3"].value == "440 мм"
        and book.worksheets[1]["D3"].value == "400 мм"
    )
