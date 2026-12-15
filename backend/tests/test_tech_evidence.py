"""Synthetic examples only. No client documents, approval records or network."""

from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from app.services import (
    tech_drawings,
    tech_grid,
    tech_interpret,
    tech_matching,
    tech_release,
)
from app.services import tech_evidence as ev
from tests.test_api_flow import MGR, H, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def fact(value, **extra):
    return dict(
        key="custom.test",
        name="Габарит",
        unit="мм",
        requirement="не менее 500 мм",
        answer={"value": value, "file": "unit.xlsx", "confirmed": False},
        **extra,
    )


@pytest.mark.parametrize(
    "value",
    [
        "Зависит от условий",
        "Функции требуют уточнения",
        "зависит от конкретных условий эксплуатации",
        "0,91 %",
        "Опция",
        "Возможно при условии установки",
        "TBD",
        "по запросу",
        "选配",
    ],
)
def test_uncertain(value):
    r = fact(value)
    assert tech_interpret.batch_reason(r)
    assert not ev.confirmation_only(r)
    r["answer"]["confirmed"] = True
    assert not tech_grid.eligible(r)


def test_group_rejects_exception_even_via_api(client):  # noqa: F811
    api, url, _, _ = fixture(client)
    pid = url.split("/")[-1]

    def call(n, edits, **kw):
        return client.post(
            api + "/batch/grid",
            headers=H(MGR),
            json=[dict(pid=pid, revision=n, edits=edits, **kw)],
        )

    keys = ["common.width", "common.clearance"]
    _ok(
        call(
            2,
            [
                {"key": k, "factory": v}
                for k, v in zip(keys, ["2200", "Зависит от условий"])
            ],
        )
    )
    assert (
        call(
            3, [{"key": k, "confirm": "phone"} for k in keys], bulk=True, reviewed=True
        ).status_code
        == 409
    )
    p = _ok(client.get(api, headers=H(MGR)))["positions"][0]
    assert p["revision"] == 3
    rows = {r["key"]: r for r in p["data"]["rows"]}
    assert not any(rows[k]["answer"]["confirmed"] for k in keys)
    assert rows[keys[1]]["bulk_reason"]
    assert (
        client.get(url + "/working-spec?revision=2", headers=H(MGR)).status_code == 409
    )
    draft = client.get(url + "/working-spec?revision=3", headers=H(MGR))
    assert draft.status_code == 200
    assert "2200" in str(list(load_workbook(BytesIO(draft.content)).active.values))
    assert (
        client.get(
            url + "/questions/client?revision=3&focus=true", headers=H(MGR)
        ).status_code
        == 422
    )
    book = load_workbook(
        BytesIO(client.get(url + "/rfq?revision=3&follow=true", headers=H(MGR)).content)
    )
    actions = {r[0]: r[12] for r in list(book.active.values)[2:]}
    assert actions[keys[1]].startswith("1") and actions[keys[0]].startswith("2")
    for line in book.active.iter_rows(min_row=3):
        if line[0].value == keys[0]:
            assert line[10].value == "2200" and not line[7].value
            line[8].value = "Лист 1"
            line[9].value = "Да / 是"
    buf = BytesIO()
    book.save(buf)
    response = _ok(
        client.post(
            url + "/answer",
            headers=H(MGR),
            files={"file": ("return.xlsx", buf.getvalue())},
            data={"revision": 3, "follow": True},
        )
    )
    assert [change["key"] for change in response["changes"]] == keys[:1]


def test_measurement_and_ocr_are_not_answers():
    r = fact("2950 мм")
    r["name"] = "Высота разгрузки по шарниру"
    assert tech_matching.preview(r)["result"] == "unknown"
    x = {"name": "Высота разгрузки", "key": r["key"], "value": "2950 мм"}
    ev.links([x], {r["key"]: r})
    assert not x["key"]
    r["name"] = "Высота с поднятым кузовом"
    scan = {"drawing": True, "value": "490 · 3810", "file": "a.xlsx · image.png"}
    tech_drawings.hints([scan], [], {r["key"]: r})
    assert "490" in scan["checks"][0] and r["answer"]["value"] == "2950 мм"


