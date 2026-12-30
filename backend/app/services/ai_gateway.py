"""D-228: единый шлюз ИИ — какая модель для какой задачи, лимиты, аварийная остановка и учёт расходов.

Принципы (документ «ИИ-помощник и живой интерфейс CRM», решения владельца 29–30.11):
- задачи разбиты на 4 класса: 1 — простые (дешёвая модель), 2 — обычные (основная), 3 — сложные (сильная),
  4 — особо чувствительные (кадры, зарплата, медицина, паспорта) — во внешнюю модель не уходят никогда;
- модели и цены задают ЗГД и администратор в «Настройки → ИИ»; ключи провайдеров — только в backend/.env (вводит владелец);
- аварийная остановка одной кнопкой; дневной лимит на сотрудника и бюджет на месяц;
- в учёт пишется кто, задача, провайдер, модель, токены, стоимость и итог — без текста вопросов и ответов.
Шлюз не меняет бизнес-логику: он стоит перед уже существующими вызовами (Канцелярия, юридический блок, помощник).
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..adapters.llm import LLMAdapter, LLMNotConfigured
from ..models import AiUsage, AiReservation

KEY = "ai_gateway"

# Провайдеры: ключи — только в backend/.env (вводит владелец). ru — обработка в РФ; иначе — зарубежный (личные данные — метками).
PROVIDERS: dict[str, dict] = {
    "yandex":  {"title": "Yandex AI Studio", "ru": True, "key": "LLM_YANDEX_API_KEY", "base": "https://llm.api.cloud.yandex.net/v1",
                "base_env": "", "project_env": "YANDEX_FOLDER_ID",
                "hint": "сервисному аккаунту ключа нужна роль ai.languageModels.user в каталоге, у ключа — область yc.ai.languageModels.execute"},
    "cloudru": {"title": "Cloud.ru Foundation Models", "ru": True, "key": "LLM_CLOUDRU_API_KEY", "base": "https://foundation-models.api.cloud.ru/v1",
                "base_env": "LLM_CLOUDRU_BASE_URL", "project_env": "", "hint": "проверьте ключ и доступ к модели в каталоге Cloud.ru"},
    "openai":  {"title": "Зарубежный OpenAI-совместимый API", "ru": False, "key": "LLM_OPENAI_API_KEY", "base": "https://api.openai.com/v1",
                "base_env": "LLM_OPENAI_BASE_URL", "project_env": "", "hint": "проверьте ключ и доступ к модели у провайдера"},
    # D-235: Kimi Open Platform (platform.kimi.ai, оплата по объёму). Ключ подписки Kimi (Kimi Code) сюда не подходит:
    # по условиям Kimi он только для программ разработчика. Модель по умолчанию — kimi-k3 (контекст до 1 млн токенов, изображения).
    "kimi":    {"title": "Kimi (Moonshot)", "ru": False, "key": "LLM_KIMI_API_KEY", "base": "https://api.moonshot.ai/v1",
                "base_env": "LLM_KIMI_BASE_URL", "project_env": "", "model_env": "LLM_KIMI_MODEL", "model": "kimi-k3",
                "hint": "ключ — с platform.kimi.ai (оплата по объёму); ключ подписки Kimi Code не подходит",
                # K3: рассуждения не отключаются — low для дешёвых коротких ответов; temperature у моделей Kimi задаёт сам провайдер
                "body": {"reasoning_effort_env": "LLM_KIMI_REASONING", "reasoning_effort": "low", "no_temperature": True}},
}


def provider_model(provider: str) -> str:
    """Модель провайдера по умолчанию (для задач, переключённых на него без явной модели). Yandex — пусто: модель задачи."""
    import os
    p = PROVIDERS.get(provider) or {}
    return (os.environ.get(p["model_env"]) if p.get("model_env") else "") or p.get("model", "")

# Классы задач и модели по умолчанию (Yandex AI Studio; имена — как в каталоге AI Studio).
CLASSES = {1: "простые", 2: "обычные", 3: "сложные", 4: "особо чувствительные — только без внешних моделей"}
# Проверка ключа рабочего сервера 30.11: YandexGPT Pro 5.1, YandexGPT Lite, DeepSeek V3.2, qwen3.6-35b-a3b/latest — 200;
# Qwen3 235B и gpt-oss — 403. DeepSeek V3.2 с 28.05.2026 переадресуется Яндексом на DeepSeek V4 Flash.
CLASS_MODELS = {1: "yandexgpt-lite/latest", 2: "yandexgpt/rc", 3: "deepseek-v32/latest"}
# Модель задачи по умолчанию, если она отличается от модели класса (Канцелярия — из OFFICE_AI_MODEL*, см. default_model).
# D-236: провайдер задачи по умолчанию, если он подключён (ключ на сервере); иначе — Yandex AI Studio
TASK_PROVIDERS = {"office_translate_zh": "kimi"}
# D-245: распознавание и оценка рисков договора — YandexGPT Pro: DeepSeek V3.2 (V4 Flash) рассуждает долго и на длинном договоре
# не укладывается во время ожидания или тратит весь лимит ответа на рассуждения. DeepSeek можно выбрать в «Настройки → ИИ».
TASK_MODELS = {"legal_extract": "yandexgpt/rc", "legal_review": "yandexgpt/rc", "office_translate": "qwen3.6-35b-a3b/latest", "office_translate_zh": "qwen3.6-35b-a3b/latest", "office_ocr": "qwen3.6-35b-a3b/latest", "legal_ocr": "qwen3.6-35b-a3b/latest", "deal_ocr": "qwen3.6-35b-a3b/latest"}

# key: (название, класс, где используется, работает ли уже)
TASKS: dict[str, tuple[str, int, str, bool]] = {
    "assistant":        ("Помощник CRM: переформулировать ответ и общие вопросы", 2, "Помощник в шапке", True),
    "office_analyze":   ("Разбор входящего письма", 2, "Канцелярия", True),
    "office_ocr":       ("Распознавание сканов и фото писем", 2, "Канцелярия", True),
    "office_edit":      ("Правка стиля документа", 2, "Канцелярия", True),
    "office_check":     ("Проверка исходящего перед согласованием", 2, "Канцелярия", True),
    "office_draft":     ("Черновик текста ответа на входящее", 2, "Канцелярия", True),   # D-335
    "office_translate": ("Перевод писем на английский", 3, "Канцелярия", True),
    "office_translate_zh": ("Перевод писем на китайский", 3, "Канцелярия", True),   # D-236: по умолчанию Kimi, если подключена
    "legal_review":     ("Оценка рисков договора со всех ролей", 3, "Юридический блок", True),
    "legal_extract":    ("Распознавание договора и заполнение карточки", 3, "Юридический блок", True),
    "legal_ocr":        ("Распознавание сканов договоров", 2, "Юридический блок", True),
    "deal_spec":        ("Распознавание ТЗ клиента: заявка и требования к машине", 2, "Сделки", True),   # D-239
    "deal_factory_check": ("Черновик сверки ответа завода с требованиями клиента", 2, "Сделки", True),
    "deal_spec_layout": ("Группировка технической спецификации по узлам", 2, "Сделки", True),
    "deal_ocr":         ("Распознавание сканов: файлы клиента, документы и переписка поставки", 2, "Сделки", True),
    "delivery_doc":     ("Распознавание входящих документов поставки: инвойс, CMR, ДТ, ЭПСМ", 2, "Поставка", True),   # логистика, этап 6
    "delivery_mail":    ("Даты вех рейса из писем и сообщений перевозчика", 2, "Поставка", True),   # логистика, этап 6б
    "parts_request":    ("Распознавание заявки клиента на запчасти", 2, "Запчасти", True),   # D-240
    "tender_review":    ("Торговые площадки: разбор закупки и документации", 2, "Сделки", True),
    "fleet_summary":    ("Сводка по машине парка: гарантия, история, что требует внимания", 2, "Парк", True),   # D-260
    "fin_fx_hint":      ("Предложение бюджетного курса по открытым курсам ЦБ", 2, "План и бюджет", True),   # D-295: только курсы ЦБ, без данных компании
    "warranty_draft":   ("Сводка гарантийного случая и черновик претензии заводу", 2, "Парк", True),   # D-260
    "tender_screen":    ("Отбор новых тендеров по направлениям", 1, "Тендеры", False),
    "briefing":         ("Утренняя сводка руководителя", 2, "Пульт ЗГД", False),
    "hr":               ("Кадровые документы и данные сотрудников", 4, "Персонал", False),
    "check":            ("Проверка подключения", 1, "Настройки → ИИ", True),
}

# Цена, ₽ за 1000 токенов: число — вход и выход одинаково, {"in": x, "out": y} — раздельно. Тариф Yandex AI Studio
# (ноябрь 2026; для договора с ООО «Яндекс.Облако» — в рублях с НДС, пересчёт долларовой сетки по курсу тарифа ≈ 122 ₽/$).
# Пусто — цена не задана: обращения учитываются, стоимость — нет. Уточняется в «Настройки → ИИ».
DEFAULT_PRICES: dict[str, Any] = {
    "yandexgpt": 0.80, "yandexgpt-lite": 0.20, "aliceai-llm": {"in": 0.50, "out": 1.20},
    "qwen3.6-35b-a3b": {"in": 0.20, "out": 0.30}, "qwen3-235b-a22b-fp8": 0.50,
    # DeepSeek: с 28.05.2026 deepseek-v32 переадресуется на DeepSeek V4 Flash — тариф V4 Flash (aistudio.yandex.ru, 01.12.2026)
    "deepseek-v32": {"in": 0.30, "out": 0.50}, "deepseek-v4-flash": {"in": 0.30, "out": 0.50},
    # Kimi K3 (platform.kimi.ai, сентябрь 2026): $3 вход / $15 выход за 1 млн токенов; пересчёт ≈80 ₽/$ — уточнить по счёту
    "kimi-k3": {"in": 0.24, "out": 1.20},
    # D-237: Vision OCR (печатный текст) — $0,00108 за страницу ≈ 0,11 ₽ с НДС; учёт: 1 «токен» = 1 страница, цена — за 1000 страниц
    "vision-ocr": {"in": 110.0, "out": 0.0},
}

CONTRACT_REVIEW_DEFAULTS = {"max_file_mb": 100, "max_pages": 0, "max_chars": 0, "max_ocr_pages": 0}

DEFAULTS: dict[str, Any] = {
    "contract_review_limits": CONTRACT_REVIEW_DEFAULTS,  # 0 — без ограничения проверки; загрузка до 100 МБ
    "stopped": False,            # аварийная остановка: ни один вызов ИИ не уходит наружу
    "routing": {},               # {task: {"provider": "yandex", "model": "…"}} — переопределение; пусто — по умолчанию
    "prices": {},                # {model: ₽ за 1000 токенов | {"in", "out"}}
    "user_daily_limit": 150,     # обращений на сотрудника в сутки (все задачи)
    "month_budget_rub": 10000,   # бюджет месяца; при достижении — ИИ останавливается до 1-го числа
    "mask": "foreign",           # foreign — личные данные метками только для зарубежных провайдеров; always — всегда
    "assistant_on": False,       # ИИ в помощнике CRM (переформулирование ответа и общий режим)
    "ocr_engine": "auto",        # D-237: сканы — auto (Vision OCR, если подключён, иначе модель задачи) | vision | llm
}
OCR_TASKS = ("office_ocr", "legal_ocr", "deal_ocr")


def ocr_engine(cfg: dict) -> str:
    """Чем распознаются сканы: vision — Yandex Vision OCR (постранично, при неудаче страницы — модель задачи); llm — модель задачи."""
    from ..adapters import vision_ocr
    e = cfg.get("ocr_engine", "auto")
    return "vision" if e in ("auto", "vision") and vision_ocr.configured() else "llm"


class AiBlocked(LLMNotConfigured):
    """Вызов ИИ не допущен шлюзом (остановка, класс 4, лимит, бюджет, провайдер не подключён). Наследует LLMNotConfigured —
    существующие вызовы показывают такие ошибки как «ИИ недоступен» и продолжают работу без модели."""

    def __init__(self, message: str = "", *, reason: str = "configuration"):
        super().__init__(message)
        self.reason = reason


def config(db: Session) -> dict:
    from . import settings_service
    cur = settings_service.get(db, KEY) or {}
    return {**DEFAULTS, **(cur if isinstance(cur, dict) else {})}


def model_key(model: str) -> str:
    """gpt://<каталог>/qwen3.6-35b-a3b/latest → qwen3.6-35b-a3b (для цен и сводок)."""
    m = re.sub(r"^gpt://[^/]+/", "", model or "")
    return re.sub(r"/(latest|rc|deprecated)(@.*)?$", "", m)


