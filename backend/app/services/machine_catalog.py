"""D-313: классификатор техники — разделы и виды машин.

Исходный перечень — assets/machine_catalog.json (файл Mining_CRM_full_catalog_177.xlsx, 70 позиций). На рабочем сервере его
заносит migrations/097_machine_catalog.sql (коды по файлу, LHD-014) и 098 (русские коды разделов, номера по порядку внутри
раздела: ПДМ-01), на dev и тестовом стенде — ensure() из init_db. Оба пути дают одно и то же:
- раздел ищется по коду, вид — по названию без учёта регистра;
- вид, который уже есть в справочнике без раздела, получает раздел, код и китайское название (если своего не было); у вида с разделом ничего не меняется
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


def type_code(section_code: str, no: int) -> str:
    """Код вида: код раздела и номер по порядку внутри раздела — ПДМ-01, СЕР-20, ТРН-100."""
    return f"{section_code}-{no:02d}"


def renumber(db: Session, section: MachineSection) -> None:
    """Номера видов раздела по порядку без пропусков: прежний порядок (номер, затем название) сохраняется."""
    db.flush()
    rows = db.scalars(select(MachineType).where(MachineType.section_id == section.id)).all()
    for i, t in enumerate(sorted(rows, key=lambda t: (t.no is None, t.no or 0, t.name.lower())), 1):
        if t.no != i or t.code != type_code(section.code, i):
            t.no, t.code = i, type_code(section.code, i)


def next_no(db: Session, section: MachineSection) -> int:
    return (db.scalar(select(func.max(MachineType.no)).where(MachineType.section_id == section.id)) or 0) + 1


def ensure(db: Session) -> dict:
    data = load()
    legacy = {new: old for old, new in data.get("legacy_codes", {}).items()}
    by_code: dict[str, MachineSection] = {}
    added_sections = 0
    for s in data["sections"]:
        sec = db.scalar(select(MachineSection).where(MachineSection.code == s["code"]))
        if sec is None and s["code"] in legacy:   # раздел, заведённый с латинским кодом (до 098), получает русский
            sec = db.scalar(select(MachineSection).where(MachineSection.code == legacy[s["code"]]))
            if sec is not None:
                sec.code = s["code"]
        if sec is None:
            sec = db.scalar(select(MachineSection).where(func.lower(MachineSection.name) == s["name"].lower()))
        if sec is None:
            sec = MachineSection(code=s["code"], name=s["name"], name_zh=s.get("name_zh", ""), sort=s["sort"])
            db.add(sec)
            db.flush()
            added_sections += 1
        by_code[s["code"]] = sec
    added, linked = 0, 0
    for t in data["types"]:
        sec = by_code[t["section"]]
        mt = db.scalar(select(MachineType).where(func.lower(MachineType.name) == t["name"].lower()))
        if mt is None:
            db.add(MachineType(name=t["name"], name_zh=t["name_zh"], section_id=sec.id, code=t["code"], no=t["no"],
                               ref_images=t["ref_images"], status="approved"))
            added += 1
        elif mt.section_id is None:
            mt.section_id, mt.no = sec.id, t["no"]
            mt.name_zh = mt.name_zh or t["name_zh"]
            mt.ref_images = mt.ref_images or t["ref_images"]
            mt.status = "approved"
            linked += 1
    for sec in db.scalars(select(MachineSection)).all():
        renumber(db, sec)
    db.flush()
    return {"sections": added_sections, "types_added": added, "types_linked": linked}


def ensure_engine(engine) -> None:
    """init_db (dev, стенд): классификатор заносится один раз; повторный запуск ничего не меняет."""
    with Session(engine) as db:
        ensure(db)
        db.commit()
