from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.services import tech_engineering as eng, technical_case as tc
from app.services.tech_consistency import checks
from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def test_handbook():
    data = eng.handbook()
    assert len(data) > 60
    assert all(f["en"] and f["code"] and f["zh"] for f in data)
    bucket = next(f for f in data if f["name"] == "Вместимость ковша")
    assert "斗容" in bucket["aliases"] and set(bucket["profiles"]) == {
        "lhd-bev",
        "lhd-diesel",
        "lhd-cable",
    }
    assert not any("truck" in profile for profile in bucket["profiles"])
    assert checks({"efficiency.motor": {"requirement": "102 %", "unit": "%"}})
    assert not checks({"common.grade": {"requirement": "101 %", "unit": "%"}})
    assert not checks({"common.width": {"requirement": "≥ 0 мм", "unit": "мм"}})
    assert checks({"common.width": {"requirement": "−2 мм", "unit": "мм"}})


@pytest.mark.parametrize(
    "title,limit,key,answer,expected",
    [
        ("Ширина клети", "2,8 м", "lift_width", "2790 мм", "match"),
        ("Грузоподъёмность клети", "17000 кг", "lift_mass", "18 т", "diff"),
        ("Доступная мощность сети", "0,25 МВт", "power", "251 кВт", "diff"),
        ("Доступная мощность сети", "250 кВА", "power", "230 кВт", "review"),
        ("Уклон маршрута", "15 %", "grade", "12 %", "diff"),
        ("Уклон маршрута", "15 °", "grade", "18 %", "review"),
        ("Ширина выработки", "3,8–4,2 м", "width", "3990 мм", "review"),
        ("Доступный расход воздуха", "20 м³/с", "air", "20 м³/с", "match"),
    ],
)
def test_site(title, limit, key, answer, expected):
    s = {
        "profile": "lhd-diesel" if key == "air" else "lhd-bev",
        "rows": {"x": {"name": title, "requirement": limit}},
    }
    eng.extend(s)
    r = s["rows"]["site." + key]
    r["answer"] = {"value": answer, "confirmed": False}
    assert tc.status(r) == "verify" and eng.site_report(s)[0]["margin"] is None
    r["answer"]["confirmed"] = True
    assert tc.status(r) == expected
    assert eng.site_report(s)[0]["risk"] == (expected == "diff")
    r["decision"] = {"kind": "accept"}
    s["rivals"] = {"b": {"values": {r["key"]: {"answer": "old"}}}}
    s["rows"]["x"]["requirement"] = "Изменение"
    eng.extend(s)
    assert (
        not s["rivals"]["b"]["values"] and not r.get("answer") and not r.get("decision")
    )
    s["rows"]["x"]["internal"] = True
    eng.extend(s)
    assert list(s["rows"]) == ["x"]


def test_multiple_routes_and_profiles():
    s = {
        "profile": "lhd-diesel",
        "rows": {
            "grid": dict(name="Доступная мощность сети", requirement="10 кВт"),
            "a": dict(name="Ширина выработки", requirement="2 м"),
            "b": dict(name="Ширина выработки", requirement="3 м"),
        },
    }
    eng.extend(s)
    assert "site.power" not in s["rows"]
    assert eng.site_status(s["rows"]["site.width"], "2500 мм") == "review"
    assert len(eng.site_report(s)) == 2


def test_no_cross_model_or_ambiguous_prefill():
    keys = ["safe", "critical", "occupied", "old", "ambiguous", "diff"]
    rows = {k: dict(requirement="5") for k in keys}
    rows["critical"]["critical"] = True
    rows["occupied"]["hint"] = "existing"
    data = [
        dict(
            same=same,
            values={
                k: dict(
                    value="5",
                    eligible=True,
                    decision="accept",
                    prior="match",
                    compare="match",
                    evidence="A",
                )
                for k in keys
            },
        )
        for same in (False, True, True)
    ]
    data[1]["values"]["ambiguous"]["value"] = "6"
    for p in data:
        p["values"]["diff"]["compare"] = "diff"
        p["values"]["old"]["prior"] = "diff"
    ranked = eng.rank(data, rows)
    assert ranked[0]["same"] and ranked[0]["safe"] == ["safe"]
    assert not ranked[-1]["same"] and not ranked[-1]["safe"]


