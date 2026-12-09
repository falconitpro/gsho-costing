import pytest
from app.services.model_prices import Schedule, calculate


QTY = {"ACY307G": 7, "AJK320C": 3, "AJK315H": 4}


def plan():
    return {"prices": {k: {"unit": n} for k, n in zip(QTY, [100, 200, 300])}}


def test_target_one_and_all():
    p = plan()
    p["prices"]["AJK320C"].update(count=1, discount={"kind": "percent", "value": 10})
    rows = calculate(Schedule(**p), QTY)
    assert sorted((r["qty"], r["unit"]) for r in rows if r["position_id"] == "AJK320C") == [(1, 180), (2, 200)]
    assert sum(r["amount"] for r in rows) == 2480
    for kind, value, total in [("amount", 140, 2340), ("percent", 10, 2232), ("amount", 1, 2479)]:
        rows = calculate(Schedule(**p, discount={"kind": kind, "value": value}), QTY)
        assert round(sum(r["amount"] for r in rows), 2) == total
        assert sum(r["qty"] for r in rows) == 14
        if value == 140:
            assert {r["unit"] for r in rows} == {90, 190, 170, 290}


def test_invalid_discount():
    p = plan()
    with pytest.raises(ValueError):
        calculate(Schedule(**p, discount={"kind":"amount", "value":1401}), QTY)
    with pytest.raises(ValueError):
        calculate(Schedule(**p), {"ACY307G":7})
