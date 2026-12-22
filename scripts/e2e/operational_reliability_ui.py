"""Read-only browser regression with simulated missing module and synthetic backup status on a disposable stand."""
import os
import re
from urllib.parse import urlparse

import httpx
from playwright.sync_api import expect, sync_playwright


def main():
    base = os.environ.get("BASE_URL", "http://localhost:5173").rstrip("/")
    url = urlparse(base)
    if os.getenv("BH_DISPOSABLE_DB") != "1" or url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("Local disposable dev stand only")
    headers = {"X-Dev-User": "evgeniy@dobrov.pro"}
    with httpx.Client(base_url=base, headers=headers, trust_env=False) as api:
        health = api.get("/api/health").json()
        assert (health.get("env"), health.get("auth"), health.get("storage")) == ("dev", "dev", "local")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("BROWSER_EXECUTABLE") or None, args=["--no-sandbox"])
        context = browser.new_context(extra_http_headers=headers, viewport={"width": 1440, "height": 940})
        page = context.new_page()
        page.set_default_timeout(20000)
        matcher = re.compile(r"/(?:src/pages/TasksPage\.tsx(?:\?.*)?|assets/TasksPage-[^/]+\.js(?:\?.*)?)$")
        page.route(matcher, lambda route: route.abort("failed"))
        page.goto(base + "/tasks")
        expect(page.get_by_text("Не удалось загрузить раздел CRM", exact=True)).to_be_visible()
        expect(page.get_by_text("Страница не перезагружается сама", exact=False)).to_be_visible()
        expect(page.get_by_role("button", name="Обновить страницу", exact=True)).to_be_visible()
        page.unroute(matcher)
        page.get_by_role("button", name="Обновить страницу", exact=True).click()
        expect(page.get_by_text("Не удалось загрузить раздел CRM", exact=True)).to_have_count(0)
        expect(page.get_by_role("heading", name="Задачи", exact=True)).to_be_visible()
        print("OK module load failure visible, explicit reload recovers Tasks")
        # The real backend status computation is independently covered in test_backup_status.py.
        full = {"run_key": "full", "reason": "daily", "kind": "daily", "status": "success", "started_at": "2026-12-22T16:00:00Z", "finished_at": "2026-12-22T16:02:00Z", "snapshot_id": "ab12cd34", "check_status": "ok", "checked_at": "2026-12-22T16:01:00Z", "retention_status": "ok", "database_bytes": 100, "files_bytes": 200, "files_count": 1, "error_text": ""}
        fast = {**full, "run_key": "fast", "kind": "frequent", "started_at": "2026-12-22T17:15:00Z", "finished_at": "2026-12-22T17:16:00Z", "check_status": "skipped", "checked_at": None, "retention_status": "skipped"}
        st = {"state": "ok", "configured": True, "stale": False, "stale_after_hours": 26, "stale_after_minutes": 50, "host_status_available": True, "status_errors": [], "last_run": fast, "last_success": fast, "frequent_observed": True, "last_check": full, "last_retention": full, "check_state": "ok", "warnings": [], "next_run_at": "2026-12-23T16:00:00Z", "schedule": "полная копия ежедневно в 19:00 МСК", "retention": "все снимки за 2 суток, затем 90 ежедневных и 12 ежемесячных", "timeweb_cutover_allowed": False, "manual_command": "sudo systemctl start gsho-backup.service", "runbook": "test"}
        page.route("**/api/operations/backups/status", lambda route: route.fulfill(json=st))
        page.route("**/api/operations/backups/runs?*", lambda route: route.fulfill(json={"items": [fast, full], "total": 2}))
        page.goto(base + "/settings?s=backup")
        expect(page.get_by_text("Порог тревоги — 50 мин", exact=False)).to_be_visible()
        expect(page.get_by_text("последняя проверка целостности · 22.12.2026", exact=False)).to_be_visible()
        expect(page.get_by_text("частая (15 мин)", exact=True)).to_be_visible()
        expect(page.get_by_text("плановая полная копия (не фактический таймер)", exact=True)).to_be_visible()
        st.update(state="warning", check_state="failed", last_check={**full, "status": "failed", "check_status": "", "error_code": "check_failed"}, warnings=["check_failed"])
        page.get_by_role("button", name="Обновить", exact=True).click()
        expect(page.get_by_text("Последняя проверка целостности не прошла.", exact=False)).to_be_visible()
        expect(page.get_by_text("Есть предупреждение", exact=True)).to_be_visible()
        print("OK frequent snapshot displayed separately; prior integrity failure remains visible")
        browser.close()


if __name__ == "__main__":
    main()
