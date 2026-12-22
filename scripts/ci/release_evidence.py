#!/usr/bin/env python3
"""D-210 (аудит REL-001/REL-006): пакет доказательств версии — что именно проверено и чем.

Собирается в задании verified после всех проверок: SHA коммита, время, версии окружения, суммы файлов зависимостей,
список миграций с суммами, итоги pytest (JUnit), итоги приёмки в браузере. Без секретов и без данных.
Запуск: python3 scripts/ci/release_evidence.py <каталог артефактов> <каталог вывода>
"""
import hashlib
import json
import math
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else "—"


def junit(p: Path) -> dict:
    if not p.exists():
        return {"found": False}
    r = ET.parse(p).getroot()
    suites = [r] if r.tag == "testsuite" else list(r.iter("testsuite"))
    tot = {k: sum(int(s.get(k, 0) or 0) for s in suites) for k in ("tests", "failures", "errors", "skipped")}
    skipped = [f"{c.get('classname')}::{c.get('name')} — {(c.find('skipped').get('message') or '')[:160]}"
               for s in suites for c in s.iter("testcase") if c.find("skipped") is not None]
    return {"found": True, **tot, "skipped_list": skipped}


def recovery_evidence(p: Path) -> dict:
    """Только агрегаты безопасной синтетической копии; не публикуем строки, пути и секреты."""
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"found": False}
    except (OSError, ValueError):
        return {"found": False}
    keys = ("postgres_major", "schema_tables", "tables_with_data", "total_rows", "dump_bytes")
    return {"found": True, **{k: data[k] for k in keys if type(data.get(k)) is int and data[k] >= 0},
            "passed": data.get("postgres_major") == 16 and data.get("schema_and_row_counts_match") is True
            and data.get("all_table_contents_match") is True}


def field_shift_evidence(p: Path) -> dict:
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {"found": False}
    offline = "OK offline · 3 events · reload · sync" in lines
    conflict = "OK offline · conflict · supervisor · receipt" in lines
    return {"found": True, "offline_sync": offline, "conflict_resolution": conflict, "passed": offline and conflict}


def load_evidence(p: Path) -> dict:
    """Only anonymous aggregates from the disposable benchmark; no real SLA claim."""
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        clients, rounds = data["concurrent_clients"], data["rounds"]
        if type(clients) is not int or clients not in (10, 20, 30) or type(rounds) is not int or not 1 <= rounds <= 20:
            return {"found": False}
        expected = clients * rounds
        modes = {}
        for mode in ("cold", "cached", "actions"):
            row = data["results"][mode]
            counts = {k: row[k] for k in ("requests", "successful", "failed")}
            if any(type(x) is not int or x < 0 for x in counts.values()):
                return {"found": False}
            if counts["requests"] != expected or counts["successful"] + counts["failed"] != expected:
                return {"found": False}
            times = {k: row[k] for k in ("p50_seconds", "p95_seconds", "p99_seconds")}
            if counts["successful"]:
                if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in times.values()):
                    return {"found": False}
                if list(times.values()) != sorted(times.values()):
                    return {"found": False}
            elif any(v is not None for v in times.values()):
                return {"found": False}
            modes[mode] = {**counts, **times}
        return {"found": True, "environment": "disposable local dev", "concurrent_clients": clients, "rounds": rounds,
                "results": modes, "passed": all(r["failed"] == 0 for r in modes.values())}
    except (OSError, ValueError, TypeError, KeyError):
        return {"found": False}


def git(*a: str) -> str:
    try:
        return subprocess.check_output(["git", *a], cwd=ROOT, text=True).strip()
    except Exception:  # noqa: BLE001
        return ""