def _price(v: Any) -> Optional[dict]:
    if v in (None, ""):
        return None
    if isinstance(v, dict):
        try:
            return {"in": float(v.get("in")), "out": float(v.get("out", v.get("in")))}
        except (TypeError, ValueError):
            return None
    try:
        return {"in": float(v), "out": float(v)}
    except (TypeError, ValueError):
        return None


def prices(cfg: dict) -> dict[str, Optional[dict]]:
    out = {k: _price(v) for k, v in DEFAULT_PRICES.items()}
    for k, v in (cfg.get("prices") or {}).items():
        pv = _price(v)
        if pv is not None or model_key(k) not in DEFAULT_PRICES:   # пустое поле не стирает тарифную цену
            out[model_key(k)] = pv
    return out


def configured(provider: str) -> bool:
    import os
    p = PROVIDERS.get(provider)
    return bool(p and os.environ.get(p["key"]) and (not p["project_env"] or os.environ.get(p["project_env"])))


def default_model(task: str) -> str:
    """Модель задачи без явной настройки: Канцелярия — из backend/.env (OFFICE_AI_MODEL*), иначе — задачи или класса."""
    import os
    if task in ("office_analyze", "office_edit", "office_check", "office_draft"):
        return os.environ.get("OFFICE_AI_MODEL") or "yandexgpt/rc"
    if task in ("office_translate", "office_translate_zh"):
        return os.environ.get("OFFICE_AI_MODEL_TRANSLATE") or TASK_MODELS[task]
    t = TASKS.get(task)
    return TASK_MODELS.get(task) or (CLASS_MODELS.get(t[1], "") if t else "")


