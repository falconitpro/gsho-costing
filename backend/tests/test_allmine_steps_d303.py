"""D-303: «Все мои» — у шагов сделки признак «закрывается в сделке» для согласований; прочие шаги закрываются вручную."""
from __future__ import annotations

from tests.test_api_flow import client, _ok, H, MGR  # noqa: F401


def test_closes_in_deal_flag(client):
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "Шаги D303"}), 201)
    for email in (MGR, "logist@example.com", "cd@example.com", "fd@example.com"):
        for t in _ok(client.get("/api/tasks/my", headers=H(email))):
            if "kind" in t:          # уточнения «Финансов» — не шаги сделки
                continue
            assert "closes_in_deal" in t
            assert t["closes_in_deal"] == ((t.get("block") or "").split(":")[0] in {"visa", "pricing", "negotiation_review", "catalog_approve"})