def main() -> int:
    art, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    sha_full = os.environ.get("GITHUB_SHA") or git("rev-parse", "HEAD")
    migs = sorted((ROOT / "backend" / "migrations").glob("*.sql"))
    be = junit(art / "backend-junit" / "backend-junit.xml")
    acc = junit(art / "acceptance-report" / "junit.xml")
    accn = junit(art / "acceptance-report" / "new-ui" / "junit.xml")
    recovery = recovery_evidence(art / "recovery-report" / "recovery.json")
    field = field_shift_evidence(art / "acceptance-report" / "field-shift.log")
    load = load_evidence(art / "acceptance-report" / "workplace-load.json")
    m = {
        "commit": sha_full, "short": sha_full[:7], "subject": git("log", "-1", "--format=%s", sha_full),
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "run": f"{os.environ.get('GITHUB_SERVER_URL', '')}/{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}",
        "environment": {"python": "3.12", "node": "20", "postgres": "16 (тот же major, что рабочий сервер)", "browser": "Chrome (Playwright)"},
        "lockfiles": {f: sha(ROOT / f) for f in ("backend/requirements.txt", "backend/constraints.txt", "frontend/package-lock.json")},
        "migrations": {"count": len(migs), "last": migs[-1].name if migs else "", "lock": sha(ROOT / "scripts/ci/migrations.lock")},
        "checks": {"backend_pytest": be, "acceptance": acc, "acceptance_new_ui": accn,
                   "recovery": recovery, "field_shift": field, "workplace_load": load,
                   "frontend": "tsc --noEmit + vite build + eslint + храповик стилей — задание frontend зелёное",
                   "ui": "разделы по ролям, сквозные сценарии, приёмка ЗГД (обычный и новый вид), доступность 1440/390 — задание ui зелёное",
                   "schema": "миграции накатываются на образец схемы рабочего сервера и сверяются с моделями (test_prod_schema_baseline)"},
    }
    (out / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1))

    def line(name: str, j: dict) -> str:
        if not j.get("found"):
            return f"| {name} | отчёт не найден |"
        ok = j["failures"] == 0 and j["errors"] == 0
        return f"| {name} | {'✅' if ok else '❌'} тестов {j['tests']}, упало {j['failures'] + j['errors']}, пропущено {j['skipped']} |"

    def evidence_line(name: str, report: dict, detail: str) -> str:
        if not report.get("found"):
            return f"| {name} | отчёт не найден |"
        return f"| {name} | {'✅' if report.get('passed') else '❌'} {detail} |"

    md = [f"# Пакет доказательств версии {m['short']}", "",
          f"- Коммит: `{m['commit']}` — {m['subject']}", f"- Собрано: {m['built_at']}", f"- Прогон CI: {m['run']}",
          f"- Окружение: Python {m['environment']['python']}, Node {m['environment']['node']}, PostgreSQL {m['environment']['postgres']}, {m['environment']['browser']}",
          "", "## Проверки", "", "| Проверка | Результат |", "|---|---|",
          line("Backend: pytest на PostgreSQL 16", be), line("Приёмка в браузере (обычный вид)", acc), line("Приёмка в браузере (новый вид)", accn),
          f"| Frontend | ✅ {m['checks']['frontend']} |", f"| Интерфейс | ✅ {m['checks']['ui']} |", f"| Схема | ✅ {m['checks']['schema']} |",
          evidence_line("Восстановление тестовой БД", recovery, f"таблиц: {recovery.get('schema_tables', '—')}, строк: {recovery.get('total_rows', '—')}; проверка схемы и содержимого всех таблиц"),
          evidence_line("Офлайн-сервис", field, "запись трёх событий, перезапуск, синхронизация и разрешение конфликта"),
          evidence_line("Нагрузка (локальная тестовая БД)", load,
                        f"клиентов: {load.get('concurrent_clients', '—')}; " +
                        ", ".join(f"{mode}: p95 {r['p95_seconds']} с, ошибки {r['failed']}"
                                  for mode, r in load.get("results", {}).items()) +
                        "; не подтверждает SLA рабочего сервера"),
          "", "## Миграции", "", f"Файлов: {m['migrations']['count']}, последняя: `{m['migrations']['last']}`, сумма замка: `{m['migrations']['lock'][:16]}…`",
          "", "## Зависимости (sha256)", ""] + [f"- `{k}`: `{v[:16]}…`" for k, v in m["lockfiles"].items()]
    if be.get("skipped_list"):
        md += ["", "## Пропущенные тесты backend и причина", ""] + [f"- {s}" for s in be["skipped_list"]]
    (out / "MANIFEST.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    sys.exit(main())
