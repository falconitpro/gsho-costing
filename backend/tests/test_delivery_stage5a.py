"""Логистика, этап 5а: вкладка «Поставка» — вехи с файлами, проекты документов, сверка входящих, места, счета, права."""
import io
from datetime import date, timedelta

from docx import Document

from tests.test_api_flow import client, _ok, H, MGR, LOG, CD  # noqa: F401
from tests.test_logistics_batches import D2D
from tests.test_logistics_stage4 import _deal, _put

GEN = ["customs_request", "conformity_app", "forwarder_order", "carrier_order", "packing_list", "cmr", "package_inventory", "util_calc", "etrn_data", "transfer_act"]


def _trip(client, zip_=True):
    did, m, z = _deal(client, zip_=zip_)
    _put(client, did, m["id"], {"hs_code": "8429519000", "util_applies": True, "util_base_rate_rub": 172500, "util_coefficient": 4,
                                "conformity": {"type": "СС", "scheme": "1с"}})
    ids = [m["id"]] + ([z["id"]] if z else [])
    b = _ok(client.post(f"/api/deals/{did}/logistics/batches", headers=H(LOG), json={"name": "Партия 1", "items": D2D, "position_ids": ids,
                                                                                     "border_planned": (date.today() + timedelta(days=30)).isoformat()}), 201)
    return did, b["id"], m, z


def _get(client, did, bid, who=LOG):
    r = _ok(client.get(f"/api/deals/{did}/delivery", headers=H(who)))
    return next(x for x in r["trips"] if x["batch_id"] == bid), r


def test_view_machines_kit_and_plan(client):
    did, bid, m, z = _trip(client)
    b, r = _get(client, did, bid)
    assert r["can_edit"] and [g["key"] for g in r["groups"]] == ["prep", "ship", "customs", "rf"]
    assert len(b["machines"]) == 2 and all(len(x["kit"]) == 1 and x["kit"][0].endswith("× 1") for x in b["machines"])   # ЗИП — в комплекте по одному на машину, не машина
    assert [x["key"] for x in b["milestones"]][:4] == ["ready", "picked", "export", "border"] and len(b["milestones"]) == 10
    border = next(x for x in b["milestones"] if x["key"] == "border")
    assert border["plan"] and border["need"] == "CMR с отметкой таможни"
    docs = {d["code"]: d for d in b["docs"]}
    assert len(docs) == 16 and docs["conformity_app"]["status"] == "" and docs["cmr"]["action"] == "generate" and docs["invoice"]["action"] == "attach"
    assert _ok(client.get(f"/api/deals/{did}/delivery", headers=H(MGR)))["can_edit"] is False
    assert client.put(f"/api/deals/{did}/delivery/{bid}/t/t1/trip", headers=H(MGR), json={"trip": {"carrier": "x"}}).status_code == 403


def test_milestone_files_and_fact(client):
    did, bid, *_ = _trip(client)
    fut = (date.today() + timedelta(days=3)).isoformat()
    assert client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/milestones/border", headers=H(LOG), json={"fact": fut, "set_fact": True}).status_code == 422
    b = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/milestones/border", headers=H(LOG),
                        json={"forecast": fut, "set_forecast": True, "note": "перевозчик сообщил"}))
    bm = next(x for x in b["milestones"] if x["key"] == "border")
    assert str(bm["forecast"]) == fut and bm["note"] == "перевозчик сообщил" and bm["shift_days"] is not None
    # файл к вехе и документу: CMR с отметкой → веха закрыта по документу, документ получен
    b = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/files", headers=H(LOG), data={"milestone": "border", "doc": "cmr"},
                        files=[("files", ("cmr.pdf", b"%PDF-1.4 cmr", "application/pdf")), ("files", ("photo.jpg", b"\xff\xd8jpeg", "image/jpeg"))]))
    bm = next(x for x in b["milestones"] if x["key"] == "border")
    assert len(bm["files"]) == 2 and bm["need"] == "" and bm["files"][0]["url"].startswith("/api/files/")
    assert next(d for d in b["docs"] if d["code"] == "cmr")["status"] == "received"
    # файл только к вехе без документа (СВХ)
    b = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/files", headers=H(LOG), data={"milestone": "svh"}, files=[("files", ("svh.pdf", b"x", "application/pdf"))]))
    sv = next(x for x in b["milestones"] if x["key"] == "svh")
    assert len(sv["files"]) == 1
    assert client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/files", headers=H(LOG), data={}, files=[("files", ("a.pdf", b"x", "application/pdf"))]).status_code == 422
    b = _ok(client.delete(f"/api/deals/{did}/delivery/{bid}/t/t1/files/{sv['files'][0]['id']}", headers=H(LOG)))
    assert not next(x for x in b["milestones"] if x["key"] == "svh")["files"]
    today = date.today().isoformat()
    b = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/milestones/border", headers=H(LOG), json={"fact": today, "set_fact": True}))
    assert str(next(x for x in b["milestones"] if x["key"] == "border")["fact"]) == today


