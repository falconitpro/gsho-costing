from datetime import date, datetime, timezone

import pytest

from app.services import tech_engineering as eng, tech_sources as src
from app.services.tech_control import efficiency
from app.services.tech_review import scan_lines
from app.services.tech_triage import explain
from app.services.technical_case import classify


@pytest.mark.parametrize(
    "req,value,expected",
    [
        ("указать", "указать", "clarify"),
        ("да, указать количество", "Да", "clarify"),
        ("不小于100", "待确认", "clarify"),
        ("описание", "n/a", "clarify"),
        ("не допускается", "указать", "review"),
        ("только исполнение А", "не подтверждено", "review"),
    ],
)
def test_route(req, value, expected):
    r = dict(
        requirement=req,
        value=value,
        state="review",
        quality=[],
        machine=False,
        unit="",
        name="Состав",
    )
    explain(r)
    assert r["state"] == expected and not r.get("answer")
    r.update(state="review", machine=True)
    explain(r)
    assert r["state"] == "review" and r["category"] == "Источник и перевод"


def test_header_roles():
    table = [
        ["Параметр / 参数", "ТЗ / 客户要求", "Ответ завода / 工厂回复", "单位"],
        ["Высота", "≤3000", "2900", "mm"],
    ]
    for customer, answer, cell in [(True, "≤3000", "B2"), (False, "2900", "C2")]:
        lines, errors = src.table(table, "Лист", customer)
        assert (
            not errors and cell in lines[0][0] and lines[0][1].endswith(answer + " mm")
        )
    table[0][2] = "ТЗ / 工厂回复"
    assert not src.table(table, "Лист", False)[0]
    table[0][2] = "实际值"
    table[0].append("Ответ")
    assert not src.table(table, "Лист", False)[0]


def test_mail_scan_sources():
    text = "Ширина: 2000 мм. Высота: 2100 мм."
    lines, originals = src.prepare([("Письмо · 4", text)])
    assert len(lines) == 2 and originals["Письмо · 4 · часть 2"] == text
    text = "Ширина: 2000 мм; Высота: 2100 мм"
    parsed = scan_lines(dict(value=text, file="ТЗ · стр. 3", name="OCR"), {})
    assert len(parsed) == 2 and parsed[1]["file"].endswith("строка 1 · часть 2")
    assert all(not v["key"] and v["quote"] == text for v in parsed)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("2100 毫米", "match"),
        ("2400 mm", "mismatch"),
        ("待确认", "unknown"),
        ("符合要求", "unknown"),
    ],
)
def test_chinese_free_answer(value, expected):
    rows = {
        "common.width": dict(
            key="common.width",
            name="Ширина",
            section="Габариты",
            unit="мм",
            requirement="не более 2200 мм",
        )
    }
    items = classify([("工厂 · A2 → C2", "整车宽度 | " + value)], rows)
    src.factory(items, rows)
    x = items[0]
    assert (
        x["comparison"] == expected
        and x["quote"].endswith(value)
        and not x.get("confirmed")
    )
    assert bool(x.get("clarification")) == (expected == "unknown")


def test_profiles_and_context():
    s = dict(
        profile="truck-bev",
        rows={
            "a": dict(name="Окно зарядки", requirement="1 ч"),
            "b": dict(name="Перерыв на заправку", requirement="10 мин"),
        },
    )
    eng.extend(s)
    charge = s["rows"]["site.charge_window"]
    assert "site.fuel_window" not in s["rows"]
    assert (
        eng.site_status(charge, "60 мин") == "match"
        and eng.site_status(charge, "61 мин") == "diff"
    )
    charge["answer"] = {"confirmed": True}
    s["rows"]["a"]["requirement"] = "45 мин"
    eng.extend(s)
    assert "answer" not in charge
    s["profile"] = "truck-diesel"
    eng.extend(s)
    assert "site.fuel_window" in s["rows"] and "site.charge_window" not in s["rows"]


def test_passport_variants():
    def card(val, compatible=True):
        return dict(
            same=True,
            compatible=compatible,
            values={
                "x": dict(
                    value=val,
                    eligible=True,
                    prior="match",
                    compare="match",
                    decision="accept",
                    evidence="A2",
                )
            },
        )

    rows = {"x": dict(requirement="не менее 10")}
    assert not eng.rank([card("10", False)], rows)[0]["safe"]
    assert eng.rank([card("10")], rows)[0]["safe"] == ["x"]
    assert all(
        p["conflicts"] == ["x"] and not p["safe"]
        for p in eng.rank([card("10"), card("12")], rows)
    )


def test_days_and_repeats():
    day = date(2026, 12, 14)

    def ev(d, act, **data):
        return (
            datetime(2026, 12, d, tzinfo=timezone.utc),
            "tech_case" if act in ("setup", "draft") else "tech_dispatch",
            act,
            data,
            "p",
        )

    base = dict(recipient="x", factory="Test", sent="2026-12-04", due="2026-12-05")
    log = [
        ev(1, "setup"),
        ev(3, "draft"),
        ev(4, "sent", **base),
        ev(7, "received", **base, end="2026-12-07", cause="factory"),
        ev(9, "sent", recipient="x", sent="2026-12-09", due="2026-12-10"),
    ]
    v = efficiency(log, day)
    assert v["preparation"] == v["response"] == 3
    assert (
        v["late"]
        == v["waiting"]
        == v["repeat"]
        == v["edits"]["draft"]
        == v["reasons"]["factory"]
        == 1
    )
    assert efficiency([], day)["response"] is None
