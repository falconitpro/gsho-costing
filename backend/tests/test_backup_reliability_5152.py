"""Regression: DR snapshot status and full integrity are independent."""
import os
from datetime import timedelta

from tests.test_backup_status import (
    TestClient, app, H, GD, SessionLocal, BackupRun, select, _now, _run, _write, _backup_notes,
    _seeded, status_dir,  # noqa: F401 — fixtures
)


def _light(**kw):
    return _run(check_status="skipped", retention_status="skipped", **kw)


def test_frequent_snapshot_keeps_last_full_check_and_correct_kind(status_dir):
    full = _run(started=_now() - timedelta(hours=4))
    fast = _light()
    _write(status_dir, last=fast, runs=[full, fast])
    c = TestClient(app)
    st = c.get("/api/operations/backups/status", headers=H(GD)).json()
    assert st["state"] == "ok" and st["frequent_observed"] and st["stale_after_minutes"] == 50
    assert st["last_success"]["kind"] == "frequent" and st["last_check"]["run_key"] == full["run_key"]
    assert st["check_state"] == "ok" and "2 суток" in st["retention"]
    runs = c.get("/api/operations/backups/runs", headers=H(GD)).json()["items"]
    assert [r["kind"] for r in runs] == ["frequent", "daily"]


def test_frequent_snapshot_cannot_hide_failed_check_or_retention(status_dir):
    check = _run(status="failed", started=_now() - timedelta(hours=2), error_code="check_failed")
    retention = _run(started=_now() - timedelta(hours=3), retention_status="failed", error_code="retention_failed")
    fast = _light()
    _write(status_dir, last=fast, runs=[check, retention, fast])
    c = TestClient(app)
    for _ in range(2):
        st = c.get("/api/operations/backups/status", headers=H(GD)).json()
        assert st["state"] == "warning" and st["check_state"] == "failed"
        assert st["last_success"]["run_key"] == fast["run_key"]
        assert st["last_check"]["run_key"] == check["run_key"]
        assert st["last_retention"]["run_key"] == retention["run_key"]
    assert len([n for n in _backup_notes(GD) if "целостности" in n.text]) == 1
    assert len([n for n in _backup_notes(GD) if "очистка" in n.text]) == 1


def test_frequent_mode_stale_at_50_minutes_and_independent_check_age(status_dir):
    full = _run(started=_now() - timedelta(hours=28))
    fast = _light(started=_now() - timedelta(minutes=60))
    _write(status_dir, last=fast, runs=[full, fast])
    c = TestClient(app)
    st = c.get("/api/operations/backups/status", headers=H(GD)).json()
    assert st["state"] == "stale" and st["check_state"] == "stale"
    assert any("50 мин" in n.text for n in _backup_notes(GD))
    fresh = _light()
    _write(status_dir, last=fresh, runs=[fresh])
    st = c.get("/api/operations/backups/status", headers=H(GD)).json()
    assert st["state"] == "warning" and st["check_state"] == "stale" and not st["stale"]


def test_unknown_check_and_missing_host_are_not_green(status_dir):
    fast = _light()
    _write(status_dir, last=fast)
    c = TestClient(app)
    st = c.get("/api/operations/backups/status", headers=H(GD)).json()
    assert st["state"] == "warning" and st["check_state"] == "unknown"
    os.unlink(os.path.join(status_dir, "last-run.json"))
    st = c.get("/api/operations/backups/status", headers=H(GD)).json()
    assert st["state"] == "warning" and "host_status" in st["warnings"] and not st["host_status_available"]


def test_concurrent_refresh_does_not_duplicate_history_or_alerts(status_dir):
    from concurrent.futures import ThreadPoolExecutor
    ok = _run(started=_now() - timedelta(hours=2))
    bad = _run(status="failed", error_code="restic_backup_failed")
    _write(status_dir, last=bad, runs=[ok, bad])
    def refresh(_):
        with TestClient(app) as c:
            return c.get("/api/operations/backups/status", headers=H(GD)).status_code
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(refresh, range(4))) == [200] * 4
    with SessionLocal() as db:
        assert len(db.scalars(select(BackupRun)).all()) == 2
    assert len(_backup_notes(GD)) == 1
