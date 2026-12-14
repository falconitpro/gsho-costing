import pytest
from app.services.offers_service import req_status
from app.services.tech_quality import diagnose, question


@pytest.mark.parametrize("v,r,expected", [
    ("是", "да", "match"), ("No", "да", "mismatch"), ("Да, кроме", "yes", "unknown"),
    ("14 t", "не менее 14 000 кг", "match"), ("7.0 m³", "7 м3", "match"),
    ("12 Ah", "12 kWh", "unknown"), ("1.2 kV", "не более 1100 В", "mismatch"),
])
def test_units(v, r, expected):
    assert req_status(v, r) == expected


def test_anomalies():
    for value in ("1O0", "8,,5", "мм", "=A12"):
        assert diagnose({"name": "Ширина", "value": value, "unit": "мм"}, True)
    assert question({"state": "match", "key": "a", "cross": "Конфликт"})[0] == "source"
    assert "клеть" in question({"state": "diff", "name": "Ширина"})[1]
