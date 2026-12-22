"""D-228: «Настройки → ИИ» — модели по задачам, лимиты, аварийная остановка, учёт расходов, проверка подключения.
Ключи провайдеров здесь не показываются и не меняются — только в backend/.env (вводит владелец)."""
from __future__ import annotations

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
    from ..services import office_ai
    ys = office_ai.state()
    out = [{"key": k, "title": p["title"], "configured": gw.configured(k), "ru": p["ru"],
            "note": {"yandex": "YandexGPT, DeepSeek, Qwen3.6; данные обрабатываются в РФ",
                     "cloudru": "GigaChat и открытые модели; данные в РФ; ключ — LLM_CLOUDRU_API_KEY",
                     "openai": "зарубежный провайдер по официальному договору; личные данные уходят только метками; ключ — LLM_OPENAI_API_KEY, адрес — LLM_OPENAI_BASE_URL",
                     "kimi": "Kimi K3 (Китай): китайский язык, документы до 1 млн токенов; личные данные — метками; ключ с platform.kimi.ai — deploy/production/ai-setup-kimi.sh"}[k],
            "model": gw.provider_model(k)} for k, p in gw.PROVIDERS.items()]
    from ..adapters import vision_ocr
    out.append({"key": "vision", "title": "Yandex Vision OCR", "configured": vision_ocr.configured(), "ru": True,
                "note": "распознавание сканов и фото: ≈0,11 ₽ за страницу, данные в РФ; ключ с областью yc.ai.vision.execute — deploy/production/ai-setup-vision.sh"})
    out.append({"key": "office", "title": "Канцелярия", "configured": ys["configured"], "enabled": ys["enabled"], "ru": True, "note": "включается OFFICE_AI=on"})
    return out


def _dto(db: Session) -> dict:
    cfg = gw.config(db)
    pr = gw.prices(cfg)
    tasks = []
    for k, (title, cls, where, live) in gw.TASKS.items():
        r = gw.route(cfg, k)
        tasks.append({"key": k, "title": title, "class": cls, "class_title": gw.CLASSES[cls], "where": where, "live": live,
                      "provider": r["provider"], "model": r["model"], "default_model": gw.default_model(k) if cls != 4 else "", "custom": r["custom"],
                      "price": pr.get(gw.model_key(r["model"])) if r["model"] else None,
                      "masked": bool(r["provider"]) and gw.must_mask(cfg, r["provider"]), "provider_ready": gw.configured(r["provider"]) if r["provider"] else False})
    return {"stopped": bool(cfg["stopped"]), "user_daily_limit": int(cfg["user_daily_limit"]), "month_budget_rub": float(cfg["month_budget_rub"]),
            "month_spent_rub": round(gw.spent_month(db), 2), "tasks": tasks, "classes": gw.CLASSES, "class_models": gw.CLASS_MODELS,
            "mask": cfg.get("mask", "foreign"), "assistant_on": bool(cfg.get("assistant_on")), "assistant_ready": gw.assistant_on(db),
            "ocr_engine": cfg.get("ocr_engine", "auto"), "ocr_active": gw.ocr_engine(cfg),
            "contract_review_limits": {**gw.CONTRACT_REVIEW_DEFAULTS, **(cfg.get("contract_review_limits") or {})},
            "prices": [{"model": k, "in": (v or {}).get("in"), "out": (v or {}).get("out")} for k, v in sorted(pr.items())],
            "providers": _providers(), "provider_titles": {k: p["title"] for k, p in gw.PROVIDERS.items()},
            "provider_models": {k: gw.provider_model(k) for k in gw.PROVIDERS}}


@router.get("/settings")
def get_settings_(db: Session = Depends(get_db), _: CurrentUser = Depends(MANAGE)):
    return _dto(db)


class RouteIn(BaseModel):
    provider: str = "yandex"
    model: str = ""


class PriceIn(BaseModel):
    in_: Optional[float] = Field(None, alias="in", ge=0)
    out: Optional[float] = Field(None, ge=0)


class ContractReviewLimitsIn(BaseModel):
    # Отдельные лимиты анализа; транспортный предел загрузки 100 МБ сохраняется.
    max_file_mb: int = Field(100, ge=0, le=100)
    max_pages: int = Field(0, ge=0, le=10000)
    max_chars: int = Field(0, ge=0, le=20_000_000)
    max_ocr_pages: int = Field(0, ge=0, le=10000)


class SettingsIn(BaseModel):
    contract_review_limits: Optional[ContractReviewLimitsIn] = None
    stopped: Optional[bool] = None
    user_daily_limit: Optional[int] = Field(None, ge=0, le=10000)
    month_budget_rub: Optional[float] = Field(None, ge=0, le=10_000_000)
    routing: Optional[dict[str, RouteIn | str]] = None      # {task: {provider, model}}; пустая модель — по умолчанию
    prices: Optional[dict[str, Optional[PriceIn | float]]] = None
    mask: Optional[str] = None
    assistant_on: Optional[bool] = None
    ocr_engine: Optional[str] = None
    comment: str = ""


