"""D-279: состояние сервера для администратора и ЗГД («Настройки → Ошибки системы»).

Без персональных данных и текстов запросов: соединения с базой (пул приложения и база в целом), самый долгий активный запрос,
свободное место на диске, ошибки за сутки, фоновые задания, резервные копии, перезапуски сторожем (watchdog на сервере).
Пороги «внимание»: пул занят ≥ 80 %, активный запрос дольше 60 с, свободно < 10 % диска или < 2 ГБ, новые ошибки за сутки.
"""
from __future__ import annotations

import os
import shutil
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session


def _disk(path: str) -> dict | None:
    try:
        u = shutil.disk_usage(path)
    except OSError:
        return None
    free_pct = round(u.free / u.total * 100, 1) if u.total else 0
    return {"path": path, "total_gb": round(u.total / 2**30, 1), "free_gb": round(u.free / 2**30, 1), "free_pct": free_pct,
            "warn": free_pct < 10 or u.free < 2 * 2**30}


def report(db: Session) -> dict:
    from ..core.config import get_settings
    from ..db import engine
    from ..models import AppError, NotificationLog
    out: dict = {"checked_at": datetime.now(timezone.utc).isoformat(), "warnings": []}
    p = engine.pool
    try:
        size, out_now, over = p.size(), p.checkedout(), p.overflow()
        cap = size + max(getattr(p, "_max_overflow", 0), 0)
        out["pool"] = {"size": size, "in_use": out_now, "overflow": max(over, 0), "capacity": cap}
        if cap and out_now / cap >= 0.8:
            out["warnings"].append(f"занято {out_now} из {cap} соединений приложения с базой")
    except Exception:   # noqa: BLE001 — не QueuePool (тесты на SQLite)
        out["pool"] = None
        out["warnings"].append("статус пула соединений не получен")
    try:
        rows = db.execute(text("select state, count(*), coalesce(extract(epoch from max(now() - query_start)), 0) from pg_stat_activity "
                               "where datname = current_database() and pid <> pg_backend_pid() group by state")).all()
        st = {(r[0] or "?"): {"count": int(r[1]), "longest_s": round(float(r[2]), 1)} for r in rows}
        out["db"] = {"by_state": st, "max_connections": int(db.execute(text("show max_connections")).scalar() or 0)}
        act = st.get("active", {}).get("longest_s", 0)
        if act > 60:
            out["warnings"].append(f"запрос к базе выполняется {int(act)} с")
        if st.get("idle in transaction", {}).get("longest_s", 0) > 300:
            out["warnings"].append("соединение «в транзакции» простаивает больше 5 минут")
    except Exception:   # noqa: BLE001
        out["db"] = None
        out["warnings"].append("статистика базы не получена")
    s = get_settings()
    disks = [d for d in (_disk("/"), _disk(s.storage_local_root) if os.path.isdir(s.storage_local_root) else None) if d]
    seen, out["disks"] = set(), []
    for d in disks:
        key = (d["total_gb"], d["free_gb"])
        if key in seen:
            continue
        seen.add(key)
        out["disks"].append(d)
        if d["warn"]:
            out["warnings"].append(f"на диске ({d['path']}) свободно {d['free_gb']} ГБ ({d['free_pct']} %)")
    if not out["disks"]:
        out["warnings"].append("статус дисков не получен")
    day = datetime.now(timezone.utc) - timedelta(days=1)
    out["errors_24h"] = db.scalar(select(func.count()).select_from(AppError).where(AppError.last_seen >= day, AppError.resolved_at.is_(None))) or 0
    if out["errors_24h"]:
        out["warnings"].append(f"новых ошибок за сутки: {out['errors_24h']}")
    # перезапуски сторожем: одно событие — уведомления нескольким получателям с одним текстом (в тексте время события)
    out["restarts_7d"] = db.scalar(select(func.count(func.distinct(NotificationLog.text))).where(
        NotificationLog.channel == "app", NotificationLog.text.like("Сторож сервера:%перезапущены%"),
        NotificationLog.at >= datetime.now(timezone.utc) - timedelta(days=7))) or 0
    try:
        from .. import jobs
        js = jobs.status()
        out["jobs"] = {"stale": js["stale"], "failing": js["failing"], "worker_alive": js["worker_alive"]}
        if js["stale"]:
            out["warnings"].append("фоновые задания не выполнялись больше 2 часов")
        if js["failing"]:
            out["warnings"].append(f"фоновых заданий с ошибками: {len(js['failing'])}")
        if s.env == "prod" and not js["worker_alive"]:
            out["warnings"].append("отдельный процесс фоновых заданий не отвечает")
    except Exception:   # noqa: BLE001
        out["jobs"] = None
        out["warnings"].append("статус фоновых заданий не получен")
    try:
        from .backup_status import compute, read_host
        bs = compute(db, read_host())
        out["backup"] = {"state": bs.get("state"), "last_ok": (bs.get("last_success") or {}).get("finished_at")}
        backup_warnings = {
            "failed": "ошибка", "stale": "нет свежей успешной копии",
            "warning": "есть замечания по проверке, хранению или статусу хоста",
            "not_configured": "не настроена",
        }
        state = bs.get("state")
        if state in backup_warnings:
            out["warnings"].append("резервная копия: " + backup_warnings[state])
        elif state not in ("ok", "running"):
            out["warnings"].append("состояние резервной копии неизвестно")
        if bs.get("status_errors"):
            out["warnings"].append("есть ошибки чтения статуса резервной копии")
        if s.env == "prod" and not bs.get("host_status_available"):
            out["warnings"].append("нет актуального статуса копирования с хоста")
    except Exception:   # noqa: BLE001
        out["backup"] = None
        out["warnings"].append("статус резервной копии не получен")
    out["ok"] = not out["warnings"]
    return out


def notify_admins(db: Session, text_: str) -> int:
    """Уведомление «в системе» администраторам и ЗГД (у кого есть «Ошибки системы»). Для сторожа сервера: `prod_init notify`."""
    from .access_service import perms_for
    from ..models import User
    from .deal_service import notify
    from zoneinfo import ZoneInfo
    # время в тексте: одинаковые непрочитанные уведомления не дублируются, а каждое событие сторожа — отдельное
    text_ = f"{text_} ({datetime.now(ZoneInfo('Europe/Moscow')):%d.%m %H:%M} МСК)"
    n = 0
    for u in db.scalars(select(User).where(User.is_active.is_(True))).all():
        if perms_for(db, u).get("security_audit", 0) >= 1:
            notify(db, None, u.id, "system", None, text_[:900], link="/settings?s=app_errors")
            n += 1
    return n
