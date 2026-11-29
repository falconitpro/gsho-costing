"""D-219: прежний вид отключается 5.12.2026; ЗГД может перенести дату; браузер сообщает вид сотрудника."""
from datetime import date, timedelta

from tests.test_api_flow import client, _ok, H  # noqa: F401
from scripts.seed import TEST_LOGIN as GD

MGR = "manager@example.com"


def test_legacy_ui_policy(client):  # noqa: F811
    from app.core import clock
    from app.db import SessionLocal
    from app.services import ui_mode
    with SessionLocal() as db:
        assert ui_mode.policy(db, date(2026, 12, 4))["legacy_allowed"] is True
        assert ui_mode.policy(db, date(2026, 12, 5))["legacy_allowed"] is False
    me = _ok(client.get("/api/auth/me", headers=H(MGR)))
    assert "legacy_allowed" in me["ui"]
    # вид сотрудника — видит ЗГД, менеджер список не получает и дату не меняет
    _ok(client.post("/api/ui-mode/report", headers=H(MGR), json={"mode": "legacy"}))
    assert client.get("/api/ui-mode", headers=H(MGR)).status_code == 403
    assert client.put("/api/ui-mode", headers=H(MGR), json={"legacy_until": "2026-12-10"}).status_code == 403
    r = _ok(client.get("/api/ui-mode", headers=H(GD)))
    assert any(u["mode"] == "legacy" for u in r["users"])
    # перенос даты и «отключить сейчас» (дата в прошлом = сегодня)
    later = clock.today() + timedelta(days=10)
    r = _ok(client.put("/api/ui-mode", headers=H(GD), json={"legacy_until": later.isoformat()}))
    assert r["legacy_until"] == later.isoformat() and r["legacy_allowed"] is True
    r = _ok(client.put("/api/ui-mode", headers=H(GD), json={"legacy_until": "2020-01-01"}))
    assert r["legacy_until"] == clock.today().isoformat() and r["legacy_allowed"] is False
    assert _ok(client.get("/api/auth/me", headers=H(MGR)))["ui"]["legacy_allowed"] is False
    _ok(client.put("/api/ui-mode", headers=H(GD), json={"legacy_until": "2026-12-05"}))
