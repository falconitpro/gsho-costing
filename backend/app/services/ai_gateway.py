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
from ..models import AiUsage

KEY = "ai_gateway"

# Классы задач и модели по умолчанию (Yandex AI Studio; имена моделей — как в каталоге AI Studio).
CLASSES = {1: "простые", 2: "обычные", 3: "сложные", 4: "особо чувствительные — только без внешних моделей"}
# класс 3 — DeepSeek V3.2: на ключе рабочего сервера Qwen3 235B и gpt-oss отвечают 403 (проверка 30.11), DeepSeek — 200
CLASS_MODELS = {1: "yandexgpt-lite/latest", 2: "yandexgpt/rc", 3: "deepseek-v32/latest"}
# Модель задачи по умолчанию, если она отличается от модели класса. Перевод — Qwen3.6 35B: в каталоге ключа рабочего сервера
# это единственная Qwen (проверка 30.11: qwen3.6-35b-a3b/latest — 200; Qwen3 235B и gpt-oss — 403).
TASK_MODELS = {"office_translate": "qwen3.6-35b-a3b/latest"}

# key: (название, класс, где используется, работает ли уже)
TASKS: dict[str, tuple[str, int, str, bool]] = {
    "assistant":        ("Помощник CRM: переформулировать ответ и общие вопросы", 2, "Помощник в шапке", True),
    "office_analyze":   ("Разбор входящего письма", 1, "Канцелярия", True),
    "office_edit":      ("Правка стиля документа", 2, "Канцелярия", True),
    "office_check":     ("Проверка исходящего перед согласованием", 2, "Канцелярия", True),
    "office_translate": ("Перевод писем на английский и китайский", 3, "Канцелярия", True),
    "legal_review":     ("Оценка рисков договора со всех ролей", 3, "Юридический блок", True),
    "legal_extract":    ("Распознавание договора и заполнение карточки", 1, "Юридический блок", False),
    "tender_screen":    ("Отбор новых тендеров по направлениям", 1, "Тендеры", False),
    "briefing":         ("Утренняя сводка руководителя", 2, "Пульт ЗГД", False),
    "hr":               ("Кадровые документы и данные сотрудников", 4, "Персонал", False),
    "check":            ("Проверка подключения", 1, "Настройки → ИИ", True),
}

# Цена, ₽ за 1000 токенов (вход и выход) — по тарифу Yandex AI Studio; уточняется в «Настройки → ИИ». Пусто — цена не задана.
DEFAULT_PRICES: dict[str, Optional[float]] = {
    "qwen3-235b-a22b-fp8": 0.50, "qwen3-32b": 0.40, "qwen3-14b": 0.20, "qwen3.6-35b-a3b": None,
    "yandexgpt": None, "yandexgpt-lite": None, "deepseek-v32": None, "gpt-oss-120b": None, "gpt-oss-20b": None,
}

DEFAULTS: dict[str, Any] = {
    "stopped": False,            # аварийная остановка: ни один вызов ИИ не уходит наружу
    "routing": {},               # {task: model} — переопределение модели задачи; пусто — по классу
    "prices": {},                # {model: ₽ за 1000 токенов} — переопределение цен
    "user_daily_limit": 150,     # обращений на сотрудника в сутки (все задачи)
    "month_budget_rub": 10000,   # бюджет месяца; при достижении — ИИ останавливается до 1-го числа
}


class AiBlocked(LLMNotConfigured):
    """Вызов ИИ не допущен шлюзом (остановка, класс 4, лимит, бюджет). Наследует LLMNotConfigured — существующие
    вызовы уже показывают такие ошибки как «ИИ недоступен» и продолжают работу без модели."""


def config(db: Session) -> dict:
    from . import settings_service
    cur = settings_service.get(db, KEY) or {}
    return {**DEFAULTS, **(cur if isinstance(cur, dict) else {})}


def model_key(model: str) -> str:
    """gpt://<каталог>/qwen3-235b-a22b-fp8/latest → qwen3-235b-a22b-fp8 (для цен и сводок)."""
    m = re.sub(r"^gpt://[^/]+/", "", model or "")
    return re.sub(r"/(latest|rc|deprecated)(@.*)?$", "", m)


