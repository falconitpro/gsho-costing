"""D-230: шлюз — единственный источник модели и провайдера; маскирование личных данных; ИИ в помощнике из настроек;
распознавание сканов писем мультимодальной моделью."""
import pytest

from tests.test_api_flow import client, _ok, H  # noqa: F401
from scripts.seed import TEST_LOGIN as GD

MGR = "manager@example.com"
CLERK = "office@example.com"


def _reset(client):
    _ok(client.put("/api/ai/settings", headers=H(GD), json={"stopped": False, "routing": {}, "prices": {}, "mask": "foreign", "assistant_on": False,
                                                            "user_daily_limit": 150, "month_budget_rub": 10000, "ocr_engine": "auto"}))


def test_mask_roundtrip():
    # Искусственные реквизиты: не соответствуют реальным номерам, адресам или документам.
    from app.services import ai_gateway as gw
    src = ("Тестов Тест Тестович, тел. +7 (000) 000-00-00, fixture@example.invalid, паспорт 00 00 000001, СНИЛС 000-000-000 00, "
           "ИНН 771200000190; Макетов М.М. и П.П. Пробников. ИНН организации 1111111111, договор TEST-1 на 100 руб.")
    m, t = gw.mask(src)
    for v in ("Тестов", "000-00-00", "fixture@example.invalid", "000001", "000-000-000", "771200000190", "Макетов", "Пробников"):
        assert v not in m
    assert "1111111111" in m and "100" in m and "TEST-1" in m     # реквизиты организации, суммы и номера — остаются
    assert gw.unmask(m, t) == src


def test_routes_prices_and_provider(client, monkeypatch):  # noqa: F811
    from app.adapters import llm as llm_mod
    from app.db import SessionLocal
    from app.models import AiUsage
    from app.services import ai_gateway as gw
    _reset(client)
    monkeypatch.setenv("LLM_YANDEX_API_KEY", "k")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "b1gtest")
    monkeypatch.setenv("OFFICE_AI_MODEL", "yandexgpt/rc")
    r = _ok(client.get("/api/ai/settings", headers=H(GD)))
    t = {x["key"]: x for x in r["tasks"]}
    assert t["office_analyze"]["model"] == "yandexgpt/rc" and t["office_ocr"]["model"].startswith("qwen3.6")   # фактические модели
    assert t["office_translate"]["price"] == {"in": 0.2, "out": 0.3}
    # зарубежный провайдер без ключа — понятный отказ; с ключом — маскирование обязательно
    r = _ok(client.put("/api/ai/settings", headers=H(GD), json={"routing": {"assistant": {"provider": "openai", "model": "gpt-x"}}}))
    a = {x["key"]: x for x in r["tasks"]}["assistant"]
    assert a["provider"] == "openai" and a["masked"] is True and a["provider_ready"] is False
    assert client.put("/api/ai/settings", headers=H(GD), json={"routing": {"assistant": {"provider": "evil"}}}).status_code == 422
    seen = {}

    def fake_chat(self, messages, temperature=0.1, max_tokens=4000):
        seen["model"], seen["base"], seen["text"] = self.model, self.base_url, messages[-1]["content"]
        return llm_mod.LLMResult("Ответ для ⟦FIO_1⟧", self.name, self.model, {"prompt_tokens": 1000, "completion_tokens": 1000})
    monkeypatch.setattr(llm_mod.OpenAIChat, "chat", fake_chat)
    with SessionLocal() as db:
        with pytest.raises(gw.AiBlocked):
            gw.llm_for(db, None, "assistant")
        monkeypatch.setenv("LLM_OPENAI_API_KEY", "x")
        monkeypatch.setenv("LLM_OPENAI_BASE_URL", "https://api.example.com/v1")
        # При включённом бюджете тестовая модель тоже требует явного тарифа.
        _ok(client.put("/api/ai/settings", headers=H(GD), json={"prices": {"gpt-x": {"in": 1, "out": 2}}}))
        out = gw.llm_for(db, None, "assistant").complete("s", "Тестов Тест Тестович просит счёт")
        assert "Тестов" not in seen["text"] and seen["base"] == "https://api.example.com/v1" and seen["model"] == "gpt-x"
        assert out.text == "Ответ для Тестов Тест Тестович"               # обратная подстановка
        # российский провайдер — без маскирования (по умолчанию), модель — gpt://каталог/…
        gw.llm_for(db, None, "office_translate").complete("s", "Тестов Тест Тестович")
        assert "Тестов" in seen["text"] and seen["model"] == "gpt://b1gtest/qwen3.6-35b-a3b/latest"
        row = db.query(AiUsage).order_by(AiUsage.at.desc()).first()
        assert row.model == "qwen3.6-35b-a3b" and row.cost_rub == pytest.approx(0.5)     # 1000 × 0,20 + 1000 × 0,30
        db.query(AiUsage).delete()
        db.commit()
    _reset(client)


