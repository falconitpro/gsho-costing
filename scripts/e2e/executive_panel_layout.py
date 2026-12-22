"""Executive overview: aligned card pairs, bounded lists, one-column mobile, no lost actions."""
import copy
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
    user = {"X-Dev-User": "evgeniy@dobrov.pro"}
    response = httpx.get(base + "/api/workplace/executive", headers=user, trust_env=False, timeout=30)
    response.raise_for_status()
    baseline = response.json()
    shots = Path(os.getenv("BH_PANEL_SHOTS", "artifacts/acceptance/panel-layout"))
    shots.mkdir(parents=True, exist_ok=True)
    problems = 0
    total = 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("BROWSER_EXECUTABLE") or None, args=["--no-sandbox"])
        ctx = browser.new_context(extra_http_headers=user, viewport={"width": 1440, "height": 940})
        page = ctx.new_page()

        def mock_actions(route):
            offset = int(parse_qs(urlparse(route.request.url).query)["offset"][0])
            items = [{"key": f"work_task:{i}", "source_type": "work_task",
                      "title": f"Тестовое действие {i} — длинное название: проверить согласование документа и результат",
                      "target_link": "/tasks", "required_action": "Открыть задачу", "status": "open",
                      "due_at": "2026-01-01", "overdue": True, "context": "Тестовый объект с подробным описанием",
                      "priority": "high"} for i in range(offset, min(offset + 8, total))]
            route.fulfill(json={"items": items, "total": total, "counts": {"all": total, "work_task": total},
                                "generated_at": "2026-01-01T10:00:00Z"})

        def mock_executive(route):
            data = copy.deepcopy(baseline)
            x = data["executive"]
            x["escalations"] = [{"key": f"test:{i}", "group": f"test:{i}", "priority": "critical" if i == 0 else "high",
                                 "title": f"Проблема {i} — длинное наименование объекта, требуется проверка документа и согласования",
                                 "reason": "Просрочено согласование, нужно уточнить ответственного", "impact": None,
                                 "owner": "Тестовый сотрудник", "owner_role": "", "head": "", "direction": "Коммерция",
                                 "object_type": "сделка", "object_number": f"D-TEST-{i}", "next_action": "Уточнить статус",
                                 "url": "/deals", "due": None, "days": 3, "source": "test", "react_by": "2026-01-01",
                                 "assignment": None} for i in range(problems)]
            x["decisions"] = [{"key": f"decision:{i}", "title": f"Решение {i}", "count": i + 1, "url": "/tasks",
                               "items": [{"title": "Длинное описание решения для проверки", "sub": "Тестовые данные", "url": "/tasks"}]}
                              for i in range(min(problems, 5))]
            x["assignments"].update(open=problems, overdue=problems // 2, today=0, review=0,
                                    items=[{"id": f"test{i}", "number": f"П-{i}", "title": f"Поручение {i}: проверить длинное описание",
                                            "assignee": "Тестовый сотрудник", "executor": "", "due_on": "2026-01-01", "overdue": True,
                                            "status": "open", "status_title": "В работе", "priority": "high", "priority_title": "Высокий"}
                                           for i in range(min(problems, 3))])
            x["deadlines"] = [{"on": "2026-01-01", "title": f"Срок {i}: проверить комплект документов и результат",
                               "sub": "Тест", "type": "Договор", "who": "Тестовый сотрудник", "url": "/tasks", "urgency": "overdue"}
                              for i in range(min(problems, 5))]
            route.fulfill(json=data)

        page.route("**/api/workplace/actions?*", mock_actions)
        page.route("**/api/workplace/executive", mock_executive)
        page.route("**/api/workplace/executive?*", mock_executive)
        page.goto(base)
        switch = page.get_by_role("switch", name="Новый вид")
        if switch.get_attribute("aria-checked") != "true":
            switch.click()
        queue = page.locator(".bh-exec-grid .bh-action-queue")
        expect(queue.get_by_text("Нет действий в этом разделе")).to_be_visible(timeout=15000)
        for width in (360, 390, 768, 834, 1024, 1152, 1280, 1440, 1920):
            page.set_viewport_size({"width": width, "height": 940})
            for label, problems, total in (("empty", 0, 0), ("one", 1, 1), ("long-left", 9, 0),
                                           ("long-right", 0, 21), ("long-both", 9, 21)):
                with page.expect_response(lambda r: "/api/workplace/executive" in r.url):
                    page.locator(".wp-exec-refresh").click()
                with page.expect_response(lambda r: "/api/workplace/actions?" in r.url):
                    queue.get_by_role("button", name="Обновить").click()
                expect(page.locator(".bh-exec-grid .bh-queue .bh-line")).to_have_count(min(problems, 5))
                if total:
                    expect(queue.locator(".bh-action-list li")).to_have_count(min(8, total))
                else:
                    expect(queue.get_by_text("Нет действий в этом разделе")).to_be_visible()
                # Wait until the refreshed list is committed, not the previous same-size result.
                if total > 8:
                    page.wait_for_function("""() => {
                      const b = document.querySelector('.bh-action-body');
                      return b && b.querySelector('.bh-action-list') && b.scrollHeight > b.clientHeight;
                    }""")
                page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
                sizes = page.evaluate("""() => {
                  const grid = document.querySelector('.bh-exec-grid');
                  const rect = el => {
                    const r = el.getBoundingClientRect();
                    return {x:r.x,y:r.y,w:r.width,h:r.height,b:r.bottom,r:r.right};
                  };
                  const scroll = s => { const el = document.querySelector(s); return {client:el.clientHeight,scroll:el.scrollHeight}; };
                  return {grid:rect(grid),cards:[...grid.children].map(c => ({...rect(c),class:c.className})),
                    cols:getComputedStyle(grid).gridTemplateColumns.split(' ').length,
                    gap:parseFloat(getComputedStyle(grid).rowGap), overflow:document.documentElement.scrollWidth-innerWidth,
                    body:scroll('.bh-action-body'), issues:scroll('.bh-queue .bh-panel-scroll'),
                    decisions:scroll('.bh-decisions-body'), departments:[...grid.querySelectorAll('.bh-dept-tile')].map(rect)};
                }""")
                info = (width, label, sizes)
                cards, grid, gap = sizes["cards"], sizes["grid"], sizes["gap"]
                assert len(cards) == 7 and sizes["overflow"] <= 2, info
                near = lambda a, b: abs(a - b) <= 2
                assert "bh-dept-panel" in cards[-1]["class"] and near(cards[-1]["w"], grid["w"]), info
                if sizes["cols"] == 2:
                    for i in (0, 2, 4):
                        left, right = cards[i:i + 2]
                        assert near(left["y"], right["y"]) and near(left["b"], right["b"]), info
                        assert near(left["w"], right["w"]) and near(left["x"], grid["x"]) and near(right["r"], grid["r"]), info
                        assert near(right["x"] - left["r"], gap), info
                        assert near(cards[i + 2]["y"] - left["b"], gap), info
                else:
                    assert sizes["cols"] == 1, info
                    for a, b in zip(cards, cards[1:]):
                        assert near(a["x"], b["x"]) and near(a["w"], b["w"]) and near(b["y"] - a["b"], gap), info
                if width >= 1440:
                    assert sizes["cols"] == 2, info
                if width < 900:
                    assert sizes["cols"] == 1, info
                assert sizes["body"]["client"] <= 253 and sizes["issues"]["client"] <= 253 and sizes["decisions"]["client"] <= 197, info
                if not total:
                    assert sizes["body"]["client"] < 65, info
                if label == "empty":
                    assert cards[0]["h"] < 240 and cards[1]["h"] < 240, info
                if total > 8:
                    assert sizes["body"]["scroll"] > sizes["body"]["client"], info
                    queue.locator(".bh-action-body").evaluate("el => { el.scrollTop = el.scrollHeight; }")
                    expect(queue.get_by_role("button", name="Далее")).to_be_visible()
                    queue.locator(".bh-action-body").evaluate("el => { el.scrollTop = 0; }")
                if problems > 5:
                    assert sizes["issues"]["scroll"] > sizes["issues"]["client"], info
                if sizes["departments"]:
                    assert all(near(d["w"], sizes["departments"][0]["w"]) for d in sizes["departments"]), info
                if width in (390, 1024, 1440) and label in ("empty", "long-both", "long-right"):
                    page.evaluate("window.scrollTo(0, 0)")
                    page.screenshot(path=shots / f"executive-{width}-{label}.png", full_page=True)
            print(f"OK width={width}: 5 scenarios, aligned pairs / mobile stack, bounded lists and pager", flush=True)
        switch.click()
        classic = page.locator(".wpx-classic-overview")
        expect(classic).to_be_visible()
        for width in (390, 1440):
            page.set_viewport_size({"width": width, "height": 940})
            sizes = page.evaluate("""() => {
              const g=document.querySelector('.wpx-classic-overview'), r=el=>{const b=el.getBoundingClientRect();return {x:b.x,y:b.y,w:b.width,b:b.bottom};};
              return {g:r(g),c:[...g.children].map(r),overflow:document.documentElement.scrollWidth-innerWidth};
            }""")
            assert sizes["overflow"] <= 2 and len(sizes["c"]) == 4, sizes
            a, b, assignments, analytics = sizes["c"]
            assert abs(assignments["w"] - sizes["g"]["w"]) <= 2 and abs(analytics["w"] - sizes["g"]["w"]) <= 2, sizes
            if width == 1440:
                assert abs(a["w"] - b["w"]) <= 2 and abs(a["b"] - b["b"]) <= 2, sizes
            page.screenshot(path=shots / f"classic-{width}.png", full_page=True)
        browser.close()
    print("OK classic overview: aligned first row and full-width lower blocks", flush=True)


if __name__ == "__main__":
    main()