def prices(cfg: dict) -> dict[str, Optional[float]]:
    out = dict(DEFAULT_PRICES)
    for k, v in (cfg.get("prices") or {}).items():
        out[model_key(k)] = None if v in (None, "") else float(v)
    return out


def model_for(cfg: dict, task: str, default: str = "") -> str:
    """Модель задачи: явная настройка → модель по умолчанию вызывающего модуля → модель класса."""
    t = TASKS.get(task)
    if not t or t[1] == 4:
        return ""
    return (cfg.get("routing") or {}).get(task) or default or TASK_MODELS.get(task) or CLASS_MODELS.get(t[1], "")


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
        raise AiBlocked("ИИ остановлен в «Настройки → ИИ» — работа продолжается без модели")
    budget = float(cfg.get("month_budget_rub") or 0)
    if budget > 0 and spent_month(db) >= budget:
        raise AiBlocked(f"Бюджет ИИ на месяц ({budget:,.0f} ₽) исчерпан — до 1-го числа ИИ отключён".replace(",", " "))
    limit = int(cfg.get("user_daily_limit") or 0)
    if user_id and limit > 0:
        since = datetime.now(timezone.utc) - timedelta(days=1)
        n = db.scalar(select(func.count(AiUsage.id)).where(AiUsage.user_id == user_id, AiUsage.at >= since)) or 0
        if n >= limit:
            raise AiBlocked(f"Лимит обращений к ИИ на сутки ({limit}) исчерпан")
    return cfg


def _tokens(usage: dict) -> tuple[int, int]:
    u = usage or {}
    tin = u.get("prompt_tokens") or u.get("inputTextTokens") or u.get("input_tokens") or 0
    tout = u.get("completion_tokens") or u.get("completionTokens") or u.get("output_tokens") or 0
    try:
        return int(tin), int(tout)
    except (TypeError, ValueError):
        return 0, 0


def record(db: Session, user_id: Optional[str], task: str, provider: str, model: str, usage: Optional[dict], ok: bool,
           ms: int = 0, error: str = "", cfg: Optional[dict] = None) -> AiUsage:
    """Строка учёта. Пишется в отдельной сессии — не теряется, если основная операция откатилась."""
    from ..db import SessionLocal
    tin, tout = _tokens(usage or {})
    price = prices(cfg or config(db)).get(model_key(model))
    row = AiUsage(user_id=user_id, task=task, provider=provider or "", model=model_key(model)[:160], tokens_in=tin, tokens_out=tout,
                  cost_rub=round((tin + tout) / 1000 * price, 4) if price is not None else None, ok=ok, error=(error or "")[:64], ms=int(ms))
    s = SessionLocal(bind=db.get_bind())
    try:
        s.add(row)
        s.commit()
    finally:
        s.close()
    return row


class Metered(LLMAdapter):
    """Обёртка адаптера модели: перед каждым вызовом — проверка шлюза, после — строка учёта.
    Остальное (name, model, base_url…) — как у исходного адаптера."""

    def __init__(self, inner: LLMAdapter, db: Session, user_id: Optional[str], task: str):
        self._inner, self._db, self._user, self._task = inner, db, user_id, task
        self.name, self.model = getattr(inner, "name", "none"), getattr(inner, "model", "")

    def __getattr__(self, item):
        return getattr(self._inner, item)

    def complete(self, system: str, user: str, temperature: float = 0.1, max_tokens: int = 4000):
        cfg = guard(self._db, self._user, self._task)
        started = time.monotonic()
        try:
            r = self._inner.complete(system, user, temperature=temperature, max_tokens=max_tokens)
        except Exception as e:
            record(self._db, self._user, self._task, self.name, self.model, getattr(self._inner, "_last_usage", None), False,
                   int((time.monotonic() - started) * 1000), type(e).__name__, cfg)
            raise
        self._last_usage = r.usage
        record(self._db, self._user, self._task, r.provider or self.name, r.model or self.model, r.usage, True, int((time.monotonic() - started) * 1000), cfg=cfg)
        return r


def metered(llm: Optional[LLMAdapter], db: Session, user_id: Optional[str], task: str) -> Optional[LLMAdapter]:
    if llm is None or getattr(llm, "name", "none") == "none":
        return llm
    return Metered(llm, db, user_id, task)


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
