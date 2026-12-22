"""Regression: closing tasks / revoking access can shrink a paginated action queue."""
import os
from urllib.parse import parse_qs, urlparse
import httpx
from playwright.sync_api import sync_playwright, expect


def main():
    base = os.getenv("BASE_URL", "http://127.0.0.1:5173").rstrip("/")
    if urlparse(base).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("Local dev stand only")
    if httpx.get(base + "/api/health", trust_env=False).json().get("auth") != "dev":
        raise SystemExit("Dev auth required")
    total = 17
    offsets = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("BROWSER_EXECUTABLE") or None, args=["--no-sandbox"])
        ctx = browser.new_context(extra_http_headers={"X-Dev-User": "manager@example.com"})
        page = ctx.new_page()

        def mock(route):
            offset = int(parse_qs(urlparse(route.request.url).query)["offset"][0])
            offsets.append(offset)
            items = [{"key": f"work_task:{i}", "source_type": "work_task", "title": f"Тестовое действие {i}",
                      "target_link": "/tasks", "required_action": "Открыть задачу", "status": "open",
                      "due_at": None, "overdue": False, "context": "", "priority": "normal"}
                     for i in range(offset, min(offset + 8, total))]
            route.fulfill(json={"items": items, "total": total, "counts": {"all": total, "work_task": total},
                                "generated_at": "2026-01-01T10:00:00Z"})

        page.route("**/api/workplace/actions?*", mock)
        page.goto(base)
        switch = page.get_by_role("switch", name="Новый вид")
        if switch.get_attribute("aria-checked") != "true":
            switch.click()
        queue = page.locator(".bh-action-queue")
        expect(queue.get_by_text("1–8 из 17")).to_be_visible(timeout=15000)
        queue.get_by_role("button", name="Далее").click()
        expect(queue.get_by_text("9–16 из 17")).to_be_visible(timeout=15000)
        total = 5
        queue.get_by_role("button", name="Далее").click()
        expect(queue.get_by_text("Тестовое действие 0", exact=True)).to_be_visible(timeout=15000)
        expect(queue.get_by_text("Тестовое действие 4", exact=True)).to_be_visible()
        assert 16 in offsets and offsets[-1] == 0
        total = 17
        queue.get_by_role("button", name="Обновить").click()
        expect(queue.get_by_text("1–8 из 17")).to_be_visible(timeout=15000)
        queue.get_by_role("button", name="Далее").click()
        expect(queue.get_by_text("9–16 из 17")).to_be_visible(timeout=15000)
        queue.get_by_role("button", name="Обновить").click()
        expect(queue.get_by_text("1–8 из 17")).to_be_visible(timeout=15000)
        browser.close()
    print("OK action queue: rebased after shrink and refreshed at first page")


if __name__ == "__main__":
    main()
