"""D-278: сквозной сценарий сервиса на стенде разработки (APP_ENV=dev, X-Dev-User) — через экраны и API, со снимками экранов.

Договор клиента со ставками → обращение с договором и сроком реакции → наряд за счёт клиента → назначение инженера →
инженер на телефоне: начать, работа, чек-лист → смета с запчастью: отправка, согласование (резерв) → закрытие с подписью
(списание, поступление в «Финансах»). На каждом шаге — снимок экрана руководителя сервиса (1366) или инженера (390).

Запуск: python3 scripts/e2e/service_scenario.py <папка> [base_url] [api_url] [browser]
"""
import json
import os
import sys
import uuid
from urllib.request import Request, urlopen

from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/svc"
BASE = (sys.argv[2] if len(sys.argv) > 2 else "http://localhost:5173").rstrip("/")
API = (sys.argv[3] if len(sys.argv) > 3 else "http://localhost:8000").rstrip("/")
BROWSER = sys.argv[4] if len(sys.argv) > 4 else None
SVC, ENG, LAW, GD = "service@example.com", "engineer@example.com", "lawyer@example.com", "evgeniy@dobrov.pro"
problems: list[str] = []


def call(method: str, path: str, who: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = Request(API + path, data=data, method=method, headers={"X-Dev-User": who, "Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=60) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except Exception as e:   # noqa: BLE001
        msg = getattr(e, "read", lambda: b"")().decode(errors="replace")[:300]
        problems.append(f"{method} {path} → {e} {msg}")
        raise


def ev(order: dict, kind: str, who: str = ENG, **payload) -> dict:
    r = call("POST", f"/api/service/orders/{order['id']}/events", who, {"id": str(uuid.uuid4()), "kind": kind, "base_version": order["version"], "payload": payload})
    if r["event"]["result"] != "applied":
        problems.append(f"событие {kind}: {r['event']['result']} — {r['event'].get('reason')}")
    return r["order"]


def shot(ctx_cache: dict, b, who: str, width: int, path: str, name: str, action=None):
    key = (who, width)
    if key not in ctx_cache:
        ctx = b.new_context(viewport={"width": width, "height": 900 if width > 500 else 820}, extra_http_headers={"X-Dev-User": who}, locale="ru-RU")
        ctx_cache[key] = ctx
    pg = ctx_cache[key].new_page()
    errs: list[str] = []
    pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
    pg.goto(BASE + path, wait_until="networkidle", timeout=90000)
    pg.wait_for_timeout(800)
    if action:
        action(pg)
        pg.wait_for_timeout(800)
    over = pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    if over > 1:
        problems.append(f"{name}: страница шире окна на {over}px")
    for e in errs:
        problems.append(f"{name}: ошибка JS {e}")
    pg.screenshot(path=os.path.join(OUT, f"{name}.png"), full_page=True)
    pg.close()


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    clients = call("GET", "/api/refs/clients", SVC)
    cl = clients[0]
    # договор клиента: действующий, с сервисными условиями (в реестр вносит юрист; на стенде — напрямую в базу)
    # договор клиента: действующий, с сервисными условиями (в реестр вносит юрист; на стенде — напрямую в базу через модели приложения)
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "backend"))
    os.environ.setdefault("DATABASE_URL", os.environ.get("E2E_DATABASE_URL", "postgresql+psycopg://gsho:gsho@localhost:5432/gsho_e2e"))
    from datetime import date, timedelta
    from app.db import SessionLocal
    from app.models import Contract
    with SessionLocal() as db:
        c = Contract(doc_type="contract", kind="client_service", direction="income", number=f"СД-{uuid.uuid4().hex[:5]}", cp_number="77/С",
                     title="Сервисное обслуживание", status="active", cp_kind="client", cp_id=cl["id"], cp_name=cl["name"], currency="RUB", vat_rate=22,
                     signed_on=date.today() - timedelta(days=30), payment_terms=[{"no": 1, "share_pct": 100, "event": "act", "offset_days": 15}],
                     service_terms={"rates": [{"code": "day", "title": "Дневная смена", "rate": 3800, "currency": "RUB", "vat_pct": None, "note": ""}],
                                    "sla": [{"code": "A", "title": "Машина стоит", "reaction_hours": 2, "arrival_hours": 24, "restore_hours": None, "calendar": "24x7"}]})
        db.add(c)
        db.commit()
        cid = c.id
    shot_cache: dict = {}
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=BROWSER, args=["--no-sandbox"]) if BROWSER else p.chromium.launch()
        shot(shot_cache, b, LAW, 1366, f"/legal?tab=contracts&contract={cid}", "01_договор_сервисные_условия",
             action=lambda pg: (pg.get_by_text("Сроки и неустойки").first.click() if pg.get_by_text("Сроки и неустойки").count() else None))
        req = call("POST", "/api/service/requests", SVC, {"client_id": cl["id"], "description": "Течь гидравлики, машина стоит", "machine_down": True,
                                                         "contract_id": cid, "contract_sla_code": "A"})
        if not (req.get("deadlines") or {}).get("reaction_due"):
            problems.append("обращение: срок реакции по договору не рассчитан")
        shot(shot_cache, b, SVC, 1366, "/service?tab=requests", "02_обращения")
        wo = call("POST", "/api/service/orders", SVC, {"request_id": req["id"]})
        if (wo.get("contract") or {}).get("id") != cid or (wo.get("rate") or {}).get("rate") != 3800:
            problems.append("наряд: договор или ставка не подставились из обращения")
        me = call("GET", "/api/auth/me", ENG)["id"]
        for pm in call("GET", "/api/service/refs", SVC)["permits"]:
            call("PUT", "/api/service/permits", SVC, {"user_id": me, "permit_code": pm["code"], "issued_on": "2026-01-15"})
        wo = ev(wo, "assign", SVC, engineer_id=me)
        shot(shot_cache, b, SVC, 1366, f"/service?o={wo['id']}", "03_наряд_руководитель")
        wo = ev(wo, "start")
        wt = next(x for x in call("GET", "/api/service/refs", SVC)["work_types"] if x["is_active"])
        wo = ev(wo, "work_add", work_type_id=wt["id"])
        wo = ev(wo, "work_update", work_id=wo["works"][0]["id"], actual_hours=3)
        shot(shot_cache, b, ENG, 390, f"/service?o={wo['id']}", "04_наряд_инженер_телефон")
        part = call("POST", "/api/parts/catalog", "cd@example.com", {"article": f"SC-{uuid.uuid4().hex[:5].upper()}", "name_ru": "Уплотнение гидроцилиндра",
                                                                     "purchase_price": 900, "purchase_currency": "RUB", "sale_price": 1500, "sale_currency": "RUB"})
        est = call("POST", f"/api/service/orders/{wo['id']}/estimates", SVC, {})
        if est["hour_rate"] != 3800:
            problems.append(f"смета: ставка {est['hour_rate']} вместо 3800 из договора")
        lines = [{k: x[k] for k in ("kind", "work_id", "title", "qty", "unit", "price")} for x in est["lines"]] + [{"kind": "part", "part_id": part["id"], "qty": 2, "price": 1500}]
        call("PUT", f"/api/service/estimates/{est['id']}", SVC, {"currency": "RUB", "vat_pct": 22, "hour_rate": 3800, "lines": lines})
        call("POST", f"/api/service/estimates/{est['id']}/send", SVC, {"channel": "email"})
        call("POST", f"/api/service/estimates/{est['id']}/decide", SVC, {"decision": "approved", "client_name": "Главный механик", "basis": "письмо"})
        st = call("GET", f"/api/service/orders/{wo['id']}/stock", SVC)
        if not st["items"]:
            problems.append("запчасти наряда: строки сметы не видны")
        shot(shot_cache, b, SVC, 1366, f"/service?o={wo['id']}", "05_смета_и_запчасти")
        wo = call("GET", f"/api/service/orders/{wo['id']}", SVC)
        for it in wo["checklist"]:
            wo = ev(wo, "checklist", item_id=it["id"], done=True)
        wo = ev(wo, "close", signed_by_name="Главный механик")
        st = call("GET", f"/api/service/orders/{wo['id']}/stock", SVC)
        if not (st.get("revenue") or {}).get("active"):
            problems.append("закрытие: поступление в «Финансах» не появилось")
        shot(shot_cache, b, SVC, 1366, f"/service?o={wo['id']}", "06_закрыт")
        shot(shot_cache, b, GD, 1366, "/finance?tab=calendar", "07_финансы_календарь")
        b.close()
    open(os.path.join(OUT, "summary.txt"), "w").write("\n".join(problems) or "без замечаний")
    print("\n".join(problems) or "без замечаний")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
