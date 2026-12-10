"""D-244: страна поставщика; российский поставщик — ИНН с заполнением из ЕГРЮЛ, проверка и дубли; Берг-Хаус — компания по умолчанию в новом договоре."""
from __future__ import annotations

import os
import tempfile
import uuid

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda e: {"X-Dev-User": e}  # noqa: E731
from scripts.seed import TEST_LOGIN as GD  # noqa: E402  — ЗГД на тестовой базе
MGR, CD = "manager@example.com", "cd@example.com"
INN = "7707083893"   # корректные контрольные цифры


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def _ok(r, code=200):
    assert r.status_code == code, (r.status_code, r.text[:600])
    return r.json() if r.content else None


def _body(name, **kw):
    return {"name": name, "supplier_status": "trader", "supplies": ["parts"], "default_currency": "RUB", **kw}


def test_ru_supplier_lookup_and_card(client, monkeypatch):
    from app import adapters
    from app.adapters.company_registry import CompanyInfo, CompanyRegistry

    class Fake(CompanyRegistry):
        name = "fake"

        def find_by_inn(self, inn):
            return [CompanyInfo(inn=inn, name="ООО «Запчасть-Сервис»", full_name="ОБЩЕСТВО С ОГРАНИЧЕННОЙ ОТВЕТСТВЕННОСТЬЮ «ЗАПЧАСТЬ-СЕРВИС»",
                                kpp="770701001", ogrn="1027700132195", address="г. Москва, ул. Тестовая, 1", status="ACTIVE")]
    monkeypatch.setattr(adapters, "company_registry", lambda *a, **k: Fake())

    assert client.get("/api/refs/factories/lookup?inn=7707083890", headers=H(MGR)).status_code == 422
    # чистый наблюдатель (отдельный пользователь: в общей базе CI роли демо-пользователей меняют другие тесты) — поиск недоступен
    obs = f"obs{uuid.uuid4().hex[:6]}@example.com"
    _ok(client.post("/api/admin/users", headers=H(GD), json={"email": obs, "display_name": "Наблюдатель D-244", "roles": ["observer"]}), 201)
    assert client.get(f"/api/refs/factories/lookup?inn={INN}", headers=H(obs)).status_code == 403
    r = _ok(client.get(f"/api/refs/factories/lookup?inn={INN}", headers=H(MGR)))
    assert r["existing_factory_id"] is None and r["results"][0]["kpp"] == "770701001"

    t = uuid.uuid4().hex[:5]
    assert client.post("/api/refs/factories", headers=H(CD), json=_body(f"Плохой {t}", country="RU", inn="7707083890")).status_code == 422
    f = _ok(client.post("/api/refs/factories", headers=H(CD), json=_body(f"ООО Запчасть-Сервис {t}", country="RU", inn=f" {INN} ",
                                                                        kpp="770701001", ogrn="1027700132195")), 201)
    assert (f["country"], f["inn"], f["kpp"], f["ogrn"]) == ("RU", INN, "770701001", "1027700132195")
    # повторно тот же ИНН — нельзя; поиск показывает, что уже есть
    dup = client.post("/api/refs/factories", headers=H(CD), json=_body(f"Дубль {t}", country="RU", inn=INN))
    assert dup.status_code == 409 and "уже есть" in dup.json()["detail"]
    assert _ok(client.get(f"/api/refs/factories/lookup?inn={INN}", headers=H(MGR)))["existing_factory_id"] == f["id"]
    # правка той же карточки со своим ИНН — можно
    _ok(client.put(f"/api/refs/factories/{f['id']}", headers=H(CD), json=_body(f["name"], country="RU", inn=INN, kpp="770701001", ogrn="1027700132195", city="Москва")))
    # профиль для договоров — «Российский поставщик» с ИНН/КПП/ОГРН
    from app.db import SessionLocal
    from app.models import Factory
    from app.services.legal_profiles import profile_from_factory
    with SessionLocal() as db:
        p = profile_from_factory(db.get(Factory, f["id"]))
        assert (p.kind, p.tax_number, p.kpp, p.reg_number) == ("ru_supplier", INN, "770701001", "1027700132195")
    # китайский завод — как раньше, без ИНН
    cn = _ok(client.post("/api/refs/factories", headers=H(CD), json=_body(f"China Works {t}", country="CN", uscc="91370000MA3C123456")), 201)
    assert cn["inn"] == "" and cn["country"] == "CN"


def test_contract_default_entity(client):
    from app.db import SessionLocal
    from app.models import LegalEntity
    from app.services import legal_contracts as svc
    reg = _ok(client.get("/api/legal/contracts", headers=H(GD)))
    with SessionLocal() as db:
        de = svc.default_entity(db)
        assert reg["default_entity_id"] == de.id and (de.country or "").upper() == "RU"
        e = LegalEntity(code=f"bh{uuid.uuid4().hex[:4]}", name='ООО "Берг-Хаус"', country="RU")
        db.add(e)
        db.commit()
        bh = e.id
    with SessionLocal() as db:   # в общей тестовой базе могут быть и другие «Берг-Хаус …» — по умолчанию одна из них
        de = svc.default_entity(db)
        from app.services.group_seller import default_seller
        ds = default_seller(db)
        if ds is not None and ds.is_default_seller:   # продавец по умолчанию задан ЗГД явно — он важнее названия
            assert de.id == ds.id
        else:
            assert "Берг-Хаус" in de.name
            assert de.id == bh or len(de.name) <= len('ООО "Берг-Хаус"')
        dflt = de.id
    assert _ok(client.get("/api/legal/contracts", headers=H(GD)))["default_entity_id"] == dflt
    c = _ok(client.post("/api/legal/contracts", headers=H(GD), json={"kind": "services", "subject": "тест"}), 201)
    assert c["own_entity_id"] == dflt
    c0 = _ok(client.post("/api/legal/contracts", headers=H(GD), json={"kind": "services", "subject": "тест", "own_entity_id": None}), 201)
    assert not c0["own_entity_id"]   # явный null — без компании, как раньше
