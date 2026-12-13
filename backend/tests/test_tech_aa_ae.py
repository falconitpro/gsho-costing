import pytest
from app.services import tech_intake as ti
from app.services import tech_sources as src
from app.services import technical_case as tc
from app.services.tech_consistency import checks
from app.services.tech_next import recommend
from app.services.tech_preflight import issues
from app.services.tech_profiles import preview
from app.services.tech_review import review, scan_lines


def fields():
    return {r["key"]: r for r in preview("lhd-bev", [])["fields"]}


def test_mail_full_quote_and_decimal():
    rows = fields()
    raw = (
        "Транспортная длина 8800 мм, ширина машины 2350 мм; номинальная нагрузка ≥5,5 т"
    )
    lines, originals = src.prepare([("Письмо", raw)])
    items = ti.proposals(tc.classify(lines, rows), rows)
    src.annotate(items, originals, rows)
    assert [i["key"] for i in items] == [
        "common.length",
        "common.width",
        "common.payload",
    ]
    assert all(i["quote"] == raw for i in items)
    assert items[-1]["value"] == "≥5,5 т"
    assert len(src.prepare([("x", "Ширина 2500 мм, с зеркалами; уточнить")])[0]) == 1
    assert src.prepare([("x", "Клиренс, мм: 250")])[0][0][1] == "Клиренс: 250 мм"


def test_profile_aliases_and_objects():
    rows = fields()
    values = [
        "Rated payload: 5 т",
        "整车宽度: 2200 мм",
        "Body capacity: 12 м³",
        "Транспортная ширина машины для штрека: 2500 мм",
        "Статус поставщика: дилер",
    ]
    items = ti.proposals(tc.classify([("a", v) for v in values], rows), rows)
    review(items, rows)
    assert [i["key"] for i in items] == ["common.payload", "common.width", "", "", ""]
    assert items[3]["route"].startswith("Условия объекта") and items[4]["internal"]
    assert not any(i.get("suggestions") for i in items[2:])
    factory = tc.classify([("b", "usable battery energy: 110 кВт·ч")], rows)
    src.factory(factory, rows)
    assert factory[0]["key"] == "battery.usable" and not factory[0].get("confirmed")


def test_ocr_leading_units():
    text = "| Ширина MM не более 2256 |\nКлиренс MM от 250 |\nШирина клети MM не более 3100 |"
    a, b, c = scan_lines({"file": "doc", "name": "стр. 1", "value": text}, fields())
    assert a["quote"] == text.splitlines()[0] and a["value"] == "не более 2256 MM"
    assert not a["key"] and a["suggestions"][0]["key"] == "common.width"
    assert not b["key"] and b["suggestions"][0]["key"] == "common.clearance"
    assert not c.get("suggestions")


def test_cross_checks_invalidate_review():
    rows = fields()
    a, b = "battery.usable", "battery.energy"
    rows[a]["requirement"] = "210 кВт·ч"
    rows[b]["requirement"] = "200"
    flags = issues(rows)
    assert set(flags) == {a, b}
    rows[a]["checked"] = flags[a]
    assert set(issues(rows)) == {b}
    rows[b]["requirement"] = "201"
    assert a in issues(rows)
    rows[b]["requirement"] = "240"
    assert not issues(rows)


@pytest.mark.parametrize(
    "gross,expected",
    [
        ("16500 кг", False),
        ("16,52 т", False),
        ("17 т", True),
        ("не более 17 т", False),
        ("10–15 т", False),
        ("17 кВт", False),
        ("около 17 т", False),
    ],
)
def test_weight(gross, expected):
    rows = fields()
    for key, value in zip(
        ("common.curb_mass", "common.payload", "common.gross_mass"),
        ("11 т", "5500 кг", gross),
    ):
        rows[key]["answer"] = {"value": value, "confirmed": True}
    assert bool(checks(rows, True)) == expected
    assert not checks(rows)
    rows["common.payload"]["answer"]["confirmed"] = False
    assert not checks(rows, True)


def test_inconsistent_matches_not_recommended_for_bulk():
    rows = fields()
    for key, value in (("traction.power", "240"), ("traction.peak", "220")):
        rows[key].update(requirement=value, answer={"value": value, "confirmed": True})
    flags = checks(rows, True)
    assert set(flags) == {"traction.power", "traction.peak"}
    data = [dict(tc.view(rows[k]), cross=warning) for k, (warning, _) in flags.items()]
    data[0]["decision"] = {"kind": "accept"}
    assert all(r["state"] == "match" for r in data)
    tasks = recommend(data, {}, 0)
    assert set(tasks[0]["keys"]) == set(flags)
    assert all(t["code"] != "match" for t in tasks)
    rows["traction.peak"]["internal"] = True
    assert not checks(rows, True)


def test_group_decision_requires_individual_review_even_for_director():
    from types import SimpleNamespace

    from fastapi import HTTPException

    rows = fields()
    for key, value in (("battery.energy", "150"), ("battery.usable", "220")):
        rows[key].update(requirement=value, answer={"value": value, "confirmed": True})
    cmd = SimpleNamespace(
        keys=["battery.usable", "battery.energy"], kind="accept", note="", terms=True
    )
    with pytest.raises(HTTPException) as error:
        tc.decide({"rows": rows}, cmd, "КД", True)
    assert error.value.status_code == 409
    assert not any(row.get("decision") for row in rows.values())
    cmd.keys = ["battery.energy"]
    tc.decide({"rows": rows}, cmd, "КД", True)
    assert rows["battery.energy"]["decision"]["kind"] == "accept"
