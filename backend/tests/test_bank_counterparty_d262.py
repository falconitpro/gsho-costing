"""D-262: контрагент из банковской выписки по ИНН — подстановка из справочника, заведение нового клиента или поставщика,
ИНН в операции (контрагент, заведённый позже, подхватывается у прежних операций); ФД заводит клиентов."""
from __future__ import annotations

import io
import os
import random
import tempfile
import uuid

import pytest

from app.services.finance import counterparties as cps
from app.services.finance import imports as imp


def _inn10() -> str:
    d = [random.randint(1, 9)] + [random.randint(0, 9) for _ in range(8)]
    w = [2, 4, 10, 3, 5, 9, 4, 6, 8]
    return "".join(map(str, d)) + str(sum(a * b for a, b in zip(d, w)) % 11 % 10)


def test_inn_of_and_mapping():
    assert cps.inn_of("", 'АО "Рудник" (ИНН 7707083893)') == "7707083893"
    assert cps.inn_of("7707 083893") == "7707083893" and cps.inn_of("ИНН: 500100732259") == "500100732259"
    assert cps.inn_of("", "ООО Брокер, счёт 40702810200000000002") == ""
    m = imp.detect_mapping(["Дата", "Сумма", "Наименование / ИНН контрагента", "ИНН контрагента", "Назначение"])
    assert m["counterparty_inn"] == 3 and m["counterparty"] == 2
    m = imp.detect_mapping(["Дата", "Сумма", "Контрагент (наименование, ИНН)", "Назначение"])
    assert "counterparty_inn" not in m and m["counterparty"] == 2


if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from scripts.seed import run as seed  # noqa: E402
from tests.test_statement_formats_d247 import FD, H, OUR, _account  # noqa: E402


def _onec(inn_in: str, inn_out: str, run: str) -> bytes:
    return f"""1CClientBankExchange
ВерсияФормата=1.03
РасчСчет={OUR}
СекцияДокумент=Платежное поручение
Номер=9{run[:3]}
Дата=01.12.2026
Сумма=1000.00
ПлательщикСчет=40702810100000000001
ПлательщикИНН={inn_in}
Плательщик1=АО "Новый клиент {run}"
ПолучательСчет={OUR}
ДатаПоступило=02.12.2026
НазначениеПлатежа=Оплата по счёту {run}
КонецДокумента
СекцияДокумент=Платежное поручение
Номер=8{run[:3]}
Дата=03.12.2026
Сумма=200.00
ПлательщикСчет={OUR}
ПолучательСчет=40702810200000000002
ПолучательИНН={inn_out}
Получатель1=ООО "Перевозчик {run}"
ДатаСписано=03.12.2026
НазначениеПлатежа=Перевозка {run}
КонецДокумента
КонецФайла
""".encode("cp1251")


def test_statement_counterparty_by_inn():
    seed()
    run = uuid.uuid4().hex[:8]
    inn_in, inn_out = _inn10(), _inn10()
    with TestClient(app_client()) as c:
        aid = _account(c, run, OUR)
        r = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": aid}, files={"file": ("kl_to_1c.txt", _onec(inn_in, inn_out, run), "text/plain")})
        assert r.status_code == 201, r.text
        b = r.json()
        rin, rout = b["rows"]
        assert (rin["counterparty_inn"], rout["counterparty_inn"]) == (inn_in, inn_out)
        assert rin["cp_match"] is None and rout["cp_match"] is None                     # в справочнике нет — экран предложит завести
        # ФД заводит клиента (решение 04.12), поставщика — как все сотрудники (ждёт утверждения КД/ЗГД)
        cl = c.post("/api/refs/clients", headers=H(FD), json={"name": f"АО Новый клиент {run}", "inn": inn_in})
        assert cl.status_code == 201, cl.text
        f = c.post("/api/refs/factories", headers=H(FD), json={"name": f"ООО Перевозчик {run}", "inn": inn_out, "country": "RU", "default_currency": "RUB"})
        assert f.status_code == 201, f.text
        assert c.post("/api/refs/clients", headers=H("observer@example.com"), json={"name": "x", "inn": _inn10()}).status_code == 403
        b = c.get(f"/api/finance/imports/{b['id']}", headers=H(FD)).json()
        rin, rout = b["rows"]
        assert rin["cp_match"]["kind"] == "client" and rin["cp_match"]["id"] == cl.json()["id"] and "client=" in rin["cp_match"]["url"]
        assert rout["cp_match"]["kind"] == "factory" and rout["cp_match"]["pending"] is True and "factory=" in rout["cp_match"]["url"]
        # проведение: ИНН хранится в операции, контрагент показывается по нему; поиск по ИНН
        r = c.post(f"/api/finance/imports/{b['id']}/confirm", headers={**H(FD), "Idempotency-Key": f"k-{run}"}, json={})
        assert r.status_code == 200, r.text
        tx = c.get(f"/api/finance/transactions?account_id={aid}&search={inn_in}", headers=H(FD)).json()["items"]
        assert len(tx) == 1 and tx[0]["counterparty_inn"] == inn_in and tx[0]["counterparty"]["name"] == f"АО Новый клиент {run}"
        card = c.get(f"/api/finance/transactions/{tx[0]['id']}", headers=H(FD)).json()
        assert card["counterparty"]["kind"] == "client"
        out = c.get(f"/api/finance/transactions?account_id={aid}&direction=out", headers=H(FD)).json()["items"][0]
        assert out["counterparty"]["kind"] == "factory"


def test_table_inn_column_and_sber_account_column():
    seed()
    run = uuid.uuid4().hex[:8]
    inn = _inn10()
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Дата", "Сумма", "Контрагент", "ИНН контрагента", "Назначение"])
    ws.append(["01.12.2026", "1500,00", f"ООО Табличный {run}", inn, f"Оплата {run}"])
    buf = io.BytesIO()
    wb.save(buf)
    with TestClient(app_client()) as c:
        aid = _account(c, run, OUR)
        r = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": aid}, files={"file": ("t.xlsx", buf.getvalue(), "application/octet-stream")})
        assert r.status_code == 201, r.text
        row = r.json()["rows"][0]
        assert row["counterparty"] == f"ООО Табличный {run}" and row["counterparty_inn"] == inn and row["cp_match"] is None
        from tests.test_statement_formats_d247 import _sber_xlsx
        r = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": aid}, files={"file": ("выписка.xlsx", _sber_xlsx(), "application/octet-stream")})
        rows = r.json()["rows"]
        assert rows[0]["counterparty_inn"] == "7707083893" and rows[1]["counterparty_inn"] == "7701000000"


def app_client():
    from app.main import app
    return app