def route(cfg: dict, task: str) -> dict:
    """Фактический маршрут задачи: {"provider", "model", "custom"}. Класс 4 — пусто (во внешние модели не уходит)."""
    t = TASKS.get(task)
    if not t or t[1] == 4:
        return {"provider": "", "model": "", "custom": False}
    r = (cfg.get("routing") or {}).get(task)
    if isinstance(r, str) and r.strip():          # формат D-228: только имя модели Yandex
        return {"provider": "yandex", "model": r.strip(), "custom": True}
    if isinstance(r, dict) and (r.get("model") or r.get("provider")):
        prov = r.get("provider") if r.get("provider") in PROVIDERS else "yandex"
        return {"provider": prov, "model": (r.get("model") or "").strip() or provider_model(prov) or default_model(task), "custom": True}
    dp = TASK_PROVIDERS.get(task)
    if dp and configured(dp):                     # D-236: китайский — Kimi, когда её ключ задан на сервере
        return {"provider": dp, "model": provider_model(dp) or default_model(task), "custom": False}
    return {"provider": "yandex", "model": default_model(task), "custom": False}


def model_for(cfg: dict, task: str, default: str = "") -> str:
    """Совместимость с D-228: имя модели задачи."""
    r = route(cfg, task)
    return r["model"] if r["custom"] or not default else default


