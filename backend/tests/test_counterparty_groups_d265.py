"""D-265: прочие контрагенты с группами; реквизиты по ИНН — DaData, при отсутствии ключа или сбое — сервис ФНС;
ИНН из выписки (ИНН/КПП, раздельные колонки плательщика и получателя), ИНН вручную у строки и операции."""
from __future__ import annotations

import io
import os
import tempfile
import uuid

import pytest

import importlib

cr = importlib.import_module("app.adapters.company_registry")
from app.services import counterparty_groups as cg
from app.services.finance import counterparties as cps
from app.services.finance import imports as imp


def test_groups_guess_and_inn():
    keys = [g["key"] for g in cg.groups()]
    assert {"carrier", "customs", "lease", "bank", "state", "telecom_it", "other"} <= set(keys) and keys[-1] == "other"
    assert cg.guess("Оплата за перевозку груза по счёту 12") == "carrier"
    assert cg.guess("Налог на прибыль КБК 18210101011011000110") == "state"
    assert cg.guess("Арендная плата за декабрь") == "lease"
    assert cg.guess("Оплата по счёту 5", "ООО Ромашка") == "other"
    assert cps.inn_of("7707083893/770701001") == "7707083893"            # колонка «ИНН/КПП»
    assert cps.inn_of("", "АО Рудник ИНН/КПП 7707083893/770701001") == "7707083893"
    assert cps.inn_of("", "ООО Брокер 40702810200000000002") == ""
    m = imp.detect_mapping(["Дата", "Сумма", "Контрагент", "Контрагент ИНН", "Назначение"])
    assert m["counterparty"] == 2 and m["counterparty_inn"] == 3
    low = ["дата", "сумма", "плательщик", "инн плательщика", "получатель", "инн получателя", "назначение"]
    assert imp._side_columns(low) == {"payer": 2, "payer_inn": 3, "payee": 4, "payee_inn": 5}
    assert "counterparty" not in imp.detect_mapping([x.title() for x in low])


class _Fake(cr.CompanyRegistry):
    def __init__(self, name, result=None, err=None):
        self.name, self.result, self.err = name, result, err

    def find_by_inn(self, inn):
        if self.err:
            raise self.err
        return self.result


def test_registry_chain_and_fns_parse():
    info = cr.parse_fns({"n": "ПУБЛИЧНОЕ АКЦИОНЕРНОЕ ОБЩЕСТВО \"СБЕРБАНК РОССИИ\"", "c": "ПАО СБЕРБАНК", "i": "7707083893", "p": "773601001",
                         "o": "1027700132195", "g": "ПРЕЗИДЕНТ: Греф Герман Оскарович", "r": "16.08.2002", "k": "ul"})
    assert (info.name, info.kpp, info.ogrn, info.status, info.registered_on, info.source) == ("ПАО СБЕРБАНК", "773601001", "1027700132195", "ACTIVE", "2002-08-16", "fns")
    assert cr.parse_fns({"n": "ООО Х", "i": "1", "e": "01.02.2020"}).status == "LIQUIDATED"
    ok = cr.CompanyInfo(inn="7707083893", name="ПАО СБЕРБАНК", source="fns")
    ch = cr.ChainRegistry([_Fake("dadata", err=RuntimeError("timeout")), _Fake("fns", [ok])])
    assert ch.find_by_inn("7707083893") == [ok] and ch.name == "fns"         # DaData упала — ответил ФНС
    with pytest.raises(cr.RegistryUnavailable):
        cr.ChainRegistry([_Fake("dadata", err=RuntimeError("x")), _Fake("fns", err=cr.RegistryUnavailable("капча"))]).find_by_inn("1")
    assert isinstance(cr.make_registry("auto", ""), cr.ChainRegistry) and [x.name for x in cr.make_registry("auto", "").items] == ["fns"]
    assert [x.name for x in cr.make_registry("auto", "k").items] == ["dadata", "fns"]


