"""D-278: обход всех экранов на ширинах ноутбука — содержимое не выходит за карточки и не прокручивает страницу вбок.

Повод: на Mac (Safari) таблицы «Финансов» выходили за карточки (D-272), список меню не помещался (D-276).
Для каждой роли из тестовых данных: разделы левой панели (с «Ещё») и вкладки каждого раздела (кнопки .tabs).
Ширины 1152 (ноутбук с увеличенным масштабом), 1280, 1366, 1440.

Ошибки:
  * страница прокручивается вбок (ширина документа больше окна);
  * элемент выходит за правый край своей карточки (.card) больше чем на 2 px и не лежит в прокручиваемом контейнере;
  * ошибки JavaScript на странице.
Запуск: python3 scripts/e2e/laptop_sweep.py <папка> [base_url] [browser]. Код выхода 1, если есть ошибки.
"""
import json
import os
import sys

from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/laptop"
BASE = (sys.argv[2] if len(sys.argv) > 2 else "http://localhost:5173").rstrip("/")
BROWSER = sys.argv[3] if len(sys.argv) > 3 else None
WIDTHS = [int(x) for x in os.environ.get("WIDTHS", "1152,1280,1366,1440").split(",")]
USERS = os.environ.get("USERS", "evgeniy@dobrov.pro,manager@example.com,logist@example.com,service@example.com,cd@example.com,fd@example.com,"
                       "admin@example.com,observer@example.com,lawyer@example.com,office@example.com,engineer@example.com,warranty@example.com,"
                       "accountant@example.com,payroll@example.com").split(",")
MAX_TABS = int(os.environ.get("MAX_TABS", "12"))

CHECK = r"""
() => {
  const W = document.documentElement.clientWidth;
  const out = { overflow: Math.max(0, document.documentElement.scrollWidth - W), outside: [] };
  // внутри прокручиваемого вбок контейнера (в т. ч. сама карточка) выход за край — норма: таблицу можно прокрутить
  const scrollable = (el, stop) => { for (let p = el.parentElement; p; p = p.parentElement) {
      if (/(auto|scroll)/.test(getComputedStyle(p).overflowX)) return true; if (p === stop) return false; } return false; };
  const desc = (el) => { const t = (el.innerText || "").trim().replace(/\s+/g, " ").slice(0, 40);
    return `${el.tagName.toLowerCase()}${typeof el.className === "string" && el.className ? "." + el.className.trim().split(/\s+/).slice(0, 2).join(".") : ""}${t ? " «" + t + "»" : ""}`; };
  document.querySelectorAll("main .card").forEach((card) => {
    const cr = card.getBoundingClientRect(); if (cr.width === 0) return;
    if (card.closest(".modal, [role=dialog]")) return;
    card.querySelectorAll("*").forEach((el) => {
      const r = el.getBoundingClientRect(); if (r.width === 0 || r.height === 0) return;
      if (r.right - cr.right > 2 && !scrollable(el, card)) {
        if (out.outside.length < 6 && !out.outside.some((x) => x.includes(desc(el)))) out.outside.push(`${desc(el)} +${Math.round(r.right - cr.right)}px`);
      }
    });
  });
  return out;
}
"""


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    rows, seen = [], set()
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=BROWSER, args=["--no-sandbox"]) if BROWSER else p.chromium.launch()
        for user in USERS:
            for w in WIDTHS:
                ctx = b.new_context(viewport={"width": w, "height": 800}, extra_http_headers={"X-Dev-User": user}, locale="ru-RU")
                ctx.add_init_script("try { localStorage.setItem('gsho.sideCollapsed', '0'); localStorage.setItem('gsho.sideHidden', '0'); } catch (e) {}")
                pg = ctx.new_page()
                errs: list[str] = []
                pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
                pg.goto(BASE + "/", wait_until="networkidle", timeout=90000)
                more = pg.locator(".app-nav-more")
                if more.count() and more.get_attribute("aria-expanded") != "true":
                    more.click()
                hrefs = []
                for a in pg.locator(".app-nav a").all():
                    h = a.get_attribute("href")
                    if h and h not in hrefs:
                        hrefs.append(h)
                for h in hrefs:
                    try:
                        pg.goto(BASE + h, wait_until="networkidle", timeout=60000)
                        pg.wait_for_timeout(600)
                    except Exception as e:   # noqa: BLE001
                        rows.append({"user": user, "width": w, "path": h, "error": f"не открылся: {str(e)[:120]}"})
                        continue
                    tabs = pg.locator("main .tabs button")
                    n = min(tabs.count(), MAX_TABS)
                    for i in range(-1, n):
                        label = "" if i < 0 else (tabs.nth(i).inner_text() or "").strip()[:30]
                        if i >= 0:
                            try:
                                tabs.nth(i).click(timeout=5000)
                                pg.wait_for_load_state("networkidle", timeout=30000)
                                pg.wait_for_timeout(400)
                            except Exception:   # noqa: BLE001
                                continue
                        r = pg.evaluate(CHECK)
                        key = (user, w, h, label)
                        if key in seen:
                            continue
                        seen.add(key)
                        bad = r["overflow"] > 1 or r["outside"] or errs
                        if bad:
                            rows.append({"user": user, "width": w, "path": h, "tab": label, "overflow": r["overflow"], "outside": r["outside"], "page_errors": list(errs)})
                        errs.clear()
                ctx.close()
        b.close()
    json.dump(rows, open(os.path.join(OUT, "report.json"), "w"), ensure_ascii=False, indent=1)
    lines = []
    for r in rows:
        parts = []
        if r.get("error"):
            parts.append(r["error"])
        if r.get("overflow", 0) > 1:
            parts.append(f"страница шире окна +{r['overflow']}px")
        if r.get("outside"):
            parts.append("за краем карточки: " + "; ".join(r["outside"]))
        if r.get("page_errors"):
            parts.append("ошибки JS: " + "; ".join(r["page_errors"][:2]))
        lines.append(f"{r['width']} {r['user']} {r['path']} {('[' + r['tab'] + ']') if r.get('tab') else ''}: {' | '.join(parts)}")
    open(os.path.join(OUT, "summary.txt"), "w").write("\n".join(lines) + ("\n" if lines else "без ошибок\n"))
    print("\n".join(lines) if lines else "без ошибок")
    return 1 if rows else 0


if __name__ == "__main__":
    sys.exit(main())
