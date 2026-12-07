"""D-309: автообновление рабочего сервера (deploy/production/autoupdate.sh) на настоящем git с заглушками update.sh и docker.

Проверяется: ставит только verified через update.sh --yes; нет новой версии — ничего; новая миграция — ждёт ручного
запуска (без AUTOUPDATE_MIGRATIONS=yes); неудача — версия помечается и повторно не ставится; пауза — ничего.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy/production/autoupdate.sh"

pytestmark = pytest.mark.skipif(not shutil.which("git") or not shutil.which("flock"), reason="нужны git и flock")


def _git(cwd: Path, *a: str) -> str:
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                               "GIT_COMMITTER_EMAIL": "t@t"}).stdout.strip()


def _exe(p: Path, body: str) -> None:
    p.write_text("#!/usr/bin/env bash\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


@pytest.fixture()
def box(tmp_path):
    origin, work, srv = tmp_path / "origin.git", tmp_path / "work", tmp_path / "srv"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    (work / "deploy/production").mkdir(parents=True)
    (work / "backend/migrations").mkdir(parents=True)
    shutil.copy(SCRIPT, work / "deploy/production/autoupdate.sh")
    calls = tmp_path / "calls.log"
    # заглушка update.sh: ставит origin/verified, как настоящий; код выхода — STUB_RC
    _exe(work / "deploy/production/update.sh",
         f'echo "update $*" >> {calls}; [ "${{STUB_RC:-0}}" = 0 ] || exit "$STUB_RC"; git reset -q --hard origin/verified\n')
    (work / "a.txt").write_text("1")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "v1")
    _git(work, "push", "-q", "origin", "main", "main:verified")
    _git(tmp_path, "clone", "-q", str(origin), str(srv))
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    _exe(bin_ / "docker", f'echo "docker $*" >> {calls}\n')
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "GSHO_AU_STATE": str(tmp_path / "state"),
           "GSHO_AU_LOG": str(tmp_path / "au.log"), "GSHO_AU_CONF": str(tmp_path / "au.env"),
           "GSHO_AU_PAUSE": str(tmp_path / "pause"), "GSHO_AU_RUNNING": str(tmp_path / "running")}
    return tmp_path, work, srv, env, calls


def _release(work: Path, name: str, sql: bool = False) -> str:
    (work / f"{name}.txt").write_text(name)
    if sql:
        (work / f"backend/migrations/{name}.sql").write_text("select 1;")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", name)
    _git(work, "push", "-q", "origin", "main", "main:verified")
    return _git(work, "rev-parse", "HEAD")


def _run(srv: Path, env: dict, **extra) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(srv / "deploy/production/autoupdate.sh"), "run"], env={**env, **extra},
                          capture_output=True, text=True, timeout=60)


def _calls(p: Path) -> list[str]:
    return p.read_text().splitlines() if p.exists() else []


def test_no_new_version_does_nothing(box):
    tmp, work, srv, env, calls = box
    assert _run(srv, env).returncode == 0
    assert not any(c.startswith("update") for c in _calls(calls))


def test_installs_verified_via_update_yes(box):
    tmp, work, srv, env, calls = box
    new = _release(work, "v2")
    assert _run(srv, env).returncode == 0
    assert "update --yes" in _calls(calls)
    assert _git(srv, "rev-parse", "HEAD") == new
    assert "готово" in (tmp / "au.log").read_text()
    assert not (tmp / "running").exists()


def test_only_verified_not_main(box):
    tmp, work, srv, env, calls = box
    (work / "x.txt").write_text("x")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "не проверено")
    _git(work, "push", "-q", "origin", "main")            # main ушёл вперёд, verified — нет
    assert _run(srv, env).returncode == 0
    assert not any(c.startswith("update") for c in _calls(calls))


def test_migration_waits_for_manual_run(box):
    tmp, work, srv, env, calls = box
    before = _git(srv, "rev-parse", "HEAD")
    _release(work, "v2", sql=True)
    _run(srv, env)
    _run(srv, env)
    assert not any(c.startswith("update") for c in _calls(calls))
    assert _git(srv, "rev-parse", "HEAD") == before
    log = (tmp / "au.log").read_text()
    assert log.count("жду ручного запуска") == 1           # сообщение — один раз, а не каждые 5 минут
    assert sum("notify" in c for c in _calls(calls)) == 1
    (tmp / "au.env").write_text("AUTOUPDATE_MIGRATIONS=yes\n")
    _run(srv, env)
    assert "update --yes" in _calls(calls)


def test_failure_marked_and_not_retried(box):
    tmp, work, srv, env, calls = box
    new = _release(work, "v2")
    _run(srv, env, STUB_RC="1")
    _run(srv, env, STUB_RC="1")
    assert _calls(calls).count("update --yes") == 1
    assert (tmp / "state" / f"failed-{new}").exists()
    assert "НЕ ВЫШЛО" in (tmp / "au.log").read_text()
    assert not (tmp / "running").exists()
    _release(work, "v3")                                    # следующая версия ставится
    _run(srv, env)
    assert _calls(calls).count("update --yes") == 2


def test_pause(box):
    tmp, work, srv, env, calls = box
    _release(work, "v2")
    (tmp / "pause").touch()
    _run(srv, env)
    assert not any(c.startswith("update") for c in _calls(calls))
