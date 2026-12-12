from datetime import date, timedelta

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Deal, NotificationLog, User, Task
from app.services import tech_tasks
from app.core.workflow import DealStatus
from app.services.deal_service import check_overdue_tasks
from tests.test_api_flow import client, H, MGR, FD, CD, _ok  # noqa: F401


def test_assignment_flow(client):
    mgr = H(MGR)
    customer = _ok(client.get("/api/refs/clients", headers=mgr))[0]
    did = _ok(client.post("/api/deals", headers=mgr, json={"client_id": customer["id"], "site": "Test M"}), 201)["id"]
    root = "/api/deals/" + did
    api = root + "/technical"

    def overview():
        return _ok(client.get(api, headers=mgr))

    def tasks(who):
        return [t for t in _ok(client.get("/api/tasks/my", headers=H(who))) if t["deal_id"] == did and t["block"] == "tech_register"]

    def patch(groups, who=MGR, **data):
        return client.post(api + "/batch/tracking", headers=H(who), json=dict(groups=groups, **data))

    with SessionLocal() as db:
        fd, cd = [db.scalar(select(User.id).where(User.email == email)) for email in (FD, CD)]
    initial = overview()
    assert fd in initial["register"]["people"] and cd in initial["register"]["people"]
    factory = initial["factories"][0]["id"]
    groups = []
    for i in range(2):
        pid = _ok(client.post(root + "/positions", headers=mgr, json=dict(factory_id=factory, machine_type="ПДМ",
                  model="TestM" + str(i), qty=1, unit_price=1, currency="CNY")), 201)["id"]
        url = api + "/" + pid
        _ok(client.post(url, headers=mgr, json=dict(action="setup", revision=0, profile="lhd-diesel", recipient=factory, details=dict(brand="Test", site="A", country="CN"))))
        _ok(client.post(url, headers=mgr, json=dict(action="requirements", revision=1, items=[{"key":"common.width","value":"2500 мм"}])))
        groups.append(dict(pid=pid, revision=2, keys=["common.width"]))
    due = (date.today() - timedelta(days=2)).isoformat()
    assert patch(groups, assignee_id="unknown", due=due).status_code == 422
    assert patch(groups, assignee_id=fd).status_code == 422
    assert patch([groups[0], dict(groups[1], revision=1)], assignee_id=fd, due=due).status_code == 409
    assert not tasks(FD)
    _ok(patch(groups, assignee_id=fd, assignee="Подмена", due=due))
    task, = tasks(FD)
    assert task["due"] == due and task["title"].endswith(": 2") and "register=mine" in task["url"]
    assert task["closes_in_deal"] and not task["can_close"]
    assert client.post("/api/tasks/" + task["id"] + "/done", headers=H(FD), json={}).status_code == 409
    with SessionLocal() as db:
        rows = db.scalars(select(NotificationLog).where(NotificationLog.deal_id == did, NotificationLog.event == "tech_register")).all()
        assert len(rows) == 1 and rows[0].channel == "app" and rows[0].user_id == fd
        check_overdue_tasks(db)
        check_overdue_tasks(db)
        db.flush()
        assert len(db.scalars(select(NotificationLog).where(NotificationLog.deal_id == did, NotificationLog.event == "tech_late")).all()) == 1
        db.rollback()
    with SessionLocal() as db:
        deal = db.get(Deal, did)
        deal.status = DealStatus.CD_APPROVAL
        tech_tasks.transition(db, deal, "draft")
        db.flush()
        assert db.get(Task, task["id"]).done_at is not None
        deal.status = DealStatus.REWORK
        tech_tasks.transition(db, deal, "cd_approval")
        db.flush()
        assert len(db.scalars(select(Task).where(Task.deal_id == did, Task.block == "tech_register", Task.done_at.is_(None))).all()) == 1
        db.rollback()
    for g in groups:
        g["revision"] += 1
    assert patch(groups, FD, due="2030-01-01").status_code == 403
    assert patch(groups, FD, assignee_id=cd).status_code == 403
    _ok(patch(groups, FD, stage="work", note="Проверяю"))
    assert [t["id"] for t in tasks(FD)] == [task["id"]]
    for g in groups:
        g["revision"] += 1
    _ok(patch(groups[:1], assignee_id=cd))
    groups[0]["revision"] += 1
    assert patch(groups, FD, stage="done").status_code == 403
    assert tasks(FD)[0]["title"].endswith(": 1") and len(tasks(CD)) == 1
    _ok(patch(groups[1:], FD, stage="done"))
    assert not tasks(FD)
    groups[1]["revision"] += 1
    _ok(patch(groups[1:], stage="open"))
    assert tasks(FD)[0]["id"] != task["id"]
    _ok(patch(groups[:1], assignee_id=""))
    assert not tasks(CD)
    _ok(client.post(api + "/" + groups[1]["pid"], headers=mgr, json=dict(action="requirements", revision=6,
                      items=[{"key":"common.width","value":"2700 мм"}])))
    assert not tasks(FD)
    groups[0]["revision"] += 1
    _ok(patch(groups[:1], team="Продажи", due=""))
    groups[0]["revision"] += 1
    assert patch(groups[:1], routing={"Продажи": fd}, due=due).status_code == 409
    manager = overview()["register"]["me"]
    _ok(patch(groups[:1], routing={"Продажи": manager}, due=due))
    assert len(tasks(MGR)) == 1
    groups[0]["revision"] += 1
    assert patch(groups[:1], routing={"Продажи": manager}, due=due).status_code == 409
    _ok(patch(groups[:1], stage="done"))
    assert not tasks(MGR)
