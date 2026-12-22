"""Check ZUP import preview and explicit missing server-health feedback.

Only a disposable local dev stand. Creates no employees; dry-run uses synthetic
CSV. A mocked 503 exercises rendering, not real server failure.
"""
import os
from urllib.parse import urlparse

import httpx
from playwright.sync_api import sync_playwright, expect


def main():
    base = os.environ.get("BASE_URL", "http://localhost:5173").rstrip("/")
    u = urlparse(base)
    if os.getenv("BH_DISPOSABLE_DB") != "1" or u.scheme != "http" or u.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("Local disposable dev stand only")
    headers = {"X-Dev-User": "evgeniy@dobrov.pro"}
    with httpx.Client(base_url=base, headers=headers, timeout=30, trust_env=False) as api:
        health = api.get("/api/health").json()
        if (health.get("env"), health.get("auth"), health.get("storage")) != ("dev", "dev", "local"):
            raise SystemExit("Local test environment required")
        companies = api.get("/api/hr/employers?all=1")
        companies.raise_for_status()
        chosen = next(c for c in companies.json() if c["code"] == "ru")
        if not chosen["is_employer"]:
            api.patch("/api/hr/employers/" + chosen["id"], json={"is_employer": True}).raise_for_status()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=os.getenv("BROWSER_EXECUTABLE") or None, args=["--no-sandbox"])
                ctx = browser.new_context(extra_http_headers=headers, viewport={"width": 1440, "height": 940})
                page = ctx.new_page()
                page.set_default_timeout(15000)
                page.goto(base + "/hr?tab=zup")
                form = page.locator(".hr-zup")
                input_file = form.locator('input[type="file"]')
                head = "Сотрудник;Табельный номер;Организация;Подразделение;Должность;Дата приема\n"
                a = "Проверка Один;QA4150-A;Организация 1;Тестовый цех;Инженер;01.01.2025\n"
                b = "Проверка Два;QA4150-B;Организация 2;Тестовый цех;Инженер;01.01.2025\n"
                button = form.get_by_role("button", name="Проверить", exact=True)
                def upload(text):
                    input_file.set_input_files({"name": "synthetic.csv", "mimeType": "text/csv", "buffer": text.encode("utf-8")})
                    button.click()
                    expect(form.get_by_text("Проверка (ничего не записано)", exact=True)).to_be_visible()
                upload(head + a + b)
                expect(form.get_by_text("Загрузка заблокирована:", exact=False)).to_be_visible()
                expect(form.get_by_role("button", name="Загрузить в CRM", exact=False)).to_have_count(0)
                upload(head + a)
                expect(form.get_by_text("Организация в файле:", exact=False)).to_be_visible()
                expect(form.get_by_role("button", name="Загрузить в CRM", exact=False)).to_be_visible()
                # Never press the commit button.
                route = "**/api/admin/server-health"
                page.route(route, lambda r: r.fulfill(status=503, json={"detail": "QA simulated unavailable"}))
                page.goto(base + "/settings?s=app_errors")
                expect(page.get_by_text("Состояние сервера не подтверждено.", exact=True)).to_be_visible()
                page.unroute(route)
                page.get_by_role("link", name="Повторить", exact=True).click()
                expect(page.locator(".server-health")).to_contain_text("Состояние сервера:")
                expect(page.get_by_text("Состояние сервера не подтверждено.", exact=True)).to_have_count(0)
                print("OK ZUP mixed employer blocked, single preview allowed; diagnostics 503 visible and retry succeeds")
                browser.close()
        finally:
            if not chosen["is_employer"]:
                api.patch("/api/hr/employers/" + chosen["id"], json={"is_employer": False}).raise_for_status()


if __name__ == "__main__":
    main()
