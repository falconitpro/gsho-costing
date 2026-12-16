from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.services import technical_case as tc


def clearance(value="400", confirmed=True):
    return dict(key="clearance", unit="мм", requirement="не менее 440 мм",
                answer=dict(value=value, confirmed=confirmed))


@pytest.mark.parametrize("confirmed", [False, True])
def test_match_is_not_an_approval(confirmed):
    row = clearance("440", confirmed)
    before = deepcopy(row)
    result = tc.view(row)
    axes = result["axes"]
    assert axes["factory"]["status"] == ("confirmed" if confirmed else "draft")
    assert axes["compliance"]["result"] == "match"
    assert axes["compliance"]["preliminary"] is not confirmed
    assert axes["resolution"]["kind"] == "pending"
    assert not result["offer"] and not result["contract"]
    assert row == before


@pytest.mark.parametrize("kind", ["offer", "agreed"])
def test_approval_does_not_remove_difference(kind):
    row = clearance()
    s = dict(rows={"clearance": row}, round=0)
    cmd = SimpleNamespace(keys=["clearance"], kind=kind, terms=True, note="")
    tc.decide(s, cmd, "Test", True)
    axes = tc.view(row)["axes"]
    assert axes["compliance"]["result"] == "mismatch"
    assert axes["factory"]["value"] == "400"
    assert axes["resolution"]["authority"] == "director"
    assert axes["resolution"]["contract"] == (kind == "agreed")
    tc.apply_answer(s, [dict(key="clearance", answer=clearance("450")["answer"])], "a.xlsx", "Test")
    new = tc.view(row)["axes"]
    assert new["resolution"]["kind"] == "pending"
    assert new["compliance"]["result"] == "match"


@pytest.mark.parametrize("value,expected", [("", "unavailable"), ("400", "mismatch")])
def test_director_value_never_becomes_factory_value(value, expected):
    row = clearance(value, False)
    row["decision"] = dict(kind="director", final="450", terms=True)
    axes = tc.view(row)["axes"]
    assert axes["factory"]["value"] == value
    assert axes["compliance"]["result"] == expected
    assert axes["resolution"]["value"] == "450"
    assert not axes["resolution"]["contract"]
    assert axes["resolution"]["authority"] is None


def test_denial_and_no_limit():
    row = clearance("", False)
    row["answer"]["confirmation"] = "Нет / 否"
    assert tc.view(row)["axes"]["factory"]["status"] == "denied"
    assert tc.view(dict(clearance(), requirement=""))["axes"]["compliance"]["result"] == "no_requirement"
    assert tc.view(dict(clearance(), blocked=True))["axes"]["compliance"]["result"] == "excluded"


def test_consent_without_contract_and_recheck():
    from app.services.tech_release import deviations
    from fastapi import HTTPException
    row = dict(clearance(), name="Клиренс")
    s = dict(rows={"clearance": row}, round=0)
    cmd = SimpleNamespace(keys=["clearance"], kind="offer", terms=True, note="Согласовано на встрече",
                          materiality="Существенное", client_method="Устно")
    with pytest.raises(HTTPException):
        tc.decide(s, cmd, "Менеджер", False)
    tc.decide(s, cmd, "КД", True)
    item = deviations([tc.view(row)])[0]
    assert item["method"] == "Устно" and item["offer"] and not item["contract"]
    assert item["level"] == "Существенное" and item["assessed"] and cmd.note not in str(item)
    cmd.kind = "agreed"
    tc.decide(s, cmd, "КД", True)
    assert deviations([tc.view(row)])[0]["contract"]
    tc.apply_answer(s, [dict(key="clearance", answer=clearance("390")["answer"])], "а.xlsx", "Ответ")
    item = deviations([tc.view(row)])[0]
    assert not item["method"] and not item["offer"] and not item["contract"] and not item["assessed"]


def test_retrofit_is_not_factory_compliance():
    row = clearance()
    row["decision"] = dict(kind="local", final="450", stamp="v1", option="1")
    axes = tc.view(row, {"1": {"stamp": "v1"}})["axes"]
    assert axes["compliance"]["result"] == "mismatch"
    assert axes["resolution"]["value"] == "450"
    assert tc.view(row)["axes"]["resolution"]["value"] is None
