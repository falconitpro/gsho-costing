"""Компании группы: заполненные поля защищены; менять заполненное — ЗГД, ФД, юрист, КД; офис-менеджер заполняет пустое, прикладывает сканы и счета."""
from __future__ import annotations

import os
import tempfile
import uuid

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
CD, FD, GD, LAW, ADM, OFF, MGR = ("cd@example.com", "fd@example.com", "evgeniy@dobrov.pro", "lawyer@example.com",
                                  "admin@example.com", "office@example.com", "manager@example.com")


def test_group_edit_lock():
    seed()
    with TestClient(app) as c:
        code = "lk" + uuid.uuid4().hex[:6]
        ent = c.post("/api/parts/entities", headers=H(CD), json={"code": code, "name": f"ООО «Замок-{code}»", "country": "RU"})
        assert ent.status_code in (200, 201), ent.text
        eid = ent.json()["id"]
        own = c.get("/api/legal/own", headers=H(OFF)).json()
        assert own["can_edit"] is True and own["can_change_filled"] is False
        assert own["can_poa"] is False and own["can_contracts"] is False
        assert c.get("/api/legal/own", headers=H(LAW)).json()["can_change_filled"] is True
        pid = next(e for e in own["items"] if e["id"] == eid)["profiles"][0]["id"]
        lst = c.get(f"/api/legal/profiles?owner_kind=own&owner_id={eid}", headers=H(OFF)).json()
        assert lst["lock_filled"] is True and lst["can_change_filled"] is False and lst["can_edit"] is True

        # офис-менеджер заполняет пустое — можно
        r = c.put(f"/api/legal/profiles/{pid}", headers=H(OFF), json={"tax_number": "7700000001", "legal_address": "Москва",
                                                                      "documents": [{"id": "d1", "title": "Устав", "number": "", "issued_on": "", "valid_until": ""}]})
        assert r.status_code == 200, r.text
        # дополнить строку документа — можно; изменить заполненное — нет
        assert c.put(f"/api/legal/profiles/{pid}", headers=H(OFF), json={"documents": [{"id": "d1", "title": "Устав", "number": "12", "issued_on": "", "valid_until": ""}]}).status_code == 200
        r = c.put(f"/api/legal/profiles/{pid}", headers=H(OFF), json={"tax_number": "7700000002"})
        assert r.status_code == 403 and "tax_number" in r.json()["detail"]
        assert c.put(f"/api/legal/profiles/{pid}", headers=H(OFF), json={"documents": []}).status_code == 403
        assert c.put(f"/api/legal/profiles/{pid}", headers=H(ADM), json={"legal_address": "Тверь"}).status_code == 403
        # менеджеру карточка компании группы закрыта
        assert c.put(f"/api/legal/profiles/{pid}", headers=H(MGR), json={"postal_address": "x"}).status_code == 403

        # счёт и скан — офис-менеджер добавляет; архивировать и удалять — нет
        bk = c.post(f"/api/legal/profiles/{pid}/banks", headers=H(OFF), json={"title": "Рублёвый", "currency": "RUB", "bank_name": "Банк", "account": "40702810000000000009"})
        assert bk.status_code == 201, bk.text
        bid = bk.json()["id"]
        assert c.put(f"/api/legal/banks/{bid}", headers=H(OFF), json={"bik": "044525225"}).status_code == 200
        assert c.put(f"/api/legal/banks/{bid}", headers=H(OFF), json={"account": "40702810000000000010"}).status_code == 403
        assert c.post(f"/api/legal/banks/{bid}/archive", headers=H(OFF)).status_code == 403
        up = c.post(f"/api/legal/profiles/{pid}/documents", headers=H(OFF), files={"file": ("ustav.pdf", b"%PDF-1.4 test", "application/pdf")}, data={"doc_id": "d1"})
        assert up.status_code == 201, up.text
        fid = next(d for d in up.json()["documents"] if d["id"] == "d1")["file"]["id"]
        assert c.post(f"/api/legal/profiles/{pid}/documents", headers=H(OFF), files={"file": ("u2.pdf", b"%PDF-1.4 x", "application/pdf")}, data={"doc_id": "d1"}).status_code == 403
        assert c.delete(f"/api/legal/profiles/{pid}/documents/{fid}", headers=H(OFF)).status_code == 403

        # ЗГД, ФД, юрист, КД — меняют заполненное
        for i, who in enumerate((LAW, FD, CD, GD)):
            r = c.put(f"/api/legal/profiles/{pid}", headers=H(who), json={"legal_address": f"Москва, {i}"})
            assert r.status_code == 200, (who, r.text)
        assert c.put(f"/api/legal/banks/{bid}", headers=H(FD), json={"account": "40702810000000000010"}).status_code == 200
        assert c.delete(f"/api/legal/profiles/{pid}/documents/{fid}", headers=H(LAW)).status_code == 200

        # настройки компании: администратор не меняет заполненное название, КД — меняет
        body = {"code": code, "name": "Другое", "country": "RU"}
        assert c.put(f"/api/parts/entities/{eid}", headers=H(ADM), json=body).status_code == 403
        assert c.put(f"/api/parts/entities/{eid}", headers=H(ADM), json={**body, "name": f"ООО «Замок-{code}»", "notes": "заметка"}).status_code == 200
        assert c.put(f"/api/parts/entities/{eid}", headers=H(CD), json=body).status_code == 200
