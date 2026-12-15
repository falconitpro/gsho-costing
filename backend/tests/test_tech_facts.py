from copy import deepcopy

import pytest
from fastapi import HTTPException

from app.services import tech_facts as facts
from app.services import tech_working
from tests.test_api_flow import LOG, MGR, H, _ok, client  # noqa: F401
from tests.test_tech_archive import create_machine
from tests.test_tech_matrix import fixture


@pytest.mark.parametrize(
    ("raw", "target", "expected"),
    [
        ("14 000 кг", "т", "14 т"),
        ("42 т", "кг", "42000 кг"),
        ("90 мин", "ч", "1,5 ч"),
        ("690 Ah", "А·ч", "690 А·ч"),
        ("420 kWh", "кВт·ч", "420 кВт·ч"),
        ("200 kW", "кВт", "200 кВт"),
        ("2 pcs", "шт", "2 шт"),
        ("614.4 V", "В", "614,4 В"),
        ("14–16 т", "кг", ""),
        ("14 кг", "кВт", ""),
        ("12 °", "%", ""),
        ("2 Ah", "кВт·ч", ""),
        ("2 мин", "ч", ""),
    ],
)
def test_units(raw, target, expected):
    assert facts.normalize(raw, target) == expected
    assert facts.unit("кВт / kW") == "кВт"
    assert facts.unit("кВт / с") is None
    assert facts.unit("об/мин / r/min") == "об/мин"


def project(change=None, unavailable=False, blocked=False, saved=None):
    source = "Example.xlsx · Table · B5 → H5"
    value = "14 000 кг"
    primary = {
        "key": "one",
        "name": "Грузоподъёмность",
        "section": "Данные",
        "unit": "кг",
        "requirement": "не менее 14000 кг",
        "answer": {
            "file": source,
            "value": value,
            "origin": "draft",
            "evidence": "Грузоподъёмность | " + value,
        },
    }
    other = {
        **primary,
        "key": "two",
        "name": "Номинальная полезная нагрузка",
        "unit": "т",
        "requirement": "не менее 14",
        "answer": dict(
            primary["answer"], file="Example.xlsx · Table · H5", evidence=""
        ),
    }
    if change:
        change(other)
    data = {
        "rows": {"one": primary, "two": other},
        "recipient": "test",
        "_work_set": saved or {},
    }
    original = deepcopy(data)
    fields = [{}, {}, {}] + [
        {
            "key": r["key"],
            "row": r["key"],
            "title": r["name"],
            "after": r["answer"]["value"],
            "reason": "Черновик · подтвердить источник",
            "state": "review",
            "source": r["answer"]["file"],
        }
        for r in (primary, other)
    ]
    archive = {
        "Example.xlsx": (
            "hash",
            {
                ("Example.xlsx", "Table", "H5"): [
                    (source, "Грузоподъёмность | " + value, "", False)
                ]
            },
        )
    }
    tech_working.project(fields, data, blocked, {} if unavailable else archive)
    assert original == data
    return fields[3:]


def test_single_fact_and_recheck():
    a, b = project()
    assert a["state"] == b["state"] == "draft"
    assert a["fact"] == b["fact"] and a["fact"]["links"][1]["converted"] == "14 т"
    saved = {"one": a["workId"]}
    assert project(saved=saved)[0]["state"] == "working"
    assert (
        project(lambda r: r.update(requirement="не менее 13"), saved=saved)[0]["state"]
        == "draft"
    )
    assert project(unavailable=True)[0]["state"] == "review"
    assert project(blocked=True)[0]["state"] == "review"
    for change in [
        lambda r: r.update(unit="А"),
        lambda r: r.update(name="Масса батареи"),
        lambda r: r.update(decision={"kind": "director"}),
        lambda r: r.update(critical=True),
        lambda r: r["answer"].update(value="15 000 кг"),
        lambda r: r["answer"].update(upload="other"),
        lambda r: r["answer"].update(evidence="Другое | 14 000 кг"),
        lambda r: r.update(requirement="не менее 16"),
    ]:
        assert all(f["state"] == "review" for f in project(change))
    assert (
        project(lambda r: r.update(requirement="не менее 16"))[0]["fact"]["lane"]
        == "diff"
    )


