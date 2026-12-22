"""Read-only status CLI regression using fake commands and a runtime-generated marker."""
import os
import subprocess
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_status_command_checks_all_timers_and_returns_failure(tmp_path):
    marker = uuid.uuid4().hex  # ephemeral in-memory test marker, not a stored credential
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {
        "systemctl": 'printf "%s\\n" "$*"',
        "restic": 'if [ "$1" = check ]; then echo "$RESTIC_PASSWORD" >&2; exit "${CHECK_EXIT:-0}"; fi; if [ "${SNAP_EXIT:-0}" != 0 ]; then echo "$RESTIC_PASSWORD" >&2; exit 1; fi; echo "synthetic snapshots"',
    }.items():
        f = bin_dir / name
        f.write_text("#!/bin/sh\n" + body + "\n")
        f.chmod(0o755)
    env = {**os.environ, "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"], "RESTIC_REPOSITORY": "synthetic", "RESTIC_PASSWORD": marker,
           "BACKUP_ENV_FILE": str(tmp_path / "no-env"), "BACKUP_STATUS_DIR": str(tmp_path / "status")}
    script = ROOT / "deploy/backup/gsho-backup-status.sh"
    ok = subprocess.run(["bash", str(script), "--check"], env=env, capture_output=True, text=True)
    assert ok.returncode == 0 and "gsho-backup-frequent.timer" in ok.stdout and "gsho-backup-mirror.timer" in ok.stdout
    for variables in ({"CHECK_EXIT": "1"}, {"SNAP_EXIT": "1"}, {"RESTIC_REPOSITORY": ""}):
        fail = subprocess.run(["bash", str(script), "--check"], env={**env, **variables}, capture_output=True, text=True)
        assert fail.returncode != 0 and marker not in fail.stdout + fail.stderr
