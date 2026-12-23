"""Проверка смены без сети. Только отдельная база с синтетическим назначенным нарядом."""
import os
from urllib.parse import urlparse

import httpx
from playwright.sync_api import sync_playwright, expect

base = os.environ.get("BASE_URL", "http://127.0.0.1:5173").rstrip("/")
# Этот сценарий изменяет наряд. Никогда не запускать на рабочем или общем стенде.
url = urlparse(base)
if os.getenv("BH_DISPOSABLE_DB") != "1" or url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost", "::1"}:
    raise SystemExit("Нужен локальный одноразовый стенд (BH_DISPOSABLE_DB=1)")
health = httpx.get(base + "/api/health", timeout=10, trust_env=False).json()
if health.get("env") != "dev" or health.get("auth") != "dev" or health.get("storage") != "local":
    raise SystemExit("Требуется dev-стенд с тестовым входом и локальным хранилищем")
order = os.environ["BH_TEST_ORDER"]
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.environ.get("BROWSER_EXECUTABLE") or None, args=["--no-sandbox"])
    ctx = browser.new_context(extra_http_headers={"X-Dev-User": "engineer@example.com"}, viewport={"width":390, "height":844})
    page = ctx.new_page()
    page.set_default_timeout(12000)
    page.on("pageerror", lambda e: print(e, flush=True))
    page.goto(base + "/field/index.html#" + order)

    def unlock():
        page.fill("#secret", "Тест-смена-2026")
        page.click("#unlock")
        page.wait_for_selector("#work", state="visible")

    unlock()
    ctx.set_offline(True)
    page.fill("#text", "Проверка гидравлики")
    page.fill("#meter", "121.5")
    page.click("#notes button")
    expect(page.locator("#count")).to_contain_text("· 1")
    page.locator("#checks input").first.check()
    expect(page.locator("#count")).to_contain_text("· 2")
    page.set_input_files("#file", "frontend/public/apple-touch-icon.png")
    page.click("#photos button")
    expect(page.locator("#count")).to_contain_text("· 3")
    page.reload()
    page.fill("#secret", "Другой-пароль")
    page.click("#unlock")
    expect(page.locator("#status")).to_contain_text("Проверьте пароль")
    unlock()
    expect(page.locator("#count")).to_contain_text("· 3")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    ctx.set_offline(False)
    expect(page.locator("#status")).to_contain_text("Синхронизация завершена", timeout=25000)
    expect(page.locator("#count")).to_contain_text("· 0")
    result = ctx.request.get(base + "/api/service/orders/" + order).json()
    assert result["checklist"][0]["done"]
    assert len(result["photos"]) == 1
    assert [e["payload"]["meter_hours"] for e in result["events"] if e["kind"] == "note"] == [121.5]
    assert len([e for e in result["events"] if e["offline"]]) == 3
    print("OK offline · 3 events · reload · sync", flush=True)
    # На другом устройстве этот пункт подтвердили после ухода инженера под землю.
    supervisor = pw.request.new_context(extra_http_headers={"X-Dev-User": "service@example.com"})
    endpoint = base + "/api/service/orders/" + order
    ctx.set_offline(True)
    page.locator("#checks input").first.uncheck()
    expect(page.locator("#count")).to_contain_text("· 1")
    other = supervisor.post(endpoint + "/events", data={"kind": "checklist", "base_version": result["version"],
                            "payload": {"item_id": result["checklist"][0]["id"], "done": True}})
    assert other.ok and other.json()["event"]["result"] == "applied"
    ctx.set_offline(False)
    expect(page.locator("#status")).to_contain_text("неподтверждённые", timeout=25000)
    conflict = supervisor.get(endpoint).json()
    assert len(conflict["open_conflicts"]) == 1 and conflict["checklist"][0]["done"]
    decision = supervisor.post(endpoint + "/events", data={"kind": "resolve", "base_version": conflict["version"],
                               "payload": {"event_id": conflict["open_conflicts"][0]["id"], "decision": "accept"}})
    assert decision.ok and decision.json()["event"]["result"] == "applied"
    page.click("#sync")
    expect(page.locator("#queue")).to_contain_text("Руководитель принял")
    page.click("#queue button")
    expect(page.locator("#count")).to_contain_text("· 0")
    assert not supervisor.get(endpoint).json()["checklist"][0]["done"]
    supervisor.dispose()
    print("OK offline · conflict · supervisor · receipt", flush=True)

    # Сеть вернулась, пока отметка сохранялась. После успешного POST
    # оборвался GET наряда. Повторная синхронизация не дублирует событие.
    reads = []
    pushes = []

    def interrupt_refresh(route):
        reads.append(route.request.url)
        if len(reads) == 2:
            route.abort()
        else:
            route.continue_()

    page.route("**/api/service/orders/" + order, interrupt_refresh)
    page.on("request", lambda req: pushes.append(req.post_data_json["events"][0]["id"])
            if req.url.endswith("/api/service/sync/push") else None)
    page.locator("#checks input").first.evaluate("""box => {
        box.click();
        window.dispatchEvent(new Event("online"));
        window.dispatchEvent(new Event("online"));
    }""")
    expect(page.locator("#status")).to_contain_text("Нет ответа сервера", timeout=25000)
    expect(page.locator("#count")).to_contain_text("· 0")
    expect(page.locator("#checks input").first).to_be_checked()
    assert len(reads) == 2 and len(pushes) == 1
    ctx.set_offline(True)
    page.reload()
    unlock()
    expect(page.locator("#checks input").first).to_be_checked()
    ctx.set_offline(False)
    expect(page.locator("#status")).to_contain_text("Синхронизация завершена", timeout=25000)
    assert len(pushes) == 1
    refreshed = ctx.request.get(endpoint).json()
    assert refreshed["checklist"][0]["done"]
    assert sum(e["id"] == pushes[0] for e in refreshed["events"]) == 1
    print("OK reconnect during save · interrupted refresh · no duplicate", flush=True)
    browser.close()
