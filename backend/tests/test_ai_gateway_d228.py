"""D-228: шлюз ИИ — модели по задачам, остановка, лимиты, бюджет, учёт без текста; «Настройки → ИИ» только ЗГД и администратору."""
import pytest

from tests.test_api_flow import client, _ok, H  # noqa: F401
from scripts.seed import TEST_LOGIN as GD

MGR = "manager@example.com"


class _Fake:
    """Модель-заглушка: отвечает «готов» и сообщает токены, как OpenAI-совместимый API."""
    name, model = "openai", "gpt://b1g/qwen3-235b-a22b-fp8/latest"

    def __init__(self, fail=False):
        self.fail, self.calls = fail, 0

    def complete(self, system, user, temperature=0.1, max_tokens=4000):
        from app.adapters.llm import LLMResult
        self.calls += 1
        if self.fail:
            raise RuntimeError("timeout")
        return LLMResult(text="готов", provider="yandex", model=self.model, usage={"prompt_tokens": 1500, "completion_tokens": 500})


def _reset(client):
    _ok(client.put("/api/ai/settings", headers=H(GD), json={"stopped": False, "user_daily_limit": 150, "month_budget_rub": 10000, "routing": {}, "prices": {}}))


def test_ai_settings_access_and_routing(client):  # noqa: F811
    assert client.get("/api/ai/settings", headers=H(MGR)).status_code == 403
    assert client.put("/api/ai/settings", headers=H(MGR), json={"stopped": True}).status_code == 403
    assert client.put("/api/ai/settings", headers=H(MGR), json={"contract_review_limits": {"max_pages": 0}}).status_code == 403
    assert client.put("/api/ai/settings", headers=H(GD), json={"contract_review_limits": {"max_pages": -1}}).status_code == 422
    limits = {"max_file_mb": 100, "max_pages": 0, "max_chars": 0, "max_ocr_pages": 0}
    saved = _ok(client.put("/api/ai/settings", headers=H(GD), json={"contract_review_limits": limits}))
    assert saved["contract_review_limits"] == limits
    _reset(client)
    r = _ok(client.get("/api/ai/settings", headers=H(GD)))
    t = {x["key"]: x for x in r["tasks"]}
    assert t["hr"]["class"] == 4 and t["hr"]["model"] == ""                  # кадровые данные — без внешней модели
    assert t["legal_review"]["class"] == 3 and "yandexgpt/rc" in t["legal_review"]["model"]   # D-245: договоры — YandexGPT Pro
    assert t["office_analyze"]["class"] == 2 and t["office_analyze"]["model"] == "yandexgpt/rc"   # D-230: фактическая модель (OFFICE_AI_MODEL)
    assert t["office_translate"]["model"] == "qwen3.6-35b-a3b/latest"   # перевод — Qwen3.6 35B (D-229)
    # переопределение модели задачи; для класса 4 — запрещено
    r = _ok(client.put("/api/ai/settings", headers=H(GD), json={"routing": {"office_edit": "deepseek-v32/latest"}}))
    assert {x["key"]: x for x in r["tasks"]}["office_edit"]["model"] == "deepseek-v32/latest"
    assert client.put("/api/ai/settings", headers=H(GD), json={"routing": {"hr": "qwen3-14b"}}).status_code == 422
    assert client.put("/api/ai/settings", headers=H(GD), json={"prices": {"qwen3-14b": -1}}).status_code == 422
    _reset(client)


