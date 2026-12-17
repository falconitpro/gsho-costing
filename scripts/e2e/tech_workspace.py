"""Проверка новой карты на локальном стенде с двумя подготовленными машинами."""
import sys
from uuid import UUID

from playwright.sync_api import sync_playwright


def check(browser, deal, role):
    page = browser.new_page(viewport={"width": 1137, "height": 588},
                            extra_http_headers={"X-Dev-User": role + "@example.com"})
    page.set_default_timeout(45000)
    errors, writes, simulated = [], [], []
    mode_test = "edit"
    variants, saved = [], []
    launches = []
    expected = []
    review_keys = []
    release_rows = {}
    document_ops = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def local_only(route):
        req = route.request
        if not req.url.startswith("http://localhost:5179/"):
            return route.abort()
        if req.url.endswith("/release/status?pid=") and req.method == "GET":
            data = route.fetch().json()
            release_rows.update({x["model"]:set(x["pendingKeys"]) for x in data["items"]})
            return route.fulfill(json=data)
        if mode_test == "offline" and "/pilot?revision=" in req.url:
            return route.abort()
        if mode_test == "questions" and "/pilot?revision=" in req.url:
            entries = [dict(key=k, category="Режим", owner="Завод", reason="Проверить базу измерения",
                            disputed=True, tips=["Режим", "Состав"], parts=["Пункт один", "Пункт два"],
                            question="Подтвердите длительность", approved=False) for k in review_keys]
            entries[1]["preliminary"]=dict(value="7 м³",file="Demo · H8",fromKey=review_keys[0])
            return route.fulfill(json=dict(state="done", mode="semantic", items=[],
                reviewDesk=dict(items=entries, counts={"Режим":len(entries)})))
        if mode_test in ("pilot","resume") and req.url.endswith("/pilot") and req.method == "POST":
            launches.append((req.url, req.post_data_json))
            return route.fulfill(json={"ok": True})
        if mode_test in ("pilot","resume") and "/pilot?revision=" in req.url:
            if launches:
                return route.fulfill(json=dict(state="pending", mode="semantic"))
            if mode_test=="resume":
                return route.fulfill(json=dict(state="done",mode="semantic",items=[],failed=True,
                   ai=0,continuation="b"*64,semanticStats=dict(accepted=2,contested=1,skipped=5)))
            return route.fulfill(json=dict(state="done", mode="semantic", items=[], failed=True,
                ai=0, aiTrace=dict(codes=dict(attempts=1, replies=1, blocked=0, errors=0))))
        if mode_test == "edition" and req.url.endswith("/technical/batch/grid"):
            saved.append(req.post_data_json)
            return route.fulfill(json={})
        if mode_test == "edition" and "/pilot?revision=" in req.url:
            options = [dict(battery=b, mass=12500, payload=15500, total=28000, delta=0,
                            edits=[dict(key=k, proposal=f"Исполнение {b}") for k in variants])
                       for b in ("215", "350")]
            return route.fulfill(json=dict(state="done", mode="local", items=[], decisions=[],
                                            choice=dict(members=variants, options=options)))
        if req.url.endswith("/technical/batch/grid") and mode_test == "save":
            simulated.append(req.post_data_json[0])
            return route.fulfill(json={})
        if mode_test=="document" and req.url.endswith(("/technical/batch/grid","/technical/batch/undo-grid")):
            document_ops.append(req.post_data_json[0])
            return route.fulfill(json={})
        if req.url.endswith("/technical"):
            data = route.fetch().json()
            pos = data["positions"][0]
            if mode_test=="document":
                pos["revision"]+=len(document_ops)
                for r in [r for r in pos["data"]["rows"] if not any(r.get(k) for k in ("blocked","internal","decision","proposal_draft","derived"))][:2]:
                    r.update(source_group="demo",document="Пример.xlsx",state="verify",
                             answer=dict(value="20",file="Пример.xlsx",confirmed=False))
            if mode_test=="questions":
                review_keys[:] = [r["key"] for r in pos["data"]["rows"]
                                  if not any(r.get(k) for k in ("internal","blocked","offer","decision"))][:2]
                next(r for r in pos["data"]["rows"] if r["key"]==review_keys[1]).pop("answer",None)
            if mode_test=="edit" and not any((r.get("answer") or {}).get("value") for r in pos["data"]["rows"]):
                # A newly seeded two-machine stand may not yet have an imported workbook.
                row=next(r for r in pos["data"]["rows"] if r["key"]=="common.width")
                row.update(answer=dict(value="2400",confirmed=False),state="match",
                           quality=[],insight=None,warning=None,clientCheck=None,cross=None)
            if mode_test == "offline":
                expected[:] = [(req.url + "/" + pos["id"] + "/pilot", {"revision": pos["revision"]})]
            if mode_test == "edition":
                variants[:] = [r["key"] for r in pos["data"]["rows"] if not any(
                    r.get(prop) for prop in ("derived", "internal", "blocked", "decision",
                                             "dependency_review", "proposal_draft", "offer")
                ) and r.get("state") != "diff" and not r.get("preliminary")][:4]
                assert len(variants) == 4
            if mode_test == "readonly":
                data["editable"] = False
            if mode_test == "stale":
                pos["stale"] = True
            if mode_test == "save" and simulated:
                pos["revision"] += 1
                edit = simulated[0]["edits"][0]
                row = next(r for r in pos["data"]["rows"] if r["key"] == edit["key"])
                row["answer"] = dict(row.get("answer") or {}, value=edit["factory"], confirmed=False)
                confirmed = next(r for r in pos["data"]["rows"] if r != row and not r.get("internal") and not r.get("blocked") and not (r.get("answer") or {}).get("value"))
                confirmed.update(batch_match=True, answer=dict(value="Тест", confirmed=True), state="match", quality=[], insight=None)
            return route.fulfill(json=data)
        if "/technical" in req.url and req.method != "GET":
            writes.append(req.method)
            return route.abort()
        route.continue_()

    page.route("**/*", local_only)
    page.goto(f"http://localhost:5179/deals/{UUID(deal)}?tab=technique")
    page.get_by_text("Новый вид · Техника", exact=True).first.click()
    shell = page.locator(".wxShell")
    grid = shell.locator(".wxGrid")
    grid.wait_for()
    page.get_by_label("Действие по строке").select_option("5")
    assert grid.locator("tr[data-line]").count() > 0
    assert not grid.locator('[data-tone="1"]').count()
    page.get_by_label("Действие по строке").select_option("0")
    actions = shell.get_by_label("Действие по строке")
    pending = int(actions.locator('option[value="pending"]').inner_text().split("·")[-1])
    groups = actions.locator('option[value^="work:"]').all_inner_texts()
    assert sum(int(title.split("·")[-1]) for title in groups) == pending
    actions.select_option("pending")
    assert grid.locator("tr[data-line]").count() == pending
    shell.get_by_text("Все строки", exact=True).click()
    actions.select_option("work:0")
    assert grid.locator("tr[data-line]").count() == int(groups[0].split("·")[-1])
    shell.get_by_text("Все строки", exact=True).click()
    for w, h in [(1137, 588), (1366, 768), (390, 844), (1440, 900)]:
        page.set_viewport_size({"width": w, "height": h})
        path = f"/deals/{UUID(deal)}"
        links = shell.locator(".wxTrail a")
        assert links.evaluate_all("els=>els.map(a=>a.getAttribute('href'))") == ["/", "/deals", path]
        assert shell.locator(".wxRelated a").evaluate_all("els=>els.map(a=>a.search)") == [
            "?tab=request", "?tab=positions", "?tab=offers"]
        for label in ("На весь экран", "Показать меню"):
            run_button = shell.locator(".wxHead .tpRun")
            assert run_button.is_visible()
            box = run_button.bounding_box()
            assert box["x"] >= 0 and box["x"]+box["width"] <= w and box["y"]+box["height"] <= h
            logo = shell.locator(".wxLogo img")
            logo.wait_for()
            page.wait_for_function("()=>document.querySelector('.wxLogo img')?.naturalWidth>0")
            assert links.count() == 3 and links.last.is_visible()
            assert shell.evaluate("e=>e.scrollWidth<=e.clientWidth")
            shell.get_by_text(label, exact=True).click()
        for mode in ("roomy", "compact", "tight"):
            page.get_by_label("Плотность таблицы").select_option(mode)
            count = grid.evaluate("""t => {
              const bottom=t.parentElement.getBoundingClientRect().bottom;
              return [...t.querySelectorAll('tr[data-line]')].filter(r=>r.getBoundingClientRect().bottom<=bottom).length
            }""")
            print(role, w, mode, count, flush=True)
            assert count and shell.evaluate("e=>e.scrollWidth<=e.clientWidth")
            if w == 1137:
                assert count >= {"roomy": 5, "compact": 7, "tight": 9}[mode]
    field = grid.locator('textarea[data-grid="factory"]').first
    before = field.input_value()
    field.fill("Отменяемая правка")
    assert shell.locator(".tpRun").is_disabled()
    assert not shell.locator(".wxTrail a, .wxRelated a").count()
    shell.get_by_text("Отменить правки").click()
    assert field.input_value() == before
    mode_test = "save"
    field.fill("Тестовый ответ")
    assert shell.get_by_text("Прежний вид").is_disabled()
    shell.locator(".tgSave").wait_for(state="hidden")
    assert len(simulated) == 1 and field.input_value() == "Тестовый ответ"
    assert field.evaluate("el=>el===document.activeElement")
    assert not simulated[0]["edits"][0].get("confirm")
    shell.get_by_role("button", name="Принять совпадения").first.click()
    page.locator(".wxDrawer").wait_for()
    page.keyboard.press("Escape")
    mode_test = "edit"
    shell.locator(".wxMachines button").last.click()
    grid.locator("tr[data-line] button").first.click()
    page.locator(".wxDrawer").wait_for()
    page.keyboard.press("Escape")
    page.locator(".wxDrawer").wait_for(state="hidden")
    page.get_by_label("Поиск по карте").fill("нетТакогоПараметра")
    assert not grid.locator("tr[data-line]").count()
    page.get_by_label("Поиск по карте").fill("")
    # Сводка сделки: все машины на одном экране, число открывает именно эти строки другой машины.
    shell.locator(".wxNav>button").filter(has_text="Сделка").click()
    board = shell.locator(".wxBoard")
    assert board.locator("tbody tr").count() == 2
    cell = board.locator("tbody tr").first.locator("td button").first
    amount = int(cell.inner_text())
    cell.click()
    grid.locator("tr[data-line]").first.wait_for()
    assert grid.locator("tr[data-line]").count() == amount
    assert shell.locator(".wxMachines button").first.get_attribute("aria-pressed") == "true"
    shell.get_by_text("Все строки", exact=True).click()
    shell.locator(".wxOptions summary").click()
    shell.locator(".wxOptions").get_by_text("Справочник", exact=True).click()
    page.locator(".wxDrawer h2").filter(has_text="Инженерный справочник").wait_for()
    page.locator(".wxDrawer").get_by_label("Поиск в справочнике").wait_for()
    page.locator(".wxDrawer .wxClose").click()
    page.locator(".wxDrawer").wait_for(state="hidden")
    shell.locator(".wxNav>button").filter(has_text="Сделка").click()
    for label in ("Вопросы и дозапросы", "Требования и обязательства", "Проверки", "Разбор и расчёт", "Выпуск по сделке"):
        shell.get_by_text(label, exact=True).click()
        assert shell.evaluate("e=>e.scrollWidth<=e.clientWidth")
    last = shell.locator(".twlist article").last
    model = last.locator("h3").inner_text()
    assert model in shell.locator(".wxMachines button").last.inner_text()
    pending_link = last.locator("button").filter(has_text="До КП")
    left = int(pending_link.inner_text().split("·")[-1])
    pending_link.click()
    grid.locator("tr[data-line]").first.wait_for()
    assert grid.locator("tr[data-line]").count() == left
    assert set(grid.locator("tr[data-line]").evaluate_all("els=>els.map(e=>e.dataset.line)")) == release_rows[model]
    assert shell.locator(".wxMachines button").last.get_attribute("aria-pressed") == "true"
    shell.get_by_text("Все строки", exact=True).click()
    assert not errors, errors
    shell.locator(".wxNav>button").filter(has_text="Характеристики").click()
    for tab in shell.locator(".wxNav>button").all():
        if tab.is_enabled():
            tab.click()
            assert tab.get_attribute("aria-pressed") == "true"
    shell.get_by_text("Прежний вид").click()
    shell.wait_for(state="hidden")
    for mode_test in ("readonly", "stale"):
        page.reload()
        page.get_by_text("Новый вид · Техника", exact=True).first.click()
        shell.wait_for()
        shell.get_by_text("Только чтение" if mode_test == "readonly" else "Требования изменились").first.wait_for()
        assert not grid.locator("textarea").count()
        assert not shell.locator(".tpRun").count()
        shell.get_by_text("Прежний вид").click()
    mode_test = "edition"
    page.reload()
    page.get_by_text("Новый вид · Техника", exact=True).first.click()
    shell.locator(".wxNav>button").filter(has_text="Решения").click()
    shell.locator(".wxQueue button").filter(has_text="Выбрать исполнение").first.click()
    for battery in ("215", "350"):
        shell.locator(".wxArticle button").filter(has_text=f"АКБ {battery}").click()
        assert not saved and shell.locator(".wxArticle small").filter(has_text=f"Исполнение {battery}").count() == 4
    with page.expect_request("**/technical/batch/grid"):
        shell.get_by_text("Сохранить в черновик КП", exact=False).click()
    page.wait_for_load_state("networkidle")
    assert len(saved) == len(saved[0]) == 1
    assert saved[0][0]["edits"] == [dict(key=k, proposal="Исполнение 350") for k in variants]
    mode_test="document"
    page.reload()
    selector=shell.get_by_label("Сверить ответы завода",exact=True)
    assert "Сверить по документу · 2" in selector.inner_text()
    actions=shell.get_by_label("Действие по строке",exact=True).inner_text()
    # Отдельные строки и групповая сверка названы по-разному; в разбивке «До КП» группа с тем же числом.
    assert "Проверить по одной · " in actions and "Сверить · " not in actions, actions
    assert actions.count("Сверить по документу · ") <= 1 and "Сверить по документу · 2" in selector.inner_text(), actions
    assert ".xlsx" not in actions and "ABC" not in actions, actions
    selector.select_option("demo")
    assert grid.locator("tr[data-line]").count()==2
    grid.get_by_label("Выбрать видимые ответы документа").check()
    attestation=shell.get_by_label("Завод подтвердил выбранное в оригинале")
    record=shell.get_by_text("Зафиксировать · 2",exact=True)
    assert record.is_disabled()
    attestation.check()
    assert record.is_enabled()
    line=grid.locator('tr[data-line] td:first-child input').first
    line.uncheck()
    line.check()
    assert not attestation.is_checked() and record.is_disabled()
    attestation.check()
    record.click()
    shell.get_by_text("Отменить запись",exact=True).click()
    page.wait_for_load_state("networkidle")
    assert len(document_ops)==2 and document_ops[0]["source_id"]=="demo"
    assert document_ops[1]["keys"]==[e["key"] for e in document_ops[0]["edits"]]
    mode_test = "questions"
    page.reload()
    shell.get_by_label("Действие по строке").select_option("ai")
    assert grid.locator("tr[data-line]").count()==2
    grid.get_by_text("Предварительно: 7 м³ · не подтверждено",exact=True).wait_for()
    shell.locator(".wxNav>button").filter(has_text="Решения").click()
    shell.get_by_label("Причина проверки").select_option("ai")
    shell.get_by_text("Проверить базу измерения", exact=True).first.wait_for()
    shell.get_by_text("Следующий вопрос ›",exact=True).click()
    shell.get_by_text("Черновик дозапроса",exact=True).click()
    shell.get_by_text("Подтвердите длительность",exact=True).wait_for()
    assert not writes
    shell.locator(".wxNav>button").filter(has_text="Характеристики").click()
    mode_test = "offline"
    page.reload()
    shell.locator(".tpRun").filter(has_text="Обновить статус").wait_for()
    mode_test = "pilot"
    shell.locator(".tpRun").click()
    shell.get_by_text("Повторить разбор", exact=True).click()
    page.get_by_role("button", name="Отмена", exact=True).click()
    assert not launches
    shell.get_by_text("Прежний вид").click()
    page.locator(".tpRun").filter(has_text="Повторить разбор").wait_for()
    assert page.locator(".tpMore[open]").count() == 0
    page.get_by_text("Новый вид · Техника", exact=True).click()
    shell.locator(".wxNav>button").filter(has_text="Решения").click()
    shell.get_by_text("Ответ ИИ не принят", exact=False).first.wait_for()
    shell.get_by_text("Повторить разбор", exact=True).click()
    page.get_by_role("button", name="Запустить разбор").click()
    shell.locator(".tpRun").filter(has_text="Идёт разбор").wait_for()
    assert shell.locator(".tpRun").is_disabled() and len(launches)==1
    assert launches == expected
    launches.clear()
    mode_test="resume"
    page.reload()
    shell.get_by_text("Продолжить разбор",exact=True).click()
    page.get_by_role("button",name="Продолжить",exact=True).click()
    shell.locator(".tpRun").filter(has_text="Идёт разбор").wait_for()
    assert launches==[(expected[0][0],dict(expected[0][1],continuation="b"*64))]
    assert not errors and not writes, (errors, writes)
    page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=sys.argv[2], args=["--no-sandbox"])
        for role in sys.argv[3:] or ["manager"]:
            check(browser, sys.argv[1], role)
        browser.close()
