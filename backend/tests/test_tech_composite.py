from io import BytesIO

from app.services import tech_composite as c
from openpyxl import load_workbook

from tests.test_api_flow import MGR, H, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def parts():
    return [
        {"name": name, "value": value, "file": f"a.xlsx · Узлы · H{i}"}
        for i, (name, value) in enumerate(zip(c.AXLES, ["A", "F100", "B", "R200"]), 1)
    ]


def test_axles():
    rows = {"axles.model": {"name": "Мосты"}}
    src = parts()
    (x,) = c.collect(src[::-1], rows)
    assert x["value"] == "Передний мост: A F100; задний мост: B R200"
    assert x["file"].count("a.xlsx") == 4 and not x["chosen"]
    reasons = {}
    assert not c.collect(src[:-1], rows, reasons)
    assert "модель заднего моста" in reasons["axles.model"]
    assert not c.collect([*src, src[1]], rows, reasons)
    assert "Несколько ответов" in reasons["axles.model"]
    assert not c.collect([*src, {**src[-1], "value": "XX"}], rows)
    for change in [
        {"value": "нет данных"},
        {"internal": True},
        {"file": "b.xlsx · Узлы · H2"},
        {"fromScan": True},
    ]:
        assert not c.collect([*src[:-1], {**src[-1], **change}], rows)
    for change in [
        {"answer": {"value": "старое"}},
        {"decision": {"kind": "reject"}},
        {"blocked": True},
    ]:
        assert not c.collect(src, {"axles.model": {**rows["axles.model"], **change}})
    assert (
        c.designation(
            {
                "key": "axles.model",
                "answer": {
                    "file": "a",
                    "value": "; ".join(i["name"] + ": " + i["value"] for i in src),
                },
            }
        )
        == x["value"]
    )


def test_manual_and_accept(client):  # noqa: F811
    api, url, _, _ = fixture(client)
    h = H(MGR)

    def command(rev, action, code=200, **fields):
        result = client.post(
            url, headers=h, json={"action": action, "revision": rev, **fields}
        )
        assert result.status_code == code, result.text

    def read():
        data = _ok(client.get(api, headers=h))["positions"][0]["data"]
        return {r["key"]: r for r in data["rows"]}

    command(
        2,
        "draft",
        items=[
            {"key": "id.maker", "value": "Factory A", "file": "a.xlsx"},
            {"key": "common.width", "value": "2400 мм", "file": "a.xlsx · A1"},
        ],
    )
    command(
        3,
        "manual_hint",
        items=[
            {"key": "id.brand", "value": "Brand B"},
            {"key": "id.maker", "value": "Plant A"},
        ],
    )
    rows = read()
    assert (
        rows["id.maker"]["answer"]["value"] == "Factory A"
        and rows["id.maker"]["hint"] == "Plant A"
    )
    assert not rows["id.brand"].get("answer") and rows["id.brand"]["manual_by"]
    book = load_workbook(
        BytesIO(client.get(url + "/rfq?revision=4", headers=h).content)
    )
    assert any(
        r[0].value == "id.brand" and r[10].value == "Brand B" and not r[7].value
        for r in list(book.active.rows)[2:]
    )
    command(4, "manual_hint", 422, items=[{"key": "common.width", "value": ""}])
    command(
        4,
        "verify_accept",
        409,
        kind="accept",
        keys=["id.maker", "common.width"],
        terms=True,
    )
    assert rows["common.width"]["fast"]
    command(4, "verify_accept", kind="accept", keys=["common.width"], terms=True)
    assert read()["common.width"]["offer"]
    command(5, "manual_hint", 409, items=[{"key": "common.width", "value": "1000"}])
    command(4, "manual_hint", 409, items=[{"key": "id.brand", "value": "B"}])


def test_no_shortcut_for_discrepancies():
    row = {
        "key": "common.width",
        "unit": "мм",
        "requirement": "не менее 440 мм",
        "answer": {"origin": "draft", "file": "x.xlsx", "value": "400 мм"},
    }
    assert not c.fast(row)
    row["answer"]["value"] = "450 мм"
    assert c.fast(row)
    assert not c.fast(
        {**row, "answer": {**row["answer"], "evidence": "Опция по заказу"}}
    )
    assert not c.fast({**row, "critical": True})
    assert not c.fast({**row, "answer": {**row["answer"], "confirmation": "Нет / 否"}})
