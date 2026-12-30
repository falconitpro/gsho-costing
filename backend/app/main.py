"""Точка входа FastAPI. Запуск: uvicorn app.main:app --reload"""
from __future__ import annotations

import os

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api import work_tasks, entity_docs, fin_plan, changes, service_desk, client_contacts, client_sites, acceptance, admin, assistant, briefing, competitors, finance, finance_reports, finance_turnover, logistics_workspace, negotiation, auth, catalog, model_docs, notifications, operations, security, summary, support, legal_profiles, legal_templates, legal_packages, legal_poa, legal_contracts, legal_claims, workplace, deal_trash, deals, documents, execution, images_options, logistics, parts_catalog, parts_fleet, parts_po, parts_requests, parts_rfq, parts_inventory, parts_setup, parts_reports, parts_stock, parts_warranty, pricing, references, service, tasks_files_planfact, team, tech_params, public_quote, deal_feed, office, management, hr, hr_personal, hr_admissions, hr_orders, hr_cases, hr_stage3, hr_stage4, hr_stage5, contacts_review, search, ui_mode, ai_gateway, deal_spec, hr_import, data_quality, china, fleet, counterparties, wecom, client_requests, deviations, legal_remarks, plan_baseline, mail_inbound, delivery
from .core.config import get_settings
from .db import engine, init_db
from sqlalchemy import text

log = logging.getLogger("gsho")
settings = get_settings()


def _bg_error(job: str, exc: BaseException) -> None:
    """D-117: сбой фонового задания — в «Ошибки системы» (администратор и ЗГД получают уведомление)."""
    from .services.app_errors import record_background
    record_background(job, exc)


async def _jobs_loop() -> None:
    """D-143: фоновые задания выполняет отдельный процесс (app/worker.py). Пока он не отмечается (старый сервер,
    worker не запущен) — цикл выполняет процесс API; блокировка в базе не даёт выполнить цикл дважды."""
    from . import jobs
    while True:
        try:
            if not await asyncio.to_thread(jobs.worker_alive):
                await asyncio.to_thread(jobs.run_cycle, "api")
        except Exception as e:   # pragma: no cover
            log.warning("jobs loop failed: %s", e)
            _bg_error("jobs loop", e)
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.is_dev:
        init_db()
    # класс данных и опасные сочетания настроек (04 §10): при нарушении backend не стартует
    from .core import environment
    from .db import SessionLocal
    with SessionLocal() as db:
        environment.check(db, settings)
    # recovery-копия для drill: никаких фоновых заданий (напоминания, уведомления, импорт курсов)
    # в тестах фоновый цикл не запускается: его шаги проверяются напрямую, а запуск при каждом TestClient(app)
    # гонялся с тестами (напоминания о доверенностях успевали уйти до проверки)
    import sys
    task = asyncio.create_task(_jobs_loop()) if settings.env != "recovery" and "pytest" not in sys.modules else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="Модуль расчёта себестоимости и маржинальности поставок ГШО", version="0.1.0", lifespan=lifespan,
              docs_url="/api/docs" if settings.is_dev else None, openapi_url="/api/openapi.json" if settings.is_dev else None)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


# Проверка загрузок (04 §8): добавлена раньше лимита размера — значит, работает внутри него (413 до чтения тела)
from .core.upload_gate import UploadGateMiddleware  # noqa: E402
app.add_middleware(UploadGateMiddleware)


@app.middleware("http")
async def security_headers_and_upload_limit(request: Request, call_next):
    """Лимит размера загрузок по Content-Length (фото и видео приёмки — крупнее, остальное — документы)
    и заголовки безопасности на каждый ответ API."""
    from .core.files import LIMIT_DOCUMENT, LIMIT_MEDIA, MB
    if request.method in ("POST", "PUT", "PATCH"):
        try:
            length = int(request.headers.get("content-length") or 0)
        except ValueError:
            length = 0
        path = request.url.path
        limit = LIMIT_MEDIA if ("/acceptance/" in path and "/files" in path) or "/photos" in path or "/photo" in path else LIMIT_DOCUMENT
        if length > limit:
            return JSONResponse(status_code=413, content={"detail": f"Файл больше допустимого размера ({limit // MB} МБ)"})
    from .services.security_events import request_id
    rid = request_id(request)       # один ID на запрос: в журнале безопасности и в ответе (для «Сообщить в поддержку»)
    response = await call_next(request)
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and response.status_code < 400 and request.url.path.startswith("/api/"):
        from .api.workplace import drop_cache
        drop_cache()   # D-248: данные изменились — рабочее место пересобирается при следующем заходе
    response.headers.setdefault("X-Request-ID", rid)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/") and not request.url.path.startswith("/api/docs") and not request.url.path.startswith("/api/openapi"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


