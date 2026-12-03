"""D-248: шум и скорость — автозакрытие задач прежних этапов, разовая чистка, защита от дублей уведомлений, кэш рабочего места."""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import date

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import TEST_LOGIN as GD, run as seed  # noqa: E402

H = lambda e: {"X-Dev-User": e}  # noqa: E731
MGR = "manager@example.com"
T = uuid.uuid4().hex[:6]


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:600])
    return r.json() if r.content else None


def _deal(client):
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    return _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": f"D248-{T}-{uuid.uuid4().hex[:4]}"}), 201)["id"]


def test_transition_closes_stale_stage_tasks(client):
    from app.core.workflow import DealStatus, TransitionResult
    from app.db import SessionLocal
    from app.models import AuditLog, Deal, Task
    from app.services.deal_service import apply_transition
    did = _deal(client)
    with SessionLocal() as db:
        deal = db.get(Deal, did)
        deal.status = DealStatus.APPROVED
        kp = Task(deal_id=did, role="manager", title="Отправить КП клиенту", block="kp", due=date(2026, 1, 1))
        visa = Task(deal_id=did, role="gd", title="Виза: ЗГД", block="visa", due=date(2026, 1, 1))
        contract = Task(deal_id=did, role="manager", title="Проект контракта", block="contract", due=date(2026, 1, 1))
        stage = Task(deal_id=did, role="logistician", title="Этап исполнения", block=f"stage:{uuid.uuid4()}", due=date(2026, 1, 1))
        db.add_all([kp, visa, contract, stage])
        db.commit()
        apply_transition(db, deal, TransitionResult(status=DealStatus.KP_SENT, audit="КП отправлено"), None)
        db.commit()
        for t in (kp, visa, contract, stage):
            db.refresh(t)
        assert kp.done_at is not None and visa.done_at is not None          # этапные задачи прежних статусов закрыты
        assert contract.done_at is None and stage.done_at is None           # задачи исполнения не трогаем
        log = db.scalars(select(AuditLog).where(AuditLog.deal_id == did, AuditLog.action == "tasks_autoclosed")).all()
        assert len(log) == 1 and "Отправить КП клиенту" in log[0].before["tasks"]
        for t in (contract, stage):                                         # не оставляем открытых задач другим тестам (сводка менеджера)
            t.done_at = t.created_at
        db.commit()


def test_same_status_keeps_tasks(client):
    from app.core.workflow import DealStatus, TransitionResult
    from app.db import SessionLocal
    from app.models import Deal, Task
    from app.services.deal_service import apply_transition
    did = _deal(client)
    with SessionLocal() as db:
        deal = db.get(Deal, did)
        deal.status = DealStatus.FD_VISA
        visa = Task(deal_id=did, role="fd", title="Виза: ФД", block="visa", due=date(2026, 1, 1))
        db.add(visa)
        db.commit()
        apply_transition(db, deal, TransitionResult(status=DealStatus.GD_VISA, audit="виза ФД"), None)   # виза → виза: блок ещё актуален
        db.commit()
        db.refresh(visa)
        assert visa.done_at is None
        visa.done_at = visa.created_at
        db.commit()


def test_stale_cleanup_preview_and_close(client):
    from app.core.workflow import DealStatus
    from app.db import SessionLocal
    from app.models import Deal, Task
    did = _deal(client)
    with SessionLocal() as db:
        db.get(Deal, did).status = DealStatus.LOST
        t = Task(deal_id=did, role="cd", title=f"Назначить цену {T}", block="pricing", due=date(2026, 1, 1))
        db.add(t)
        db.commit()
        tid = t.id
    assert client.get("/api/tasks/stale", headers=H(MGR)).status_code == 403
    assert client.post("/api/tasks/stale/close", headers=H(MGR)).status_code == 403
    prev = _ok(client.get("/api/tasks/stale", headers=H(GD)))
    assert any(x["id"] == tid for x in prev["items"]) and prev["by_block"].get("pricing", 0) >= 1
    res = _ok(client.post("/api/tasks/stale/close", headers=H(GD)))
    assert res["closed"] >= 1
    with SessionLocal() as db:
        assert db.get(Task, tid).done_at is not None
    assert not any(x["id"] == tid for x in _ok(client.get("/api/tasks/stale", headers=H(GD)))["items"])


def test_notify_skips_identical_unread(client):
    from app.db import SessionLocal
    from app.models import Deal, NotificationLog, User
    from app.services.deal_service import notify
    did = _deal(client)
    with SessionLocal() as db:
        u = db.scalar(select(User).where(User.email == MGR))
        deal = db.get(Deal, did)
        text = f"Проверка дублей {T}"
        q = select(NotificationLog).where(NotificationLog.user_id == u.id, NotificationLog.text == text, NotificationLog.channel == "app")
        notify(db, deal, u.id, "task", None, text)
        notify(db, deal, u.id, "task", None, text)
        db.commit()
        rows = db.scalars(q).all()
        assert len(rows) == 1
        notify(db, deal, u.id, "task", None, text + " (другое)")          # другой текст — отдельное уведомление
        rows[0].read_at = rows[0].at                                       # прочитано → повтор снова приходит
        db.commit()
        notify(db, deal, u.id, "task", None, text)
        db.commit()
        assert len(db.scalars(q).all()) == 2


def test_workplace_cache(client, monkeypatch):
    from app.api import workplace as wp
    monkeypatch.setattr(wp, "CACHE_TTL", 60.0)
    wp.drop_cache()
    a = _ok(client.get("/api/workplace", headers=H(GD)))
    b = _ok(client.get("/api/workplace", headers=H(GD)))
    assert a["cached"] is False and b["cached"] is True
    assert _ok(client.get("/api/workplace?fresh=1", headers=H(GD)))["cached"] is False
    m = _ok(client.get("/api/workplace", headers=H(MGR)))               # кэш у каждого свой
    assert m["cached"] is False
    e1 = _ok(client.get("/api/workplace/executive", headers=H(GD)))
    e2 = _ok(client.get("/api/workplace/executive", headers=H(GD)))
    assert e1["cached"] is False and e2["cached"] is True
    wp.drop_cache()
    assert _ok(client.get("/api/workplace", headers=H(GD)))["cached"] is False
    assert _ok(client.get("/api/workplace", headers=H(GD)))["cached"] is True
    _ok(client.put("/api/notifications/settings", headers=H(MGR), json={"digest": False}))   # любая успешная запись в API сбрасывает кэш
    assert _ok(client.get("/api/workplace", headers=H(GD)))["cached"] is False