def test_assistant_on_from_settings(client, monkeypatch):  # noqa: F811
    from app.adapters import llm as llm_mod
    _reset(client)
    assert _ok(client.get("/api/assistant/status", headers=H(MGR)))["external_context_allowed"] is False
    monkeypatch.setenv("LLM_YANDEX_API_KEY", "k")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "b1gtest")
    _ok(client.put("/api/ai/settings", headers=H(GD), json={"assistant_on": True}))
    st = _ok(client.get("/api/assistant/status", headers=H(MGR)))
    assert st["external_context_allowed"] is True and st["modes"]["general"] is True and st["provider"] == "yandex"
    monkeypatch.setattr(llm_mod.OpenAIChat, "chat", lambda self, m, temperature=0.1, max_tokens=4000:
                        llm_mod.LLMResult("Короткий ответ.", "yandex", self.model, {}))
    _ok(client.put("/api/ai/settings", headers=H(GD), json={"stopped": True}))
    assert _ok(client.get("/api/assistant/status", headers=H(MGR)))["external_context_allowed"] is False   # остановка ИИ выключает и помощник
    _reset(client)


def test_office_scan_ocr(client, monkeypatch, tmp_path):  # noqa: F811
    from app.adapters import llm as llm_mod
    from app.services import office_ai
    from PIL import Image
    _ok(client.put("/api/ai/settings", headers=H(GD), json={"ocr_engine": "llm"}))   # D-237: здесь проверяется модель задачи, не Vision OCR
    m = _ok(client.get("/api/office/meta", headers=H(CLERK)))
    ent = next(e for e in m["entities"] if e["code"] != "ru")   # не трогаем нумерацию РФ: test_office ждёт первый номер РФ-ВХ
    d = _ok(client.post("/api/office/docs", headers=H(CLERK), json={"entity_id": ent["id"], "kind": "in", "letter_type": "other", "channel": "edo",
                                                                    "subject": "Скан претензии"}), 201)
    img = tmp_path / "scan.jpg"
    Image.new("RGB", (400, 300), "white").save(img)
    with open(img, "rb") as f:
        _ok(client.post(f"/api/office/docs/{d['id']}/files", headers=H(CLERK), files={"file": ("scan.jpg", f, "image/jpeg")}), 201)
    monkeypatch.setenv("OFFICE_AI", "on")
    monkeypatch.setenv("LLM_YANDEX_API_KEY", "k")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "b1gtest")
    letter = "Требуем заменить ковш по договору № TEST-1 и возместить 100 руб. Ответ просим дать до 05.12.2026."
    seen = []

    def fake_chat(self, messages, temperature=0.1, max_tokens=4000):
        c = messages[-1]["content"]
        if isinstance(c, list):                 # изображения — распознавание
            seen.append(("ocr", self.model, sum(1 for p in c if p["type"] == "image_url")))
            return llm_mod.LLMResult(letter, "yandex", self.model, {})
        seen.append(("analyze", self.model, 0))
        return llm_mod.LLMResult('{"summary": "Требуют заменить ковш", "letter_type": "claim", "due_on": "2026-12-05", "due_quote": "до 05.12.2026",'
                                 ' "requirements": [], "amounts": ["100 руб."], "dates": [], "refs": [], "suggested_role": "lawyer", "needs_reply": true}',
                                 "yandex", self.model, {})
    monkeypatch.setattr(llm_mod.OpenAIChat, "chat", fake_chat)
    monkeypatch.setattr(office_ai, "file_text", lambda doc, files_dir, limit=30000: "")
    r = _ok(client.post(f"/api/office/docs/{d['id']}/ai", headers=H(CLERK), json={"action": "analyze"}))
    assert r["recognized_text"] == letter and r["recognized_pages"] == 1 and r["letter_type"] == "claim"
    assert seen[0][0] == "ocr" and "qwen3.6" in seen[0][1] and seen[1][0] == "analyze"
