from io import BytesIO
import pytest
from fastapi import HTTPException
from openpyxl import load_workbook
from app.services.tech_follow import restore, workbook


def test_separate_questions():
    a = dict(name="Ширина", unit="мм", requirement="=C1", question=["source",""], clientCheck="Проверить",
             answer={"value":"НЕ ПОКАЗЫВАТЬ"}, hint="Внутри")
    b = dict(name="Модель", unit="", requirement="", question=["factory",""], key="model")
    for dest, expected in [("client","Ширина"),("factory","Модель")]:
        ws = load_workbook(BytesIO(workbook([a,b,dict(b, internal=True)],dest,"M1",4))).active
        assert ws.max_row == 3 and ws["A3"].value == expected
        assert "НЕ ПОКАЗЫВАТЬ" not in str(list(ws.values))
        assert ws["C3"].data_type != "f"


def test_restore_one():
    old = {"rows":{"a":{"decision":{"kind":"alternative"}}}}
    new = {"rows":{"a":{"decision":{"kind":"offer"}}}}
    restore(new, old, ["a"])
    assert new == old
    with pytest.raises(HTTPException):
        restore(new, old, ["a"])
