"""D-313: классификатор техники — разделы и виды машин.

Исходный перечень — assets/machine_catalog.json (файл Mining_CRM_full_catalog_177.xlsx, 70 позиций). На рабочем сервере его
заносит migrations/097_machine_catalog.sql, на dev и тестовом стенде — ensure() из init_db. Оба пути одинаковы:
- раздел ищется по коду, вид — по названию без учёта регистра;
- вид, который уже есть в справочнике без раздела, получает раздел, код и английское название; у вида с разделом ничего не меняется
  (правки КД / ЗГД не затираются);
- прежние виды вне классификатора не удаляются: остаются у моделей и сделок, в заявках не предлагаются.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import MachineSection, MachineType

ASSET = Path(__file__).resolve().parents[1] / "assets" / "machine_catalog.json"


@lru_cache(maxsize=1)
def load() -> dict:
    return json.loads(ASSET.read_text(encoding="utf-8"))


def ensure(db: Session) -> dict:
    data = load()
    by_code: dict[str, MachineSection] = {}
    added_sections = 0
    for s in data["sections"]:
        sec = db.scalar(select(MachineSection).where(MachineSection.code == s["code"]))
        if sec is None:
            sec = db.scalar(select(MachineSection).where(func.lower(MachineSection.name) == s["name"].lower()))
        if sec is None:
            sec = MachineSection(code=s["code"], name=s["name"], name_en=s.get("name_en", ""), sort=s["sort"])
            db.add(sec)
            db.flush()
            added_sections += 1
        by_code[s["code"]] = sec
    added, linked = 0, 0
    for t in data["types"]:
        sec = by_code[t["section"]]
        mt = db.scalar(select(MachineType).where(func.lower(MachineType.name) == t["name"].lower()))
        if mt is None:
            db.add(MachineType(name=t["name"], name_en=t["name_en"], section_id=sec.id, code=t["code"], no=t["no"],
                               ref_images=t["ref_images"], status="approved"))
            added += 1
        elif mt.section_id is None:
            mt.section_id, mt.code, mt.no = sec.id, mt.code or t["code"], mt.no or t["no"]
            mt.name_en = mt.name_en or t["name_en"]
            mt.ref_images = mt.ref_images or t["ref_images"]
            mt.status = "approved"
            linked += 1
    db.flush()
    return {"sections": added_sections, "types_added": added, "types_linked": linked}


def ensure_engine(engine) -> None:
    """init_db (dev, стенд): классификатор заносится один раз; повторный запуск ничего не меняет."""
    with Session(engine) as db:
        ensure(db)
        db.commit()


def sql() -> str:
    """Текст migrations/097 — тот же порядок, что ensure(). Пересобрать: python -m scripts.machine_catalog_sql > migrations/097_…"""
    def q(v) -> str:
        return "'" + str(v).replace("'", "''") + "'"
    data = load()
    out = [
        "-- 097 (D-313): классификатор техники — разделы и виды машин. Источник: backend/app/assets/machine_catalog.json",
        "-- (" + data["source"] + "). Собрано python -m scripts.machine_catalog_sql. Прежние виды не удаляются и не меняются,",
        "-- если у них уже есть раздел; виды с таким же названием без раздела получают раздел, код и английское название.",
        "BEGIN;",
        "",
        "CREATE TABLE IF NOT EXISTS machine_sections (",
        "    id VARCHAR(36) PRIMARY KEY,",
        "    code VARCHAR(16) NOT NULL UNIQUE,",
        "    name VARCHAR(255) NOT NULL UNIQUE,",
        "    name_en VARCHAR(255) NOT NULL DEFAULT '',",
        "    sort INTEGER NOT NULL DEFAULT 0,",
        "    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),",
        "    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()",
        ");",
        "ALTER TABLE machine_types ADD COLUMN IF NOT EXISTS name_en VARCHAR(255) NOT NULL DEFAULT '';",
        "ALTER TABLE machine_types ADD COLUMN IF NOT EXISTS section_id VARCHAR(36) REFERENCES machine_sections(id);",
        "ALTER TABLE machine_types ADD COLUMN IF NOT EXISTS code VARCHAR(32) NOT NULL DEFAULT '';",
        "ALTER TABLE machine_types ADD COLUMN IF NOT EXISTS no INTEGER;",
        "ALTER TABLE machine_types ADD COLUMN IF NOT EXISTS ref_images JSONB NOT NULL DEFAULT '[]'::jsonb;",
        "CREATE INDEX IF NOT EXISTS ix_machine_types_section_id ON machine_types (section_id);",
        "",
    ]
    for s in data["sections"]:
        out.append("INSERT INTO machine_sections (id, code, name, name_en, sort) SELECT gen_random_uuid()::text, "
                   f"{q(s['code'])}, {q(s['name'])}, {q(s.get('name_en', ''))}, {s['sort']} WHERE NOT EXISTS "
                   f"(SELECT 1 FROM machine_sections WHERE code = {q(s['code'])} OR lower(name) = lower({q(s['name'])}));")
    out.append("")
    for t in data["types"]:
        sec = f"(SELECT id FROM machine_sections WHERE code = {q(t['section'])})"
        img = q(json.dumps(t["ref_images"], ensure_ascii=False)) + "::jsonb"
        out.append(f"UPDATE machine_types SET section_id = {sec}, code = CASE WHEN code = '' THEN {q(t['code'])} ELSE code END, "
                   f"no = COALESCE(no, {t['no']}), name_en = CASE WHEN name_en = '' THEN {q(t['name_en'])} ELSE name_en END, "
                   f"ref_images = CASE WHEN ref_images = '[]'::jsonb THEN {img} ELSE ref_images END, status = 'approved', updated_at = now() "
                   f"WHERE lower(name) = lower({q(t['name'])}) AND section_id IS NULL;")
        out.append("INSERT INTO machine_types (id, name, name_zh, name_en, section_id, code, no, ref_images, status, created_at, updated_at) "
                   f"SELECT gen_random_uuid()::text, {q(t['name'])}, '', {q(t['name_en'])}, {sec}, {q(t['code'])}, {t['no']}, {img}, "
                   f"'approved', now(), now() WHERE NOT EXISTS (SELECT 1 FROM machine_types WHERE lower(name) = lower({q(t['name'])}));")
    out += ["", "COMMIT;", ""]
    return "\n".join(out)
