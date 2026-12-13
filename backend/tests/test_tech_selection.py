from copy import deepcopy
from io import BytesIO

from app.services.tech_selection import compare_bids, shortlist
from openpyxl import load_workbook

from tests.test_api_flow import MGR, H, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


def test_shortlist_api(client):  # noqa: F811
    h = H(MGR)
    _, old, a, _ = fixture(client)
    wb = load_workbook(BytesIO(client.get(old + "/rfq?revision=2", headers=h).content))
    for cells in list(wb.active.rows)[2:]:
        value = {
            "common.width": "2350 мм",
            "common.model": "Alpha",
            "id.maker": a["name"],
        }.get(cells[0].value)
        if value:
            cells[7].value = value
            cells[8].value = "Обмер"
            cells[9].value = "Да / 是"
    out = BytesIO()
    wb.save(out)

    def upload(token=""):
        return _ok(
            client.post(
                old + "/answer",
                headers=h,
                data={"revision": 2, "apply": token},
                files={"file": ("answer.xlsx", out.getvalue())},
            )
        )

    upload(upload()["token"])
    api, url, _, _ = fixture(client)
    assert client.get(url + "/shortlist?revision=1", headers=h).status_code == 409
    result = _ok(client.get(url + "/shortlist?revision=2", headers=h))
    assert result["required"] == 1
    number = _ok(client.get(old.split("/technical")[0], headers=h))["number"]
    candidate = next(c for c in result["candidates"] if c["number"] == number)
    assert candidate["matches"][0]["value"] == "2350 мм" and not candidate["deviations"]
    assert candidate["id"] == a["id"] and "price" not in candidate
    assert _ok(client.get(api, headers=h))["positions"][0]["revision"] == 2
    assert all(
        c["number"] != number
        for c in _ok(client.get(old + "/shortlist?revision=3", headers=h))["candidates"]
    )


def test_priority_and_scope():
    def passport(fid, width):
        def field(v):
            return {
                "answer": {"value": v, "confirmed": True, "evidence": "лист 2"},
                "unit": "мм",
                "requirement": "",
                "name": "Ширина",
            }

        return {
            "recipient": fid,
            "manufacturer": fid,
            "model": "Alpha",
            "site_base": {"maker": fid},
            "rows": {
                "common.model": field("Alpha"),
                "id.maker": field(fid),
                "common.width": field(width),
            },
        }

    current = {
        "rows": {
            "common.width": {
                "name": "Ширина",
                "requirement": "не более 2500 мм",
                "unit": "мм",
                "critical": True,
            },
            "custom.1": {"name": "Частное условие", "requirement": "да", "unit": ""},
        }
    }
    factories = {"a": "A", "b": "B"}
    hist = [
        (passport("a", "2700 мм"), "new", 3),
        (passport("a", "2100 мм"), "old", 2),
        (passport("b", "2400 мм"), "b", 1),
        (passport("hidden", "2400 мм"), "hidden", 0),
    ]
    result = shortlist(current, hist, factories)["candidates"]
    assert [r["number"] for r in result] == ["b", "new"]
    assert result[1]["critical"] == 1 and result[0]["unknown"] == 1
    hist[2][0]["rows"]["common.width"]["answer"]["confirmed"] = False
    assert len(shortlist(current, hist, factories)["candidates"]) == 1


def test_commercial_deltas():
    a = {
        "price": {"currency": "CNY", "basis": "FCA", "amount": 105},
        "term": {"value": 90, "unit": "calendar_days"},
        "stats": {"matched": 4},
    }
    b = deepcopy(a)
    b["price"]["amount"] = 100
    b["term"]["value"] = 100
    b["stats"]["matched"] = 6

    def delta():
        return compare_bids(deepcopy([a, b]), 3)[1]["delta"]

    assert delta() == {"cost": -15, "time": 10, "unit": "кал. дн.", "matched": 2}
    b["term"]["unit"] = "working_days"
    b["price"]["currency"] = "USD"
    assert delta() == {"matched": 2, "incomparable": True}
    b["price"].update(currency="CNY", basis="EXW")
    assert "cost" not in delta()
    a["price"] = b["price"] = None
    assert delta() == {"matched": 2}
