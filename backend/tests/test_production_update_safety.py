"""Regression tests for production update, using fake Docker/Git and a scratch repository.

No real containers, network, backup, production database or service files are touched.
The hanging CLI test uses real timeout with shortened deadlines.
"""
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
OLD = "1" * 40
NEW = "2" * 40

MOCK = r'''#!{python}
import json, os, pathlib, signal, sys, time
args = sys.argv[1:]
exe = pathlib.Path(sys.argv[0]).name
state = pathlib.Path(os.environ["MOCK_ROOT"])
def record(*item):
    with (state / "calls.jsonl").open("a") as f:
        f.write(json.dumps([exe, *item]) + "\n")
def head():
    return (state / "head").read_text().strip()
record(*args)
if exe == "git":
    op = args[0]
    if op == "fetch":
        sys.exit(0)
    if op == "rev-parse":
        ref = args[-1]
        ref = head() if ref == "HEAD" else os.environ["MOCK_NEW"] if ref.startswith("origin/") else ref
        print(ref[:7] if "--short" in args else ref)
    elif op == "merge-base":
        sys.exit(1)
    elif op == "diff":
        if "--diff-filter=A" in args and os.environ.get("MOCK_MIGRATION") == "1":
            print("backend/migrations/999_synthetic.sql")
    elif op == "show":
        print("SELECT 42;")
    elif op == "reset":
        (state / "head").write_text(os.environ["MOCK_NEW"])
    elif op != "log":
        sys.exit(98)
elif exe == "docker":
    if "ps" in args:
        if os.environ.get("MOCK_SCANNER") == "1" and "clamav" in args:
            print("scanner-id")
    elif "inspect" in args:
        print("healthy")
    elif "psql" in args:
        assert (state / "state/pending").exists(), "SQL started before pending state"
        assert "--interactive=false" not in args, "SQL stdin must stay open"
        record("SQL", sys.stdin.read())
        sys.exit(int(os.environ.get("MOCK_SQL_RC", "0")))
    elif "exec" in args:
        assert "-T" in args and "--interactive=false" in args, args
        assert sys.stdin.read() == "", "probe inherited interactive stdin"
        if "urlopen" in " ".join(args):
            mode = os.environ.get("MOCK_HEALTH", "ok")
            if mode == "hang":
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                while True:
                    time.sleep(.05)
            if args[-1] != head()[:7] or mode == "bad":
                sys.exit(1)
        elif "get_settings().is_dev" in " ".join(args):
            sys.exit(1)
        elif "scripts.prod_init" in args:
            print("ITOG: ready")
            sys.exit(int(os.environ.get("MOCK_POST_RC", "0")))
        elif "file_scanner" in " ".join(args):
            sys.exit(int(os.environ.get("MOCK_SCANNER_RC", "0")))
    elif "up" not in args and "restart" not in args and "prune" not in args:
        sys.exit(99)
elif exe == "backup":
    sys.exit(int(os.environ.get("MOCK_BACKUP_RC", "0")))
elif exe == "timeout":
    # Record actual production parameters; shorten only the intentionally stuck
    # read-only probe so the test exercises real TERM -> KILL without a 25 s wait.
    if os.environ.get("MOCK_HEALTH") == "hang" and "urlopen" in " ".join(args):
        assert args[:3] == ["-k", "5s", "20s"], args
        args[:3] = ["-k", "0.5s", "0.5s"]
    os.execv(os.environ["MOCK_REAL_TIMEOUT"], [os.environ["MOCK_REAL_TIMEOUT"], *args])
else:
    sys.exit(97)
'''