def _month_start() -> datetime:
    n = datetime.now(timezone.utc)
    return n.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def spent_month(db: Session) -> float:
    return float(db.scalar(select(func.coalesce(func.sum(AiUsage.cost_rub), 0)).where(AiUsage.at >= _month_start())) or 0)


def guard(db: Session, user_id: Optional[str], task: str, cfg: Optional[dict] = None) -> dict:
    """Можно ли сейчас вызвать внешнюю модель для задачи. Иначе — AiBlocked с понятной причиной."""
    cfg = cfg or config(db)
    t = TASKS.get(task)
    if t is None:
        raise AiBlocked(f"Неизвестная задача ИИ: {task}")
    if t[1] == 4:
        raise AiBlocked("Кадровые и личные данные во внешние модели не отправляются")
    if cfg.get("stopped"):
        raise AiBlocked("ИИ остановлен в «Настройки → ИИ» — работа продолжается без модели", reason="stopped")
    budget = float(cfg.get("month_budget_rub") or 0)
    if budget > 0 and spent_month(db) >= budget:
        raise AiBlocked(f"Бюджет ИИ на месяц ({budget:,.0f} ₽) исчерпан — до 1-го числа ИИ отключён".replace(",", " "), reason="budget")
    limit = int(cfg.get("user_daily_limit") or 0)
    if user_id and limit > 0:
        since = datetime.now(timezone.utc) - timedelta(days=1)
        n = db.scalar(select(func.count(AiUsage.id)).where(AiUsage.user_id == user_id, AiUsage.at >= since)) or 0
        if n >= limit:
            raise AiBlocked(f"Лимит обращений к ИИ на сутки ({limit}) исчерпан", reason="daily_limit")
    return cfg


