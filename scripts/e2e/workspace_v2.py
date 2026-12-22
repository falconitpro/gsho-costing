"""Проверка 16 профилей на отдельном dev-стенде с тестовыми пользователями."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

base = os.environ.get("BASE_URL", "http://127.0.0.1:5173")
profiles = ["evgeniy@dobrov.pro"] + [x + "@example.com" for x in
    "manager logist service cd fd admin observer lawyer engineer payroll office purchasing.ui intl.ui warranty accountant".split()]
dest = Path(os.environ.get("BH_SHOTS", "artifacts/workspace"))
dest.mkdir(parents=True, exist_ok=True)
errors = []
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.environ.get("BROWSER_EXECUTABLE") or None, args=["--no-sandbox"])
    for i, user in enumerate(profiles):
        ctx = browser.new_context(extra_http_headers={"X-Dev-User": user}, viewport={"width": 1440, "height": 940})
        page = ctx.new_page()
        page.set_default_timeout(12000)
        page.on("pageerror", lambda e: errors.append((user, str(e))))
        page.on("response", lambda r: errors.append((user, r.status, r.url)) if "/api/" in r.url and (r.status >= 500 or r.status == 403) else None)
        try:
            page.goto(base)
            btn = page.locator(".bh-switch")
            btn.wait_for()
            assert btn.get_attribute("aria-checked") == "false"
            btn.click()
            home = page.locator(".bh-overview" if not i else ".bh-columns")
            home.wait_for()
            page.reload()
            home.wait_for()
            for width in ([360,390,430,768,834,1024,1152,1280,1366,1440,1600,1920] if not i else [360,768,1440]):
                page.set_viewport_size({"width":width,"height":920})
                page.wait_for_timeout(120)
                if page.evaluate("document.documentElement.scrollWidth > innerWidth + 1"):
                    errors.append((user,width,"overflow"))
                if width <= 430:
                    assert page.locator(".bh-dock").is_visible()
                if width in (360,768,1440):
                    page.screenshot(path=dest/f"{i}-{width}.png")
            if not i:
                page.locator(".bh-overview .wpx-kpi").first.click()
                page.locator(".sec-modal[aria-modal=true]").first.wait_for()
                page.keyboard.press("Escape")
            if i == 1:
                page.set_viewport_size({"width":390, "height":844})
                page.locator('.bh-dock a[href="/tasks"]').click()
                page.wait_for_url("**/tasks")
                page.wait_for_selector("main", state="visible")
                page.wait_for_selector("text=Загружаем раздел…", state="hidden")
                assert not page.locator('.bh-dock').is_visible()
                page.go_back()
                home.wait_for()
            btn.click()
            assert btn.get_attribute("aria-checked") == "false"
            print("OK", i, flush=True)
        except Exception as e:
            errors.append((user, str(e)[:350]))
            page.screenshot(path=dest/f"error-{i}.png")
            print(errors[-1],flush=True)
        finally:
            ctx.close()
    browser.close()
print("errors",errors)
assert not errors
