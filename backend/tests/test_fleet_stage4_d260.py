"""D-260/D-261: ИИ-сводка по машине и черновик претензии (ничего не сохраняет, без личных данных); загрузка парка из Excel с пробным прогоном."""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import date, timedelta

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import TEST_LOGIN as GD, run as seed  # noqa: E402

H = lambda e: {"X-Dev-User": e}  # noqa: E731
T = uuid.uuid4().hex[:6]


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:600])
    return r.json()



def _xlsx(rows: list[list]) -> bytes:
    import io
    from openpyxl import Workbook
    from app.services.fleet_import import COLUMNS
    wb = Workbook()
    ws = wb.active
    ws.title = "Парк"
    ws.append([h + (" *" if req else "") for _, h, req, _ in COLUMNS])
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _row(**kw):
    from app.services.fleet_import import COLUMNS
    return [kw.get(k, "") for k, *_ in COLUMNS]


def test_ai_summary_and_case_draft(client, monkeypatch):
    from app.adapters import llm as llm_mod
    from app.db import SessionLocal
    from app.models import AiUsage, MachineEvent
    monkeypatch.setenv("LLM_YANDEX_API_KEY", "k")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "b1gtest")
    _ok(client.put("/api/ai/settings", headers=H(GD), json={"stopped": False, "routing": {}}))
    cl = _ok(client.get("/api/refs/clients", headers=H(GD)))[0]
    m = _ok(client.post("/api/parts/fleet/machines", headers=H(GD), json={"client_id": cl["id"], "other_manufacturer": "SANY", "other_model": f"AI-{T}",
                                                                          "serial": f"AI-{T}", "delivered_on": (date.today() - timedelta(days=200)).isoformat()}), 201)
    _ok(client.post(f"/api/fleet/machines/{m['id']}/events", headers=H(GD),
                    data={"on": (date.today() - timedelta(days=20)).isoformat(), "kind": "letter", "party": "client", "title": "Жалоба на течь",
                          "text": "Тестовый механик, +7 000 000-00-01, fixture@example.invalid"}), 201)
    c = _ok(client.post(f"/api/fleet/machines/{m['id']}/cases", headers=H(GD), json={
        "component": "Гидроцилиндр", "symptom": "Течь по штоку", "hours": 840, "contact_name": "Тестовый контакт", "contact_phone": "+7 000 000-00-02"}), 201)
    seen = []

    def fake_chat(self, messages, temperature=0.1, max_tokens=4000):
        seen.append(messages[-1]["content"])
        txt = ('{"summary": "Машина работает, есть открытый случай.", "risks": ["открытый гарантийный случай"], "next_steps": ["запросить фото"], "gaps": ["моточасы"],'
               ' "claim_text": "Просим рассмотреть претензию по гидроцилиндру [уточнить]", "missing": ["фото"]}')
        return llm_mod.LLMResult(txt, self.name, self.model, {"prompt_tokens": 10, "completion_tokens": 10})
    monkeypatch.setattr(llm_mod.OpenAIChat, "chat", fake_chat)
    with SessionLocal() as db:
        before = db.query(MachineEvent).filter(MachineEvent.machine_id == m["id"]).count()
    s = _ok(client.post(f"/api/fleet/machines/{m['id']}/ai-summary", headers=H("engineer@example.com")))
    assert s["draft"] and s["summary"].startswith("Машина") and s["risks"] == ["открытый гарантийный случай"]
    ctx = seen[-1]
    assert f"AI-{T}" in ctx and "Жалоба на течь" in ctx
    assert "fixture@example.invalid" not in ctx and "000-00-01" not in ctx                       # почта и телефоны в модель не уходят
    d = _ok(client.post(f"/api/fleet/cases/{c['id']}/ai-draft", headers=H("warranty@example.com")))
    assert d["claim_text"].startswith("Просим") and d["missing"] == ["фото"]
    assert "Течь по штоку" in seen[-1] and "Тестовый контакт" not in seen[-1] and "000-00-02" not in seen[-1]   # контакт клиента не отправляется
    with SessionLocal() as db:                                                             # ничего не записано в ленту; обращение учтено
        assert db.query(MachineEvent).filter(MachineEvent.machine_id == m["id"]).count() == before
        assert db.query(AiUsage).filter(AiUsage.task.in_(["fleet_summary", "warranty_draft"])).count() >= 2
    # права: юрист — нет; аварийная остановка — понятный отказ
    assert client.post(f"/api/fleet/machines/{m['id']}/ai-summary", headers=H("lawyer@example.com")).status_code == 403
    _ok(client.put("/api/ai/settings", headers=H(GD), json={"stopped": True}))
    assert client.post(f"/api/fleet/machines/{m['id']}/ai-summary", headers=H(GD)).status_code == 409
    _ok(client.put("/api/ai/settings", headers=H(GD), json={"stopped": False}))
    tasks = {x["key"]: x for x in _ok(client.get("/api/ai/settings", headers=H(GD)))["tasks"]}
    assert tasks["fleet_summary"]["class"] == 2 and tasks["warranty_draft"]["class"] == 2


