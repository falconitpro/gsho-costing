"""D-228: «Настройки → ИИ» — модели по задачам, лимиты, аварийная остановка, учёт расходов, проверка подключения.
Ключи провайдеров здесь не показываются и не меняются — только в backend/.env (вводит владелец)."""
from __future__ import annotations

import os
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, require_roles
from ..core.roles import Role
from ..db import get_db
from ..services import ai_gateway as gw
from ..services import settings_service

router = APIRouter(prefix="/api/ai", tags=["ai"])
MANAGE = require_roles(Role.GD, Role.ADMIN)


def _providers() -> list[dict]:
    from ..adapters.llm import configured_providers
    from ..core.config import get_settings
    from ..services import office_ai
    e, conf, s = os.environ, configured_providers(), get_settings()
    ys = office_ai.state()
    return [
        {"key": "yandex", "title": "Yandex AI Studio", "configured": bool(e.get("LLM_YANDEX_API_KEY") or e.get("YANDEX_TRANSLATE_API_KEY")) and bool(e.get("YANDEX_FOLDER_ID")),
         "note": "основной провайдер: YandexGPT, Qwen3 235B, DeepSeek, gpt-oss; данные в РФ"},
        {"key": "cloudru", "title": "Cloud.ru (GigaChat и др.)", "configured": False, "note": "второй провайдер для сравнения и запаса — подключается после теста первого"},
        {"key": "office", "title": "Канцелярия", "configured": ys["configured"], "enabled": ys["enabled"], "note": "включается OFFICE_AI=on"},
        {"key": "assistant", "title": "Помощник CRM", "configured": s.assistant_provider != "none" and conf.get(s.assistant_provider, False),
         "enabled": s.assistant_context_policy == "allow_minimized", "note": f"провайдер: {s.assistant_provider}"},
    ]


def _dto(db: Session) -> dict:
    cfg = gw.config(db)
    pr = gw.prices(cfg)
    tasks = []
    for k, (title, cls, where, live) in gw.TASKS.items():
        m = gw.model_for(cfg, k)
        tasks.append({"key": k, "title": title, "class": cls, "class_title": gw.CLASSES[cls], "where": where, "live": live,
                      "model": m, "custom": bool((cfg.get("routing") or {}).get(k)), "price": pr.get(gw.model_key(m)) if m else None})
    return {"stopped": bool(cfg["stopped"]), "user_daily_limit": int(cfg["user_daily_limit"]), "month_budget_rub": float(cfg["month_budget_rub"]),
            "month_spent_rub": round(gw.spent_month(db), 2), "tasks": tasks, "classes": gw.CLASSES, "class_models": gw.CLASS_MODELS,
            "prices": [{"model": k, "price": v} for k, v in sorted(pr.items())], "providers": _providers()}


@router.get("/settings")
def get_settings_(db: Session = Depends(get_db), _: CurrentUser = Depends(MANAGE)):
    return _dto(db)


class SettingsIn(BaseModel):
    stopped: Optional[bool] = None
    user_daily_limit: Optional[int] = Field(None, ge=0, le=10000)
    month_budget_rub: Optional[float] = Field(None, ge=0, le=10_000_000)
    routing: Optional[dict[str, str]] = None      # {task: model}; пустая строка — по классу
    prices: Optional[dict[str, Optional[float]]] = None
    comment: str = ""


@router.put("/settings")
def put_settings(body: SettingsIn, db: Session = Depends(get_db), user: CurrentUser = Depends(MANAGE)):
    cur = {**gw.config(db)}
    if body.stopped is not None:
        cur["stopped"] = body.stopped
    if body.user_daily_limit is not None:
        cur["user_daily_limit"] = body.user_daily_limit
    if body.month_budget_rub is not None:
        cur["month_budget_rub"] = body.month_budget_rub
    if body.routing is not None:
        bad = [k for k in body.routing if k not in gw.TASKS or gw.TASKS[k][1] == 4]
        if bad:
            raise HTTPException(422, f"Нельзя задать модель для задач: {', '.join(bad)}")
        cur["routing"] = {k: v.strip() for k, v in body.routing.items() if (v or "").strip()}
    if body.prices is not None:
        if any(v is not None and v < 0 for v in body.prices.values()):
            raise HTTPException(422, "Цена не может быть отрицательной")
        cur["prices"] = {gw.model_key(k): v for k, v in body.prices.items() if k.strip()}
    settings_service.set_value(db, gw.KEY, {k: cur[k] for k in gw.DEFAULTS}, user.id,
                               body.comment or ("ИИ остановлен" if body.stopped else "ИИ запущен" if body.stopped is False else "настройки ИИ"))
    db.commit()
    return _dto(db)


@router.get("/usage")
def usage(days: int = 30, db: Session = Depends(get_db), _: CurrentUser = Depends(MANAGE)):
    return gw.summary(db, max(1, min(days, 366)))


@router.post("/test")
def test(db: Session = Depends(get_db), user: CurrentUser = Depends(MANAGE)):
    """Короткий запрос к Yandex AI Studio моделью простых задач — проверка ключа, каталога и прав. Учитывается в расходах."""
    from ..adapters.llm import LLMProviderError
    from ..services import office_ai
    e = os.environ
    key, folder = e.get("LLM_YANDEX_API_KEY") or "", e.get("YANDEX_FOLDER_ID") or ""
    if not (key and folder):
        return {"ok": False, "message": "Ключ Yandex AI Studio не задан: владелец вводит его на сервере (deploy/production/ai-setup.sh)"}
    try:
        cfg = gw.guard(db, user.id, "check")
    except gw.AiBlocked as ex:
        return {"ok": False, "message": str(ex)}
    model = gw.model_for(cfg, "check")
    llm = office_ai._YandexOpenAI(key, folder, model)
    started = time.monotonic()
    try:
        r = llm.complete("Ты проверка связи.", "Ответь одним словом: готов", max_tokens=10)
    except (LLMProviderError, Exception) as ex:   # noqa: BLE001
        gw.record(db, user.id, "check", "yandex", model, getattr(llm, "_last_usage", None), False, int((time.monotonic() - started) * 1000), type(ex).__name__, cfg)
        return {"ok": False, "message": f"Провайдер не ответил: {str(ex)[:400]}"}
    gw.record(db, user.id, "check", "yandex", r.model, r.usage, True, int((time.monotonic() - started) * 1000), cfg=cfg)
    return {"ok": True, "model": gw.model_key(r.model), "answer": r.text[:60], "ms": int((time.monotonic() - started) * 1000)}
