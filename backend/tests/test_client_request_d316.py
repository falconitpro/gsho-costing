"""D-316 (этап 5а): ТЗ клиента → проверяемый список машин → позиции; новая версия ТЗ — построчное сравнение без затирания.
Контрольный пример: 3 модели, 14 машин, Excel (два листа) + PDF со сканом, который не прочитан, — «проверка неполная»."""
import io

import pymupdf
from PIL import Image

from tests.test_api_flow import CD, H, LOG, MGR, _ok, client  # noqa: F401


class _R:
    def __init__(self, t):
        self.text = t


class _LLM:
    model = "fake"
    answer: dict = {}
    calls: list = []

    def complete_json(self, system, user, **kw):
        _LLM.calls.append(user)
        return _LLM.answer

    def vision(self, prompt, imgs):
        return _R("")           # скан не прочитан


def _xlsx() -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Состав"
    ws.append(["Наименование", "Количество"])
    ws.append(["Погрузочно-доставочная машина 14 т", 7])
    ws.append(["Самосвал подземный 30 т", 4])
    ws.append(["Машина для зарядки шпуров", 3])
    ws.append(["Всего: 14 единиц техники"])
    ws2 = wb.create_sheet("Требования")
    ws2.append(["Грузоподъёмность ПДМ — не менее 14 т"])
    ws2.append(["Объём ковша — 7 м3"])
    ws2.append(["Самосвал: грузоподъёмность не менее 30 т"])
    ws2.append(["Срок поставки — 180 дней"])
    ws2.append(["Срок поставки — 150 дней с даты договора"])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _pdf(tmp) -> bytes:
    doc = pymupdf.open()
    doc.new_page().insert_text((40, 60), "Annex A. General technical conditions for the mining equipment supply. " * 3, fontsize=6)
    img = tmp / "s.png"
    Image.new("L", (600, 800), 250).save(img)
    doc.new_page().insert_image(pymupdf.Rect(0, 0, 595, 842), filename=str(img))
    return doc.tobytes()


def _answer(types, v2=False):
    t1, t2, t3 = types
    items = [
        {"client_text": "Погрузочно-доставочная машина 14 т", "machine_type": t1.upper(), "qty": 8 if v2 else 7,
         "qty_quote": "Погрузочно-доставочная машина 14 т | 8" if v2 else "Погрузочно-доставочная машина 14 т | 7",
         "quote": "Погрузочно-доставочная машина 14 т",
         "requirements": [{"name": "Грузоподъёмность", "unit": "т", "requirement": "не менее 14 т", "quote": "Грузоподъёмность ПДМ — не менее 14 т", "required": True},
                          {"name": "Объём ковша", "unit": "м3", "requirement": "8 м3", "quote": "Объём ковша — 7 м3"}]},      # 8 — не из ТЗ
        {"client_text": "Самосвал подземный 30 т", "machine_type": t2, "qty": 4, "qty_quote": "Самосвал подземный 30 т | 4", "quote": "Самосвал подземный 30 т",
         "requirements": ([{"name": "Грузоподъёмность", "unit": "т", "requirement": "не менее 30 т", "quote": "Самосвал: грузоподъёмность не менее 30 т"}] if v2 else [])},
    ]
    if not v2:
        items.append({"client_text": "Машина для зарядки шпуров", "machine_type": "Чего нет в каталоге", "qty": 3, "qty_quote": "Машина для зарядки шпуров | 3",
                      "quote": "Машина для зарядки шпуров", "requirements": []})
    else:
        items.append({"client_text": "Машина доставки людей", "machine_type": t3, "qty": 2, "qty_quote": "Машина доставки людей | 2",
                      "quote": "Машина доставки людей", "requirements": []})
    return {"items": items, "total_qty": 14, "total_quote": "Всего: 14 единиц техники",
            "conflicts": [{"text": "Срок поставки указан по-разному", "quotes": ["Срок поставки — 180 дней", "Срок поставки — 150 дней с даты договора"]}],
            "summary": "14 машин трёх видов"}


