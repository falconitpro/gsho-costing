from tests.test_api_flow import client, _ok, H, MGR, LOG
from app.db import SessionLocal
from app.models import Task, DealParticipant
from datetime import date, datetime, timezone


def test_queue_reads_current_sources_and_scope(client):
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    d = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id":cl["id"],"site":"BH-action"}),201)
    uid = _ok(client.get("/api/auth/me", headers=H(LOG)))["id"]
    task = _ok(client.post("/api/work-tasks", headers=H(LOG), json={"title":"BH-own-no-date"}))
    with SessionLocal() as db:
        g = DealParticipant(deal_id=d["id"], user_id=uid, level="view")
        t = Task(deal_id=d["id"], assignee_id=uid, role="logistician", title="BH-scoped", block="visa", due=date.today())
        db.add_all([g,t]); db.commit(); tids=(g.id,t.id)
    def queue():
        return _ok(client.get("/api/workplace/actions?limit=100", headers=H(LOG)))
    r=queue()
    assert len({x["key"] for x in r["items"]}) == len(r["items"])
    assert any(x["source_id"] == task["id"] and x["due_at"] is None for x in r["items"])
    assert any(x["source_id"] == tids[1] and x["required_action"] == "Решение в карточке" for x in r["items"])
    with SessionLocal() as db:
        db.get(DealParticipant,tids[0]).revoked_at=datetime.now(timezone.utc); db.commit()
    assert not any(x["source_id"] == tids[1] for x in queue()["items"])
