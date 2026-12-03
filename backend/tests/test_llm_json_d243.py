"""D-243: пустой ответ / рассуждения без JSON от модели — повтор с бо́льшим лимитом и понятная ошибка вместо «Expecting value»."""
import pytest

from app.adapters.llm import LLMAdapter, LLMBadAnswer, LLMResult, parse_json


class Fake(LLMAdapter):
    name = "fake"

    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def complete(self, system, user, temperature=0.1, max_tokens=4000):
        self.calls.append((system, max_tokens))
        t, fin = self.answers.pop(0)
        return LLMResult(text=t, provider="fake", model="m", usage={}, finish=fin)


def test_parse_json():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Вот ответ: {"a": [1, 2]} готово') == {"a": [1, 2]}
    assert parse_json('[{"x": 1}]') == [{"x": 1}]
    for bad in ("", "   ", "нет данных", '{"a": 1', "<think>думаю"):
        with pytest.raises(ValueError):
            parse_json(bad)


def test_retry_then_ok():
    f = Fake([("", "length"), ('{"ok": true}', "stop")])
    assert f.complete_json("sys", "u", max_tokens=6000) == {"ok": True}
    assert [c[1] for c in f.calls] == [6000, 12000] and "первый символ ответа" in f.calls[1][0]


def test_retry_fails_readable():
    f = Fake([("", "length"), ("", "length")])
    with pytest.raises(LLMBadAnswer) as e:
        f.complete_json("sys", "u", max_tokens=6000)
    msg = str(e.value)
    assert "пустой ответ" in msg and "обрезан" in msg and "Expecting" not in msg
    assert isinstance(e.value, ValueError)
    f = Fake([("не знаю", "stop"), ("всё ещё не знаю", "stop")])
    with pytest.raises(LLMBadAnswer, match="не в формате JSON"):
        f.complete_json("sys", "u")


def test_first_ok_no_retry():
    f = Fake([('{"a": 1}', "stop")])
    assert f.complete_json("s", "u") == {"a": 1} and len(f.calls) == 1


def test_openai_chat_unclosed_think(monkeypatch):
    import httpx
    from app.adapters.llm import OpenAIChat

    class R:
        status_code = 200
        def __init__(self, content, fin):
            self._d = {"choices": [{"message": {"content": content}, "finish_reason": fin}], "usage": {}}
        def json(self):
            return self._d
    seq = [R("<think>долго рассуждаю {про договор", "length"), R("<think>кратко</think>{\"x\": 2}", "stop")]
    monkeypatch.setattr(httpx, "post", lambda *a, **k: seq.pop(0))
    llm = OpenAIChat("t", "T", "key", "https://x", "m")
    r = llm.complete("s", "u")
    assert r.text == "" and r.finish == "length"
    assert llm.complete("s", "u").text == '{"x": 2}'


def test_timeout_is_readable(monkeypatch):
    """D-245: истекло время ожидания модели — понятная ошибка провайдера (не «внутренняя ошибка сервера»)."""
    import httpx
    from app.adapters.llm import LLMProviderError, OpenAIChat

    def boom(*a, **k):
        raise httpx.ReadTimeout("The read operation timed out")
    monkeypatch.setattr(httpx, "post", boom)
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "150")
    llm = OpenAIChat("yandex", "Yandex AI Studio", "key", "https://x", "m")
    assert llm.timeout == 150
    with pytest.raises(LLMProviderError, match="не ответила за 150 с"):
        llm.complete("s", "u")


def test_legal_tasks_default_model():
    from app.services import ai_gateway as gw
    assert gw.default_model("legal_extract") == "yandexgpt/rc" and gw.default_model("legal_review") == "yandexgpt/rc"