def test_import_dry_run_and_apply(client):
    from app.db import SessionLocal
    from app.models import Client, ClientMachine
    with SessionLocal() as db:
        cl = db.query(Client).filter(Client.inn != "").first()
        inn, name = cl.inn, cl.name
        existing = db.query(ClientMachine).count()
    t = client.get("/api/fleet/import/template", headers=H("logist@example.com"))
    assert t.status_code == 200 and t.content[:2] == b"PK"
    good = _row(client=inn, manufacturer="XCMG", model=f"IMP-{T}", serial=f"IMP1-{T}", delivered_on="10.02.2025", warranty_hours=2000,
                op_status="в работе", warranty_doc="Договор 1")
    by_name = _row(client=f"«{name}»", manufacturer="XCMG", model=f"IMP-{T}", serial=f"IMP2-{T}", fw_same="нет", fw_months=18)
    no_serial = _row(client=inn, manufacturer="XCMG", model=f"IMP-{T}")
    bad = [_row(client="0000000000", manufacturer="XCMG", model="X", serial=f"B1-{T}"),             # нет такого клиента — не заводим
           _row(client=inn, manufacturer="", model="X", serial=f"B2-{T}"),                          # нет производителя
           _row(client=inn, manufacturer="XCMG", model="X", serial=f"IMP1-{T}"),                    # повтор в файле
           _row(client=inn, manufacturer="XCMG", model="X", serial=f"B4-{T}", delivered_on="31.31.2025", op_status="летает"),
           _row(client=inn, manufacturer="XCMG", model="X", serial=f"B5-{T}", delivered_on=(date.today() + timedelta(days=5)).strftime("%d.%m.%Y"))]
    data = _xlsx([good, by_name, no_serial, *bad])
    files = lambda: [("file", ("park.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))]  # noqa: E731
    r = _ok(client.post("/api/fleet/import", headers=H("office@example.com"), files=files(), data={"apply": "false"}))
    assert (r["total"], r["ok"], r["errors"], r["created"]) == (8, 3, 5, 0)
    rows = {x["row"]: x for x in r["rows"]}
    assert "не найден" in rows[5]["errors"][0] and any("производитель" in e for e in rows[6]["errors"])
    assert any("повторяется" in e for e in rows[7]["errors"]) and len(rows[8]["errors"]) == 2 and any("будущем" in e for e in rows[9]["errors"])
    assert rows[4]["warnings"] and "заводского номера" in rows[4]["warnings"][0]
    with SessionLocal() as db:
        assert db.query(ClientMachine).count() == existing                                  # пробный прогон ничего не пишет
    r = _ok(client.post("/api/fleet/import", headers=H("office@example.com"), files=files(), data={"apply": "true"}))
    assert r["created"] == 3
    ov = _ok(client.get(f"/api/fleet/overview?q=IMP1-{T}", headers=H(GD)))["items"][0]
    p = _ok(client.get(f"/api/fleet/machines/{ov['id']}/passport", headers=H(GD)))
    assert p["data_source"] == "import" and p["warranty"]["client"]["confirmed"] is False and p["warranty"]["client"]["months"] == 12
    assert p["warranty"]["client"]["hours_limit"] == 2000 and p["op_status"] == "working" and p["delivered_on"] == "2025-02-10"
    p2 = _ok(client.get(f"/api/fleet/machines/{_ok(client.get(f'/api/fleet/overview?q=IMP2-{T}', headers=H(GD)))['items'][0]['id']}/passport", headers=H(GD)))
    assert p2["warranty"]["factory"]["months"] == 18 and not p2["warranty"]["factory"]["same"]
    # повторная загрузка того же файла — номера уже в парке, дублей нет
    r = _ok(client.post("/api/fleet/import", headers=H("office@example.com"), files=files(), data={"apply": "true"}))
    assert r["created"] == 0 and all("уже есть в парке" in x["errors"][0] for x in r["rows"][:3])
    assert client.post("/api/fleet/import", headers=H(GD), files=files(), data={"apply":"true","expected_hash":"0"*64}).status_code == 409
    assert client.post("/api/fleet/import", headers=H("lawyer@example.com"), files=files(), data={"apply": "false"}).status_code == 403
    assert client.post("/api/fleet/import", headers=H(GD), files=[("file", ("x.csv", b"a,b", "text/csv"))]).status_code == 422
    r = client.post("/api/fleet/import", headers=H(GD), files=[("file", ("x.xlsx", b"not excel", "application/octet-stream"))])
    assert r.status_code == 422 and "Excel" in r.json()["detail"]
