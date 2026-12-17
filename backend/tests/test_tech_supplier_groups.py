from io import BytesIO

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook
from app.services import tech_grid, tech_interpret, technical_case as tc
from app.services.tech_rfq_groups import YES, TITLE
from tests.test_tech_linked_review import sample
from tests.test_api_flow import H, MGR, CD, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def grouped():
    s = sample()
    for i, r in enumerate(s["rows"].values()):
        r.pop("answer", None)
        r.update(requirement="", hint=f"{5 + i} м³")
    wb = load_workbook(BytesIO(tc.rfq(s, "p", False)))
    wb[TITLE]["E4"] = "Паспорт 2"
    wb[TITLE]["F4"] = YES
    return s, wb


def test_group_and_override():
    s, w = grouped()
    changes = tc.inspect(s, "p", False, tc.save(w))
    assert len(changes) == 2 and all(
        c["answer"]["confirmed"] and c["answer"]["supplier_group"] == "1"
        for c in changes
    )
    w.active["H3"] = "9 м³"
    changes = tc.inspect(s, "p", False, tc.save(w))
    assert (
        changes[0]["answer"]["value"] == "9 м³"
        and not changes[0]["answer"]["confirmed"]
    )
    assert changes[1]["answer"]["confirmed"]
    tc.apply_answer(s, changes, "test.xlsx", "manager")
    assert s["rows"]["b"]["answer"]["supplier_group"] == "1"
    assert not s["rows"]["b"].get("decision")


@pytest.mark.parametrize(
    "cell,value",
    [
        ("E4", None),
        ("F4", None),
        ("C2", "9"),
        ("G2", "b"),
        ("G1", "bad"),
        ("E4", "=1+1"),
    ],
)
def test_wrong_group(cell, value):
    s, w = grouped()
    w[TITLE][cell] = value
    with pytest.raises(HTTPException):
        tc.inspect(s, "p", False, tc.save(w))


@pytest.mark.parametrize(
    "v",
    [
        "牵引电机：2台；单台额定功率：90千瓦；单台峰值功率：130千瓦",
        "Тяговые двигатели: 2 шт.; номинальная мощность каждого: 90 кВт; пиковая мощность каждого: 130 кВт",
    ],
)
def test_components(v):
    r = dict(
        name="Мощность тягового двигателя",
        key="power",
        unit="кВт",
        requirement="≥ 175 кВт",
        answer=dict(value=v, confirmed=True),
    )
    hint = tech_interpret.suggestion(r, {})
    assert (
        "180 кВт" in hint["text"] and "130" in hint["text"] and tc.status(r) == "review"
    )
    r["answer"]["value"] += " или другой вариант"
    assert not tech_interpret.suggestion(r, {})


def test_fact():
    row = dict(
        key="width",
        unit="мм",
        name="Ширина",
        requirement="",
        answer=dict(
            value="2220 мм",
            file="a.xlsx",
            origin="xlsx",
            confirmed=True,
            evidence="Паспорт",
        ),
    )
    assert tech_grid.fact(row)
    for v in ["≤ 12 мм", "12 т", "?", "0", "12 или 14", "12–14 мм"]:
        assert not tech_grid.fact(dict(row, answer=dict(row["answer"], value=v)))
    assert not tech_grid.fact(dict(row, critical=True))


def test_document_and_undo(client):  # noqa: F811
    api, url, *_ = fixture(client)
    pid = url.split("/")[-1]
    h = H(MGR)

    def row():
        return next(
            r
            for r in _ok(client.get(api, headers=h))["positions"][0]["data"]["rows"]
            if r["key"] == "common.width"
        )

    w = load_workbook(BytesIO(_ok_book(client, url, h)))
    n = next(c.row for c in w.active["A"] if c.value == "common.width")
    w.active[f"H{n}"] = "2400 мм"
    w.active[f"I{n}"] = "Паспорт"
    files = {"file": ("demo.xlsx", tc.save(w))}
    token = _ok(
        client.post(url + "/answer", headers=h, files=files, data=dict(revision=2))
    )["token"]
    _ok(
        client.post(
            url + "/answer", headers=h, files=files, data=dict(revision=2, apply=token)
        )
    )
    r = row()
    assert r["source_group"]
    body = dict(
        pid=pid,
        revision=3,
        bulk=True,
        reviewed=True,
        document=r["document"],
        source_id="bad",
        edits=[dict(key=r["key"], confirm="document")],
    )
    assert client.post(api + "/batch/grid", headers=h, json=[body]).status_code == 409
    _ok(
        client.post(
            api + "/batch/grid",
            headers=h,
            json=[dict(body, source_id=r["source_group"])],
        )
    )
    assert row()["batch_match"] and not row()["offer"]
    accept = dict(pid=pid, revision=4, keys=[r["key"]])
    assert (
        client.post(
            api + "/batch/accept", headers=h, json=[dict(accept, facts=True)]
        ).status_code
        == 409
    )
    _ok(client.post(api + "/batch/accept", headers=h, json=[accept]))
    assert row()["offer"]
    undo = [dict(accept, revision=5)]
    assert (
        client.post(api + "/batch/undo-grid", headers=H(CD), json=undo).status_code
        == 409
    )
    _ok(client.post(api + "/batch/undo-grid", headers=h, json=undo))
    assert not row()["offer"] and row()["answer"]["confirmed"]
    assert (
        client.post(api + "/batch/undo-grid", headers=h, json=undo).status_code == 409
    )


def _ok_book(client, url, h):
    result = client.get(url + "/rfq?revision=2", headers=h)
    assert result.status_code == 200, result.text[:100]
    return result.content
