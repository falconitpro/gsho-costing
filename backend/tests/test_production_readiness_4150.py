"""Public contract for the anonymous read-only post-deployment check."""
import importlib.util
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / "scripts/acceptance/production_readiness.py"
SPEC = importlib.util.spec_from_file_location("production_readiness", PATH)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
SHA = "be3f28552a6014a053e6078471b12572fe342d51"


def check(**changes):
    body = {"status": "ok", "database": "ok", "version": SHA[:7], "env": "prod", "auth": "password",
            "jobs": {"runner": "worker", "stale": False, "failing": 0}, "private": "DO NOT LOG"}
    body.update(changes)
    seen = []

    def req(base, path, read=False):
        seen.append((path, read))
        if path == "/api/health":
            return {"http": 200, "no_store": True, "seconds": 0.1}, body
        if path == "/":
            return {"http": 200, "content_type": "text/html", "seconds": 0.1}, {}
        return {"http": 401, "seconds": 0.1}, {}
    result = module.run("https://example.invalid", SHA, request=req)
    return result, seen


def test_readiness_only_anonymous_get_and_no_private_fields():
    r, seen = check()
    assert r["passed"] and r["not_checked"]
    assert "DO NOT LOG" not in str(r)
    assert seen == [("/api/health", True), ("/", False)] + [(p, False) for p in module.PROTECTED]


def test_health_wrong_version_broken_database_or_worker_are_not_passed():
    for changes in ({"version": "abcdef1"}, {"database": "unavailable"}, {"jobs": {}},
                    {"jobs": {"runner": "worker", "stale": False, "failing": 1}}):
        assert not check(**changes)[0]["passed"]


def test_never_probe_protected_paths_in_dev_mode():
    r, seen = check(env="dev", auth="dev")
    assert not r["passed"] and seen == [("/api/health", True)]


def test_incorrectly_public_protected_route_is_failure():
    def req(base, path, read=False):
        if path == "/api/health":
            return {"http": 200, "no_store": True}, {"env": "prod", "auth": "password",
                "status": "ok", "database": "ok", "version": SHA[:7],
                "jobs": {"runner": "worker", "stale": False, "failing": 0}}
        return {"http": 200, "content_type": "text/html", "seconds": 0.1}, {}
    r = module.run("https://example.invalid", SHA, request=req)
    assert not r["passed"] and not r["checks"]["anonymous_denied:/api/hr/employees"]
