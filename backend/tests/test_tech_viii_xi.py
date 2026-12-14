from datetime import timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.core.clock import today
from app.services import tech_engineering, tech_profiles
from app.services import technical_case as tc
from app.services.tech_bounds import compare
from app.services.tech_preview import interpret
from tests.test_api_flow import CD, FD, GD, MGR, H, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


@pytest.mark.parametrize("profile", tech_profiles.PROFILES)
def test_round_trip_all_profiles(profile):
    fields = tech_profiles.preview(profile, [])["fields"]
    rows = {r["key"]: r for r in fields}
    assert len(rows) == len(fields)
    assert all(
        r["zh"] and r["name"] and tech_engineering.ENGLISH[r["key"]] for r in fields
    )
    assert {"common.docs", "common.maintenance", "common.transport"} <= rows.keys()
    assert ("lhd.suspension" in rows) == profile.startswith("lhd")
    assert ("truck.density" in rows) == profile.startswith("truck")
    assert ("drill.flush" in rows) == profile.startswith("drill")
    assert ("cable.section" in rows) == (profile == "lhd-cable")
    s = {
        "profile": profile,
        "model": "Trial",
        "rows": rows,
        "edition": 1,
        "round": 0,
        "qty": 2,
        "series": "check",
        "recipient_name": "Test",
    }
    b = load_workbook(BytesIO(tc.rfq(s, "trial", False)))
    for i in range(3, len(rows) + 3):
        b.active[f"H{i}"] = str(i)
        b.active[f"I{i}"] = "page " + str(i)
        b.active[f"J{i}"] = "Да / 是"
    result = tc.inspect(s, "trial", False, tc.save(b))
    assert len(result) == len(rows)
    for item in result:
        answer = item["answer"]
        assert (
            answer["confirmed"] and b.active["A" + answer["value"]].value == item["key"]
        )


def test_safe_preview_language():
    for a, b in [
        ("Соответствует", "да"),
        ("4×4", "4x4"),
        ("DANA C270", "тип DANA C270"),
        ("±42,5°", "±42,5°"),
    ]:
        assert interpret(a, b, "")[0] == "match"
    for a, b in [
        ("Соответствует", "2"),
        ("DANA D82", "DANA D8"),
        ("2 спереди, 2 сзади", "указать количество"),
    ]:
        assert interpret(a, b, "")[0] == "unknown"
    assert interpret("2 шт.", "указать количество", "шт")[0] == "fact"
    assert compare("Соответствует", "да", "")[0] != "match"
    assert compare("不小于 230 мм", "не ниже 200", "мм")[0] == "match"
    assert compare("at most 0.2 м", "не выше 199", "мм")[0] == "unknown"
    assert compare("200 кг", "не выше 300 мм", "мм")[0] == "unknown"


def test_board_and_journal(client):  # noqa: F811
    api, url, _, _ = fixture(client)
    pid = url.split("/")[-1]
    endpoint = "/api/technical-control"
    for actor in (MGR, FD):
        assert client.get(endpoint, headers=H(actor)).status_code == 403

    def item(actor=GD):
        data = _ok(client.get(endpoint, headers=H(actor)))
        return next(r for r in data["items"] if r["pid"] == pid)

    def post(code=200, who=MGR, **values):
        res = client.post(url + "/dispatch", headers=H(who), json={**form, **values})
        assert res.status_code == code, res.text
        return res.json()

    def tasks():
        return [
            x
            for x in _ok(client.get("/api/tasks/my", headers=H(MGR)))
            if x["block"] == "tech_reply:" + pid
        ]

    assert item(CD)["card"] == "active" and not item()["dispatch"]
    day = today()
    form = {
        "revision": 2,
        "action": "sent",
        "day": (day - timedelta(days=3)).isoformat(),
        "due": (day - timedelta(days=1)).isoformat(),
        "confirmed": True,
    }
    post(403, FD)
    post(409, revision=1)
    post(422, confirmed=False)
    post(422, day=day.isoformat())
    sent = post()
    post(409)
    r = item()
    assert r["replyLate"] and r["dispatch"]["id"] == sent["id"]
    (task,) = tasks()
    assert not task["can_close"] and task["tab"] == "technique"
    assert (
        client.post(
            "/api/tasks/" + task["id"] + "/done", headers=H(MGR), json={}
        ).status_code
        == 409
    )
    post(409, previous=sent["id"])
    post(
        422,
        action="received",
        previous=sent["id"],
        day=(day + timedelta(days=1)).isoformat(),
    )
    done = post(action="received", previous=sent["id"], day=day.isoformat())
    assert not tasks() and not item()["replyLate"] and done["end"] == day.isoformat()
    assert _ok(client.get(api, headers=H(MGR)))["positions"][0]["revision"] == 2
    again = post(previous=done["id"])
    post(action="cancel", previous=again["id"])
    assert not tasks() and item()["dispatch"]["action"] == "cancel"
    from app.db import SessionLocal
    from app.models import Position

    with SessionLocal() as db:
        db.get(Position, pid).qty += 1
        db.commit()
    assert item()["card"] == "stale" and not item()["confirmed"]