def test_fns_protocol():
    class Resp:
        def __init__(self, j): self._j = j
        def raise_for_status(self): pass
        def json(self): return self._j

    class Client:
        calls = []
        def post(self, url, data): self.calls.append(("post", data["query"])); return Resp({"t": "TOKEN", "captchaRequired": False})
        def get(self, url, params=None):
            self.calls.append(("get", url))
            return Resp({"status": "wait"}) if len(self.calls) == 2 else Resp({"rows": [{"c": "ПАО СБЕРБАНК", "i": "7707083893", "p": "773601001"}]})
    reg = cr.FnsEgrulRegistry(client=Client())
    import time
    real = time.sleep
    time.sleep = lambda s: None
    try:
        r = reg.find_by_inn("7707083893")
    finally:
        time.sleep = real
    assert r[0].name == "ПАО СБЕРБАНК" and Client.calls[0] == ("post", "7707083893") and Client.calls[-1][1].endswith("/search-result/TOKEN")


if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import TEST_LOGIN as GD, run as seed  # noqa: E402
from tests.test_bank_counterparty_d262 import _inn10  # noqa: E402
from tests.test_statement_formats_d247 import FD, H, OUR, _account  # noqa: E402

ACC = "accountant@example.com"


def test_counterparties_api_and_statement(monkeypatch):
    seed()
    run = uuid.uuid4().hex[:6]
    inn, inn2 = _inn10(), _inn10()
    with TestClient(app) as c:
        g = c.get("/api/refs/counterparties/groups", headers=H(ACC)).json()["items"]
        assert any(x["key"] == "carrier" for x in g)
        r = c.post("/api/refs/counterparties", headers=H(ACC), json={"group": "carrier", "name": f"ООО Перевозчик {run}", "inn": inn})
        assert r.status_code == 201, r.text
        cid = r.json()["id"]
        assert c.post("/api/refs/counterparties", headers=H(ACC), json={"group": "carrier", "name": "дубль", "inn": inn}).status_code == 409
        assert c.post("/api/refs/counterparties", headers=H(ACC), json={"group": "nope", "name": "x"}).status_code == 422
        assert c.post("/api/refs/counterparties", headers=H(ACC), json={"group": "other", "name": "x", "inn": "1234567890"}).status_code == 422
        from fastapi import HTTPException
        from app.api.counterparties import _writer
        from app.core.roles import Role
        with pytest.raises(HTTPException):   # наблюдатель не заводит (роли наблюдателя в общем прогоне меняют другие тесты — проверяем напрямую)
            _writer(type("U", (), {"roles": {Role.OBSERVER}})())
        lst = c.get("/api/refs/counterparties?group=carrier", headers=H(GD)).json()
        assert any(x["id"] == cid for x in lst["items"]) and next(x for x in lst["groups"] if x["key"] == "carrier")["count"] >= 1
        # реестр недоступен — понятная ошибка, не 500
        monkeypatch.setattr("app.adapters.company_registry", lambda s=None: _Fake("fns", err=cr.RegistryUnavailable("Сервис ФНС просит подтверждение (капчу)")))
        r = c.get(f"/api/refs/counterparties/lookup?inn={inn2}", headers=H(ACC))
        assert r.status_code == 502 and "капчу" in r.json()["detail"]
        monkeypatch.setattr("app.adapters.company_registry", lambda s=None: _Fake("fns", [cr.CompanyInfo(inn=inn, name="ООО ПЕРЕВОЗЧИК", source="fns")]))
        r = c.get(f"/api/refs/counterparties/lookup?inn={inn}", headers=H(ACC)).json()
        assert r["existing"]["kind"] == "other" and r["results"][0]["name"] == "ООО ПЕРЕВОЗЧИК"
        # выписка: Excel с раздельными колонками сторон; у списания контрагент — получатель (наш перевозчик)
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(["Дата", "Поступление", "Списание", "Плательщик", "ИНН плательщика", "Получатель", "ИНН получателя", "Назначение"])
        ws.append(["01.12.2026", None, "500,00", "ООО Берг-Хаус", "7700000000", f"ООО Перевозчик {run}", f"{inn}/770101001", f"Оплата за перевозку {run}"])
        ws.append(["02.12.2026", "900,00", None, f"ООО Без ИНН {run}", "", "ООО Берг-Хаус", "7700000000", f"Арендная плата {run}"])
        buf = io.BytesIO()
        wb.save(buf)
        aid = _account(c, run, OUR)
        r = c.post("/api/finance/imports/preview", headers=H(ACC), data={"account_id": aid}, files={"file": ("a.xlsx", buf.getvalue(), "application/octet-stream")})
        assert r.status_code == 201, r.text
        rows = r.json()["rows"]
        assert rows[0]["counterparty"] == f"ООО Перевозчик {run}" and rows[0]["counterparty_inn"] == inn
        assert rows[0]["cp_match"]["kind"] == "other" and rows[0]["cp_match"]["group"] == "carrier"
        assert rows[1]["counterparty"] == f"ООО Без ИНН {run}" and rows[1]["counterparty_inn"] == "" and rows[1]["cp_group_hint"] == "lease"
        # ИНН вручную у строки — применяется к строкам того же контрагента
        r = c.post(f"/api/finance/imports/{r.json()['id']}/rows/{rows[1]['n']}/inn", headers=H(ACC), json={"inn": inn2})
        assert r.status_code == 200 and r.json()["inn_rows"] == 1 and r.json()["rows"][1]["counterparty_inn"] == inn2
        assert c.post(f"/api/finance/imports/{r.json()['id']}/rows/1/inn", headers=H(ACC), json={"inn": "123"}).status_code == 422
        b = r.json()
        assert c.post(f"/api/finance/imports/{b['id']}/confirm", headers={**H(ACC), "Idempotency-Key": f"k{run}"}, json={}).status_code == 200
        txs = c.get(f"/api/finance/transactions?account_id={aid}", headers=H(FD)).json()["items"]
        out = next(t for t in txs if t["direction"] == "out")
        assert out["counterparty"]["kind"] == "other" and out["counterparty"]["id"] == cid
        # операция без ИНН — ИНН вручную
        t = c.post("/api/finance/transactions", headers={**H(FD), "Idempotency-Key": f"m{run}"},
                   json={"account_id": aid, "direction": "out", "amount": "10", "currency": "RUB", "booked_at": "2026-12-03T12:00:00+03:00", "counterparty_name": f"ИП Без ИНН {run}"})
        assert t.status_code == 201, t.text
        r = c.post(f"/api/finance/transactions/{t.json()['id']}/counterparty-inn", headers=H(ACC), json={"inn": inn})
        assert r.status_code == 200 and r.json()["operations"] == 1
        card = c.get(f"/api/finance/transactions/{t.json()['id']}", headers=H(FD)).json()
        assert card["counterparty_inn"] == inn and card["counterparty"]["id"] == cid