@router.put("/settings")
def put_settings(body: SettingsIn, db: Session = Depends(get_db), user: CurrentUser = Depends(MANAGE)):
    cur = {**gw.config(db)}
    for k in ("stopped", "user_daily_limit", "month_budget_rub", "assistant_on"):
        if getattr(body, k) is not None:
            cur[k] = getattr(body, k)
    if body.contract_review_limits is not None:
        cur["contract_review_limits"] = body.contract_review_limits.model_dump()
    if body.ocr_engine is not None:
        if body.ocr_engine not in ("auto", "vision", "llm"):
            raise HTTPException(422, "Распознавание сканов: auto, vision или llm")
        cur["ocr_engine"] = body.ocr_engine
    if body.mask is not None:
        if body.mask not in ("foreign", "always"):
            raise HTTPException(422, "Маскирование: foreign или always")
        cur["mask"] = body.mask
    if body.routing is not None:
        bad = [k for k in body.routing if k not in gw.TASKS or gw.TASKS[k][1] == 4]
        if bad:
            raise HTTPException(422, f"Нельзя задать модель для задач: {', '.join(bad)}")
        rt = {}
        for k, v in body.routing.items():
            r = RouteIn(model=v) if isinstance(v, str) else v
            if r.provider not in gw.PROVIDERS:
                raise HTTPException(422, f"Неизвестный провайдер: {r.provider}")
            if r.model.strip() or r.provider != "yandex":
                rt[k] = {"provider": r.provider, "model": r.model.strip()}
        cur["routing"] = rt
    if body.prices is not None:
        pr = {}
        for k, v in body.prices.items():
            if not k.strip():
                continue
            if v is None or isinstance(v, (int, float)):
                if isinstance(v, (int, float)) and v < 0:
                    raise HTTPException(422, "Цена не может быть отрицательной")
                pr[gw.model_key(k)] = v
            else:
                pr[gw.model_key(k)] = None if v.in_ is None and v.out is None else {"in": v.in_ if v.in_ is not None else v.out, "out": v.out if v.out is not None else v.in_}
        cur["prices"] = pr
    note = body.comment or ("ИИ остановлен" if body.stopped else "ИИ запущен" if body.stopped is False else "настройки ИИ")
    settings_service.set_value(db, gw.KEY, {k: cur[k] for k in gw.DEFAULTS}, user.id, note)
    db.commit()
    return _dto(db)


@router.get("/usage")
def usage(days: int = 30, db: Session = Depends(get_db), _: CurrentUser = Depends(MANAGE)):
    return gw.summary(db, max(1, min(days, 366)))


def _test_vision() -> dict:
    """D-237: проверка Vision OCR на сгенерированной картинке (без личных данных); учёт расходов не ведётся — 1 страница ≈0,11 ₽."""
    import io
    from PIL import Image, ImageDraw
    from ..adapters import vision_ocr
    img = Image.new("RGB", (900, 220), "white")
    ImageDraw.Draw(img).text((40, 80), "BERGHAUS CRM 2026 OCR TEST 4815", fill="black", font_size=48)
    b = io.BytesIO()
    img.save(b, "JPEG", quality=90)
    started = time.monotonic()
    try:
        text = vision_ocr.recognize(b.getvalue(), "image/jpeg", langs=["en"])
    except vision_ocr.VisionOcrError as ex:
        return {"ok": False, "message": str(ex)[:400]}
    ok = "4815" in text.replace(" ", "")
    return {"ok": ok, "provider": "vision", "model": "vision-ocr", "answer": text[:60], "ms": int((time.monotonic() - started) * 1000),
            **({} if ok else {"message": f"Vision OCR ответил, но текст не распознан: «{text[:60]}»"})}


@router.post("/test")
def test(task: str = "check", provider: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(MANAGE)):
    """Короткий запрос моделью задачи (по умолчанию — «Проверка подключения») или моделью провайдера по умолчанию (D-235: ?provider=kimi):
    ключ, каталог, права, доступ к модели. Учитывается в расходах."""
    if task not in gw.TASKS or gw.TASKS[task][1] == 4:
        raise HTTPException(422, "Неизвестная задача")
    if provider == "vision":
        return _test_vision()
    if provider and provider not in gw.PROVIDERS:
        raise HTTPException(422, "Неизвестный провайдер")
    started = time.monotonic()
    try:
        if provider:
            gw.guard(db, user.id, task)
            llm = gw.Metered(gw.build(provider, gw.provider_model(provider) or gw.default_model(task)), db, user.id, task)
        else:
            llm = gw.llm_for(db, user.id, task)
        r = llm.complete("Ты проверка связи.", "Ответь одним словом: готов", max_tokens=10)
    except gw.AiBlocked as ex:
        return {"ok": False, "message": str(ex)}
    except Exception as ex:   # noqa: BLE001
        return {"ok": False, "message": f"Провайдер не ответил: {str(ex)[:400]}"}
    return {"ok": True, "provider": llm.name, "model": gw.model_key(r.model), "answer": r.text[:60], "ms": int((time.monotonic() - started) * 1000)}
