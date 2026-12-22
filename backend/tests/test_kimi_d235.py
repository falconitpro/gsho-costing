"""D-235: Kimi (Moonshot) в шлюзе ИИ — модель kimi-k3 по умолчанию, reasoning_effort, без temperature, маскирование, класс 4 — никогда."""
import pytest

from tests.test_api_flow import client, _ok, H  # noqa: F401
from tests.test_ai_gateway_d230 import _reset
from scripts.seed import TEST_LOGIN as GD


class _Resp:
    status_code = 200
    text = ""

    def json(self):
        return {"choices": [{"message": {"content": "铲斗 · ⟦FIO_1⟧"}}], "usage": {"prompt_tokens": 1000, "completion_tokens": 1000}}


def test_kimi_route_body_mask_price(client, monkeypatch):  # noqa: F811
    import httpx
    from app.db import SessionLocal
    from app.models import AiUsage
    from app.services import ai_gateway as gw
    _reset(client)
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, body=json, auth=headers.get("Authorization"))
        return _Resp()
    monkeypatch.setattr(httpx, "post", fake_post)
    # перевод — на Kimi без явной модели: берётся модель провайдера, а не модель Yandex
    r = _ok(client.put("/api/ai/settings", headers=H(GD), json={"routing": {"office_translate": {"provider": "kimi"}}}))
    t = {x["key"]: x for x in r["tasks"]}["office_translate"]
    assert t["provider"] == "kimi" and t["model"] == "kimi-k3" and t["masked"] is True and t["provider_ready"] is False
    assert t["price"] == {"in": 0.24, "out": 1.2} and r["provider_models"]["kimi"] == "kimi-k3"
    with SessionLocal() as db:
        with pytest.raises(gw.AiBlocked):              # ключа нет — понятный отказ, без обращения к провайдеру
            gw.llm_for(db, None, "office_translate")
        monkeypatch.setenv("LLM_KIMI_API_KEY", "sk-test")
        out = gw.llm_for(db, None, "office_translate").complete("Переводчик", "Тестов Тест Тестович просит прислать ковш")
        b = seen["body"]
        assert seen["url"] == "https://api.moonshot.ai/v1/chat/completions" and seen["auth"] == "Bearer sk-test"
        assert b["model"] == "kimi-k3" and b["reasoning_effort"] == "low" and "temperature" not in b
        assert "Тестов" not in b["messages"][-1]["content"]                    # личные данные — метками
        assert out.text == "铲斗 · Тестов Тест Тестович"
        row = db.query(AiUsage).order_by(AiUsage.at.desc()).first()
        assert row.provider == "kimi" and row.cost_rub == pytest.approx(1.44)   # 1000 × 0,24 + 1000 × 1,20
        monkeypatch.setenv("LLM_KIMI_REASONING", "high")
        monkeypatch.setenv("LLM_KIMI_MODEL", "kimi-k2.6")
        # Бюджет активен: модель без тарифа не должна попасть к провайдеру.
        with pytest.raises(gw.AiBlocked, match="тариф"):
            gw.llm_for(db, None, "office_translate").complete("s", "ковш")
        assert seen["body"]["model"] == "kimi-k3"  # HTTP-вызова не было
        # Условная цена только тестового сценария, не реальный тариф Kimi.
        _ok(client.put("/api/ai/settings", headers=H(GD), json={"prices": {"kimi-k2.6": {"in": 1, "out": 2}}}))
        gw.llm_for(db, None, "office_translate").complete("s", "ковш")
        assert seen["body"]["reasoning_effort"] == "high" and seen["body"]["model"] == "kimi-k2.6"
        # класс 4 (кадры) во внешние модели не уходит даже при маршруте на Kimi
        assert gw.route({"routing": {"hr": {"provider": "kimi"}}}, "hr")["provider"] == ""
        db.query(AiUsage).delete()
        db.commit()
    # проверка подключения конкретного провайдера
    monkeypatch.setenv("LLM_KIMI_MODEL", "kimi-k3")
    r = _ok(client.post("/api/ai/test?provider=kimi", headers=H(GD)))
    assert r["ok"] and r["provider"] == "kimi" and r["model"] == "kimi-k3"
    assert client.post("/api/ai/test?provider=evil", headers=H(GD)).status_code == 422
    _reset(client)


def test_zh_translate_defaults_to_kimi(client, monkeypatch):  # noqa: F811
    """D-236: перевод на китайский — своя задача; по умолчанию Kimi, если её ключ задан, иначе Qwen3.6; английский — Qwen3.6."""
    from app.adapters.llm import LLMProviderError, _raise_for
    from app.services import ai_gateway as gw
    _reset(client)
    monkeypatch.delenv("LLM_KIMI_API_KEY", raising=False)
    assert gw.route({}, "office_translate_zh") == {"provider": "yandex", "model": "qwen3.6-35b-a3b/latest", "custom": False}
    monkeypatch.setenv("LLM_KIMI_API_KEY", "sk-test")
    assert gw.route({}, "office_translate_zh") == {"provider": "kimi", "model": "kimi-k3", "custom": False}
    assert gw.route({}, "office_translate")["provider"] == "yandex"
    # явный выбор владельца важнее значения по умолчанию
    assert gw.route({"routing": {"office_translate_zh": {"provider": "yandex"}}}, "office_translate_zh")["provider"] == "yandex"
    t = {x["key"]: x for x in _ok(client.get("/api/ai/settings", headers=H(GD)))["tasks"]}
    assert t["office_translate_zh"]["provider"] == "kimi" and t["office_translate_zh"]["masked"] is True

    class R:
        status_code = 429
        text = '{"error": {"message": "Your account is suspended due to insufficient balance"}}'

        def json(self):
            return {"error": {"message": "Your account is suspended due to insufficient balance"}}
    with pytest.raises(LLMProviderError, match="пополните баланс"):
        _raise_for(R(), "Kimi", "")
