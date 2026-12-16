from io import BytesIO

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

from app.services import tech_profiles, technical_case as tc, client_intake


@pytest.mark.parametrize("profile", tech_profiles.PROFILES)
def test_first_request_explicit_confirmation(profile):
    rows = {r["key"]: r for r in tech_profiles.preview(profile, [])["fields"]}
    rows["common.model"]["hint"] = "TEST-1"
    s = dict(profile=profile, model="TEST-1", rows=rows, edition=1, round=0, qty=1,
             series="demo", recipient_name="Завод")
    b = load_workbook(BytesIO(tc.rfq(s, "test", False)))
    ws = b.active
    n = next(c.row for c in ws["A"] if c.value == "common.model")
    assert ws[f"K{n}"].value == "TEST-1" and "确认" in ws[f"L{n}"].value
    def no_answers():
        with pytest.raises(HTTPException) as error:
            tc.inspect(s, "test", False, tc.save(b))
        assert error.value.detail == "Нет новых ответов"
    no_answers()
    ws[f"J{n}"] = "Да / 是"
    no_answers()
    ws[f"I{n}"] = "Паспорт, стр. 1"
    changes = tc.inspect(s, "test", False, tc.save(b))
    assert len(changes) == 1 and changes[0]["answer"]["confirmed"]
    assert changes[0]["answer"]["value"] == "TEST-1"
    ws[f"H{n}"] = "TEST-2"
    assert tc.inspect(s, "test", False, tc.save(b))[0]["answer"]["value"] == "TEST-2"
    old = tc.questionnaire(s, False, classic=True)
    ws["E1"] = tech_profiles.token(old, "test")
    ws[f"L{n}"] = ""
    ws[f"H{n}"] = ""
    no_answers()
    ws[f"H{n}"] = "TEST-3"
    assert tc.inspect(s, "test", False, tc.save(b))[0]["answer"]["value"] == "TEST-3"


def test_lift_terminology():
    rows = [{"name": "Грузоподъёмность платформы", "value": "2000 кг"},
            {"name": "Высота подъёма", "value": "6 м"}]
    assert [r["field"] for r in client_intake.canon(rows, "lift")] == ["lift.load", "lift.height"]