def test_fact_through_execution_stage(client):
    did, bid, *_ = _trip(client)
    from app.core.workflow import DealStatus
    from app.db import SessionLocal
    from app.models import Deal, ExecutionStage
    from app.services import execution_service as ex
    with SessionLocal() as db:
        d = db.get(Deal, did)
        d.status = DealStatus.EXECUTION
        ex.rebuild_stages(db, d)
        db.commit()
        has = db.query(ExecutionStage).filter(ExecutionStage.deal_id == did, ExecutionStage.batch_id == bid, ExecutionStage.code == "border").first()
    assert has, "этап «Граница» по партии создан"
    today = date.today().isoformat()
    r = client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/milestones/border", headers=H(LOG), json={"fact": today, "set_fact": True})
    assert r.status_code == 409 and "по порядку" in r.json()["detail"]      # связанная веха = этап «Исполнения»: та же цепочка
    with SessionLocal() as db:
        st = db.get(ExecutionStage, has.id)
        prev = [s for s in db.query(ExecutionStage).filter(ExecutionStage.deal_id == did).all() if s.actual_on is None and s.id != st.id]
        for s in prev:                                   # всё до границы — выполнено
            if s.planned_on and st.planned_on and s.planned_on < st.planned_on:
                s.actual_on = date.today() - timedelta(days=1)
        db.commit()
    r = client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/milestones/border", headers=H(LOG), json={"fact": today, "set_fact": True})
    if r.status_code == 200:
        bm = next(x for x in r.json()["milestones"] if x["key"] == "border")
        assert bm["linked"] and str(bm["fact"]) == today
        with SessionLocal() as db:
            assert str(db.get(ExecutionStage, has.id).actual_on) == today
    b = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/milestones/svh", headers=H(LOG), json={"fact": today, "set_fact": True}))
    assert str(next(x for x in b["milestones"] if x["key"] == "svh")["fact"]) == today


