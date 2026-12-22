"""Audit the opt-in workspace, visible navigation and responsive routes on a disposable dev stand.

Does not submit domain mutations. Writes only role/route/width evidence and home screenshots.
The separate UI-smoke suite validates synthetic deal tabs and the standard shell.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlparse

import httpx
from playwright.async_api import async_playwright

ROLES = ["evgeniy@dobrov.pro"] + [x + "@example.com" for x in
    "manager logist service cd fd admin observer lawyer engineer payroll office purchasing.ui intl.ui warranty accountant".split()]
WIDTHS = (360, 390, 768, 1440)
GD_WIDTHS = (360, 390, 430, 768, 834, 1024, 1152, 1280, 1366, 1440, 1600, 1920)


async def sweep(base, out, executable, selected):
    rows = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=executable, args=["--no-sandbox"])
        semaphore = asyncio.Semaphore(2)

        async def role(idx, user):
            async with semaphore:
                ctx = await browser.new_context(extra_http_headers={"X-Dev-User": user},
                    viewport={"width": 1440, "height": 940}, locale="ru-RU", timezone_id="Europe/Moscow")
                page = await ctx.new_page()
                page.set_default_timeout(12000)
                failures = []
                page.on("pageerror", lambda _: failures.append("javascript"))
                page.on("response", lambda r: failures.append(f"HTTP {r.status} {urlparse(r.url).path}")
                        if "/api/" in r.url and (r.status >= 500 or r.status == 403) else None)
                try:
                    await page.goto(base, wait_until="networkidle")
                    switch = page.locator(".bh-switch")
                    await switch.wait_for()
                    if await switch.get_attribute("aria-checked") != "true":
                        await switch.click()
                    await page.locator(".bh-overview" if idx == 0 else ".bh-columns").wait_for()
                    more = page.locator(".app-nav-more[aria-expanded=false]")
                    if await more.count():
                        await more.first.click()
                    hrefs = await page.locator(".app-sidebar nav a[href^='/']").evaluate_all(
                        "links => [...new Set(links.map(a => a.getAttribute('href')))]")
                    if len(hrefs) < 3:
                        raise ValueError(f"Insufficient menu coverage: {len(hrefs)}")
                    for route in ["/"] + [h for h in hrefs if h != "/"]:
                        await page.set_viewport_size({"width": 1440, "height": 940})
                        failures.clear()
                        await page.goto(base + route, wait_until="networkidle")
                        await page.locator("main").wait_for()
                        await page.get_by_text("Загружаем раздел…", exact=True).wait_for(state="hidden")
                        await page.wait_for_timeout(175)
                        widths = GD_WIDTHS if idx == 0 and route == "/" else WIDTHS
                        for width in widths:
                            await page.set_viewport_size({"width": width, "height": 940})
                            await page.wait_for_timeout(110)
                            check = await page.evaluate("""() => ({
                                overflow: Math.max(0, document.documentElement.scrollWidth - innerWidth),
                                main: !!document.querySelector('main') && document.querySelector('main').getBoundingClientRect().width > 0,
                                dock: !!document.querySelector('.bh-dock') && document.querySelector('.bh-dock').getBoundingClientRect().height > 0
                            })""")
                            issues = list(set(failures))
                            if check["overflow"] > 2:
                                issues.append("overflow")
                            if not check["main"]:
                                issues.append("main hidden")
                            if width <= 390 and check["dock"] != (route == "/"):
                                issues.append("mobile dock")
                            rows.append({"role": idx, "path": route, "width": width, "overflow_px": check["overflow"], "issues": issues})
                            if route == "/" and width in WIDTHS:
                                await page.screenshot(path=out / f"role-{idx:02d}-{width}.png")
                        # Capture navigation/request errors even if they happen after first resize.
                    print(f"role {idx:02d}: {len(hrefs)} menu routes", flush=True)
                except Exception as exc:
                    rows.append({"role": idx, "path": "", "width": 0, "issues": [type(exc).__name__ + ": " + str(exc)[:180]]})
                    print(f"role {idx:02d}: failed", flush=True)
                finally:
                    await ctx.close()

        await asyncio.gather(*(role(i, r) for i, r in enumerate(ROLES) if i in selected))
        await browser.close()
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:5173")
    parser.add_argument("--out", type=Path, default=Path("artifacts/role-sweep"))
    parser.add_argument("--roles", type=int, nargs="+", choices=range(len(ROLES)), default=list(range(len(ROLES))))
    args = parser.parse_args()
    base = args.base.rstrip("/")
    u = urlparse(base)
    if os.getenv("BH_DISPOSABLE_DB") != "1" or u.hostname not in ("127.0.0.1", "localhost", "::1") or u.scheme != "http":
        parser.error("Disposable local dev stand required")
    health = httpx.get(base + "/api/health", trust_env=False, timeout=10).json()
    if health.get("env") != "dev" or health.get("auth") != "dev" or health.get("storage") != "local":
        parser.error("Not a dev stand")
    args.out.mkdir(parents=True, exist_ok=True)
    rows = asyncio.run(sweep(base, args.out, os.getenv("BROWSER_EXECUTABLE") or None, args.roles))
    failures = [r for r in rows if r["issues"]]
    report = {"roles": len({r["role"] for r in rows}), "checks": len(rows),
              "routes": len({(r["role"], r["path"]) for r in rows if r["path"]}), "failures": len(failures), "rows": rows}
    (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print({k: v for k, v in report.items() if k != "rows"})
    return int(bool(failures) or report["roles"] != len(set(args.roles)))


if __name__ == "__main__":
    raise SystemExit(main())