def test_partial_split_and_deviation():
    assert not facts.split("Мощность", "120/240 кВт")
    assert (
        facts.split("Номинальная / пиковая мощность", "120/240 кВт")[1][1] == "240 кВт"
    )
    assert (
        facts.split("Пиковая мощность / длительность", "250 кВт / 60 с")[1][1] == "60 с"
    )
    assert facts.split("Количество на машине", "2, интегрированы в КП")[0][1] == "2"
    for title, req, value, lane in [
        ("Скорость", "не менее 20 км/ч", "18 км/ч", "diff"),
        ("Ремень", "двухточечный втягивающийся", "Трёхточечные", "diff"),
        ("Фары", "4 шт. (20 Вт)", "LED, 4 шт. на раме", "ask"),
        ("Проблесковый маяк", "Оранжевый", "Есть", "ask"),
        ("Огнетушители", "4 шт. по 8 кг", "Есть", "ask"),
    ]:
        r = {"name": title, "requirement": req, "answer": {"value": value}}
        assert facts.classify([r], title, value, facts.split(title, value))[0] == lane


def test_mapping_guard():
    class Model:
        def complete_json(self, prompt, data, **kw):
            assert "private" not in prompt + data
            return {"order": [0, 1], "mapping": [self.pair], "check": "mount"}

    model = Model()
    model.pair = [0, 0]
    parts = [("Количество", "private"), ("Установка", "private")]
    links = [{"name": "Количество двигателей", "requirement": "private"}]
    assert facts.recommend(model, parts, links)["mapping"] == [[0, 0]]
    for pair in [[1, 0], [0, 2], [True, 0], [-1, 0]]:
        model.pair = pair
        with pytest.raises(HTTPException):
            facts.recommend(model, parts, links)


def test_ai_only_indices():
    class Model:
        def complete_json(self, prompt, data, **kw):
            assert "секрет" not in prompt + data
            return {"order": [0, 0], "check": "mode"}

    with pytest.raises(HTTPException):
        facts.recommend(Model(), [("Тип", "секрет"), ("Количество", "42")])


def test_fact_draft_api(client, monkeypatch):  # noqa: F811
    from app.db import SessionLocal
    from app.services import ai_gateway
    from app.services.technical_case import latest

    api, _, a, _ = fixture(client)
    h = H(MGR)
    pid = create_machine(client, api, h, a)
    url = api + "/" + pid
    with SessionLocal() as db:
        rev = latest(db, pid)
        s = deepcopy(rev.snapshot)
        row = s["rows"]["common.width"]
        row.update(name="Количество на машине", unit="шт", requirement="")
        row["answer"].update(
            value="2, интегрированы в КП",
            file="Demo.xlsx · Sheet · B5 → H5",
            evidence="Количество на машине | 2, интегрированы в КП",
        )
        rev.snapshot = s
        db.commit()

    def read():
        plan = _ok(client.get(url + "/calculation", headers=h))
        f = next(x["fact"] for x in plan["fields"] if x.get("fact"))
        return {
            "fact": f["id"],
            "revision": plan["revision"],
            "token": plan["token"],
        }, f

    body, f = read()
    assert f["parts"][0][1] == "2"

    class Fake:
        def complete_json(self, prompt, data, **opts):
            assert "Demo.xlsx" not in data and "КП" not in data
            return {"order": [1, 0], "check": "mount"}

    monkeypatch.setattr(ai_gateway, "llm_for", lambda *args: Fake())
    assert _ok(client.post(url + "/fact-advice", headers=h, json=body))["order"] == [
        1,
        0,
    ]
    assert read()[0] == body
    note = {**body, "values": ["2", "В КП"]}
    assert client.post(url + "/fact-note", headers=H(LOG), json=note).status_code in (
        403,
        404,
    )
    assert (
        client.post(
            url + "/fact-note", headers=h, json=dict(note, token="0" * 64)
        ).status_code
        == 409
    )
    _ok(client.post(url + "/fact-note", headers=h, json=note))
    assert client.post(url + "/fact-note", headers=h, json=note).status_code == 409
    again, updated = read()
    assert updated["saved"] == note["values"]
    with SessionLocal() as db:
        assert latest(db, pid).snapshot["rows"] == s["rows"]
    _ok(client.post(url + "/fact-note", headers=h, json=dict(again, values=[])))
    assert "saved" not in read()[1]