def test_ai_gateway_guard_record_and_budget(client):  # noqa: F811
    from app.db import SessionLocal
    from app.models import AiUsage, User
    from app.services import ai_gateway as gw
    _reset(client)
    with SessionLocal() as db:
        uid = db.query(User).filter(User.email == MGR).one().id
        db.query(AiUsage).delete()
        db.commit()
        fake = _Fake()
        m = gw.metered(fake, db, uid, "legal_review")
        assert m.complete("s", "u").text == "готов" and fake.calls == 1
        row = db.query(AiUsage).one()
        # учёт: модель без каталога и /latest, токены, цена Qwen3 235B 0,50 ₽/1000 → 2000 токенов = 1 ₽; текста нет
        assert (row.task, row.model, row.tokens_in, row.tokens_out, row.ok) == ("legal_review", "qwen3-235b-a22b-fp8", 1500, 500, True)
        assert row.cost_rub == pytest.approx(1.0)
        assert not any(hasattr(row, f) for f in ("prompt", "text", "answer"))
        # complete_json идёт через обёртку (и учитывается)
        with pytest.raises(Exception):
            m.complete_json("s", "u")       # «готов» — не JSON, но вызов прошёл через шлюз
        assert db.query(AiUsage).count() == 3   # D-243: не-JSON — один повтор, оба вызова учтены
        # ошибка провайдера учитывается как неудачная
        with pytest.raises(RuntimeError):
            gw.metered(_Fake(fail=True), db, uid, "assistant").complete("s", "u")
        assert db.query(AiUsage).filter(AiUsage.ok.is_(False)).count() == 1
        # класс 4 и неизвестная задача — не допускаются
        with pytest.raises(gw.AiBlocked):
            gw.guard(db, uid, "hr")
        with pytest.raises(gw.AiBlocked):
            gw.guard(db, uid, "nope")
    # аварийная остановка: вызов не уходит к модели
    _ok(client.put("/api/ai/settings", headers=H(GD), json={"stopped": True}))
    with SessionLocal() as db:
        fake = _Fake()
        with pytest.raises(gw.AiBlocked):
            gw.metered(fake, db, uid, "assistant").complete("s", "u")
        assert fake.calls == 0
    # бюджет месяца исчерпан (1 ₽ уже потрачен, бюджет 0,5 ₽) — тоже остановка
    _ok(client.put("/api/ai/settings", headers=H(GD), json={"stopped": False, "month_budget_rub": 0.5}))
    with SessionLocal() as db, pytest.raises(gw.AiBlocked, match="Бюджет"):
        gw.guard(db, uid, "assistant")
    # дневной лимит сотрудника
    _ok(client.put("/api/ai/settings", headers=H(GD), json={"month_budget_rub": 10000, "user_daily_limit": 3}))
    with SessionLocal() as db, pytest.raises(gw.AiBlocked, match="Лимит"):
        gw.guard(db, uid, "assistant")
    # сводка «Настройки → ИИ»
    u = _ok(client.get("/api/ai/usage", headers=H(GD)))
    assert u["month_spent_rub"] >= 1.0
    assert any(x["key"] == "legal_review" and x["calls"] == 3 for x in u["by_task"])
    assert any(x["name"] and x["calls"] >= 3 for x in u["by_user"])
    assert client.get("/api/ai/usage", headers=H(MGR)).status_code == 403
    # проверка подключения без ключа — понятный ответ, без вызова
    r = _ok(client.post("/api/ai/test", headers=H(GD)))
    assert r["ok"] is False
    _reset(client)
    with SessionLocal() as db:
        db.query(AiUsage).delete()
        db.commit()


def test_parallel_admission(client, monkeypatch):
    from app.db import SessionLocal
    from app.models import AiReservation
    from app.services import ai_gateway as gw
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    import uuid
    uid = uuid.uuid4().hex
    start = Barrier(2)
    monkeypatch.setattr(gw, "config", lambda db: {**gw.DEFAULTS, "user_daily_limit": 1})
    def run(_):
        with SessionLocal() as db:
            start.wait(timeout=10)
            try:
                return gw.reserve(db, uid, "assistant", "yandexgpt", 100, 100)[0]
            except gw.AiBlocked:
                return None
    with ThreadPoolExecutor(2) as pool:
        ids = list(pool.map(run, range(2)))
    with SessionLocal() as db:
        db.query(AiReservation).filter_by(user_id=uid).delete()
        db.commit()
    assert ids.count(None) == 1



def test_unknown_tariff_does_not_bypass_budget(client):
    from app.db import SessionLocal
    from app.services import ai_gateway as gw
    _reset(client)
    with SessionLocal() as db:
        fake = _Fake()
        fake.model = "not-a-priced-model"
        with pytest.raises(gw.AiBlocked, match="тариф"):
            gw.metered(fake, db, None, "assistant").complete("s", "u")
        assert fake.calls == 0