def test_previous_questionnaire_is_read_only_until_extension(client, monkeypatch):  # noqa: F811
    api, url, _, _ = fixture(client)
    h = H(MGR)
    with monkeypatch.context() as old:
        old.setattr(eng, "extend", lambda s: None)
        _ok(
            client.post(
                url,
                headers=h,
                json=dict(
                    action="requirements",
                    revision=2,
                    items=[dict(name="Ширина клети", value="3 м")],
                ),
            )
        )
    _ok(
        client.post(
            url,
            headers=h,
            json=dict(
                action="draft",
                revision=3,
                items=[dict(key="common.width", value="3200 мм", file="Обмер")],
            ),
        )
    )
    previous = _ok(client.get(api, headers=h))["positions"][0]
    assert (
        previous["revision"] == 4
        and len(previous["data"]["engineering"]["site"][0]["keys"]) == 1
    )
    body = dict(action="site_questions", revision=4, terms=True)
    _ok(client.post(url, headers=h, json=body))
    assert client.post(url, headers=h, json=body).status_code == 409
    assert client.post(url, headers=h, json={**body, "revision": 5}).status_code == 409
    current = _ok(client.get(api, headers=h))["positions"][0]["data"]
    rows = {r["key"]: r for r in current["rows"]}
    assert current["edition"] == previous["data"]["edition"] + 1
    assert "site.lift_width" in rows and not rows["site.lift_width"].get("answer")
    assert rows["common.width"]["answer"]["value"] == "3200 мм"


def test_trace_and_site_api(client):  # noqa: F811
    api, url, _, _ = fixture(client)
    h = H(MGR)
    assert _ok(client.get(api + "/handbook", headers=h))
    raw = "Размеры выработок: высота 3 100 мм, ширина 4 200 мм; температура воздуха +25…+30 °C, в тупиковых выработках — до +50 °C"
    _ok(
        client.post(
            url,
            headers=h,
            json=dict(
                action="requirements",
                revision=2,
                items=[dict(name="Условия эксплуатации", value=raw)],
            ),
        )
    )
    preview = _ok(client.get(url + "/rfq-preview?revision=3", headers=h))
    site = [f for f in preview["fields"] if f["key"].startswith("site.")]
    assert len(site) == 3 and all(f["zh"] and f["why"] and not f["hint"] for f in site)
    _ok(
        client.post(
            url,
            headers=h,
            json=dict(
                action="draft",
                revision=3,
                items=[
                    dict(key="site.width", value="4300 мм", file="Обмер", quote="=A1")
                ],
            ),
        )
    )
    _ok(
        client.post(
            url,
            headers=h,
            json=dict(
                action="confirm",
                revision=4,
                terms=True,
                keys=["site.width"],
                note="Обмер",
            ),
        )
    )
    data = _ok(client.get(api, headers=h))["positions"][0]["data"]
    assert next(x for x in data["engineering"]["site"] if x["risk"])["margin"] == "-100"
    assert any(x["requirement"] == raw for x in data["rows"])
    assert data["engineering"]["groups"][0]["keys"][-1] == "site.width"
    status = _ok(client.get(api + "/release/status", headers=H(CD)))
    assert status["canTrace"] and not status["variants"]
    assert (
        client.get(api + "/release/trace?token=wrong", headers=H(CD)).status_code == 409
    )
    r = client.get(api + "/release/trace?token=" + status["token"], headers=H(CD))
    assert r.status_code == 200
    ws = load_workbook(BytesIO(r.content)).active
    assert not any(c.data_type == "f" for row in ws for c in row)
    line = next(row for row in list(ws.values)[4:] if row[4] == "4300 мм")
    assert (
        line[6] == "Не сверено" and line[8] is None and "Ограничения объекта" in line[9]
    )
