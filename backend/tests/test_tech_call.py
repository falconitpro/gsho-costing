from app.services import (
    tech_composite,
    tech_release,
)
from app.services import tech_interpret as ti
from app.services import technical_case as tc
from tests.test_api_flow import CD, MGR, H, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def test_group_call_with_revision_and_undo(client):  # noqa: F811
    api, url, _, _ = fixture(client)
    pid = url.split("/")[-1]
    h = H(MGR)
    keys = ["common.width", "common.clearance"]

    def save(n, edits, code=200, **kw):
        result = client.post(
            api + "/batch/grid",
            headers=h,
            json=[dict(pid=pid, revision=n, edits=edits, **kw)],
        )
        assert result.status_code == code, result.text

    def read():
        data = _ok(client.get(api, headers=h))["positions"][0]["data"]
        return {x["key"]: x for x in data["rows"]}

    def undo(n, who=MGR, subset=None):
        return client.post(
            api + "/batch/undo-grid",
            headers=H(who),
            json=[{"pid": pid, "revision": n, "keys": subset or keys}],
        ).status_code

    save(2, [{"key": k, "factory": v} for k, v in zip(keys, ["2600", "410"])])
    edits = [{"key": k, "confirm": "phone"} for k in keys]
    save(3, edits, 422)
    save(3, edits, 422, bulk=True)
    save(3, edits, 409, bulk=True, reviewed=True, document="other.xlsx")
    save(3, edits, bulk=True, reviewed=True, call="one", contact="Тест")
    rows = read()
    assert rows[keys[0]]["state"] == "diff"
    for k in keys:
        assert rows[k]["answer"]["confirmed"] and rows[k]["answer"]["contact"] == "Тест"
        assert not rows[k]["offer"] and not rows[k]["contract"]
    assert undo(4, CD) == 409
    assert undo(4, subset=keys[:1]) == 409
    assert undo(4) == 200
    assert not read()[keys[0]]["answer"]["confirmed"]
    assert undo(4) == 409
    save(5, [{"key": keys[0], "defer": True}], call="one")
    assert read()[keys[0]]["follow_call"]["call"] == "one"
    save(6, edits, 409, bulk=True, reviewed=True)
    save(6, [edits[0]], call="one")
    assert not read()[keys[0]].get("follow_call")


def test_suggestions_are_not_machine_capability():
    row = {
        "key": "position.x",
        "name": "Мощность тягового двигателя",
        "unit": "кВт",
        "requirement": "не менее 430",
        "answer": {
            "value": "200 кВт",
            "file": "a.xlsx · Motors · H153",
            "confirmed": True,
        },
    }
    count = {
        "answer": {"file": "a.xlsx · Motors · H151", "value": "2, интегрированы в КП"}
    }
    rows = {"traction.count": count}
    assert "2 × 200 = 400" in ti.suggestion(row, rows)["text"]
    assert tc.status(row) == "review"
    assert not tc.view(row)["offer"]
    count["answer"]["file"] = "b.xlsx · Motors · H151"
    assert "400" not in ti.suggestion(row, rows)["text"]
    assert not ti.suggestion(dict(row, name="Мощность одного тягового двигателя"), rows)
    body = {
        "key": "truck.volume",
        "requirement": "не менее 22,0 м³",
        "unit": "м³",
        "answer": {
            "value": "21 м³",
            "evidence": "Опционально доступны кузова объёмом от 20 до 22 [м³]",
        },
    }
    assert ti.suggestion(body, {})["proposal"] == "22 м³"
    assert not ti.suggestion(dict(body, requirement="не менее 23 м³"), {})
    assert ti.batch_reason(body)
    assert body["answer"]["value"] == "21 м³"


def test_short_label_for_offer_only():
    value = "; ".join(
        k + ": " + v for k, v in zip(tech_composite.AXLES, ["Kessler", "D106"] * 2)
    )
    row = {
        "key": "axles.model",
        "answer": {"file": "a.xlsx", "value": value, "confirmed": True},
        "offer": True,
        "contract": True,
    }
    assert tech_release.values(row) == (
        value,
        "Передний и задний мосты: Kessler D106",
        value,
    )
    assert (
        tech_release.values(dict(row, decision={"final": "Собственное значение"}))[1]
        == "Собственное значение"
    )
    row["answer"]["value"] += "; Исключение: только по запросу"
    assert not tech_composite.concise(row)
    assert ti.batch_reason(row)


def test_related_drafts_and_separate_uploads():
    from app.services import tech_matching as matching

    power = {
        "key": "custom.p",
        "name": "Тяговый электрический двигатель · ТЗ",
        "requirement": "Номинальная мощность – не менее 430 кВт",
        "unit": "",
    }
    body = {"key": "truck.volume", "name": "Кузов", "requirement": "не менее 22 м³"}
    motor = {
        "name": "Номинальная мощность",
        "key": "traction.power",
        "component": "11. Тяговые моторы",
        "value": "200 кВт",
    }
    volume = {
        "name": "Номинальный объём ковша",
        "key": "",
        "value": "21 м³",
        "note": "Опционально доступны кузова объёмом от 20 до 22 [м³]",
    }
    matching.related([motor, volume], {r["key"]: r for r in (power, body)})
    assert motor["relatedKey"] == power["key"] and motor["key"] == "traction.power"
    assert volume["relatedKey"] == body["key"] and not volume["key"]
    power["answer"] = {"value": motor["value"], "file": "test.xlsx", "upload": "a"}
    count = {"answer": {"value": "2", "file": "test.xlsx", "upload": "b"}}
    assert matching.preview(power)["result"] == "unknown"
    assert ti.document(power) != ti.document(count)
    assert "400" not in ti.suggestion(power, {"traction.count": count})["text"]
    count["answer"]["upload"] = "a"
    assert "400" in ti.suggestion(power, {"traction.count": count})["text"]