def test_registry_cache_and_fns_breaker(monkeypatch):
    """Инцидент 04.12: повторный запрос по ИНН — из кэша; сервис ФНС не ответил — 5 минут быстрый отказ без ожидания."""
    from app.api import references as refs
    refs._REG_CACHE.clear()
    calls = []

    class R(cr.CompanyRegistry):
        name = "x"
        def find_by_inn(self, inn):
            calls.append(inn)
            return [cr.CompanyInfo(inn=inn, name="ООО Тест")]
    assert refs.cached_find(R(), "7707083893")[0].name == "ООО Тест" and refs.cached_find(R(), "7707083893") and calls == ["7707083893"]
    refs._REG_CACHE.clear()
    import httpx
    def boom(*a, **k):
        raise httpx.ConnectTimeout("timeout")
    monkeypatch.setattr(cr.FnsEgrulRegistry, "_find", lambda self, inn: boom())
    cr.FnsEgrulRegistry._down_until = 0.0
    with pytest.raises(httpx.ConnectTimeout):
        cr.FnsEgrulRegistry().find_by_inn("7707083893")
    with pytest.raises(cr.RegistryUnavailable):                     # второй раз — сразу, без сетевого ожидания
        cr.FnsEgrulRegistry().find_by_inn("7707083893")
    cr.FnsEgrulRegistry._down_until = 0.0
