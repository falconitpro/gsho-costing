"""Three legal registry layouts, filters, preview, preferences and mobile.
Runs only on disposable CI dev data; uses a unique synthetic draft.
"""
import os
from urllib.parse import urlparse
from uuid import uuid4

import httpx
from playwright.sync_api import sync_playwright, expect


def main():
    base = os.environ.get("BASE_URL", "http://localhost:5173").rstrip("/")
    assert urlparse(base).hostname in ("localhost", "127.0.0.1", "::1")
    assert os.getenv("BH_DISPOSABLE_DB") == "1"
    headers = {"X-Dev-User": "lawyer@example.com"}
    with httpx.Client(base_url=base, headers=headers, trust_env=False, timeout=30) as api:
        health = api.get("/api/health").json()
        assert (health.get("env"), health.get("auth"), health.get("storage")) == ("dev", "dev", "local")
        reg = api.get("/api/legal/contracts").json()
        marker = "QA-registry-" + uuid4().hex[:8]
        res = api.post("/api/legal/contracts", json={"kind": "logistics", "own_entity_id": reg["entities"][0]["id"],
                       "cp_name": marker, "subject": marker, "amount": 120000, "currency": "RUB"})
        res.raise_for_status()
        number = res.json()["number"]
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get("BROWSER_EXECUTABLE") or None, args=["--no-sandbox"])
            ctx = browser.new_context(extra_http_headers=headers, viewport={"width":1440,"height":920})
            page = ctx.new_page()
            page.set_default_timeout(20000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(base + "/legal?tab=contracts")
            rd = page.locator(".rd")
            search = rd.get_by_role("searchbox")
            search.fill(marker)
            expect(rd.locator("tbody tr")).to_have_count(1)
            expect(rd.locator("tbody tr")).to_contain_text(number)
            rd.locator("tbody .rd-name").click()
            expect(rd.get_by_role("complementary")).to_contain_text(marker)
            expect(rd.get_by_role("complementary")).to_contain_text("120")
            rd.get_by_role("button", name="Закрыть", exact=True).click()
            rd.get_by_role("button", name="Просмотр", exact=True).click()
            expect(rd.get_by_role("complementary")).to_contain_text(marker)
            rd.get_by_role("button", name="Контроль", exact=True).click()
            expect(rd.locator(".rd-board")).to_contain_text(marker)
            rd.get_by_role("button", name="Реестр", exact=True).click()
            rd.get_by_role("button", name="Настроить вид").click()
            rd.get_by_role("checkbox", name="Куратор", exact=True).check()
            rd.get_by_role("combobox", name="Плотность").select_option("2")
            expect(rd.get_by_role("columnheader", name="Куратор")).to_be_visible()
            rd.get_by_role("textbox", name="Название фильтра").fill("QA")
            rd.get_by_role("button", name="Сохранить фильтр").click()
            page.reload()
            rd.get_by_role("button", name="QA", exact=True).click()
            expect(rd.locator("tbody tr")).to_have_count(1)
            expect(rd.get_by_role("columnheader", name="Куратор")).to_be_visible()
            expect(rd).to_have_class("rd rd-density2")
            page.set_viewport_size({"width":390,"height":844})
            expect(rd.locator(".rd-mobile .rd-brief")).to_be_visible()
            rd.locator(".rd-mobile .rd-brief").click()
            expect(rd.get_by_role("complementary")).to_contain_text(marker)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
            assert not errors, errors
            browser.close()
        print("OK registry: all three modes, filtering, preview, saved preferences, mobile")


if __name__ == "__main__":
    main()
