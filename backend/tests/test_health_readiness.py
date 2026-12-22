"""Публичный health не сообщает ложный успех при недоступности БД и не раскрывает детали."""
from contextlib import contextmanager
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import jobs, main


def test_database_unavailable_is_503_and_safe(monkeypatch):
    def fail():
        raise RuntimeError("private connection detail")

    monkeypatch.setattr(main.engine, "connect", fail)
    # Без контекстного менеджера: startup самостоятельно требует доступной БД.
    client = TestClient(main.app)
    result = client.get("/api/health")
    assert result.status_code == 503
    assert result.json()["status"] == "unavailable"
    assert result.json()["database"] == "unavailable"
    assert result.json()["jobs"] == {"runner": "unknown"}
    assert result.headers["cache-control"] == "no-store"
    assert "private connection detail" not in result.text


@contextmanager
def _connection():
    yield SimpleNamespace(execute=lambda _query: SimpleNamespace(scalar_one=lambda: 1))


def test_ready_response_contains_version_database_and_jobs(monkeypatch):
    monkeypatch.setattr(main.engine, "connect", _connection)
    monkeypatch.setattr(jobs, "status", lambda: {"worker_alive": True, "stale": False, "failing": []})
    response = TestClient(main.app).get("/api/health")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["database"] == response.json()["status"] == "ok"
    assert response.json()["version"] == main._VERSION
    assert response.json()["jobs"] == {"runner": "worker", "stale": False, "failing": 0}


def test_jobs_unknown_is_not_confused_with_database_down(monkeypatch):
    monkeypatch.setattr(main.engine, "connect", _connection)
    def fail():
        raise RuntimeError("private job detail")
    monkeypatch.setattr(jobs, "status", fail)
    response = TestClient(main.app).get("/api/health")
    assert response.status_code == 200 and response.json()["database"] == "ok"
    assert response.json()["jobs"] == {"runner": "unknown"}
    assert "private job detail" not in response.text
