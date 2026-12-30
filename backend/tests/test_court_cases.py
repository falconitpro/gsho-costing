"""Синтетическое досье, без передачи материалов внешнему ИИ."""

import os
from datetime import timedelta
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

if not os.environ.get("DATABASE_URL"):
    pytest.skip("Нужна тестовая база", allow_module_level=True)

from app.main import app
from app.core import clock
from app.db import SessionLocal
from app.models import CourtEntry, NotificationLog, User
from app.services import ai_gateway
from app.services.court_control import remind, access
from scripts.seed import run as seed

BASE = "/api/legal/courts"
LAW = {"X-Dev-User": "lawyer@example.com"}
FD = {"X-Dev-User": "fd@example.com"}
GD = {"X-Dev-User": "evgeniy@dobrov.pro"}


@pytest.fixture()
def client():
    seed()
    with TestClient(app, headers=LAW) as c:
        yield c


def create(c, **kw):
    me = c.get(BASE).json()["me"]
    data = dict(
        owner=me,
        subject="Синтетическое дело",
        opponent="Тест",
        number=str(uuid4()),
        **kw,
    )
    res = c.post(BASE, json=data)
    assert res.status_code == 200, res.text
    return BASE + "/" + res.json()["id"]


def test_visibility_and_versions(client):
    c = client
    path = create(c, privacy="Особый")
    assert c.get(path, headers=GD).status_code == 404
    assert c.get(path, headers=FD).status_code == 404
    card = c.get(path).json()["card"]
    assert (
        c.post(
            BASE + "?cid=" + path.split("/")[-1], json={**card, "privacy": "Обычный"}
        ).status_code
        == 200
    )
    assert c.post(BASE + "?cid=" + path.split("/")[-1], json=card).status_code == 409
    file = c.post(path + "/files", files={"file": ("a.txt", b"first")}).json()["id"]
    other = create(c)
    assert (
        c.post(
            other + "/files", files={"file": ("b.txt", b"x")}, data={"previous": file}
        ).status_code
        == 404
    )
    assert (
        c.post(
            path + "/files",
            files={"file": ("b.txt", b"second")},
            data={"previous": file},
        ).status_code
        == 200
    )
    assert [r["version"] for r in c.get(path).json()["entries"]] == [1, 2]
    assert c.get(path + "/files/" + file).content == b"first"
    assert c.get(path + "/files/" + file, headers=FD).status_code == 403
    assert "entries" not in c.get(path, headers=FD).json()
    assert (
        c.post(
            path + "/entries", headers=FD, json={"kind": "Участник", "title": "X"}
        ).status_code
        == 403
    )


def test_deadline(client):
    c = client
    path = create(c)
    now = clock.now()
    uid = c.get(BASE).json()["me"]
    day = (now.date() + timedelta(days=2)).isoformat()
    data = dict(kind="Срок", title="Отзыв", person=uid, basis="Определение", day=day)
    assert c.post(path + "/entries", json=data).status_code == 422
    entry = c.post(path + "/entries", json={**data, "confirmed": True}).json()["id"]
    with SessionLocal() as db:
        # Изолируем тест транзакцией
        remind(db, now)
        db.flush()
        e = db.get(CourtEntry, entry)
        assert len(e.sent) == 1
        remind(db, now)
        assert len(e.sent) == 1
        remind(db, now + timedelta(days=3))
        db.flush()
        gd = db.scalar(select(User).where(User.email == GD["X-Dev-User"]))
        assert db.scalar(
            select(NotificationLog.id).where(
                NotificationLog.user_id == gd.id,
                NotificationLog.link.endswith(path.split("/")[-1]),
                NotificationLog.text.contains("пропущен"),
            )
        )
        db.rollback()
    url = path + "/entries/" + entry
    original = c.get(path).json()["entries"][0]["due"]
    move = dict(
        day=(now.date() + timedelta(days=4)).isoformat(),
        hour="12:30",
        person=uid,
        reason="Новое определение",
        previous=original,
        confirmed=True,
    )
    assert c.post(url + "/revise", json=move).status_code == 200
    assert c.post(url + "/revise", json=move).status_code == 409
    assert not c.post(url, json=dict(status="Отправлен", proof="Чек")).json()["closed"]
    assert c.post(url, json=dict(status="Принят судом", proof="Квитанция")).json()[
        "closed"
    ]
    task = c.post(
        path + "/entries",
        json={
            **data,
            "confirmed": True,
            "kind": "Поручение",
            "instruction": "Подготовить акт",
            "delegate": uid,
        },
    )
    assert task.status_code == 200, task.text
    assert c.get(path).json()["entries"][-1]["task"]


def test_ai(client, monkeypatch):
    c = client

    class Model:
        def complete_json(self, system, prompt, **kw):
            assert "Суд назначил" in prompt
            return dict(
                answer="Черновик",
                fields={"court": "Тест", "owner": "не менять"},
                quotes=[
                    dict(source="Д1", quote="Суд назначил"),
                    dict(source="Д1", quote="Выдумано"),
                ],
            )

    monkeypatch.setattr(ai_gateway, "llm_for", lambda *a: Model())
    file = {"file": ("doc.txt", "Суд назначил заседание".encode())}
    r = c.post(BASE + "/ai/prefill", files=file, data={"consent": "true"})
    assert r.status_code == 200, r.text
    assert r.json()["fields"] == {"court": "Тест"} and len(r.json()["quotes"]) == 1
    path = create(c, privacy="Обычный")
    private = c.post(path + "/files", files=file, data={"private": "true"}).json()["id"]
    doc = c.post(path + "/files", files=file).json()["id"]
    data = dict(mode="Юрист", consent=True, files=[doc])
    assert c.post(path + "/ai", json={**data, "files": [private]}).status_code == 403
    assert c.post(path + "/ai", json=data).json()["answer"] == "Черновик"
    assert c.post(create(c) + "/ai", json=data).status_code == 403


def test_all_roles():
    from types import SimpleNamespace
    from app.core.roles import Role

    o = SimpleNamespace(
        owner="a", card=dict(lead="a", team=[], readers=[], privacy="Обычный")
    )
    for role in Role:
        assert access(o, "b", [role]) == (
            "edit"
            if role.value in ("lawyer", "gd")
            else "brief"
            if role.value in ("cd", "fd")
            else ""
        )
    o.card["privacy"] = "Особый"
    assert not access(o, "b", list(Role))
