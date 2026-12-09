"""D-313: классификатор техники — 10 разделов и 70 видов из файла, добавление разделов и видов, миграция 097 на рабочей схеме."""
import os
import re
import shutil
import uuid
from pathlib import Path

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from tests.test_api_flow import client, _ok, H, MGR, CD  # noqa: F401,E402

ROOT = Path(__file__).resolve().parents[1]
SQL = ROOT / "migrations" / "097_machine_catalog.sql"


def test_sql_matches_asset():
    from app.services.machine_catalog import load, sql
    assert SQL.read_text(encoding="utf-8") == sql(), "пересоберите: python -m scripts.machine_catalog_sql > migrations/097_machine_catalog.sql"
    data = load()
    assert len(data["sections"]) == 10 and len(data["types"]) == 70
    assert len({t["code"] for t in data["types"]}) == 70 and all(t["name_zh"] for t in data["types"]) and all(s["name_zh"] for s in data["sections"])
    assert not any("name_en" in x for x in data["types"] + data["sections"])


def test_catalog_loaded_and_grouped(client):
    types = _ok(client.get("/api/refs/machine-types", headers=H(MGR)))
    cat = [t for t in types if t["section_id"]]
    assert {t["code"] for t in cat} >= {"LHD-014", "TRN-063", "AUX-177"}
    lhd = next(t for t in cat if t["code"] == "LHD-014")
    assert lhd["name"] == "Подземная погрузочно-доставочная машина" and lhd["name_zh"] == "地下铲运机"
    assert lhd["section_code"] == "LHD" and lhd["status"] == "approved" and len(lhd["ref_images"]) == 2
    # порядок: разделы по порядку файла, виды без раздела — в конце
    first_free = next((i for i, t in enumerate(types) if not t["section_id"]), len(types))
    assert all(t["section_id"] for t in types[:first_free]) and not any(t["section_id"] for t in types[first_free:])
    secs = _ok(client.get("/api/refs/machine-sections", headers=H(MGR)))
    assert [s["code"] for s in secs[:3]] == ["LHD", "TRK", "GSE"] and secs[0]["types"] >= 4


def test_add_section_and_types(client):
    code = "Z" + uuid.uuid4().hex[:5].upper()
    assert client.post("/api/refs/machine-sections", headers=H(MGR), json={"code": code, "name": "Буровая техника " + code}).status_code == 403
    assert client.post("/api/refs/machine-sections", headers=H(CD), json={"code": "б1", "name": "x"}).status_code == 422
    sec = _ok(client.post("/api/refs/machine-sections", headers=H(CD), json={"code": code.lower(), "name": " Буровая  техника " + code}), 201)
    assert sec["code"] == code and sec["name"] == "Буровая техника " + code
    assert client.post("/api/refs/machine-sections", headers=H(CD), json={"code": code, "name": "другое"}).status_code == 409
    # КД заводит вид в разделе: следующий номер, код раздела
    t = _ok(client.post("/api/refs/machine-types", headers=H(CD), json={"name": "Буровая каретка " + code, "name_zh": "掘进钻车", "section_id": sec["id"]}), 201)
    assert t["name_zh"] == "掘进钻车" and t["status"] == "approved" and t["section_code"] == code and t["no"] >= 178 and t["code"] == f"{code}-{t['no']:03d}"
    # менеджер предлагает вид — на утверждение, но уже в разделе
    m = _ok(client.post("/api/refs/machine-types", headers=H(MGR), json={"name": "Анкероустановщик " + code, "section_id": sec["id"]}), 201)
    assert m["status"] == "pending" and m["section_id"] == sec["id"]
    # прежний вид без раздела привязывается к разделу; правят только КД / ЗГД
    old = _ok(client.post("/api/refs/machine-types", headers=H(CD), json={"name": "Прежний тип " + code}), 201)
    assert old["section_id"] is None and old["code"] == ""
    assert client.patch(f"/api/refs/machine-types/{old['id']}", headers=H(MGR), json={"section_id": sec["id"]}).status_code == 403
    moved = _ok(client.patch(f"/api/refs/machine-types/{old['id']}", headers=H(CD), json={"section_id": sec["id"], "name_zh": "旧类型"}))
    assert moved["section_code"] == code and moved["code"].startswith(code + "-") and moved["name_zh"] == "旧类型"
    lhd = next(s for s in _ok(client.get("/api/refs/machine-sections", headers=H(CD))) if s["code"] == "LHD")
    back = _ok(client.patch(f"/api/refs/machine-types/{t['id']}", headers=H(CD), json={"section_id": lhd["id"]}))
    assert back["code"] == f"LHD-{t['no']:03d}"
    assert _ok(client.patch(f"/api/refs/machine-sections/{sec['id']}", headers=H(CD), json={"name_zh": "钻孔设备"}))["name_zh"] == "钻孔设备"


def test_ensure_idempotent(client):
    from app.db import SessionLocal
    from app.services.machine_catalog import ensure
    with SessionLocal() as db:
        assert ensure(db) == {"sections": 0, "types_added": 0, "types_linked": 0}
        db.rollback()


@pytest.mark.skipif(not shutil.which("psql") and not os.environ.get("CI"), reason="нет psql (локально)")
def test_migration_097_on_prod_schema_links_existing_types():
    from tests.test_prod_schema_baseline import BASELINE, MIGRATIONS, _last_in_baseline, _psql
    base = make_url(os.environ["DATABASE_URL"])
    name = f"mc097_{uuid.uuid4().hex[:8]}"
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    url = base.set(database=name)
    eng = create_engine(url)
    try:
        _psql(url, "-f", str(BASELINE))
        for p in sorted(p for p in MIGRATIONS.glob("*.sql") if _last_in_baseline() < int(re.match(r"\d+", p.name).group()) < 97):
            _psql(url, stdin=p.read_text())
        with eng.begin() as c:   # как на рабочем сервере: типы заведены по ходу работы, у модели — ссылка на тип
            c.execute(text("INSERT INTO machine_types (id, name, name_zh, status, created_at, updated_at) VALUES "
                           "('t1', 'подземный шахтный самосвал', '地下矿用卡车', 'pending', now(), now()), "
                           "('t2', 'Самосвал прежний', '', 'approved', now(), now())"))
        _psql(url, stdin=SQL.read_text())
        _psql(url, stdin=SQL.read_text())   # повторный запуск ничего не дублирует
        with eng.connect() as c:
            assert c.scalar(text("SELECT count(*) FROM machine_sections")) == 10
            assert c.scalar(text("SELECT count(*) FROM machine_types WHERE section_id IS NOT NULL")) == 70
            t1 = c.execute(text("SELECT name, name_zh, code, no, status FROM machine_types WHERE id = 't1'")).one()
            assert tuple(t1) == ("подземный шахтный самосвал", "地下矿用卡车", "TRK-025", 25, "approved")
            t2 = c.execute(text("SELECT section_id, code, status FROM machine_types WHERE id = 't2'")).one()
            assert tuple(t2) == (None, "", "approved")
            imgs = c.scalar(text("SELECT ref_images FROM machine_types WHERE code = 'TRN-067'"))
            assert len(imgs) == 4 and imgs[0]["file"].endswith(".png")
    finally:
        eng.dispose()
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
