"""Логистика, этап 5б: несколько рейсов в одной партии — состав машин, ЗИП с машинами, документы, файлы, счета и этапы по рейсам."""
import io
from datetime import date, timedelta

from docx import Document

from tests.test_api_flow import client, _ok, H, LOG  # noqa: F401
from tests.test_delivery_stage5a import _trip


def _all(client, did):
    return _ok(client.get(f"/api/deals/{did}/delivery", headers=H(LOG)))


def _t(r, tid):
    return next(x for x in r["trips"] if x["trip_id"] == tid)


def test_legacy_5a_data_reads_as_trip_1(client):
    did, bid, m, z = _trip(client)
    from app.db import SessionLocal
    from app.models import Attachment, Batch
    with SessionLocal() as db:
        b = db.get(Batch, bid)
        b.delivery = {"trip": {"carrier": "ООО Старый"}, "places": [{"id": "p1", "marks": "M1", "gross_kg": 100}],
                      "docs": {"cmr": {"status": "sent", "version": 2}}, "milestones": {"svh": {"forecast": "2030-01-01"}},
                      "invoices": [{"id": "i1", "kind": "svh", "amount": 5, "currency": "RUB"}],
                      "machines": [{"position_id": m["id"], "unit_no": 1, "serial": "OLD-1"}]}
        db.add(Attachment(deal_id=did, folder="07_fact", entity="delivery", entity_id=bid, category="svh", file_name="old.pdf",
                          storage_path="x/old.pdf", storage_url="", sha256="", size=1))
        db.commit()
    r = _all(client, did)
    assert len(r["trips"]) == 1
    t = r["trips"][0]
    assert t["trip_id"] == "t1" and t["name"] == "Рейс 1" and t["label"] == "Партия 1" and t["trip"]["carrier"] == "ООО Старый"
    assert t["totals"]["gross_kg"] == 100 and next(d for d in t["docs"] if d["code"] == "cmr")["version"] == 2
    assert t["invoices"]["invoices"][0]["id"] == "i1" and t["machines"][0]["serial"] == "OLD-1"
    assert [f["name"] for f in next(x for x in t["milestones"] if x["key"] == "svh")["files"]] == ["old.pdf"]


def test_split_units_zip_docs_files_invoices(client):
    did, bid, m, z = _trip(client)
    # второй рейс сразу с машиной №2: ЗИП (комплектов столько же, сколько машин) делится вместе с машинами
    r = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/trips", headers=H(LOG), json={"units": [{"position_id": m["id"], "unit_no": 2}]}))
    assert r["current"] == f"{bid}:t2" and [x["name"] for x in r["trips"]] == ["Рейс 1", "Рейс 2"]
    t1, t2 = _t(r, "t1"), _t(r, "t2")
    assert t1["label"] == "Партия 1, Рейс 1" and t2["multi"]
    assert [x["unit_no"] for x in t1["machines"]] == [1] and [x["unit_no"] for x in t2["machines"]] == [2]
    assert all(p["qty"] == 1 for p in t2["positions"])
    assert len(t2["positions"]) == 2 and any(p["zip"] for p in t2["positions"])
    assert [u["trip_id"] for u in t2["batch_machines"]] == ["t1", "t2"] and [x["units"] for x in t2["batch_trips"]] == [1, 1]
    sug = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t2/places/suggest", headers=H(LOG)))["places"]
    assert len(sug) == 2 and sug[1]["contents"].endswith("× 1")
    # план счетов делится по доле машин рейса
    p1 = {s["kind"]: s["plan"] for s in t1["invoices"]["summary"]}
    p2 = {s["kind"]: s["plan"] for s in t2["invoices"]["summary"]}
    assert p1 and p1 == p2
    assert p2.get("util") == 690000                                     # 172 500 × 4 — одна машина рейса
    # документы и файлы — у каждого рейса свои
    g = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t2/docs/util_calc/generate", headers=H(LOG), json={}))
    assert next(d for d in g["docs"] if d["code"] == "util_calc")["version"] == 1
    assert "Рейс 2" in g["generated"][0]["name"]
    t1 = _t(_all(client, did), "t1")
    assert next(d for d in t1["docs"] if d["code"] == "util_calc")["version"] == 0 and not t1["files"]
    f = client.get(g["generated"][0]["url"], headers=H(LOG))
    text = "\n".join(p.text for p in Document(io.BytesIO(f.content)).paragraphs)
    assert text.count("Машина:") == 1 and "единица 2" in text
    up = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/files", headers=H(LOG), data={"milestone": "ready"},
                         files=[("files", ("t1.pdf", b"x", "application/pdf"))]))
    assert [x["name"] for x in up["files"]] == ["t1.pdf"]
    assert client.delete(f"/api/deals/{did}/delivery/{bid}/t/t2/files/{up['files'][0]['id']}", headers=H(LOG)).status_code == 404
    inv = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t2/invoices", headers=H(LOG), json={"kind": "svh", "amount": 10}))
    assert len(inv["invoices"]["invoices"]) == 1 and not _t(_all(client, did), "t1")["invoices"]["invoices"]
    # данные машины сохраняются, рейс машины при этом не меняется; своя ДТ у машины
    ms = [{**x, "dt_no": "10719110/171226/0000002"} for x in inv["machines"]]
    b = _ok(client.put(f"/api/deals/{did}/delivery/{bid}/machines", headers=H(LOG), json={"machines": ms, "trip_id": "t2"}))
    assert b["trip_id"] == "t2" and b["machines"][0]["dt_no"].endswith("0000002") and b["machines"][0]["trip_id"] == "t2"
    items = _ok(client.get(f"/api/deals/{did}/delivery/{bid}/t/t2/docs/dt/check", headers=H(LOG)))["items"]
    assert next(i for i in items if i["key"] == "number")["expected"] == "10719110/171226/0000002"
    assert next(i for i in items if i["key"] == "models")["expected"].endswith("× 1")


