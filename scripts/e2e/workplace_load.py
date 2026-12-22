"""Non-production benchmark — use only a disposable seeded dev database.
Report p50/p95/p99 and failures, not personal data or response bodies.
"""
import argparse
import concurrent.futures
import json
import math
import os
import time
from urllib.parse import urlparse
import httpx

USERS = [s + "@example.com" for s in
    "manager logist service cd fd admin observer lawyer engineer payroll office".split()]
MODES = {"cold": "/api/workplace?fresh=true", "cached": "/api/workplace", "actions": "/api/workplace/actions?limit=8"}


def percentile(values, p):
    s = sorted(values)
    return round(s[max(0, math.ceil(len(s) * p / 100) - 1)], 3) if s else None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--users", type=int, choices=(10, 20, 30), default=10)
    parser.add_argument("--extra-login", help="Необязательный dev-логин дополнительного тестового профиля")
    parser.add_argument("--rounds", type=int, choices=range(1, 21), default=2)
    args = parser.parse_args()
    base = args.base.rstrip("/")
    u = urlparse(base)
    if os.environ.get("BH_DISPOSABLE_DB") != "1" or u.hostname not in ("localhost", "127.0.0.1", "::1") or u.scheme != "http":
        parser.error("Нужен локальный одноразовый стенд (BH_DISPOSABLE_DB=1)")
    health = httpx.get(base + "/api/health", timeout=10, trust_env=False).json()
    if health.get("env") != "dev" or health.get("auth") != "dev" or health.get("storage") != "local":
        parser.error("Обнаружена среда, отличная от тестовой")
    results = {}
    def run(job):
        endpoint, email = job
        started = time.monotonic()
        try:
            r = httpx.get(base + endpoint, headers={"X-Dev-User": email}, timeout=90, trust_env=False)
            ok = r.status_code == 200 and isinstance(r.json(), dict)
            return time.monotonic()-started, "ok" if ok else str(r.status_code)
        except httpx.HTTPError as e:
            return time.monotonic()-started, type(e).__name__
    for mode, endpoint in MODES.items():
        # Force the intended cache state; the cached run follows the fresh run.
        users = ([args.extra_login] if args.extra_login else []) + USERS
        jobs = [(endpoint, users[i % len(users)]) for i in range(args.users * args.rounds)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.users) as pool:
            rows = list(pool.map(run, jobs))
        vals = [t for t, status in rows if status == "ok"]
        results[mode] = {"requests": len(rows), "successful": len(vals), "failed": len(rows)-len(vals),
                         "p50_seconds": percentile(vals, 50), "p95_seconds": percentile(vals, 95),
                         "p99_seconds": percentile(vals, 99)}
    print(json.dumps({"concurrent_clients": args.users, "rounds": args.rounds, "results": results}, ensure_ascii=False, indent=2))
    return int(any(x["failed"] for x in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
