"""D-313: классификатор техники — 10 разделов и 70 видов из файла, русские коды и номера по порядку в разделе,
добавление разделов и видов, миграции 097 и 098 на рабочей схеме."""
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

GD = "evgeniy@dobrov.pro"

ROOT = Path(__file__).resolve().parents[1]
SQL = ROOT / "migrations" / "097_machine_catalog.sql"
SQL98 = ROOT / "migrations" / "098_machine_codes_in_section.sql"


def test_asset_codes_in_section():
    from app.services.machine_catalog import load
    data = load()
    assert len(data["sections"]) == 10 and len(data["types"]) == 70
    assert [s["code"] for s in data["sections"]] == ["ПДМ", "ШАС", "КРП", "ОБН", "ТРН", "СЕР", "СПО", "КФР", "ПОД", "ТЕХ"]
    assert len({t["code"] for t in data["types"]}) == 70 and all(t["name_zh"] for t in data["types"]) and all(s["name_zh"] for s in data["sections"])
    for s in data["sections"]:   # номера по порядку с 01, без пропусков
        ts = [t for t in data["types"] if t["section"] == s["code"]]
        assert [t["no"] for t in ts] == list(range(1, len(ts) + 1)) and all(t["code"] == f"{s['code']}-{t['no']:02d}" for t in ts)
    assert set(data["legacy_codes"].values()) == {s["code"] for s in data["sections"]}
    assert not any("name_en" in x for x in data["types"] + data["sections"])


def test_catalog_loaded_and_grouped(client):
    types = _ok(client.get("/api/refs/machine-types", headers=H(MGR)))
    cat = [t for t in types if t["section_id"]]
    assert {t["code"] for t in cat} >= {"ПДМ-01", "ПДМ-04", "ШАС-03", "ТРН-01", "СЕР-20", "ТЕХ-10"}
    lhd = next(t for t in cat if t["code"] == "ПДМ-01")
    assert lhd["name"] == "Подземная погрузочно-доставочная машина" and lhd["name_zh"] == "地下铲运机" and lhd["no"] == 1
    assert lhd["section_code"] == "ПДМ" and lhd["status"] == "approved" and len(lhd["ref_images"]) == 2
    assert next(t for t in cat if t["code"] == "ШАС-01")["name"] == "Подземный шахтный самосвал"
    # порядок: разделы по порядку файла, виды без раздела — в конце
    first_free = next((i for i, t in enumerate(types) if not t["section_id"]), len(types))
    assert all(t["section_id"] for t in types[:first_free]) and not any(t["section_id"] for t in types[first_free:])
    secs = _ok(client.get("/api/refs/machine-sections", headers=H(MGR)))
    assert [s["code"] for s in secs[:3]] == ["ПДМ", "ШАС", "КРП"] and secs[0]["types"] >= 4