def _tokens(usage: dict) -> tuple[int, int]:
    u = usage or {}
    tin = u.get("prompt_tokens") or u.get("inputTextTokens") or u.get("input_tokens") or 0
    tout = u.get("completion_tokens") or u.get("completionTokens") or u.get("output_tokens") or 0
    try:
        return int(tin), int(tout)
    except (TypeError, ValueError):
        return 0, 0


def reserve(db: Session, user_id: Optional[str], task: str, model: str, inputs: int, outputs: int):
    """Атомарный допуск. Блокировка освобождается до обращения к провайдеру."""
    from sqlalchemy import delete
    with Session(bind=db.get_bind(), expire_on_commit=False) as journal:
        journal.execute(select(func.pg_advisory_xact_lock(141, 1)))
        journal.execute(delete(AiReservation).where(AiReservation.expires <= func.now()))
        cfg = guard(journal, user_id, task)
        limit = int(cfg.get("user_daily_limit") or 0)
        if user_id and limit > 0:
            cutoff = datetime.now(timezone.utc) - timedelta(days=1)
            used = journal.scalar(select(func.count()).select_from(AiUsage).where(AiUsage.user_id == user_id, AiUsage.at >= cutoff))
            busy = journal.scalar(select(func.count()).select_from(AiReservation).where(AiReservation.user_id == user_id))
            if used + busy >= limit:
                raise AiBlocked("Лимит обращений к ИИ занят активными запросами", reason="daily_limit")
        tariff = prices(cfg).get(model_key(model))
        cost = round((inputs * tariff["in"] + outputs * tariff["out"]) / 1000, 4) if tariff else 0
        budget = float(cfg.get("month_budget_rub") or 0)
        pending = float(journal.scalar(select(func.sum(AiReservation.amount))) or 0)
        if budget > 0 and tariff is None:
            raise AiBlocked("Для модели не задан тариф — укажите стоимость в Настройки → ИИ перед вызовом", reason="tariff")
        if budget > 0 and spent_month(journal) + pending + cost > budget:
            raise AiBlocked("Бюджет ИИ с учётом текущих запросов недостаточен", reason="budget")
        row = AiReservation(user_id=user_id, amount=cost, expires=datetime.now(timezone.utc) + timedelta(hours=1))
        journal.add(row)
        journal.commit()
        return row.id, cfg