def test_assign_rename_delete_and_shipped_lock(client):
    did, bid, m, z = _trip(client)
    r = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/trips", headers=H(LOG), json={"name": "Второй"}))
    assert _t(r, "t2")["name"] == "Второй" and not _t(r, "t2")["machines"]
    assert client.put(f"/api/deals/{did}/delivery/{bid}/t/t2", headers=H(LOG), json={"name": "рейс 1"}).status_code == 422
    r = _ok(client.put(f"/api/deals/{did}/delivery/{bid}/t/t2", headers=H(LOG), json={"name": "Рейс 2"}))
    assert _t(r, "t2")["name"] == "Рейс 2"
    r = _ok(client.put(f"/api/deals/{did}/delivery/{bid}/assign", headers=H(LOG), json={"units": [{"position_id": m["id"], "unit_no": 2, "trip_id": "t2"}]}))
    assert r["moved"] == 1 and [x["unit_no"] for x in _t(r, "t2")["machines"]] == [2]
    assert client.put(f"/api/deals/{did}/delivery/{bid}/assign", headers=H(LOG), json={"units": [{"position_id": "x", "unit_no": 1, "trip_id": "t2"}]}).status_code == 422
    d = client.delete(f"/api/deals/{did}/delivery/{bid}/t/t2", headers=H(LOG))
    assert d.status_code == 409 and "машины" in d.json()["detail"]
    # рейс 1 забран с завода — его состав не меняется
    today = date.today().isoformat()
    _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/milestones/picked", headers=H(LOG), json={"fact": today, "set_fact": True}))
    lock = client.put(f"/api/deals/{did}/delivery/{bid}/assign", headers=H(LOG), json={"units": [{"position_id": m["id"], "unit_no": 1, "trip_id": "t2"}]})
    assert lock.status_code == 409 and "забран" in lock.json()["detail"]
    lock = client.put(f"/api/deals/{did}/delivery/{bid}/assign", headers=H(LOG), json={"units": [{"position_id": m["id"], "unit_no": 2, "trip_id": "t1"}]})
    assert lock.status_code == 409
    # пустой рейс удаляется; последний — нет
    r = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/trips", headers=H(LOG), json={}))
    assert _t(r, "t3")["name"] == "Рейс 3"
    r = _ok(client.delete(f"/api/deals/{did}/delivery/{bid}/t/t3", headers=H(LOG)))
    assert [x["trip_id"] for x in r["trips"]] == ["t1", "t2"]
    assert client.put(f"/api/deals/{did}/delivery/{bid}/t/t9/trip", headers=H(LOG), json={"trip": {}}).status_code == 404


def test_batch_stage_set_when_all_trips_pass(client):
    did, bid, m, z = _trip(client)
    from app.core.workflow import DealStatus
    from app.db import SessionLocal
    from app.models import Deal, ExecutionStage
    from app.services import execution_service as ex
    _ok(client.post(f"/api/deals/{did}/delivery/{bid}/trips", headers=H(LOG), json={"units": [{"position_id": m["id"], "unit_no": 2}]}))
    with SessionLocal() as db:
        d = db.get(Deal, did)
        d.status = DealStatus.EXECUTION
        ex.rebuild_stages(db, d)
        db.commit()
        sid = db.query(ExecutionStage).filter(ExecutionStage.deal_id == did, ExecutionStage.batch_id == bid, ExecutionStage.code == "shipment").first().id
        st = db.get(ExecutionStage, sid)
        for s in db.query(ExecutionStage).filter(ExecutionStage.deal_id == did).all():     # всё до отгрузки — выполнено
            if s.id != sid and s.actual_on is None and s.planned_on and st.planned_on and s.planned_on < st.planned_on:
                s.actual_on = date.today() - timedelta(days=5)
        db.commit()
    d1, d2 = (date.today() - timedelta(days=2)).isoformat(), (date.today() - timedelta(days=1)).isoformat()
    bad = client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/milestones/border", headers=H(LOG), json={"fact": d1, "set_fact": True})
    assert bad.status_code == 409 and "Забрано с завода" in bad.json()["detail"]          # порядок вех — внутри рейса
    r = client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/milestones/picked", headers=H(LOG), json={"fact": d1, "set_fact": True})
    assert r.status_code == 200, r.text
    pm = next(x for x in r.json()["milestones"] if x["key"] == "picked")
    assert str(pm["fact"]) == d1 and pm["stage_fact"] is None                      # рейс 2 ещё на заводе — этап партии не отмечен
    r = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t2/milestones/picked", headers=H(LOG), json={"fact": d2, "set_fact": True}))
    with SessionLocal() as db:
        assert str(db.get(ExecutionStage, sid).actual_on) == d2                    # оба рейса забраны — дата последнего
    _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t2/milestones/picked", headers=H(LOG), json={"fact": None, "set_fact": True}))
    with SessionLocal() as db:
        assert db.get(ExecutionStage, sid).actual_on is None
