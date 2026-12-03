"""D-232: распознавание договора ИИ (предложения с цитатами и проверкой по тексту, применяет человек) и реквизиты письма из разбора."""
from __future__ import annotations

import io
import json
import os
import tempfile

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
LOG, LAW, OBS = "logist@example.com", "lawyer@example.com", "observer@example.com"

TEXT = [
    "ДОГОВОР ПЕРЕВОЗКИ № 45-ТЛ/26",
    "г. Москва «15» марта 2026 г.",
    "ООО «ТрансЛогистик», ИНН 7701234567, именуемое «Перевозчик», и покупатель заключили настоящий договор.",
    "1.1. Перевозчик обязуется доставить горно-шахтное оборудование по маршруту Забайкальск — Алдан.",
    "2.1. Цена договора составляет 1 350 000 (один миллион триста пятьдесят тысяч) рублей, в том числе НДС 20 %.",
    "3.1. Оплата: 30 % в течение 5 банковских дней с даты подписания договора, 70 % в течение 10 дней после доставки.",
    "4.1. Срок доставки — 25 календарных дней с даты подписания договора.",
    "5.1. За просрочку доставки Перевозчик уплачивает неустойку 0,1 % от стоимости перевозки за каждый день, но не более 10 %.",
    "8.1. Договор действует до 31.12.2026.",
]

ANSWER = {
    "cp_number": {"value": "45-ТЛ/26", "quote": "ДОГОВОР ПЕРЕВОЗКИ № 45-ТЛ/26"},
    "signed_on": {"value": "2026-03-15", "quote": "г. Москва «15» марта 2026 г."},
    "valid_to": {"value": "2026-12-31", "quote": "Договор действует до 31.12.2026."},
    "amount": {"value": 1350000, "quote": "Цена договора составляет 1 350 000 (один миллион триста пятьдесят тысяч) рублей"},
    "vat_rate": {"value": 22, "quote": "в том числе НДС 22 %"},                     # выдумано моделью — в тексте 20 %
    "cp_inn": {"value": "7701234567", "quote": "ИНН 7701234567"},
    "payment_terms": {"value": [{"share_pct": 30, "event": "contract", "offset_days": 5, "offset_kind": "working"},
                                {"share_pct": 70, "event": "delivery", "offset_days": 10}], "quote": "Оплата: 30 % в течение 5 банковских дней"},
    "penalties": {"value": [{"payer": "seller", "reason": "late_delivery", "rate_kind": "pct_day", "rate": 0.1, "base": "undelivered_value",
                             "cap_kind": "pct_contract", "cap_value": 10}], "quote": "неустойку 0,1 % от стоимости перевозки за каждый день"},
    "warranty": {"value": {}, "quote": ""},
    "foo": {"value": 1, "quote": "x"},
}


