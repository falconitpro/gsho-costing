import pytest

from app.services.offers_service import req_status


@pytest.mark.parametrize("value,requirement,unit,expected", [
    ("1500 мм", "500 мм", "мм", "mismatch"),
    ("не соответствует", "соответствует", "", "mismatch"),
    ("50 А", "50 кВт", "", "unknown"),
    ("50", "50 кВт", "", "unknown"),
    ("5 мВт", "5 МВт", "", "mismatch"),
    ("8,7 м", "не более 8 500 мм", "мм", "mismatch"),
    ("8,5 м", "не более 8 500 мм", "мм", "match"),
    ("8 500", "не более 8 500 мм", "мм", "match"),
    ("4 т", "от 3 до 5 т", "", "match"),
    ("5.1", "5 ± 0,1", "", "match"),
    ("500 ± 50", "500", "", "unknown"),
    ("L5", "L4 / L5", "", "match"),
    ("5", "5,5", "", "mismatch"),
    ("5", ">5", "", "mismatch"),
    ("два мотора по 50 кВт", "50 кВт", "", "unknown"),
    ("", "", "", "unknown"),
])
def test_whole_expression(value, requirement, unit, expected):
    assert req_status(value, requirement, unit) == expected


def test_supplier_column_unit_does_not_inherit_customer_dimension():
    assert req_status("50", "50", "кВт", "А") == "unknown"