def record(db: Session, user_id: Optional[str], task: str, provider: str, model: str, usage: Optional[dict], ok: bool,
           ms: int = 0, error: str = "", cfg: Optional[dict] = None, reservation: Optional[str] = None) -> AiUsage:
    """Строка учёта. Пишется в отдельной сессии — не теряется, если основная операция откатилась."""
    from ..db import SessionLocal
    tin, tout = _tokens(usage or {})
    pr = prices(cfg or config(db)).get(model_key(model))
    row = AiUsage(user_id=user_id, task=task, provider=provider or "", model=model_key(model)[:160], tokens_in=tin, tokens_out=tout,
                  cost_rub=round((tin * pr["in"] + tout * pr["out"]) / 1000, 4) if pr else None, ok=ok, error=(error or "")[:64], ms=int(ms))
    s = SessionLocal(bind=db.get_bind())
    try:
        if reservation:
            from sqlalchemy import delete
            s.execute(select(func.pg_advisory_xact_lock(141, 1)))
            s.execute(delete(AiReservation).where(AiReservation.id == reservation))
        s.add(row)
        s.commit()
    finally:
        s.close()
    return row


# --- Личные данные → метки (D-230). Обратная подстановка — в ответе модели. ---
_PII = [
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("PHONE", re.compile(r"(?<![\d])(?:\+7|8)[\s(-]*\d{3}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?![\d])|\+\d{10,14}(?![\d])")),
    ("SNILS", re.compile(r"(?<![\d])\d{3}-\d{3}-\d{3}[\s-]\d{2}(?![\d])")),
    ("PASSPORT", re.compile(r"(?i)(?<=паспорт)[^\d\n]{0,25}\d{2}\s?\d{2}\s?№?\s?\d{6}")),
    ("INN", re.compile(r"(?<![\d])\d{12}(?![\d])")),     # ИНН физлица (12 цифр); ИНН организаций (10) не трогаем
    ("FIO", re.compile(r"\b[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?\s+[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+(?:вич|вна|чна|ична|ич|кызы|оглы)\b")),
    ("FIO", re.compile(r"\b[А-ЯЁ][а-яё]{2,}(?:-[А-ЯЁ][а-яё]+)?\s+[А-ЯЁ]\.\s?[А-ЯЁ]\.")),
    ("FIO", re.compile(r"\b[А-ЯЁ]\.\s?[А-ЯЁ]\.\s?[А-ЯЁ][а-яё]{2,}(?:-[А-ЯЁ][а-яё]+)?")),
]


def mask(text: str, table: Optional[dict[str, str]] = None) -> tuple[str, dict[str, str]]:
    """Заменяет ФИО, телефоны, почту, паспорт, СНИЛС, ИНН физлица метками ⟦ФИО_1⟧…; одинаковое значение — одна метка."""
    table = table if table is not None else {}
    rev = {v: k for k, v in table.items()}
    for kind, rx in _PII:
        def sub(m, kind=kind):
            val = m.group(0)
            if val in rev:
                return rev[val]
            n = sum(1 for k in table if k.startswith(f"⟦{kind}_")) + 1
            tag = f"⟦{kind}_{n}⟧"
            table[tag], rev[val] = val, tag
            return tag
        text = rx.sub(sub, text or "")
    return text, table


def unmask(text: str, table: dict[str, str]) -> str:
    for tag, val in sorted(table.items(), key=lambda x: -len(x[0])):
        text = text.replace(tag, val)
        text = text.replace(tag.strip("⟦⟧"), val) if tag.strip("⟦⟧") in text else text   # модель иногда теряет скобки
    return text


def must_mask(cfg: dict, provider: str) -> bool:
    return cfg.get("mask") == "always" or not PROVIDERS.get(provider, {}).get("ru", False)


