"""Адаптер ИИ-моделей для юридического анализа договоров (юридический блок, этап 4).

Провайдеры (ключи — только в backend/.env, в интерфейсе не показываются):
  yandexgpt — Yandex Foundation Models: LLM_YANDEX_API_KEY (или YANDEX_TRANSLATE_API_KEY), YANDEX_FOLDER_ID; модель по умолчанию yandexgpt/latest
  openai    — любой OpenAI-совместимый API: LLM_OPENAI_API_KEY, LLM_OPENAI_BASE_URL (по умолчанию https://api.openai.com/v1), LLM_OPENAI_MODEL
  kimi      — Moonshot Kimi (OpenAI-совместимый): LLM_KIMI_API_KEY, LLM_KIMI_BASE_URL (по умолчанию https://api.moonshot.ai/v1), LLM_KIMI_MODEL (kimi-k3)
Провайдер и модель по умолчанию — YandexGPT; ЗГД переключает в «Юридический блок → Правила». Анализ работает и без ИИ — правила внутри системы.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Optional

PROVIDERS = {"none": "без ИИ (только правила)", "yandexgpt": "YandexGPT", "openai": "OpenAI-совместимый API", "kimi": "Kimi (Moonshot)"}
DEFAULT_MODELS = {"yandexgpt": "yandexgpt/latest", "openai": "gpt-4o-mini", "kimi": "kimi-k3"}   # D-235: серия kimi-k2 снята Moonshot


class LLMNotConfigured(RuntimeError):
    pass


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    usage: dict[str, Any]
    finish: str = ""          # D-243: причина окончания ответа (length — обрезан по лимиту)


class LLMBadAnswer(ValueError):
    """D-243: модель ответила, но ответ не разобрать (пустой, не JSON)."""


def parse_json(text: str) -> Any:
    """JSON из ответа модели: без ```-обёрток и рассуждений; ValueError — если JSON нет."""
    txt = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", txt, re.S)
    if m:
        txt = m.group(1).strip()
    starts = [i for i in (txt.find("{"), txt.find("[")) if i >= 0]
    if not starts:
        raise ValueError("в ответе нет JSON")
    start = min(starts)
    end = max(txt.rfind("}"), txt.rfind("]"))
    if end <= start:
        raise ValueError("JSON в ответе не закрыт")
    try:
        return json.loads(txt[start:end + 1])
    except json.JSONDecodeError as e:
        raise ValueError(f"JSON не разобран: {e.msg}") from None


class LLMAdapter:
    name = "none"
    model = ""

    def complete(self, system: str, user: str, temperature: float = 0.1, max_tokens: int = 4000) -> LLMResult:
        raise LLMNotConfigured("ИИ-провайдер не настроен")

    def complete_json(self, system: str, user: str, **kw) -> Any:
        """Ответ модели как JSON (модели иногда оборачивают в ```json … ``` — вырезаем).
        D-243: пустой ответ или не-JSON (рассуждающая модель израсходовала лимит на рассуждения, ответ обрезан) — один повтор
        с бо́льшим лимитом и требованием сразу выдать JSON; не вышло — понятная ошибка вместо «Expecting value…»."""
        sys_ = system + "\nОтвечай строго одним JSON без пояснений."
        r = self.complete(sys_, user, **kw)
        try:
            return parse_json(r.text)
        except ValueError:
            pass
        kw2 = dict(kw)
        kw2["max_tokens"] = min(max(int(kw.get("max_tokens") or 4000) * 2, 8000), 12000)   # D-245: не больше 12000 — иначе не успевает за время ожидания
        r2 = self.complete(sys_ + "\nНе рассуждай и не пиши ничего, кроме JSON: первый символ ответа — «{».", user, **kw2)
        try:
            return parse_json(r2.text)
        except ValueError:
            cut = "length" in (r.finish, r2.finish)
            raise LLMBadAnswer("Модель вернула " + ("пустой ответ" if not r2.text.strip() else "ответ не в формате JSON")
                               + (" — ответ обрезан по лимиту длины (документ большой)" if cut else "")
                               + ". Повторите; если повторяется — выберите для этой задачи другую модель в «Настройки → ИИ»") from None


class LLMProviderError(RuntimeError):
    """Провайдер ответил ошибкой; метаданные безопасны для диагностики без текста ответа."""

    def __init__(self, message: str = "", *, status_code: int | None = None, transient: bool = False, billing: bool = False):
        super().__init__(message)
        self.status_code, self.transient, self.billing = status_code, transient, billing


def _raise_for(r, name: str, hint_403: str = "") -> None:
    if r.status_code < 400:
        return
    msg = ""
    try:
        j = r.json()
        err = j.get("error")
        msg = (err.get("message") if isinstance(err, dict) else err) or j.get("message") or ""
    except Exception:  # noqa: BLE001
        msg = (r.text or "")[:300]
    hint = {401: "ключ не принят — проверьте значение ключа", 403: hint_403 or "у ключа нет доступа к модели", 404: "модель не найдена — проверьте имя модели",
            429: "превышена квота или частота запросов"}.get(r.status_code, "")
    billing = r.status_code == 402 or (r.status_code == 429 and bool(re.search(r"balance|insufficient|余额|quota_exceeded|billing", str(msg), re.I)))
    if billing:   # D-236: Kimi при пустом счёте отвечает 429
        hint = "на счёте провайдера закончились деньги — пополните баланс в его кабинете"
    raise LLMProviderError(f"{name}: HTTP {r.status_code}" + (f" — {msg}" if msg else "") + (f". Что проверить: {hint}" if hint else ""),
                           status_code=r.status_code, transient=not billing and (r.status_code in (408, 429) or 500 <= r.status_code < 600), billing=billing)


def _timeout(default: float) -> float:
    """D-245: время ожидания ответа модели — LLM_TIMEOUT_SECONDS в backend/.env (по умолчанию 180 с)."""
    try:
        return float(os.environ.get("LLM_TIMEOUT_SECONDS") or default)
    except ValueError:
        return default


def _post(url: str, **kw):
    """POST к модели; истекло время ожидания или нет связи — понятная ошибка провайдера вместо «внутренней ошибки сервера»."""
    import httpx
    try:
        return httpx.post(url, **kw)
    except httpx.TimeoutException:
        raise LLMProviderError(f"модель не ответила за {int(kw.get('timeout') or 0)} с. Что проверить: длинный документ или модель с рассуждениями "
                               "(DeepSeek) — выберите для этой задачи более быструю модель (YandexGPT Pro) в «Настройки → ИИ» и повторите", transient=True) from None
    except httpx.TransportError as e:
        raise LLMProviderError(f"нет связи с сервисом модели ({type(e).__name__}) — повторите через минуту", transient=True) from None


class YandexGPT(LLMAdapter):
    name = "yandexgpt"
    URL = "https://llm.api.cloud.yandex.net/foundationModels/v1/completion"

    def __init__(self, api_key: str, folder_id: str, model: str = "", timeout: float = 0.0, key_source: str = "LLM_YANDEX_API_KEY"):
        if not api_key or not folder_id:
            raise LLMNotConfigured("YandexGPT: задайте LLM_YANDEX_API_KEY (или YANDEX_TRANSLATE_API_KEY) и YANDEX_FOLDER_ID в backend/.env")
        self.api_key, self.folder_id, self.model, self.timeout = api_key, folder_id, model or DEFAULT_MODELS["yandexgpt"], timeout or _timeout(180.0)
        self.key_source = key_source

    def hint_403(self) -> str:
        """403 у YandexGPT — почти всегда права ключа, а не код: сервисному аккаунту ключа нужна роль ai.languageModels.user
        в каталоге YANDEX_FOLDER_ID, а у ключа с ограниченной областью — область yc.ai.languageModels.execute."""
        base = (f"сервисному аккаунту ключа нужна роль ai.languageModels.user в каталоге {self.folder_id}; "
                "если ключ создан с областью действия — добавьте область yc.ai.languageModels.execute")
        if self.key_source == "YANDEX_TRANSLATE_API_KEY":
            base = ("используется ключ переводчика (YANDEX_TRANSLATE_API_KEY) — у него, как правило, нет доступа к YandexGPT. "
                    "Создайте отдельный ключ и задайте LLM_YANDEX_API_KEY; " + base)
        return base

    def complete(self, system: str, user: str, temperature: float = 0.1, max_tokens: int = 4000) -> LLMResult:
        import httpx
        uri = self.model if self.model.startswith("gpt://") else f"gpt://{self.folder_id}/{self.model}"
        body = {"modelUri": uri, "completionOptions": {"stream": False, "temperature": temperature, "maxTokens": str(max_tokens)},
                "messages": [{"role": "system", "text": system}, {"role": "user", "text": user}]}
        r = _post(self.URL, json=body, timeout=self.timeout, headers={"Authorization": f"Api-Key {self.api_key}", "x-folder-id": self.folder_id})
        _raise_for(r, "YandexGPT", self.hint_403())
        res = r.json().get("result") or {}
        alt = (res.get("alternatives") or [{}])[0]
        return LLMResult(text=(alt.get("message") or {}).get("text", ""), provider=self.name, model=self.model, usage=res.get("usage") or {})


class OpenAICompatible(LLMAdapter):
    name = "openai"

    def __init__(self, api_key: str, base_url: str, model: str, name: str = "openai", timeout: float = 0.0):
        if not api_key:
            raise LLMNotConfigured(f"{PROVIDERS.get(name, name)}: задайте ключ API в backend/.env")
        self.api_key, self.base_url, self.model, self.name, self.timeout = api_key, (base_url or "https://api.openai.com/v1").rstrip("/"), model, name, timeout or _timeout(180.0)

    def complete(self, system: str, user: str, temperature: float = 0.1, max_tokens: int = 4000) -> LLMResult:
        import httpx
        body = {"model": self.model, "temperature": temperature, "max_tokens": max_tokens, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        r = _post(f"{self.base_url}/chat/completions", json=body, timeout=self.timeout, headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"})
        _raise_for(r, PROVIDERS.get(self.name, self.name))
        data = r.json()
        text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content", "")
        return LLMResult(text=text or "", provider=self.name, model=self.model, usage=data.get("usage") or {})


class OpenAIChat(LLMAdapter):
    """D-230: OpenAI-совместимый чат для шлюза ИИ — текст и изображения (распознавание сканов).
    Yandex AI Studio: ключ — Bearer, каталог — заголовок OpenAI-Project, модель — gpt://<каталог>/<модель>."""

    def __init__(self, name: str, title: str, api_key: str, base_url: str, model: str, project: str = "", timeout: float = 0.0, hint_403: str = "",
                 extra: Optional[dict] = None, temperature: bool = True):
        if not api_key:
            raise LLMNotConfigured(f"{title}: ключ не задан в backend/.env (вводит владелец)")
        self.name, self.title, self.api_key, self.base_url, self.project, self.timeout, self.hint = name, title, api_key, base_url.rstrip("/"), project, timeout or _timeout(180.0), hint_403
        self.model = f"gpt://{project}/{model}" if (project and not model.startswith("gpt://")) else model
        self._last_usage: dict = {}
        self.extra, self.send_temperature = dict(extra or {}), temperature   # D-235: параметры провайдера (Kimi: reasoning_effort, без temperature)

    def chat(self, messages: list[dict], temperature: float = 0.1, max_tokens: int = 4000) -> LLMResult:
        import httpx
        h = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        if self.project:
            h["OpenAI-Project"] = self.project
        r = _post(f"{self.base_url}/chat/completions", timeout=self.timeout, headers=h,
                       json={"model": self.model, **({"temperature": temperature} if self.send_temperature else {}), "max_tokens": max_tokens,
                             "messages": messages, **self.extra})
        _raise_for(r, self.title, self.hint)
        data = r.json()
        ch = (data.get("choices") or [{}])[0]
        text = (ch.get("message") or {}).get("content", "") or ""
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)       # рассуждения Qwen / DeepSeek — не показываем
        text = re.sub(r"^\s*<think>.*\Z", "", text, flags=re.S).strip()   # D-243: рассуждения не закончились (обрезаны) — ответа нет
        self._last_usage = data.get("usage") or {}
        return LLMResult(text=text, provider=self.name, model=self.model, usage=self._last_usage, finish=str(ch.get("finish_reason") or ""))

    def complete(self, system: str, user: str, temperature: float = 0.1, max_tokens: int = 4000) -> LLMResult:
        return self.chat([{"role": "system", "content": system}, {"role": "user", "content": user}], temperature, max_tokens)

    def vision(self, prompt: str, images: list[tuple[str, bytes]], max_tokens: int = 6000) -> LLMResult:
        """images: [(mime, bytes)] — страницы скана или фото; модель должна понимать изображения (Qwen3.6 35B)."""
        import base64
        parts: list[dict] = [{"type": "text", "text": prompt}]
        parts += [{"type": "image_url", "image_url": {"url": f"data:{m};base64,{base64.b64encode(b).decode()}"}} for m, b in images]
        return self.chat([{"role": "user", "content": parts}], 0.0, max_tokens)


def make_llm(provider: str, model: str = "", env: Optional[dict[str, str]] = None) -> LLMAdapter:
    e = env if env is not None else os.environ
    if provider == "yandexgpt":
        src = "LLM_YANDEX_API_KEY" if e.get("LLM_YANDEX_API_KEY") else "YANDEX_TRANSLATE_API_KEY"
        return YandexGPT(e.get("LLM_YANDEX_API_KEY") or e.get("YANDEX_TRANSLATE_API_KEY", ""), e.get("YANDEX_FOLDER_ID", ""), model, key_source=src)
    if provider == "openai":
        return OpenAICompatible(e.get("LLM_OPENAI_API_KEY", ""), e.get("LLM_OPENAI_BASE_URL", ""), model or e.get("LLM_OPENAI_MODEL") or DEFAULT_MODELS["openai"], "openai")
    if provider == "kimi":
        return OpenAICompatible(e.get("LLM_KIMI_API_KEY", ""), e.get("LLM_KIMI_BASE_URL", "https://api.moonshot.ai/v1"), model or e.get("LLM_KIMI_MODEL") or DEFAULT_MODELS["kimi"], "kimi")
    return LLMAdapter()


def configured_providers(env: Optional[dict[str, str]] = None) -> dict[str, bool]:
    """Какие провайдеры настроены ключами в .env (сами ключи не раскрываются)."""
    e = env if env is not None else os.environ
    return {"none": True, "yandexgpt": bool((e.get("LLM_YANDEX_API_KEY") or e.get("YANDEX_TRANSLATE_API_KEY")) and e.get("YANDEX_FOLDER_ID")),
            "openai": bool(e.get("LLM_OPENAI_API_KEY")), "kimi": bool(e.get("LLM_KIMI_API_KEY"))}


def yandex_key_source(env: Optional[dict[str, str]] = None) -> str:
    e = env if env is not None else os.environ
    return "LLM_YANDEX_API_KEY" if e.get("LLM_YANDEX_API_KEY") else ("YANDEX_TRANSLATE_API_KEY" if e.get("YANDEX_TRANSLATE_API_KEY") else "")