def _docx() -> bytes:
    from docx import Document
    d = Document()
    for p in TEXT:
        d.add_paragraph(p)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def test_contract_recognize(monkeypatch):
    from app.adapters import llm as llm_mod
    seed()
    monkeypatch.setenv("LLM_YANDEX_API_KEY", "k")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "b1gtest")
    seen = {}

    def fake_chat(self, messages, temperature=0.1, max_tokens=4000):
        seen["model"], seen["prompt"] = self.model, messages[-1]["content"]
        return llm_mod.LLMResult("```json\n" + json.dumps(ANSWER, ensure_ascii=False) + "\n```", self.name, self.model, {})
    monkeypatch.setattr(llm_mod.OpenAIChat, "chat", fake_chat)
    with TestClient(app) as c:
        c.put("/api/ai/settings", headers=H("evgeniy@dobrov.pro"), json={"stopped": False, "routing": {}})
        ent = c.get("/api/legal/contracts", headers=H(LAW)).json()["entities"][0]
        k = c.post("/api/legal/contracts", headers=H(LOG), json={"kind": "logistics", "own_entity_id": ent["id"], "cp_name": "ООО «ТрансЛогистик»"}).json()
        url = f"/api/legal/contracts/{k['id']}/recognize"
        r = c.post(url, headers=H(LOG), json={})
        assert r.status_code == 422 and "нет файла" in r.json()["detail"]
        c.post(f"/api/legal/contracts/{k['id']}/files", headers=H(LOG), data={"kind": "draft"}, files={"file": ("dogovor.docx", _docx())})
        assert c.post(url, headers=H(OBS), json={}).status_code in (403, 404, 409)       # наблюдатель не правит
        r = c.post(url, headers=H(LOG), json={})
        assert r.status_code == 200, r.text
        res = r.json()
        assert seen["model"] == "gpt://b1gtest/yandexgpt/rc" and "45-ТЛ/26" in seen["prompt"]    # D-245: распознавание договора — YandexGPT Pro
        p = {x["field"]: x for x in res["proposals"]}
        assert "foo" not in p and "warranty" not in p and res["ocr_pages"] == 0
        assert p["cp_number"]["verified"] and p["signed_on"]["verified"] and p["valid_to"]["value"] == "2026-12-31" and p["valid_to"]["verified"]
        assert p["amount"]["value"] == 1350000 and p["amount"]["verified"]
        assert p["vat_rate"]["verified"] is False                                         # 22 % в договоре нет — не подтверждено
        assert p["cp_inn"]["verified"] and p["payment_terms"]["verified"]
        assert [x["no"] for x in p["payment_terms"]["value"]] == [1, 2] and p["payment_terms"]["value"][0]["offset_kind"] == "working"
        pen = p["penalties"]["value"][0]
        assert pen["payer"] == "cp" and pen["rate"] == 0.1 and p["penalties"]["verified"]      # расходный: продавец = контрагент
        # человек применяет выбранное обычным сохранением карточки
        body = {f: p[f]["value"] for f in ("cp_number", "signed_on", "valid_to", "amount", "payment_terms", "penalties")}
        r = c.put(f"/api/legal/contracts/{k['id']}", headers=H(LOG), json=body)
        assert r.status_code == 200, r.text
        k2 = r.json()
        assert k2["cp_number"] == "45-ТЛ/26" and k2["amount"] == 1350000 and len(k2["payment_terms"]) == 2
        assert any(h["action"] == "ai_recognize" for h in k2["history"])
        # уже совпадающие с карточкой поля больше не предлагаются
        p2 = {x["field"] for x in c.post(url, headers=H(LOG), json={}).json()["proposals"]}
        assert "cp_number" not in p2 and "amount" not in p2
        # остановка ИИ — понятный отказ
        c.put("/api/ai/settings", headers=H("evgeniy@dobrov.pro"), json={"stopped": True})
        r = c.post(url, headers=H(LOG), json={})
        assert r.status_code == 409 and "ИИ недоступен" in r.json()["detail"]
        c.put("/api/ai/settings", headers=H("evgeniy@dobrov.pro"), json={"stopped": False})


def test_letter_card_fields():
    from app.services.office_ai import _card
    text = "Исх. № 112/4 от 3 ноября 2026 г. ООО «Северная руда» просит направить КП на запасные части."
    c = _card({"counterparty": "ООО «Северная руда»", "sender_number": "112/4", "sender_date": "2026-11-03", "subject": "Запрос КП"}, text)
    assert c == {"counterparty": "ООО «Северная руда»", "sender_number": "112/4", "sender_date": "2026-11-03", "subject": "Запрос КП"}
    c = _card({"counterparty": "АО «Выдумка»", "sender_number": "999", "sender_date": "2026-11-04"}, text)
    assert "counterparty" not in c and "sender_number" not in c and "sender_date" not in c


def test_deepseek_price_default():
    from app.services import ai_gateway as gw
    p = gw.prices({"prices": {"deepseek-v32": None, "qwen3.6-35b-a3b": {"in": 0.25, "out": 0.35}}})
    assert p["deepseek-v32"] == {"in": 0.30, "out": 0.50} and p["deepseek-v4-flash"] == {"in": 0.30, "out": 0.50}
    assert p["qwen3.6-35b-a3b"] == {"in": 0.25, "out": 0.35}


def test_scan_to_docx_and_reflow(tmp_path):
    """D-233: скан договора → OCR (подменён) → абзацы по пунктам → DOCX; правила видят пункты."""
    from PIL import Image
    from app.services import legal_source as ls
    from app.services.legal_rules import parse_clauses
    png = tmp_path / "scan.png"
    Image.new("RGB", (800, 1100), "white").save(png)
    ocr_text = ("ДОГОВОР ПОСТАВКИ № 7\n1. ПРЕДМЕТ ДОГОВОРА\n1.1. Поставщик обязуется поставить оборудо-\nвание, указанное в Спецификации,\n"
                "а Покупатель — принять и оплатить его.\nСтр. 1 из 2\n4.1. Оплата производится в течение 60 дней\nпосле поставки.\n")
    seen = {}

    def fake_ocr(imgs):
        seen["pages"] = len(imgs)
        return ocr_text * 3
    info = ls.to_docx(str(png), str(tmp_path / "out.docx"), fake_ocr)
    assert info["method"] == "ocr" and seen["pages"] == 1
    cl = {c.no: c.text for c in parse_clauses(info["path"])}
    assert "оборудование, указанное в Спецификации, а Покупатель — принять и оплатить его." in cl["1.1"]
    assert cl["4.1"].endswith("в течение 60 дней после поставки.")
    try:
        ls.to_docx(str(png), str(tmp_path / "x.docx"), None)
        raise AssertionError("скан без ИИ должен давать понятную ошибку")
    except ValueError as e:
        assert "нужен ИИ" in str(e)
