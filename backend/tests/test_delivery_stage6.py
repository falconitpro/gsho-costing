"""Логистика, этап 6: ИИ читает входящий документ рейса (ДТ, CMR) — черновик сверки, полей рейса, машин и вех; применяет логист."""
import io
from datetime import date, timedelta

from docx import Document

from tests.test_api_flow import client, _ok, H, LOG, MGR  # noqa: F401
from tests.test_delivery_stage5a import _trip
from app.services import delivery_ai as dai


def _docx(lines):
    doc = Document()
    for ln in lines:
        doc.add_paragraph(ln)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class _Fake:
    model = "fake-model"

    def __init__(self, raw):
        self.raw = raw
        self.calls = []

    def complete_json(self, system, user, **kw):
        self.calls.append(user)
        return self.raw


def _patch(monkeypatch, raw):
    from app.services import ai_gateway as gw
    fake = _Fake(raw)
    monkeypatch.setattr(gw, "llm_for", lambda db, uid, task: fake if task == "delivery_doc" else (_ for _ in ()).throw(AssertionError(task)))
    return fake


def test_dt_recognize_fill_check_and_apply(client, monkeypatch):
    did, bid, m, z = _trip(client)
    v = _ok(client.get(f"/api/deals/{did}/delivery", headers=H(LOG)))["trips"][0]
    m = {**m, "designation": v["machines"][0]["designation"]}
    z = {**z, "designation": next(p["designation"] for p in v["positions"] if p["zip"])}
    rel = date.today() - timedelta(days=1)
    filed = date.today() - timedelta(days=3)
    text = [f"ДЕКЛАРАЦИЯ НА ТОВАРЫ 10719110/{filed:%d%m%y}/3012345", f"Дата регистрации {filed:%d.%m.%Y}",
            f"Выпуск товаров разрешён {rel:%d.%m.%Y}", f"Товар: {m['designation']} — 2 шт., в комплекте с ЗИП {z['designation']} × 2, код ТН ВЭД 8429 51 900 0",
            "Заводской номер TSR-001, двигатель CUM-7781; заводской номер TSR-002, двигатель CUM-7782. Мощность 110 кВт. Год выпуска 2026.",
            "Таможенные платежи: пошлина 0, НДС 22%, сбор за таможенные операции 30 000 руб. " * 2]
    up = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/files", headers=H(LOG), data={"milestone": "release", "doc": "dt"},
                         files=[("files", ("ДТ.docx", _docx(text), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))]))
    att = up["files"][0]["id"]
    raw = {"number": f"10719110/{filed:%d%m%y}/3012345", "filed": filed.isoformat(), "release": rel.isoformat(),
           "hs": [{"goods": m["designation"], "code": "8429519000"}], "goods": f"{m['designation']} × 2, {z['designation']} × 2",
           "payments": "пошлина 0, НДС 22%, сбор 30 000 руб.",
           "machines": [{"model": "TSR", "serial": "TSR-001", "engine_no": "CUM-7781", "power_kw": "110", "year": "2026"},
                        {"model": "TSR", "serial": "TSR-002", "engine_no": "CUM-9999", "power_kw": "110", "year": "2026"}]}
    fake = _patch(monkeypatch, raw)
    # менеджер не логист — не может
    assert client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/dt/recognize", headers=H(MGR), json={"attachment_id": att}).status_code == 403
    assert client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/util_calc/recognize", headers=H(LOG), json={"attachment_id": att}).status_code == 404
    r = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/dt/recognize", headers=H(LOG), json={"attachment_id": att}))
    assert fake.calls and "TSR-001" in fake.calls[0] and r["model"] == "fake-model" and r["file"] == "ДТ.docx"
    rows = {x["key"]: x for x in r["rows"]}
    assert rows["number"]["actual"].endswith("3012345") and rows["number"]["result"] == ""      # номер — сверяет логист
    assert rows["hs"]["result"] == "ok" and rows["models"]["result"] == "ok"
    assert rows["release"]["actual"] == rel.strftime("%d.%m.%Y") and rows["release"]["verified"]
    # машины без номеров в CRM получают номера по порядку; номер двигателя, которого нет в файле, помечен
    mach = {x["unit_no"]: {v["field"]: v for v in x["values"]} for x in r["machines"]}
    assert mach[1]["serial"]["value"] == "TSR-001" and mach[1]["engine_no"]["verified"]
    assert mach[2]["engine_no"]["value"] == "CUM-9999" and not mach[2]["engine_no"]["verified"]
    assert mach[1]["manufactured"]["value"] == "2026" and mach[1]["power_kw"]["value"] == "110"
    assert [x["field"] for x in r["trip"]] == ["dt_no"]
    assert [x["key"] for x in r["milestones"]] == ["dt_filed", "release"] and all(x["verified"] for x in r["milestones"])
    # ничего не сохранено, пока логист не применил
    b = _ok(client.get(f"/api/deals/{did}/delivery", headers=H(LOG)))["trips"][0]
    assert not b["trip"].get("dt_no") and not b["machines"][0]["serial"]
    # применяем выбранное: ДТ, номера машин, факты вех (порядок вех внутри — по процессу)
    body = {"code": "dt", "number": r["number"], "doc_date": r["date"], "trip": {"dt_no": r["trip"][0]["value"], "cmr_no": "чужое поле"},
            "machines": [{"position_id": m["id"], "unit_no": 1, "values": {"serial": "TSR-001", "engine_no": "CUM-7781", "trip_id": "t9"}},
                         {"position_id": m["id"], "unit_no": 2, "values": {"serial": "TSR-002"}}],
            "milestones": [{"key": "release", "fact": rel.isoformat()}, {"key": "dt_filed", "fact": filed.isoformat()}]}
    a = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/ai/apply", headers=H(LOG), json=body))
    assert a["errors"] == []
    assert a["trip"]["dt_no"].endswith("3012345") and not a["trip"].get("cmr_no")
    assert [x["serial"] for x in a["machines"]] == ["TSR-001", "TSR-002"] and a["machines"][0]["engine_no"] == "CUM-7781"
    assert all(x["trip_id"] == "t1" for x in a["machines"])
    ms = {x["key"]: x for x in a["milestones"]}
    assert str(ms["release"]["fact"])[:10] == rel.isoformat() and str(ms["dt_filed"]["fact"])[:10] == filed.isoformat()
    dt = next(d for d in a["docs"] if d["code"] == "dt")
    assert dt["number"].endswith("3012345") and dt["status"] == "received"
    # повторное распознавание: всё уже в CRM — предлагать нечего, сверка номеров машин — совпадает
    r2 = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/dt/recognize", headers=H(LOG), json={"attachment_id": att}))
    assert not r2["trip"] and not r2["milestones"] and {x["key"]: x for x in r2["rows"]}["serials"]["result"] == "ok"
    left = {x["unit_no"]: [v["field"] for v in x["values"]] for x in r2["machines"]}      # не применённое предлагается снова
    assert left == {1: ["power_kw", "manufactured"], 2: ["engine_no", "power_kw", "manufactured"]}


