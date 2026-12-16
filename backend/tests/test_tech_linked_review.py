from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

from app.services import tech_linked_review as link
from app.services import tech_profiles
from app.services import technical_case as tc
from app.services.tech_exception_review import exceptions
from app.services.tech_pilot_queue import presentation


def sample():
    rows = {}
    for k, name in [("a", "Вместимость ковша"), ("b", "Объём ковша")]:
        quote = (
            "Объем ковша (по SAE), не менее  м3 | 4,7"
            if k == "a"
            else "Объём ковша (по SAE), не менее м³ | 4.7"
        )
        rows[k] = {
            "key": k,
            "name": name,
            "section": "Машина",
            "unit": "м³",
            "zh": "斗容",
            "requirement": "не менее 4,7 м³" if k == "a" else "≥ 4.7 м3",
            "source": {"file": "internal-" + k + ".doc", "quote": quote},
        }
    rows["a"]["answer"] = {
        "file": "private.xlsx · Лист · B7",
        "origin": "draft",
        "upload": "file1",
        "value": "5 м³",
        "confirmed": False,
        "evidence": "private reference",
    }
    return {
        "profile": "lhd-bev",
        "model": "Demo",
        "edition": 2,
        "round": 1,
        "series": "sample",
        "qty": 1,
        "recipient_name": "Test",
        "rows": rows,
    }


def test_old_analysis_projects_without_write():
    s = sample()
    rows = s["rows"]
    stored = {
        "items": [
            {
                "key": k,
                "name": r["name"],
                "requirement": r["requirement"],
                "value": r.get("answer", {}).get("value", ""),
                "kind": "check",
            }
            for k, r in rows.items()
        ],
        "cache": {"secret": []},
    }
    before = deepcopy((s, stored))
    report = presentation(None, None, SimpleNamespace(snapshot=s), stored)
    assert "cache" not in report
    assert exceptions(stored, rows) == {"a", "b"}
    assert len(report["linkedReview"]) == 1
    findings = {x["key"]: x for x in report["reviewDesk"]["items"]}
    assert findings["b"]["preliminary"] == {
        "value": "5 м³",
        "file": rows["a"]["answer"]["file"],
        "fromKey": "a",
    }
    assert not findings["b"]["approved"] and not findings["b"]["source"]
    assert findings["a"]["request"] != findings["b"]["request"]
    assert before == (s, stored)


@pytest.mark.parametrize(
    "change",
    [
        {"name": "Объём ковша с шапкой"},
        {"requirement": ">4.7 м³"},
        {"requirement": "≤4.7 м³"},
        {"unit": "мм"},
        {"internal": True},
        {"dependency_review": True},
        {"decision": {"kind": "accept"}},
        {"critical": True},
        {"hint": "7 м³"},
        {"blocked": True},
        {"answer": {"confirmation": "Нет / 否"}},
        {"source": {"file": "new", "quote": "Объем ковша, не менее м3 | 4,7"}},
        {"answer": {"value": "9 м³", "origin": "draft", "file": "second"}},
    ],
)
def test_no_transfer(change):
    rows = sample()["rows"]
    rows["b"].update(change)
    assert not link.hints(rows)


@pytest.mark.parametrize(
    "change",
    [
        {"value": "возможно 5 м³"},
        {"file": ""},
        {"origin": "grid"},
        {"evidence": "не подходит"},
        {"confirmation": "Нет / 否"},
        {"value": "5 т"},
    ],
)
def test_reject_untrusted(change):
    rows = sample()["rows"]
    rows["a"]["answer"].update(change)
    assert not link.hints(rows)


