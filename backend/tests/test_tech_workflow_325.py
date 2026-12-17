from copy import deepcopy

import pytest
from fastapi import HTTPException

from app.services import (
    technical_case as tc,
    tech_linked_review as links,
    tech_release as release,
)
from tests.test_tech_linked_review import sample


@pytest.mark.parametrize(
    "left,right",
    [
        ("Уровень шума на месте водителя", "Уровень вибрации на месте водителя"),
        ("Выключатель массы снаружи", "Выключатель двигателя снаружи"),
        ("Объем ковша с шапкой", "Объем ковша"),
        ("Температура окружающего воздуха", "Температура воздуха"),
    ],
)
def test_different_subject(left, right):
    assert links.different_subject(left.lower(), right.lower())
    assert links.different_subject(right.lower(), left.lower())
    assert not links.different_subject(left.lower(), left.lower())


def test_related_is_navigation_only():
    rows = dict(
        a=dict(
            name="Макс. преодолеваемый уклон, груженый",
            answer=dict(value="20%", file="demo H8", origin="draft", confirmed=False),
        ),
        b=dict(name="Допустимый продольный уклон", requirement="10°"),
        c=dict(name="Допустимый продольный уклон", internal=True),
    )
    original = deepcopy(rows)
    hints = links.related_sources(rows)
    assert list(hints) == ["b"] and hints["b"][0]["key"] == "a"
    assert rows == original
    rows["a"]["answer"]["evidence"] = "Вариант по запросу"
    assert not links.related_sources(rows)
    rows["a"]["answer"].pop("evidence")
    rows["a"]["answer"]["confirmation"] = "Нет / 否"
    assert not links.related_sources(rows)


def test_disappearing_source_keeps_history():
    s = sample()
    links.draft_links(s, ["b"], "Тест")
    changed = deepcopy(s)
    del changed["rows"]["a"]
    links.invalidate_links(s, changed)
    assert changed["rows"]["b"]["previous"] == s["rows"]["b"]["answer"]


def test_reuse_keeps_proof_not_approval():
    snapshot = sample()
    original = deepcopy(snapshot)
    with pytest.raises(HTTPException):
        links.draft_links(snapshot, ["b", "a"], "Тест")
    assert snapshot == original
    links.draft_links(snapshot, ["b"], "Тест")
    row = snapshot["rows"]["b"]
    assert row["answer"]["file"] == original["rows"]["a"]["answer"]["file"]
    assert row["answer"]["value"] == "5 м³"
    assert not row["answer"]["confirmed"] and not tc.view(row)["offer"]
    with pytest.raises(HTTPException):
        links.draft_links(snapshot, ["b"], "Тест")
    changed = deepcopy(snapshot)
    changed["rows"]["a"]["answer"]["value"] = "7 м³"
    links.invalidate_links(snapshot, changed)
    assert "answer" not in changed["rows"]["b"]
    assert changed["rows"]["b"]["previous"]["value"] == "5 м³"
    independent = deepcopy(snapshot)
    independent["rows"]["b"]["answer"]["confirmed"] = True
    independent["rows"]["a"]["answer"]["value"] = "8 м³"
    links.invalidate_links(snapshot, independent)
    assert independent["rows"]["b"]["answer"]["confirmed"]


@pytest.mark.parametrize(
    "req,val,expected",
    [
        ("≤ 2500 мм", "2,56 м", "Выше максимума на 2,4%"),
        ("≥ 500 мм", "0,4 м", "Ниже минимума на 20%"),
        ("≥ 0 мм", "-1 мм", ""),
        ("≤ 200 мм", "300–400 мм", ""),
        ("< 200 мм", "200 мм", ""),
        ("≤ 2500 мм", "2200 мм", ""),
    ],
)
def test_relative_boundary(req, val, expected):
    row = tc.view(
        dict(
            key="common.width",
            name="Ширина",
            unit="мм",
            requirement=req,
            answer=dict(value=val, confirmed=False),
        )
    )
    assert release.difference(row, val) == expected
    if expected:
        item = release.deviations([row])[0]
        assert not item["confirmed"] and not item["offer"] and not item["contract"]
        assert item["difference"] == expected