def test_cmr_trip_fields_and_future_dates(client, monkeypatch):
    did, bid, m, z = _trip(client)
    d0 = date.today() - timedelta(days=2)
    text = [f"CMR № 778899 от {d0:%d.%m.%Y}", "Перевозчик: ООО «Транс Восток»", "Тягач А123ВС 77, прицеп ВК 4455 77", "Водитель Иванов И. И.",
            "Мест 2, брутто 52 540 кг. " * 5]
    up = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/files", headers=H(LOG), data={"milestone": "picked"},
                         files=[("files", ("cmr.docx", _docx(text), "application/octet-stream"))]))
    future = (date.today() + timedelta(days=5)).isoformat()
    _patch(monkeypatch, {"number": "778899", "date": d0.isoformat(), "carrier": "ООО «Транс Восток»", "vehicle": "А123ВС 77",
                         "trailer": "ВК 4455 77", "driver": "Петров П. П.", "border": future})
    r = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/docs/cmr/recognize", headers=H(LOG), json={"attachment_id": up["files"][0]["id"]}))
    assert r["rows"] == []
    tr = {x["field"]: x for x in r["trip"]}
    assert set(tr) == {"cmr_no", "cmr_date", "carrier", "vehicle", "trailer", "driver"}
    assert tr["cmr_date"]["value"] == d0.isoformat() and tr["cmr_date"]["verified"] and tr["vehicle"]["verified"]
    assert not tr["driver"]["verified"]                                     # водителя в файле нет — модель ошиблась
    assert [x["key"] for x in r["milestones"]] == ["picked"]                # дата границы в будущем — не предлагается
    a = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/ai/apply", headers=H(LOG),
                        json={"code": "cmr", "trip": {"cmr_no": "778899", "vehicle": "А123ВС 77"}, "milestones": [{"key": "border", "fact": d0.isoformat()}]}))
    assert a["trip"]["cmr_no"] == "778899" and a["trip"]["vehicle"] == "А123ВС 77" and not a["trip"].get("driver") and a["errors"] == []
    assert str(next(x for x in a["milestones"] if x["key"] == "border")["fact"])[:10] == d0.isoformat()
    assert next(d for d in a["docs"] if d["code"] == "cmr")["status"] == ""          # проект CMR — исходящий, статус не трогаем
    # будущая дата вехи — отказ с понятной причиной, остальное применяется
    a = _ok(client.post(f"/api/deals/{did}/delivery/{bid}/t/t1/ai/apply", headers=H(LOG),
                        json={"code": "cmr", "trip": {"driver": "Иванов И. И."}, "milestones": [{"key": "picked", "fact": future}]}))
    assert a["trip"]["driver"] == "Иванов И. И." and len(a["errors"]) == 1 and a["errors"][0].startswith("Забрано с завода")


def test_compare_and_found_rules():
    assert dai.compare("serials", "A-1, B-2", "b2; a1") == "ok"
    assert dai.compare("serials", "A-1, B-2", "A-1") == "diff"
    assert dai.compare("amount", "1 200 000 USD", "1,200,000.00") == "ok"
    assert dai.compare("amount", "1 200 000 USD", "1 100 000") == "diff"
    assert dai.compare("amount", "3 900 000 CNY", "385400.0 USD") == ""          # другая валюта — решает логист
    assert dai.found("GRP-INV-2026-1187 от 08.12.2026", "Invoice No.: GRP-INV-2026-1187  Date: 2026-12-08")
    assert dai.compare("models", "TSR 2509 ML × 2", "TSR2509ML 2 pcs") == "ok"
    assert dai.compare("number", "внесите", "123") == ""
    assert dai.compare("seller", "Shandong GRP", "山东") == ""
    assert dai.compare("valid", "01.03.2027", "2028-01-01") == "ok"
    assert dai.found("10719110/011226/3012345", "ДТ № 10719110 / 011226 / 3012345")
    assert dai.found("2026-12-01", "дата 01.12.2026") and dai.found("2026-12-01", "2026年12月1日")
    assert not dai.found("CUM-9999", "двигатель CUM-7781")
    assert dai._date("01.12.26") == date(2026, 12, 1)