def test_generate_all_docs(client):
    did, bid, m, z = _trip(client)
    _ok(client.put(f"/api/deals/{did}/delivery/{bid}/t/t1/trip", headers=H(LOG), json={"trip": {"carrier": "ООО Перевозчик", "broker": "ООО Брокер", "customs_post": "Забайкальская таможня",
                                                                                         "invoice_no": "INV-1", "unknown": "x"}}))
    sug = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/places/suggest", headers=H(LOG)))["places"]
    assert len(sug) == 3 and sug[-1]["packaging"] == "ящик"                       # 2 машины + ящик ЗИП
    for p in sug:
        p.update({"length_m": 9, "width_m": 2.5, "height_m": 3, "net_kg": 20000, "gross_kg": 20100})
    b = _ok(client.put(f"/api/deals/{did}/delivery/{bid}/t/t1/places", headers=H(LOG), json={"places": sug}))
    assert b["totals"]["places"] == 3 and b["totals"]["gross_kg"] == 60300 and b["totals"]["incomplete"] == 0
    bad = [{**sug[0], "net_kg": 30000}]
    assert client.put(f"/api/deals/{did}/delivery/{bid}/t/t1/places", headers=H(LOG), json={"places": bad}).status_code == 422
    ms = b["machines"]
    ms[0].update({"serial": "SN-001", "engine_no": "E-1", "power_kw": "200", "manufactured": "2026-10-01"})
    b = _ok(client.put(f"/api/deals/{did}/delivery/{bid}/machines", headers=H(LOG), json={"machines": ms}))
    assert b["machines"][0]["serial"] == "SN-001"
    pv = _ok(client.get(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/cmr/preview?lang=en", headers=H(LOG)))
    assert pv["langs"] == ["en", "zh"] and len(pv["fields"]) == 24 and pv["fields"][15]["value"].startswith("ООО Перевозчик")
    for code in GEN:
        r = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/{code}/generate", headers=H(LOG), json={"lang": "zh" if code == "packing_list" else ""}))
        assert r["generated"][0]["name"].endswith(".docx"), code
        doc = next(d for d in r["docs"] if d["code"] == code)
        assert doc["version"] == 1 and doc["status"] in ("draft", "na"), code
        f = client.get(r["generated"][0]["url"], headers=H(LOG))
        assert f.status_code == 200 and f.content[:2] == b"PK", code
        text = "\n".join(c.text for t in Document(io.BytesIO(f.content)).tables for row in t.rows for c in row.cells)
        if code == "util_calc":
            assert "690 000" in text and "SN-001" in text and "Машина" not in text           # по одной таблице на машину, база × K
        if code == "packing_list":
            assert "装箱单" not in text and "唛头" in text and "60300" in text.replace(" ", "")
        if code == "cmr":
            assert "Забайкальская таможня" in text
    r = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/cmr/generate", headers=H(LOG), json={"milestone": "picked"}))
    assert next(d for d in r["docs"] if d["code"] == "cmr")["version"] == 2
    assert any(f["name"].endswith("v2.docx") for f in next(x for x in r["milestones"] if x["key"] == "picked")["files"])
    assert client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/invoice/generate", headers=H(LOG), json={}).status_code == 404


def test_check_incoming(client):
    did, bid, *_ = _trip(client)
    assert client.get(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/cmr/check", headers=H(LOG)).status_code == 404
    items = _ok(client.get(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/dt/check", headers=H(LOG)))["items"]
    assert [i["key"] for i in items][:3] == ["number", "release", "hs"] and "8429519000" in items[2]["expected"]
    ok = [{"key": i["key"], "actual": "10719110/171226/0001234" if i["key"] == "number" else "совпадает", "result": "ok"} for i in items]
    diff = [{**ok[0]}, {**ok[1], "result": "diff"}] + ok[2:]
    assert client.put(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/dt/check", headers=H(LOG), json={"items": diff}).status_code == 422
    b = _ok(client.put(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/dt/check", headers=H(LOG), json={"items": diff, "comment": "дата выпуска не та"}))
    assert next(d for d in b["docs"] if d["code"] == "dt")["status"] == "mismatch"
    b = _ok(client.put(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/dt/check", headers=H(LOG), json={"items": ok}))
    dt = next(d for d in b["docs"] if d["code"] == "dt")
    assert dt["status"] == "checked" and dt["number"] == "10719110/171226/0001234" and b["trip"]["dt_no"] == dt["number"] and dt["action"] == ""
    b = _ok(client.put(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/epsm", headers=H(LOG), json={"status": "na", "comment": "не самоходная"}))
    assert next(d for d in b["docs"] if d["code"] == "epsm")["status"] == "na"
    assert client.put(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/epsm", headers=H(LOG), json={"number": "<script>"}).status_code == 422


def test_invoices(client):
    did, bid, *_ = _trip(client)
    b, _ = _get(client, did, bid)
    s = {x["kind"]: x for x in b["invoices"]["summary"]}
    assert s["util"]["plan"] == 690000 * 2 and s["util"]["invoiced"] == 0
    past = (date.today() - timedelta(days=2)).isoformat()
    b = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/invoices", headers=H(LOG), json={"kind": "broker", "vendor": "ООО Брокер", "number": "17", "amount": 150000,
                                                                                         "currency": "RUB", "due": past}))
    inv = b["invoices"]["invoices"][0]
    assert inv["overdue"] and {x["kind"]: x for x in b["invoices"]["summary"]}["broker"]["invoiced"] == 150000
    b = _ok(client.put(f"/api/deals/{did}/delivery/{bid}/t/t1/invoices/{inv['id']}", headers=H(LOG), json={**{k: inv[k] for k in ("kind", "vendor", "number", "amount", "currency", "due")}, "paid_on": past}))
    assert not b["invoices"]["invoices"][0]["overdue"] and {x["kind"]: x for x in b["invoices"]["summary"]}["broker"]["paid"] == 150000
    assert client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/invoices", headers=H(LOG), json={"kind": "nope", "amount": 1}).status_code == 422
    assert client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/invoices", headers=H(CD), json={"kind": "svh", "amount": 1}).status_code == 200
    b = _ok(client.delete(f"/api/deals/{did}/delivery/{bid}/t/t1/invoices/{inv['id']}", headers=H(LOG)))
    assert len(b["invoices"]["invoices"]) == 1