# Журнал скачиваний и выгрузок (04 §7): снаружи всех обработчиков, ловит любой ответ с файлом; без записи в журнал файл не выдаётся
from .core.download_audit import DownloadAuditMiddleware  # noqa: E402
app.add_middleware(DownloadAuditMiddleware)

from .api import technical  # noqa: E402

for r in (technical.router, technical.sites, technical.control, work_tasks.router, changes.router, service_desk.router, client_contacts.router, client_sites.router, auth.router, deals.router, logistics.router, service.router, pricing.router, references.router, admin.router, tasks_files_planfact.router,
          execution.router, tech_params.router, catalog.router, images_options.router, team.router, documents.router, deal_trash.router, parts_setup.router, parts_catalog.router, parts_requests.router, parts_rfq.router, parts_po.router, parts_stock.router, parts_inventory.router, parts_fleet.router, parts_warranty.router, parts_reports.router, model_docs.router, acceptance.router, notifications.router, summary.router, legal_profiles.router, legal_templates.router, legal_packages.router, legal_poa.router, legal_contracts.router, legal_claims.router, workplace.router, fin_plan.router, entity_docs.router, finance_turnover.router, finance_reports.router, finance.router, finance.deal_router, operations.router, security.router, support.router, briefing.router, assistant.router, competitors.router, logistics_workspace.router, logistics_workspace.refs, negotiation.router, public_quote.router, deal_feed.router, office.router, management.router, hr.router, hr_cases.router, hr_stage3.router, hr_stage4.router, hr_stage5.router, hr_personal.router, hr_admissions.router, hr_orders.router, contacts_review.router, search.router, ui_mode.router, ai_gateway.router, deal_spec.router, hr_import.router, data_quality.router, china.router, fleet.router, counterparties.router, wecom.router, client_requests.router, deviations.router, legal_remarks.router, plan_baseline.router, mail_inbound.router, delivery.router):
    app.include_router(r)

from .api import factory_forms
app.include_router(factory_forms.router)

from .api import machine_type_requests  # noqa: E402  D-352: тип машины только из каталога
app.include_router(machine_type_requests.router)

from .api import deal_participants  # noqa: E402  D-342: участники сделки
app.include_router(deal_participants.router)
from .api import court_cases
app.include_router(court_cases.router)
from .api import court_workspace
app.include_router(court_workspace.router)
from .api import court_feed
app.include_router(court_feed.router)
from .api import inquiries
app.include_router(inquiries.router)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("unhandled: %s", exc)
    # D-117: ошибка попадает в «Ошибки системы» и приходит администратору / ЗГД; номер запроса — в ответе (для поддержки)
    from .services import app_errors
    from .services.security_events import request_id
    rid = request_id(request)
    await asyncio.to_thread(app_errors.record_exception, exc, method=request.method, path=request.url.path,
                            user_id=getattr(request.state, "audit_user_id", None), request_id=rid)
    return JSONResponse(status_code=500, content={"detail": f"Внутренняя ошибка сервера. Номер ошибки: {rid[:8]} — администратор уже получил уведомление."},
                        headers={"X-Request-ID": rid})


# D-309: короткий коммит, записанный deploy-remote.sh перед сборкой; локально и в CI — "dev"
_VERSION = (lambda p: open(p).read().strip() if os.path.isfile(p) else "dev")(os.path.join(os.path.dirname(os.path.dirname(__file__)), "VERSION"))


@app.get("/api/health")
def health(response: Response):
    # Проверка готовности, а не только наличия процесса: без базы CRM не работает.
    # Не возвращаем информацию об исключении (маршрут не требует входа).
    response.headers["Cache-Control"] = "no-store"
    out = {"status": "ok", "version": _VERSION, "env": settings.env, "auth": settings.auth_provider, "storage": settings.storage_provider, "file_scan": settings.file_scan, "database": "ok"}
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1")).scalar_one()
    except Exception:
        response.status_code = 503
        out.update(status="unavailable", database="unavailable", jobs={"runner": "unknown"})
        return out
    try:   # D-143: фоновые задания — кто выполняет и не застряли ли (без подробностей: адрес открыт без входа)
        from . import jobs
        st = jobs.status()
        out["jobs"] = {"runner": "worker" if st["worker_alive"] else "api", "stale": st["stale"], "failing": len(st["failing"])}
    except Exception:   # noqa: BLE001 — таблицы ещё нет (до миграции 044)
        out["jobs"] = {"runner": "unknown"}
    return out