def test_ambiguous_and_unique_links():
    assert ev.incompatible("Высота разгрузки", "Высота по шарниру")
    assert ev.incompatible("Наружный радиус", "Внутренний радиус")
    r = fact("")
    r.pop("answer")
    r["name"] = "Полная эксплуатационная масса"
    a = {"name": "Gross vehicle weight", "value": "4200 kg"}
    ev.links([a], {"custom.a": r, "custom.b": r})
    assert "relatedKey" not in a
    ev.links([a], {"custom.a": r})
    assert a["relatedKey"] == "custom.a" and a["relatedNote"]


def test_profile_grade_and_distinct_fire_zones():
    rows = {
        "common.grade": {
            "name": "Допустимый продольный уклон с полной загрузкой",
            "requirement": "не менее 12°",
        },
        "custom.battery": {
            "name": "Аккумуляторная батарея",
            "requirement": "Автономная система пожаротушения",
        },
        "custom.body": {
            "name": "Система пожаротушения",
            "requirement": "Защита машины",
        },
    }
    data = [
        {"name": "Макс. преодолеваемый уклон, гружёный", "value": "14°"},
        {
            "name": "Тип системы пожаротушения",
            "value": "Устройство в АКБ",
            "relatedKey": "custom.body",
        },
        {
            "name": "Система пожаротушения",
            "value": "Составной ответ",
            "method": "composite",
            "key": "custom.body",
        },
    ]
    ev.links(data, rows)
    assert data[0]["relatedKey"] == "common.grade"
    assert data[1]["relatedKey"] == "custom.battery" and data[1]["relatedNote"]
    assert data[2]["key"] == "custom.body"


def test_conditions_and_combined_power():
    a = fact("Мин.: −18 °C; Макс.: 35 °C")
    text = ev.advisory(
        {
            "requirement": "Влажность. Температура окружающего воздуха от -25 до 45 градусов."
        },
        {"common.ambient": a},
    )
    assert "уже" in text["title"]
    r = fact("Количество на машине: 3; Номинальная мощность: 125 кВт")
    r.update(
        name="Тяговый электрический двигатель",
        unit="",
        requirement="Номинальная мощность – не менее 400 кВт",
    )
    assert "375" in tech_interpret.suggestion(r, {})["text"]
    assert tech_matching.preview(r)["result"] == "unknown"
    r.update(requirement="Не менее 8 часов работы")
    r["answer"]["value"] = "350 кВт·ч"
    assert "автономность" in ev.method(r)


def test_draft_and_release_are_distinct():
    r = fact("480 мм", state="verify", offer=False, contract=False, section="Габариты")
    p = SimpleNamespace(model="Example", qty=1)
    rev = SimpleNamespace(snapshot={"edition": 1, "rows": {r["key"]: r}}, revision=2)
    cases = [(p, rev, [r])]
    draft = tech_release.book(cases, "spec", "demo", "").active
    assert draft["B4"].value == r["name"] and "Не подтверждено" in draft["E4"].value
    assert "Без допуска" in draft["F4"].value
    assert (
        tech_release.book(cases, "spec", "demo", "issued").active["B4"].value
        == "Нет готовых строк"
    )


def test_comment_and_number_format(tmp_path):
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from app.services.tech_sources import office

    w = Workbook()
    w.active.append(["Параметр", "Ед. изм.", "Ответ завода"])
    w.active.append(["КПД", "%", 0.85])
    w.active["C2"].number_format = "0%"
    w.active["C2"].comment = Comment("Только при полной нагрузке", "Test")
    path = tmp_path / "example.xlsx"
    w.save(path)
    details = {}
    lines, _ = office(path, path.name, False, details)
    note = details[lines[0][0]]["note"]
    assert "при полной нагрузке" in note and "Формат Excel" in note


def test_selective_invalidation():
    before = {
        "series": "demo",
        "rows": {
            "battery.energy": fact("500 кВт·ч"),
            "common.payload": fact("22 т", decision={"kind": "accept"}),
            "cab.seat": fact("2", decision={"kind": "accept"}),
        },
    }
    after = deepcopy(before)
    after["rows"]["battery.energy"]["answer"]["value"] = "600 кВт·ч"
    ev.dependencies(before, after)
    assert "decision" not in after["rows"]["common.payload"]
    assert after["rows"]["common.payload"]["dependency_review"]["previous"] == {
        "kind": "accept"
    }
    assert (
        before["rows"]["common.payload"]["decision"]
        and after["rows"]["cab.seat"]["decision"]
    )