class Metered(LLMAdapter):
    """Обёртка адаптера модели: проверка шлюза → маскирование (по настройке) → вызов → обратная подстановка → строка учёта."""

    def __init__(self, inner: LLMAdapter, db: Session, user_id: Optional[str], task: str, masked: Optional[bool] = None):
        self._inner, self._db, self._user, self._task, self._masked = inner, db, user_id, task, masked
        self.name, self.model = getattr(inner, "name", "none"), getattr(inner, "model", "")
        self.masked_count = 0

    def __getattr__(self, item):
        return getattr(self._inner, item)

    def _call(self, fn, *a, **kw):
        # Оценка текста по байтам UTF-8 плюс запас на служебные поля и страницы.
        inputs = 64 + sum(len(x.encode()) if isinstance(x, str) else 4096 * len(x) for x in a)
        token, cfg = reserve(self._db, self._user, self._task, self.model, inputs, kw.get("max_tokens", 4000))
        started = time.monotonic()
        try:
            r = fn(*a, **kw)
        except Exception as e:
            record(self._db, self._user, self._task, self.name, self.model, getattr(self._inner, "_last_usage", None), False,
                   int((time.monotonic() - started) * 1000), type(e).__name__, cfg, reservation=token)
            raise
        self._last_usage = r.usage
        record(self._db, self._user, self._task, r.provider or self.name, r.model or self.model, r.usage, True, int((time.monotonic() - started) * 1000), cfg=cfg, reservation=token)
        return r

    def complete(self, system: str, user: str, temperature: float = 0.1, max_tokens: int = 4000):
        do_mask = self._masked if self._masked is not None else must_mask(config(self._db), _prov_key(self.name))
        table: dict[str, str] = {}
        if do_mask:
            system, table = mask(system, table)
            user, table = mask(user, table)
            self.masked_count = len(table)
        r = self._call(self._inner.complete, system, user, temperature=temperature, max_tokens=max_tokens)
        if table:
            r.text = unmask(r.text, table)
        return r

    def vision(self, prompt: str, images: list, max_tokens: int = 6000):
        if self._task in OCR_TASKS and ocr_engine(config(self._db)) == "vision":
            return self._vision_ocr(prompt, images, max_tokens)
        return self._llm_vision(prompt, images, max_tokens)

    def _vision_ocr(self, prompt: str, images: list, max_tokens: int):
        """D-237: страницы — Yandex Vision OCR; страница, которую сервис не прочитал (ошибка или почти пусто), — модель задачи."""
        from ..adapters import vision_ocr
        from ..adapters.llm import LLMResult
        guard(self._db, self._user, self._task)
        texts: list[str] = []
        fallback = 0
        for mime, data in images:
            token, cfg = reserve(self._db, self._user, self._task, "vision-ocr", 1, 0)
            started, text = time.monotonic(), ""
            try:
                text = vision_ocr.recognize(data, mime)
                record(self._db, self._user, self._task, "yandex", "vision-ocr", {"prompt_tokens": 1, "completion_tokens": 0}, True,
                       int((time.monotonic() - started) * 1000), cfg=cfg, reservation=token)
            except vision_ocr.VisionOcrError as e:
                record(self._db, self._user, self._task, "yandex", "vision-ocr", None, False, int((time.monotonic() - started) * 1000), type(e).__name__, cfg, reservation=token)
            if len(text.strip()) < 20:
                try:
                    text = self._llm_vision(prompt, [(mime, data)], max_tokens).text or ""
                    fallback += 1
                except AiBlocked:
                    pass
            texts.append(text.strip())
        res = LLMResult("\n\n".join(t for t in texts if t), "yandex", "vision-ocr" + (f"+{self.model}" if fallback else ""), {})
        self._last_usage = {}
        return res

    def _llm_vision(self, prompt: str, images: list, max_tokens: int = 6000):
        if not PROVIDERS.get(_prov_key(self.name), {}).get("ru", False):
            raise AiBlocked("Сканы с личными данными распознаются только российскими моделями")
        if not hasattr(self._inner, "vision"):
            raise AiBlocked("Модель задачи не умеет читать изображения")
        return self._call(self._inner.vision, prompt, images, max_tokens=max_tokens)