def test_supplier_roundtrip():
    s = sample()
    before = deepcopy(s)
    wb = load_workbook(BytesIO(tc.rfq(s, "pid", True)))
    ws = wb["Опросник"]
    assert not any(
        "private" in str(c.value) or "internal-" in str(c.value)
        for sheet in wb
        for row in sheet
        for c in row
    )
    n = next(i for i in range(3, 5) if ws[f"A{i}"].value == "b")
    assert ws[f"K{n}"].value == "5 м³" and ws[f"K{n}"].protection.locked
    assert ws[f"M{n}"].value.startswith("2")
    assert ws[f"H{n}"].value is None
    ws[f"J{n}"] = "Да / 是"
    with pytest.raises(HTTPException, match="Нет новых ответов"):
        tc.inspect(s, "pid", True, tc.save(wb))
    ws[f"I{n}"] = "catalog"
    result = tc.inspect(s, "pid", True, tc.save(wb))
    assert (
        len(result) == 1
        and result[0]["key"] == "b"
        and result[0]["answer"]["confirmed"]
    )
    assert result[0]["answer"]["value"] == "5 м³"
    ws[f"H{n}"] = "4 м³"
    assert tc.inspect(s, "pid", True, tc.save(wb))[0]["answer"]["value"] == "4 м³"
    with pytest.raises(HTTPException):
        tc.inspect(s, "other", True, tc.save(wb))
    ws[f"K{n}"] = "9 м³"
    with pytest.raises(HTTPException, match="подсказка"):
        tc.inspect(s, "pid", True, tc.save(wb))
    assert s == before


def test_form_before_upgrade():
    s = sample()
    old = tc.questionnaire(s, True, unlinked=True)
    assert not old["fields"][1].get("confirm_hint")
    wb = load_workbook(BytesIO(tc.rfq(s, "pid", True)))
    ws = wb.active
    ws["E1"] = tech_profiles.token(old, "pid")
    for n in (3, 4):
        f = next(f for f in old["fields"] if f["key"] == ws[f"A{n}"].value)
        ws[f"K{n}"], ws[f"L{n}"] = f["hint"], f["question"]
        if f["key"] == "b":
            ws[f"H{n}"], ws[f"I{n}"], ws[f"J{n}"] = "6 м³", "new", "Да / 是"
    assert tc.inspect(s, "pid", True, tc.save(wb))[0]["answer"]["value"] == "6 м³"


def test_engineering():
    rows = {
        "site": {
            "requirement": "Температура окружающей среды от -35 до 45 градусов по Цельсию"
        },
        "temp": {
            "name": "Рабочий температурный диапазон",
            "unit": "°C",
            "answer": {"value": "от −20 до +50"},
        },
        "traction.count": {"answer": {"value": "3", "file": "book", "upload": "q"}},
        "motor": {
            "name": "Мощность тягового двигателя",
            "unit": "кВт",
            "requirement": "≥ 390 кВт",
            "answer": {"value": "120 кВт", "file": "book", "upload": "q"},
        },
    }
    results = dict(link.engineering(rows))
    assert "15 °C" in results["temp"][1]
    rows["temp"]["unit"] = ""
    assert "Уточните единицу" in dict(link.engineering(rows))["temp"][1]
    assert results["motor"][0] == "Режим" and "360 кВт" in results["motor"][1]
    rows["traction.count"]["answer"]["upload"] = "another"
    rows["temp"]["unit"] = "°F"
    assert "360" not in dict(link.engineering(rows))["motor"][1]
    assert "temp" not in dict(link.engineering(rows))
    rows["motor"]["name"] = "Пиковая мощность тягового двигателя"
    assert not dict(link.engineering(rows))


def test_alternatives():
    rows = {
        k: {
            "name": "Приводной механизм",
            "source": {"file": "one.doc"},
            "requirement": req,
        }
        for k, req in [("a", "Вариант 1: коробка передач"), ("b", "Вариант 2: без КПП")]
    }
    assert link.links(rows)[0]["members"] == ["a", "b"]
    rows["a"]["source"]["file"] = "other"
    assert not link.links(rows)


def test_wrong_quote_and_other_method():
    rows = sample()["rows"]
    rows["a"]["answer"]["evidence"] = "Объём с шапкой"
    assert not link.hints(rows)
    for row in rows.values():
        row["requirement"] = "не менее 4 м³"
    assert not link.links(rows)
