"""D-237: сканы — Yandex Vision OCR постранично; страница, которую он не прочитал, — модель задачи; учёт ≈0,11 ₽ за страницу."""
import pytest

from tests.test_api_flow import client, _ok, H  # noqa: F401
from tests.test_ai_gateway_d230 import _reset
from scripts.seed import TEST_LOGIN as GD


class _Resp:
    def __init__(self, code, data):
        self.status_code, self._d, self.text = code, data, str(data)

    def json(self):
        return self._d


def test_vision_ocr_pages_fallback_and_cost(client, monkeypatch):  # noqa: F811
    import httpx
    from app.adapters import llm as llm_mod
    from app.db import SessionLocal
    from app.models import AiUsage
    from app.services import ai_gateway as gw
    _reset(client)
    monkeypatch.setenv("LLM_YANDEX_API_KEY", "k")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "b1gtest")
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append((url, json, headers))
        if json["content"] == "cGFnZTI=":                       # «page2» — сервис не прочитал
            return _Resp(200, {"result": {"textAnnotation": {"fullText": ""}}})
        if json["content"] == "cGFnZTM=":                       # «page3» — ошибка сервиса
            return _Resp(500, {"error": "boom"})
        return _Resp(200, {"result": {"textAnnotation": {"blocks": [{"lines": [{"text": "Исх. № 112/4 от 03.11.2026"}, {"text": "Просим направить КП на ковш"}]}]}}})
    monkeypatch.setattr(httpx, "post", fake_post)
    llm_pages = []

    def fake_vision(self, prompt, images, max_tokens=6000):
        llm_pages.append(images[0][1])
        return llm_mod.LLMResult("Текст страницы, прочитанный моделью задачи", self.name, self.model, {"prompt_tokens": 2000, "completion_tokens": 500})
    monkeypatch.setattr(llm_mod.OpenAIChat, "vision", fake_vision)
    imgs = [("image/jpeg", b"page1"), ("image/jpeg", b"page2"), ("image/jpeg", b"page3")]
    with SessionLocal() as db:
        db.query(AiUsage).delete()
        db.commit()
        r = gw.llm_for(db, None, "office_ocr").vision("prompt", imgs)
        assert r.text.startswith("Исх. № 112/4 от 03.11.2026\nПросим направить КП на ковш") and r.text.count("моделью задачи") == 2
        assert llm_pages == [b"page2", b"page3"] and r.model.startswith("vision-ocr+")
        url, body, hdr = calls[0]
        assert url.endswith("/ocr/v1/recognizeText") and hdr["Authorization"] == "Api-Key k" and hdr["x-folder-id"] == "b1gtest"
        assert hdr["x-data-logging-enabled"] == "false" and body["model"] == "page" and body["languageCodes"] == ["ru", "en"]
        rows = db.query(AiUsage).filter(AiUsage.model == "vision-ocr").all()
        assert len(rows) == 3 and sum(1 for x in rows if x.ok) == 2
        assert sum(float(x.cost_rub or 0) for x in rows) == pytest.approx(0.22)   # 2 страницы × 0,11 ₽
        # отдельный ключ Vision важнее общего
        monkeypatch.setenv("YANDEX_VISION_API_KEY", "vk")
        gw.llm_for(db, None, "legal_ocr").vision("p", imgs[:1])
        assert calls[-1][2]["Authorization"] == "Api-Key vk"
        # переключатель «модель задачи» — Vision OCR не вызывается
        n = len(calls)
        s = _ok(client.put("/api/ai/settings", headers=H(GD), json={"ocr_engine": "llm"}))
        assert s["ocr_engine"] == "llm" and s["ocr_active"] == "llm"
        gw.llm_for(db, None, "office_ocr").vision("p", imgs[:1])
        assert len(calls) == n
        db.query(AiUsage).delete()
        db.commit()
    s = _ok(client.put("/api/ai/settings", headers=H(GD), json={"ocr_engine": "auto"}))
    assert s["ocr_active"] == "vision" and any(p["key"] == "vision" and p["configured"] for p in s["providers"])
    assert client.put("/api/ai/settings", headers=H(GD), json={"ocr_engine": "x"}).status_code == 422
    # проверка подключения Vision — по картинке без личных данных
    monkeypatch.setattr(httpx, "post", lambda url, json=None, headers=None, timeout=None: _Resp(200, {"result": {"textAnnotation": {"fullText": "BERGHAUS CRM 2026 OCR TEST 4815"}}}))
    t = _ok(client.post("/api/ai/test?provider=vision", headers=H(GD)))
    assert t["ok"] and t["model"] == "vision-ocr"
    _reset(client)