def _prov_key(name: str) -> str:
    return {"yandexgpt": "yandex", "yandex": "yandex"}.get(name, name)


def metered(llm: Optional[LLMAdapter], db: Session, user_id: Optional[str], task: str) -> Optional[LLMAdapter]:
    if llm is None or getattr(llm, "name", "none") == "none":
        return llm
    return Metered(llm, db, user_id, task)


def build(provider: str, model: str) -> LLMAdapter:
    """Адаптер модели провайдера по ключам из backend/.env."""
    import os
    from ..adapters.llm import OpenAIChat
    p = PROVIDERS.get(provider)
    if p is None:
        raise AiBlocked(f"Неизвестный провайдер: {provider}")
    if not configured(provider):
        raise AiBlocked(f"{p['title']}: не подключён — ключ задаёт владелец в backend/.env")
    base = (os.environ.get(p["base_env"]) if p["base_env"] else "") or p["base"]
    body = dict(p.get("body") or {})
    extra: dict = {}
    if body.get("reasoning_effort"):
        extra["reasoning_effort"] = os.environ.get(body.get("reasoning_effort_env", ""), "") or body["reasoning_effort"]
    return OpenAIChat(provider, p["title"], os.environ.get(p["key"], ""), base, model or provider_model(provider),
                      project=os.environ.get(p["project_env"], "") if p["project_env"] else "", hint_403=p["hint"],
                      extra=extra, temperature=not body.get("no_temperature"))


def llm_for(db: Session, user_id: Optional[str], task: str) -> Metered:
    """Единственная точка выбора модели (D-230): провайдер и модель задачи из «Настройки → ИИ», проверка шлюза, учёт."""
    cfg = guard(db, user_id, task)
    r = route(cfg, task)
    return Metered(build(r["provider"], r["model"]), db, user_id, task)


def assistant_on(db: Session) -> bool:
    cfg = config(db)
    return bool(cfg.get("assistant_on")) and not cfg.get("stopped") and configured(route(cfg, "assistant")["provider"])


def summary(db: Session, days: int = 30) -> dict:
    """Сводка для «Настройки → ИИ»: месяц, по задачам, по моделям, по сотрудникам, по дням."""
    from ..models import User
    since = datetime.now(timezone.utc) - timedelta(days=days)
    rows = db.execute(select(AiUsage.task, AiUsage.model, AiUsage.user_id, func.date(AiUsage.at), func.count(AiUsage.id),
                             func.sum(AiUsage.tokens_in + AiUsage.tokens_out), func.sum(AiUsage.cost_rub),
                             func.sum(case((AiUsage.ok.is_(False), 1), else_=0)))
                      .where(AiUsage.at >= since).group_by(AiUsage.task, AiUsage.model, AiUsage.user_id, func.date(AiUsage.at))).all()
    names = {u.id: u.display_name for u in db.scalars(select(User)).all()}

    def agg(keyf):
        out: dict[str, dict] = {}
        for task, model, uid, day, n, tok, cost, err in rows:
            k = keyf(task, model, uid, day)
            a = out.setdefault(k, {"key": k, "calls": 0, "tokens": 0, "cost_rub": 0.0, "errors": 0, "unpriced": 0})
            a["calls"] += n
            a["tokens"] += int(tok or 0)
            a["cost_rub"] = round(a["cost_rub"] + float(cost or 0), 2)
            a["errors"] += int(err or 0)
            if cost is None and tok:
                a["unpriced"] += n
        return sorted(out.values(), key=lambda x: -x["calls"])

    by_user = agg(lambda t, m, u, d: u or "")
    for x in by_user:
        x["name"] = names.get(x["key"], "система")
    return {"days": days, "month_spent_rub": round(spent_month(db), 2),
            "by_task": [{**x, "title": TASKS.get(x["key"], (x["key"],))[0]} for x in agg(lambda t, m, u, d: t)],
            "by_model": agg(lambda t, m, u, d: m), "by_user": by_user,
            "by_day": sorted(agg(lambda t, m, u, d: str(d)), key=lambda x: x["key"])}