def test_radius_and_language_boundaries():
    from app.services.tech_consistency import checks
    from app.services.tech_intake import proposals

    rows = {r["key"]: r for r in tech_profiles.preview("lhd-bev", [])["fields"]}
    rows["common.inner_turn"]["requirement"] = "3 м"
    rows["common.turn"]["requirement"] = "2999 мм"
    assert "common.inner_turn" in checks(rows)
    rows["common.turn"]["requirement"] = "3500 мм"
    assert not checks(rows)

    def match(name):
        return proposals([{"name": name, "value": "1", "quote": "1", "key": ""}], rows)[
            0
        ]["key"]

    assert match("外转弯半径") == "common.turn"
    assert match("inside turning radius") == "common.inner_turn"
    assert match("ширина клети") == ""
    assert match("Пиковая мощность двигателя") != "diesel.power"


@pytest.mark.parametrize(
    "scenario",
    [
        "large",
        "multi",
        "offer",
        "retrofit",
        "new",
        "rival",
        "edition",
        "replace",
        "battery",
        "partial",
    ],
)
def test_document_boundaries(scenario):
    from types import SimpleNamespace as NS
    from zipfile import ZipFile

    from docx import Document

    from app.services import tech_release as release

    cases = []
    for i in range(3 if scenario == "multi" else 1):
        p = NS(id=f"item-{i}", model=f"Test-{i}", qty=i + 1)
        s = {
            "edition": 2 if scenario == "edition" else 1,
            "recipient_name": "New maker"
            if scenario in ("replace", "rival")
            else "Trial",
        }
        keys = (
            ["battery.energy", "battery.usable"]
            if scenario == "battery"
            else ["common.width"]
        )
        if scenario == "large":
            keys = [str(n) for n in range(168)]
        data = []
        for key in keys:
            row = {
                "key": key,
                "name": "Param " + key,
                "unit": "",
                "section": "Test",
                "requirement": "100",
                "answer": {
                    "value": "102",
                    "confirmed": scenario != "partial",
                    "evidence": "INTERNAL_EVIDENCE",
                },
            }
            kind = {"offer": "offer", "retrofit": "local"}.get(scenario, "agreed")
            if scenario != "partial":
                row.update(decision={"kind": kind})
            if scenario == "retrofit":
                row["decision"].update(option="opt", stamp="ok", final="102 + GST")
            data.append(tc.view(row, {"opt": {"stamp": "ok"}}))
        cases.append((p, NS(snapshot=s, revision=3), data))
    # Подготовка черновика не выпускает незакрытые условия.
    content = release.packet(cases, "full", {"deal": "Trial", "kp": {}})
    with ZipFile(BytesIO(content)) as package:
        assert len(package.namelist()) == 14 + 2 * (len(cases) - 1)
        for path in package.namelist():
            file = BytesIO(package.read(path))
            if path.endswith(".docx"):
                doc = Document(file)
                text = (
                    " ".join(p.text for p in doc.paragraphs)
                    + " "
                    + " ".join(
                        c.text for t in doc.tables for row in t.rows for c in row.cells
                    )
                )
            else:
                wb = load_workbook(file, read_only=True)
                text = str([list(sheet.values) for sheet in wb])
            assert "INTERNAL_EVIDENCE" not in text
            if path.endswith("contract.xlsx"):
                assert ("Param " in text) == (scenario not in ("offer", "partial"))
                if scenario == "retrofit":
                    assert "102 + GST" in text
                if scenario == "large":
                    assert "Param 167" in text
            if "Заводу/" in path:
                assert "GST" not in text