def test_add_section_and_types(client):
    code = "Б" + "".join("АБВГДЕЖЗИК"[int(c, 16) % 10] for c in uuid.uuid4().hex[:5])
    assert client.post("/api/refs/machine-sections", headers=H(MGR), json={"code": code, "name": "Буровая техника " + code}).status_code == 403
    assert client.post("/api/refs/machine-sections", headers=H(CD), json={"code": "1Б", "name": "x"}).status_code == 422
    sec = _ok(client.post("/api/refs/machine-sections", headers=H(CD), json={"code": code.lower(), "name": " Буровая  техника " + code}), 201)
    assert sec["code"] == code and sec["name"] == "Буровая техника " + code
    assert client.post("/api/refs/machine-sections", headers=H(CD), json={"code": code, "name": "другое"}).status_code == 409
    # ЗГД заводит вид в разделе (D-352): номер по порядку в разделе, код раздела
    t = _ok(client.post("/api/refs/machine-types", headers=H(GD), json={"name": "Буровая каретка " + code, "name_zh": "掘进钻车", "section_id": sec["id"]}), 201)
    assert t["name_zh"] == "掘进钻车" and t["status"] == "approved" and t["section_code"] == code and t["no"] == 1 and t["code"] == f"{code}-01"
    # менеджер предлагает вид — на утверждение, но уже в разделе
    m = _ok(client.post("/api/refs/machine-types", headers=H(MGR), json={"name": "Анкероустановщик " + code, "section_id": sec["id"]}), 201)
    assert m["status"] == "pending" and m["section_id"] == sec["id"] and m["code"] == ""      # код — при утверждении
    _ok(client.post(f"/api/refs/machine-types/{m['id']}/approve", headers=H(GD), json={"name": m["name"]}))
    # прежний вид без раздела привязывается к разделу; правят только КД / ЗГД
    from app.db import SessionLocal
    from app.models import MachineType
    with SessionLocal() as db:
        row = MachineType(name="Прежний тип " + code)
        db.add(row); db.commit()
        old = {"id": row.id}
    assert client.patch(f"/api/refs/machine-types/{old['id']}", headers=H(MGR), json={"section_id": sec["id"]}).status_code == 403
    assert client.patch(f"/api/refs/machine-types/{old['id']}", headers=H(CD), json={"section_id": sec["id"]}).status_code == 403
    moved = _ok(client.patch(f"/api/refs/machine-types/{old['id']}", headers=H(GD), json={"section_id": sec["id"], "name_zh": "旧类型"}))
    assert moved["section_code"] == code and moved["code"] == f"{code}-03" and moved["name_zh"] == "旧类型"
    # перенос в другой раздел: вид последний в новом разделе, в прежнем номера без пропусков
    lhd = next(s for s in _ok(client.get("/api/refs/machine-sections", headers=H(CD))) if s["code"] == "ПДМ")
    back = _ok(client.patch(f"/api/refs/machine-types/{t['id']}", headers=H(CD), json={"section_id": lhd["id"]}))
    assert back["code"] == f"ПДМ-{lhd['types'] + 1:02d}" and back["no"] == lhd["types"] + 1
    left = {x["id"]: x["code"] for x in _ok(client.get("/api/refs/machine-types", headers=H(CD))) if x["section_id"] == sec["id"]}
    assert left == {m["id"]: f"{code}-01", old["id"]: f"{code}-02"}
    assert _ok(client.patch(f"/api/refs/machine-sections/{sec['id']}", headers=H(CD), json={"name_zh": "钻孔设备"}))["name_zh"] == "钻孔设备"


def test_ensure_idempotent(client):
    from app.db import SessionLocal
    from app.services.machine_catalog import ensure
    with SessionLocal() as db:
        assert ensure(db) == {"sections": 0, "types_added": 0, "types_linked": 0}
        db.rollback()


@pytest.mark.skipif(not shutil.which("psql") and not os.environ.get("CI"), reason="нет psql (локально)")
def test_migrations_097_098_on_prod_schema():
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
        _psql(url, stdin=SQL98.read_text())
        _psql(url, stdin=SQL98.read_text())   # повторный запуск ничего не меняет
        from app.services.machine_catalog import load
        data = load()
        with eng.connect() as c:
            assert [r[0] for r in c.execute(text("SELECT code FROM machine_sections ORDER BY sort"))] == [s["code"] for s in data["sections"]]
            got = dict(c.execute(text("SELECT lower(name), code FROM machine_types WHERE section_id IS NOT NULL")).all())
            assert got == {t["name"].lower(): t["code"] for t in data["types"]}   # то же, что ensure() на стенде
            t1 = c.execute(text("SELECT name_zh, code, no FROM machine_types WHERE id = 't1'")).one()
            assert tuple(t1) == ("地下矿用卡车", "ШАС-01", 1)
            assert c.scalar(text("SELECT code FROM machine_types WHERE id = 't2'")) == ""
    finally:
        eng.dispose()
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
