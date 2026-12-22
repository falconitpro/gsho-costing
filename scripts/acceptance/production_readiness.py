#!/usr/bin/env python3
"""Read-only, anonymous, low-rate smoke check of a deployed HTTPS CRM.

No cookies, tokens, user identifiers, mutations, redirects, load or private
response bodies. A passed report is NOT an operational acceptance certificate:
backups, authenticated roles and real integrations still require separate evidence.
"""
import argparse
import json
import re
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

PROTECTED = ("/api/admin/server-health", "/api/workplace", "/api/hr/employees")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def get(base, path, read=False):
    started = time.monotonic()
    try:
        # Never forward credentials or follow a redirect to another origin.
        with build_opener(NoRedirect()).open(
            Request(base + path, headers={"Accept": "application/json" if read else "*/*",
                                         "Cache-Control": "no-cache"}, method="GET"),
            timeout=15,
        ) as response:
            status = response.status
            headers = response.headers
            content = response.read(32769) if read else b""
    except HTTPError as exc:
        status, headers, content = exc.code, exc.headers, b""
        exc.close()
    except (URLError, OSError, ValueError):
        return {"http": None, "seconds": round(time.monotonic() - started, 3)}, {}
    result = {"http": status, "seconds": round(time.monotonic() - started, 3),
              "content_type": headers.get_content_type()}
    if not read:
        return result, {}
    result["no_store"] = "no-store" in headers.get("Cache-Control", "").lower()
    try:
        data = json.loads(content) if len(content) <= 32768 else {}
    except (ValueError, UnicodeError):
        data = {}
    return result, data if isinstance(data, dict) else {}


def run(base, expected, request=get):
    http, body = request(base, "/api/health", True)
    jobs = body.get("jobs") if isinstance(body.get("jobs"), dict) else {}
    version = body.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[a-f0-9]{7,40}", version):
        version = None
    tests = {
        "api_ready": http.get("http") == 200 and body.get("status") == body.get("database") == "ok",
        "version_matches": bool(version and len(version) >= 7 and expected.startswith(version)),
        "production_mode": body.get("env") == "prod" and body.get("auth") in {"password", "entra", "yandex", "keycloak"},
        "health_not_cached": http.get("no_store") is True,
        "worker_healthy": jobs.get("runner") == "worker" and jobs.get("stale") is False
                          and type(jobs.get("failing")) is int and jobs["failing"] == 0,
    }
    # Never publish unexpected body fields or values.
    probes = {"health": {"http": http.get("http"), "seconds": http.get("seconds"), "version": version}}
    if tests["production_mode"]:
        home, _ = request(base, "/")
        tests["frontend_html"] = home.get("http") == 200 and home.get("content_type") == "text/html"
        probes["frontend"] = {"http": home.get("http"), "seconds": home.get("seconds")}
        for path in PROTECTED:
            info, _ = request(base, path)
            probes[path] = {"http": info.get("http"), "seconds": info.get("seconds")}
            tests["anonymous_denied:" + path] = info.get("http") in (401, 403)
    else:
        tests["frontend_html"] = False
        tests.update(("anonymous_denied:" + p, False) for p in PROTECTED)
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "expected_commit": expected, "source": "anonymous HTTPS GET (no credentials)",
        "checks": tests, "probes": probes, "passed": all(tests.values()),
        "not_checked": ["backup freshness and restore", "authenticated role/KPI", "external AI",
                        "1C real import", "production load/SLA", "real offline shift"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="HTTPS origin; no path or credentials")
    parser.add_argument("--expected-commit", required=True, help="Full 40-character verified commit")
    a = parser.parse_args()
    base = a.base.rstrip("/")
    u = urlsplit(base)
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.path or u.query or u.fragment:
        parser.error("Use a bare HTTPS origin without credentials")
    if not re.fullmatch(r"[a-f0-9]{40}", a.expected_commit):
        parser.error("Use the full verified SHA")
    report = run(base, a.expected_commit)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
