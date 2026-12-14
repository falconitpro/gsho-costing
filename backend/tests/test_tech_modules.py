from io import BytesIO

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

from app.services import technical_case as tc
from app.services.tech_profiles import PROFILES, preview


@pytest.mark.parametrize("profile", PROFILES)
def test_profiles(profile):
    rows = preview(profile, [])["fields"]
    keys = {r["key"] for r in rows}
    assert "common.model" in keys and len(keys) == len(rows)
    assert all(r["zh"] and r["name"] for r in rows)
    if profile in {"device", "station", "pack"}:
        assert not {"common.turn", "common.payload", "axles.model", "charger.scope"} & keys
    if profile == "lhd-cable":
        assert "cable.reel" in keys and "battery.energy" not in keys
    if profile.startswith("drill-"):
        assert "drill.depth" in keys and "lhd.volume" not in keys


def test_feedback():
    rows = {r["key"]:r for r in preview("station", [])["fields"]}
    s = dict(profile="station", model="Z1", rows=rows, edition=1, round=1, qty=1,
             series="trial", recipient_name="Пилот")
    first = next(iter(rows.values()))
    first.update(answer=dict(value="A", confirmed=True), decision={"kind":"accept"})
    book = load_workbook(BytesIO(tc.rfq(s, "p1", False)))
    ws = book.active
    assert ws.protection.sheet and ws["K3"].protection.locked
    assert all(not ws[c+"3"].protection.locked for c in "HIJ")
    assert book["Готовность 进度"]["B5"].data_type == "f"
    ws["J3"] = "Да / 是"
    ws["H4"], ws["I4"], ws["J4"] = "10", "лист 1", "Да / 是"
    summary = {}
    changes = tc.inspect(s, "p1", False, tc.save(book), summary)
    assert summary["retained"] == summary["added"] == len(changes) == 1
    ws["J3"] = "Нет / 否"
    with pytest.raises(HTTPException) as exc:
        tc.inspect(s, "p1", False, tc.save(book))
    assert exc.value.status_code == 409
    tc.apply_answer(s, changes, "a.xlsx", "test")
    assert first["decision"] and first["answer"]["value"] == "A"
