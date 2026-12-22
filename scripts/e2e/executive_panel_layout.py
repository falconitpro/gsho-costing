"""The executive overview grows naturally and keeps bounded long lists accessible."""
import os
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import httpx
from playwright.sync_api import sync_playwright, expect


def main():
    base = os.getenv("BASE_URL", "http://127.0.0.1:5173").rstrip("/")
    if urlparse(base).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit("Local dev stand only")
    if httpx.get(base + "/api/health", trust_env=False).json().get("auth") != "dev":
        raise SystemExit("Dev auth required")
    total = 0
    shots = Path(os.getenv("BH_PANEL_SHOTS", "artifacts/acceptance/panel-layout"))
    shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("BROWSER_EXECUTABLE") or None, args=["--no-sandbox"])
        ctx = browser.new_context(extra_http_headers={"X-Dev-User": "evgeniy@dobrov.pro"},
                                  viewport={"width": 1440, "height": 940})
        page = ctx.new_page()

        def mock(route):
            offset = int(parse_qs(urlparse(route.request.url).query)["offset"][0])
            items = [{"key": f"work_task:{i}", "source_type": "work_task",
                      "title": f"Тестовое действие {i} — длинное название: проверить согласование документа и результат",
                      "target_link": "/tasks", "required_action": "Открыть задачу",
                      "status": "open", "due_at": "2026-01-01", "overdue": True,
                      "context": "Тестовый объект с подробным описанием", "priority": "high"}
                     for i in range(offset, min(offset + 8, total))]
            route.fulfill(json={"items": items, "total": total, "counts": {"all": total, "work_task": total},
                                "generated_at": "2026-01-01T10:00:00Z"})

        page.route("**/api/workplace/actions?*", mock)
        page.goto(base)
        switch = page.get_by_role("switch", name="Новый вид")
        if switch.get_attribute("aria-checked") != "true":
            switch.click()
        queue = page.locator(".bh-exec-grid .bh-action-queue")
        expect(queue.get_by_text("Нет действий в этом разделе")).to_be_visible(timeout=15000)
        for width in (360, 390, 768, 834, 1024, 1152, 1440, 1920):
            page.set_viewport_size({"width": width, "height": 940})
            empty_queue = None
            company_height = None
            for total in (0, 1, 21):
                queue.get_by_role("button", name="Обновить").click()
                if total:
                    expect(queue.locator(".bh-action-list li")).to_have_count(min(8, total))
                else:
                    expect(queue.get_by_text("Нет действий в этом разделе")).to_be_visible()
                sizes = page.evaluate("""() => {
                  const grid = document.querySelector('.bh-exec-grid');
                  const rect = el => {
                    const r = el.getBoundingClientRect();
                    return {x:r.x,y:r.y,w:r.width,h:r.height,b:r.bottom};
                  };
                  const stacks = [...grid.children].map(c => ({
                    ...rect(c), cards:[...c.children].map(rect)
                  }));
                  const body = document.querySelector('.bh-action-body');
                  const queue = document.querySelector('.bh-action-queue');
                  return {stacks, queue:rect(queue), overflow: document.documentElement.scrollWidth - innerWidth,
                    body:{client:body.clientHeight,scroll:body.scrollHeight}, height:grid.getBoundingClientRect().height};
                }""")
                assert sizes["overflow"] <= 2, (width, total, sizes)
                for stack in sizes["stacks"]:
                    # Adjacent cards use the declared gap, not leftover space from another column.
                    for a, b in zip(stack["cards"], stack["cards"][1:]):
                        assert 9 <= b["y"] - a["b"] <= 13, (width, total, sizes)
                if width > 900:
                    a, b = sizes["stacks"]
                    assert abs(a["y"] - b["y"]) <= 1 and a["x"] < b["x"], (width, total, sizes)
                else:
                    a, b = sizes["stacks"]
                    assert 9 <= b["y"] - a["b"] <= 13, (width, total, sizes)
                if total == 0:
                    empty_queue = sizes["queue"]["h"]
                    company_height = sizes["stacks"][0]["h"]
                    assert empty_queue < (220 if width <= 760 else 175), (width, total, sizes)
                    assert sizes["body"]["client"] < 65, (width, total, sizes)
                else:
                    assert abs(sizes["stacks"][0]["h"] - company_height) <= 1, (width, total, sizes)
                    assert sizes["queue"]["h"] > empty_queue, (width, total, sizes)
                if total == 21:
                    assert sizes["body"]["scroll"] > sizes["body"]["client"], (width, total, sizes)
                    assert sizes["body"]["client"] <= 301, (width, total, sizes)
                    queue.locator(".bh-action-body").evaluate("(el) => { el.scrollTop = el.scrollHeight; }")
                    expect(queue.get_by_role("button", name="Далее")).to_be_visible()
                    queue.locator(".bh-action-body").evaluate("(el) => { el.scrollTop = 0; }")
                else:
                    assert sizes["body"]["scroll"] <= sizes["body"]["client"] + 1, (width, total, sizes)
                if width in (390, 1440) and total in (0, 21):
                    page.evaluate("window.scrollTo(0, 0)")
                    page.screenshot(path=shots / f"executive-{width}-{total}.png", full_page=True)
            print(f"OK width={width}: 0/1/21 actions, compact cards, independent stacks, scroll and pager", flush=True)
        browser.close()


if __name__ == "__main__":
    main()