def test_client_request_flow(client, tmp_path, monkeypatch):  # noqa: F811
    from app.db import SessionLocal
    from app.models import Position, Task
    from app.services import ai_gateway, settings_service
    monkeypatch.setattr(ai_gateway, "llm_for", lambda db, uid, task: _LLM())
    with SessionLocal() as db:
        settings_service.set_value(db, "client_request_cd_approval", True, None, "тест")
        db.commit()
    cl = _ok(client.get("/api/refs/clients", headers=H(MGR)))[0]
    deal = _ok(client.post("/api/deals", headers=H(MGR), json={"client_id": cl["id"], "site": "рудник"}), 201)
    base = f"/api/deals/{deal['id']}/client-requests"
    lst = _ok(client.get(base, headers=H(MGR)))
    assert lst["versions"] == [] and lst["approval_required"] is True and lst["can_edit"] is True
    types = lst["machine_types"][:3]
    assert len(types) == 3
    _ok(client.post(f"/api/deals/{deal['id']}/documents", headers=H(MGR), data={"category": "client_spec"},
                    files={"file": ("ТЗ состав.xlsx", _xlsx())}), 201)
    att = _ok(client.get(f"/api/deal-spec/deals/{deal['id']}/files", headers=H(MGR)))[0]
    _LLM.answer = _answer(types)
    assert client.post(f"{base}/parse", headers=H(LOG), data={"attachment_ids": att["id"]}).status_code in (403, 404)
    r = _ok(client.post(f"{base}/parse", headers=H(MGR), data={"attachment_ids": att["id"]},
                        files=[("files", ("Приложение А.pdf", _pdf(tmp_path), "application/pdf"))]), 201)
    assert "[[Файл: ТЗ состав.xlsx | Лист Состав]]" in _LLM.calls[-1] and "Страница 1" in _LLM.calls[-1]
    assert r["version"] == 1 and r["status"] == "draft" and len(r["items"]) == 3
    pdm, truck, third = r["items"]
    assert pdm["machine_type"] == types[0] and pdm["qty"] == 7 and pdm["source"]["sheet"] == "Состав" and pdm["source"]["verified"]
    req = {x["name"]: x for x in pdm["requirements"]}
    assert req["Грузоподъёмность"]["verified"] and req["Грузоподъёмность"]["sheet"] == "Требования" and req["Грузоподъёмность"]["required"]
    assert not req["Объём ковша"]["verified"]                                    # 8 м3 нет в ТЗ — «не подтверждено»
    assert third["machine_type"] == "" and any("каталоге" in f for f in third["flags"])
    assert r["incomplete"] and r["unread"][0]["page"] == 2                         # скан не прочитан → проверка неполная
    assert r["total_qty"] == 14 and not r["warnings"][:0]
    assert len(r["conflicts"]) == 1 and r["conflicts"][0]["quotes"][1]["sheet"] == "Требования"
    b = client.post(f"{base}/{r['id']}/submit", headers=H(MGR))
    assert b.status_code == 422
    msg = b.json()["detail"]["message"]
    assert "вид техники" in msg and "неполная" in msg and "противоречия" in msg
    # второй разбор, пока есть черновик, — нельзя
    assert client.post(f"{base}/parse", headers=H(MGR), data={"attachment_ids": att["id"]}).status_code == 409
    assert client.patch(f"{base}/{r['id']}/items/{third['id']}", headers=H(MGR), json={"machine_type": "Выдуманный вид"}).status_code == 422
    r = _ok(client.patch(f"{base}/{r['id']}/items/{third['id']}", headers=H(MGR), json={"machine_type": types[2]}))
    r = _ok(client.post(f"{base}/{r['id']}/ack-incomplete", headers=H(MGR)))
    assert r["incomplete_ack"]
    r = _ok(client.post(f"{base}/{r['id']}/conflicts/{r['conflicts'][0]['id']}", headers=H(MGR), json={"comment": "уточнили у клиента: 180 дней"}))
    r = _ok(client.post(f"{base}/{r['id']}/submit", headers=H(MGR)))
    assert r["status"] == "approval" and r["result"] is None
    with SessionLocal() as db:
        assert db.query(Task).filter(Task.deal_id == deal["id"], Task.block == f"client_request:{r['id']}", Task.done_at.is_(None)).count() == 1
        assert db.query(Position).filter(Position.deal_id == deal["id"]).count() == 0     # до визы позиций нет
    assert client.post(f"{base}/{r['id']}/approve", headers=H(MGR)).status_code == 403
    assert client.patch(f"{base}/{r['id']}/items/{third['id']}", headers=H(MGR), json={"qty": 5}).status_code == 409
    r = _ok(client.post(f"{base}/{r['id']}/approve", headers=H(CD)))
    assert r["status"] == "confirmed" and len(r["result"]["created"]) == 3
    with SessionLocal() as db:
        ps = {p.machine_type: p for p in db.query(Position).filter(Position.deal_id == deal["id"]).all()}
        assert ps[types[0]].qty == 7 and ps[types[1]].qty == 4 and ps[types[2]].qty == 3 and sum(p.qty for p in ps.values()) == 14
        row = next(x for x in ps[types[0]].tech_param_rows if x.customer_requirement_ru == "не менее 14 т")
        assert row.source == "client_import" and row.required and row.source_ref["sheet"] == "Требования" and row.source_ref["version"] == 1
        assert db.query(Task).filter(Task.block == f"client_request:{r['id']}", Task.done_at.is_(None)).count() == 0
        pdm_pos = ps[types[0]].id

    # v2: ПДМ 8 вместо 7, новое требование к самосвалу, зарядная машина исключена, добавлена машина доставки людей
    _LLM.answer = _answer(types, v2=True)
    v2 = _ok(client.post(f"{base}/parse", headers=H(MGR), data={"attachment_ids": att["id"]}), 201)
    assert v2["version"] == 2 and len(v2["items"]) == 3
    assert next(i for i in v2["items"] if i["machine_type"] == types[0])["qty"] == 7              # подтверждённое не затёрто
    kinds = sorted(c["kind"] for c in v2["changes"])
    assert kinds == ["add", "field", "remove", "req_add"], kinds
    assert client.post(f"{base}/{v2['id']}/submit", headers=H(MGR)).status_code == 422             # без решений по отличиям — нельзя
    for c in v2["changes"]:
        dec = "reject" if c["kind"] == "remove" else "accept"
        v2 = _ok(client.post(f"{base}/{v2['id']}/changes/{c['id']}", headers=H(MGR), json={"decision": dec}))
    assert client.post(f"{base}/{v2['id']}/changes/{v2['changes'][0]['id']}", headers=H(MGR), json={"decision": "accept"}).status_code == 409
    assert all(c["decision"] != "pending" and c["by_name"] for c in v2["changes"])
    assert next(i for i in v2["items"] if i["machine_type"] == types[0])["qty"] == 8
    assert len([i for i in v2["items"] if not i["removed"]]) == 4
    assert any("не совпадает" in w for w in v2["warnings"])                                      # 17 ≠ 14 — предупреждение
    for c in v2["conflicts"]:
        v2 = _ok(client.post(f"{base}/{v2['id']}/conflicts/{c['id']}", headers=H(MGR), json={"comment": "клиент добавил машины письмом"}))
    with SessionLocal() as db:                                                                     # согласование КД выключено
        settings_service.set_value(db, "client_request_cd_approval", False, None, "тест")
        db.commit()
    v2 = _ok(client.post(f"{base}/{v2['id']}/submit", headers=H(MGR)))
    assert v2["status"] == "confirmed" and len(v2["result"]["created"]) == 1 and pdm_pos in v2["result"]["updated"]
    allv = _ok(client.get(base, headers=H(MGR)))["versions"]
    assert [x["status"] for x in allv] == ["confirmed", "superseded"]
    with SessionLocal() as db:
        allp = db.query(Position).filter(Position.deal_id == deal["id"]).all()
        ps = {p.machine_type: p for p in allp}
        assert ps[types[0]].qty == 8 and len(allp) == 4 and sum(p.qty for p in allp) == 17
        assert any(x.customer_requirement_ru == "не менее 30 т" and x.source_ref.get("version") == 2 for x in ps[types[1]].tech_param_rows)
        settings_service.set_value(db, "client_request_cd_approval", True, None, "тест")
        db.commit()