@unittest.skipUnless(shutil.which("timeout") and shutil.which("sha256sum"), "requires timeout and sha256sum")
class UpdateSafety(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for sub in ("deploy/production", "backend", "bin", "state"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        for name in ("deploy/production/update.sh", "deploy/deploy-remote.sh"):
            shutil.copyfile(ROOT / name, self.root / name)
        (self.root / "head").write_text(OLD)
        self.pending = self.root / "state/pending"
        self.log = self.root / "update.log"
        self.log.touch()
        self.trace = self.root / "calls.jsonl"
        mock = self.root / "bin/mock"
        mock.write_text(MOCK.replace("{python}", sys.executable))
        mock.chmod(0o700)
        for name in ("git", "docker", "backup", "timeout"):
            (self.root / "bin" / name).symlink_to(mock)
        self.env = os.environ.copy()
        self.env.pop("UNVERIFIED", None)
        self.env.update({
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
            "MOCK_ROOT": str(self.root), "MOCK_NEW": NEW,
            "MOCK_REAL_TIMEOUT": shutil.which("timeout"),
            "GSHO_DIR": str(self.root), "GSHO_UPDATE_STATE_DIR": str(self.root / "state"),
            "GSHO_UPDATE_LOCK_FILE": str(self.root / "update.lock"),
            "GSHO_UPDATE_LOG": str(self.log), "GSHO_BACKUP_BIN": str(self.root / "bin/backup"),
            "BACKUP_ENV_FILE": str(self.root / "absent.env"), "GSHO_SKIP_MSS": "1",
            "GSHO_HEALTH_ATTEMPTS": "2", "GSHO_HEALTH_RETRY_SLEEP": "0",
            "GSHO_SCANNER_WAIT": "1", "BACKUP_REQUIRED": "false",
        })
        # macOS development environment lacks util-linux flock; exercise the
        # inner logic locally, and the real outer lock in the Linux CI test.
        if not shutil.which("flock"):
            self.env["GSHO_UPDATE_LOCK_HELD"] = "1"
        else:
            self.env.pop("GSHO_UPDATE_LOCK_HELD", None)

    def run_script(self, script, *args, **overrides):
        p = subprocess.run(
            ["bash", str(self.root / script), *args], env=dict(self.env, **overrides),
            cwd=self.root, input="unused terminal input\n", text=True,
            capture_output=True, timeout=30
        )
        return p

    def update(self, *args, **env):
        return self.run_script("deploy/production/update.sh", *args, **env)

    def deploy(self, **env):
        return self.run_script("deploy/deploy-remote.sh", **env)

    def calls(self):
        if not self.trace.exists():
            return []
        return [json.loads(line) for line in self.trace.read_text().splitlines()]

    def count(self, exe, token):
        return sum(row[0] == exe and token in row for row in self.calls())

    def ok(self, p):
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def test_equal_version_requires_health_without_changes(self):
        (self.root / "head").write_text(NEW)
        self.ok(self.update("--yes"))
        self.assertEqual(self.count("backup", "--reason=pre_deploy"), 0)
        self.assertEqual(self.count("docker", "up"), 0)
        self.assertEqual(self.count("docker", "psql"), 0)
        self.assertNotEqual(self.update("--yes", MOCK_HEALTH="bad").returncode, 0)

    def test_backup_failure_prevents_all_changes(self):
        p = self.update("--yes", MOCK_BACKUP_RC="1", MOCK_MIGRATION="1")
        self.assertNotEqual(p.returncode, 0, p.stdout)
        self.assertEqual(self.count("docker", "psql"), 0)
        self.assertEqual(self.count("git", "reset"), 0)
        self.assertFalse(self.pending.exists())

    def test_successful_update_keeps_sql_stdin_and_clears_pending(self):
        p = self.update("--yes", MOCK_MIGRATION="1", MOCK_SCANNER="1")
        self.ok(p)
        self.assertIn(["docker", "SQL", "SELECT 42;\n"], self.calls())
        self.assertEqual(self.count("docker", "psql"), 1)
        self.assertEqual(self.count("docker", "up"), 1)
        self.assertEqual(self.count("docker", "scripts.seed"), 0)
        self.assertFalse(self.pending.exists())
        self.assertIn("ИТОГ: обновление завершено", self.log.read_text())

    def test_uncertain_migration_is_not_replayed(self):
        self.assertNotEqual(self.update("--yes", MOCK_MIGRATION="1", MOCK_SQL_RC="1").returncode, 0)
        self.assertEqual(self.pending.read_text().strip(), f"{OLD} {NEW}")
        self.assertEqual((self.root / "head").read_text(), OLD)
        self.assertNotEqual(self.update("--yes", MOCK_MIGRATION="1").returncode, 0)
        self.assertNotEqual(self.update("--after-deploy").returncode, 0)
        self.assertEqual(self.count("docker", "psql"), 1)
        self.assertEqual(self.count("git", "reset"), 0)

    def test_post_deploy_resume_does_not_repeat_backup_migrations_or_build(self):
        p = self.update("--yes", MOCK_MIGRATION="1", MOCK_POST_RC="1")
        self.assertNotEqual(p.returncode, 0)
        self.assertTrue(self.pending.exists())
        self.assertEqual((self.root / "head").read_text(), NEW)
        self.assertNotEqual(self.update("--yes").returncode, 0)
        self.assertNotEqual(self.update("--after-deploy", MOCK_HEALTH="bad").returncode, 0)
        self.assertTrue(self.pending.exists())
        self.ok(self.update("--after-deploy"))
        self.assertFalse(self.pending.exists())
        self.assertEqual(self.count("backup", "--reason=pre_deploy"), 1)
        self.assertEqual(self.count("docker", "psql"), 1)
        self.assertEqual(self.count("docker", "up"), 1)

    def test_unresponsive_scanner_prevents_completion(self):
        p = self.update("--yes", MOCK_SCANNER="1", MOCK_SCANNER_RC="1")
        self.assertNotEqual(p.returncode, 0)
        self.assertTrue(self.pending.exists())
        self.ok(self.update("--after-deploy", MOCK_SCANNER="1"))
        self.assertFalse(self.pending.exists())

    def test_stubborn_health_probe_is_killed_and_failure_is_visible(self):
        (self.root / "head").write_text(NEW)
        p = self.deploy(GSHO_DEPLOY_STAGE="after_reset", MOCK_HEALTH="hang")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("попытка 2/2", p.stdout)
        self.assertIn("ОБНОВЛЕНИЕ НЕ ПОДТВЕРЖДЕНО", p.stderr)
        self.assertEqual(self.count("docker", "scripts.seed"), 0)
        self.assertEqual(self.count("docker", "prune"), 0)
        probes = [row for row in self.calls() if row[0] == "timeout" and "urlopen" in " ".join(row)]
        self.assertEqual(len(probes), 2)
        self.assertTrue(all(row[1:4] == ["-k", "5s", "20s"] for row in probes))

    @unittest.skipUnless(shutil.which("flock"), "real util-linux flock required")
    def test_second_update_cannot_start(self):
        lock = self.root / "update.lock"
        with lock.open("w") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            p = self.update("--yes")
            self.assertEqual(p.returncode, 75, p.stdout + p.stderr)
            self.assertEqual(self.calls(), [])
        # The next invocation is allowed after release.
        (self.root / "head").write_text(NEW)
        self.ok(self.update("--yes"))

if __name__ == "__main__":
    unittest.main()
