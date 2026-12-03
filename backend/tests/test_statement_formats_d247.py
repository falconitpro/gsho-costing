"""D-247: выписки в форматах банков — 1С (СберБизнес и др.), MT940, camt.053, XLS/HTML, двухуровневые заголовки СберБизнеса."""
from __future__ import annotations

import io
import os
import tempfile
import uuid

import pytest

from app.services.finance import statement_formats as sf

OUR = "40702810938000012345"
ONEC = f"""1CClientBankExchange
ВерсияФормата=1.03
Кодировка=Windows
Отправитель=СберБизнес
ДатаНачала=01.12.2026
ДатаКонца=03.12.2026
РасчСчет={OUR}
СекцияРасчСчет
РасчСчет={OUR}
НачальныйОстаток=100000.00
КонецРасчСчет
СекцияДокумент=Платежное поручение
Номер=512
Дата=01.12.2026
Сумма=1250000.50
ПлательщикСчет=40702810100000000001
Плательщик=ИНН 7707083893 АО "Рудник"
ПлательщикИНН=7707083893
Плательщик1=АО "Рудник"
ПолучательСчет={OUR}
Получатель1=ООО "Берг-Хаус"
ДатаПоступило=02.12.2026
НазначениеПлатежа=Аванс по договору К-RU-2026-001. В т.ч. НДС
КонецДокумента
СекцияДокумент=Платежное поручение
Номер=77
Дата=03.12.2026
Сумма=45000.00
ПлательщикСчет={OUR}
Плательщик1=ООО "Берг-Хаус"
ПолучательСчет=40702810200000000002
Получатель1=ООО "Брокер"
ПолучательИНН=7701000000
ДатаСписано=03.12.2026
НазначениеПлатежа=Оплата услуг СВХ
КонецДокумента
КонецФайла
"""

MT940 = """{1:F01BKCHCNBJAXXX0000000000}{4:
:20:STMT20261203
:25:CN12345678901234
:28C:1/1
:60F:C261201CNY100000,00
:61:2612021202C250000,00NTRFNONREF//BOC0001
:86:/ORDP/SHANDONG MINING CO/REMI/PAYMENT FOR INVOICE 7
:61:2612031203D3800,50NMSCREF77
:86:BANK CHARGES
:62F:C261203CNY346199,50
-}"""

CAMT = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt><Stmt>
<Ntry><Amt Ccy="EUR">1500.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><BookgDt><Dt>2026-12-02</Dt></BookgDt><AcctSvcrRef>EU-1</AcctSvcrRef>
<NtryDtls><TxDtls><RltdPties><Cdtr><Nm>Bauer GmbH</Nm></Cdtr></RltdPties><RmtInf><Ustrd>Invoice 55</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
</Stmt></BkToCstmrStmt></Document>"""


def test_parse_1c_direction_by_our_account():
    kind = sf.detect(ONEC.encode("cp1251"), "kl_to_1c.txt")
    assert kind == "1c"
    r = sf.parse(kind, ONEC.encode("cp1251"), OUR)
    assert not r["warnings"]
    inn, out = r["rows"]
    assert (inn["direction"], str(inn["amount"]), inn["booked_on"]) == ("in", "1250000.50", "2026-12-02")
    assert inn["counterparty"].startswith('АО "Рудник"') and "7707083893" in inn["counterparty"] and "К-RU-2026-001" in inn["purpose"]
    assert (out["direction"], str(out["amount"]), out["booked_on"]) == ("out", "45000.00", "2026-12-03") and out["counterparty"].startswith('ООО "Брокер"')
    assert inn["external_ref"] == "№ 512 от 01.12.2026, сч. …000001"
    # номер счёта в CRM не задан — берётся из файла с предупреждением; другой счёт — предупреждение
    assert "использован счёт из выписки" in sf.parse("1c", ONEC.encode("cp1251"), "")["warnings"][0]
    assert "проверьте, тот ли счёт" in sf.parse("1c", ONEC.encode("utf-8"), "40702810000000099999")["warnings"][0]


def test_parse_mt940_and_camt():
    assert sf.detect(MT940.encode(), "stmt.sta") == "mt940"
    r = sf.parse("mt940", MT940.encode(), "")["rows"]
    assert [(x["direction"], str(x["amount"]), x["currency"], x["booked_on"]) for x in r] == [("in", "250000.00", "CNY", "2026-12-02"), ("out", "3800.50", "CNY", "2026-12-03")]
    assert r[0]["counterparty"] == "SHANDONG MINING CO" and r[0]["external_ref"] == "BOC0001" and r[1]["external_ref"] == "REF77"
    assert sf.detect(CAMT.encode(), "camt.xml") == "camt053"
    c = sf.parse("camt053", CAMT.encode(), "")["rows"][0]
    assert (c["direction"], str(c["amount"]), c["currency"], c["counterparty"], c["purpose"], c["external_ref"]) == ("out", "1500.00", "EUR", "Bauer GmbH", "Invoice 55", "EU-1")
    assert sf.detect(b"date;amount\n", "x.csv") is None


if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import LegalEntity  # noqa: E402
from scripts.seed import TEST_LOGIN as GD, run as seed  # noqa: E402

H = lambda e: {"X-Dev-User": e}  # noqa: E731
FD = "fd@example.com"


def _account(c, run, number, currency="RUB"):
    with SessionLocal() as db:
        e = LegalEntity(code=f"s{run}", name=f"Компания {run}", country="RU", currency="RUB")
        db.add(e)
        db.commit()
        eid = e.id
    prof = next(x for x in c.get("/api/legal/own", headers=H(GD)).json()["items"] if x["id"] == eid)["profiles"][0]
    bank = c.post(f"/api/legal/profiles/{prof['id']}/banks", headers=H(GD), json={"title": currency, "currency": currency, "bank_name": "Сбербанк", "account": number}).json()
    a = c.post("/api/finance/accounts", headers=H(FD), json={"legal_entity_id": eid, "bank_profile_id": bank["id"]})
    assert a.status_code == 201, a.text
    return a.json()["id"]


def _sber_xlsx() -> bytes:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["ПАО Сбербанк"])
    ws.append(["Выписка операций по лицевому счету", OUR])
    ws.append([])
    ws.append(["Дата проводки", "Счет", None, "Сумма по дебету", "Сумма по кредиту", "№ документа", "ВО", "Банк (БИК и наименование)", "Назначение платежа"])
    ws.append([None, "Дебет", "Кредит", None, None, None, None, None, None])
    ws.append(["01.12.2026", f"40702810100000000001\n7707083893\nАО \"Рудник\"", OUR, None, "1 000,00", "15", "01", "044525225 ПАО Сбербанк", "Оплата по счёту 1"])
    ws.append(["02.12.2026", OUR, "40702810200000000002\n7701000000\nООО \"Брокер\"", "250,50", None, "16", "01", "044525225", "Услуги"])
    ws.append(["Итого обороты", None, None, "250,50", "1 000,00"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_import_api_all_formats():
    seed()
    run = uuid.uuid4().hex[:8]
    with TestClient(app) as c:
        aid = _account(c, run, OUR)
        r = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": aid}, files={"file": ("kl_to_1c.txt", ONEC.encode("cp1251"), "text/plain")})
        assert r.status_code == 201, r.text
        b = r.json()
        assert b["mapping"]["format"].startswith("1С") and b["rows_valid"] == 2 and b["totals"] == {"in": "1250000.50", "out": "45000.00"}
        # СберБизнес Excel: двухуровневый заголовок, контрагент — из колонки счёта другой стороны
        r = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": aid}, files={"file": ("выписка.xlsx", _sber_xlsx(), "application/octet-stream")})
        assert r.status_code == 201, r.text
        rows = r.json()["rows"]
        assert [(x["direction"], x["amount"]) for x in rows] == [("in", "1000.00"), ("out", "250.50")]
        assert rows[0]["counterparty"] == 'АО "Рудник"' and rows[1]["counterparty"] == 'ООО "Брокер"' and rows[0]["external_ref"] == "15"
        # «Excel» в виде HTML-таблицы
        html = ("<html><body><table><tr><th>Дата</th><th>Сумма</th><th>Назначение</th></tr>"
                "<tr><td>01.12.2026</td><td>-500,00</td><td>Комиссия</td></tr></table></body></html>").encode("cp1251")
        r = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": aid}, files={"file": ("statement.xls", html, "application/vnd.ms-excel")})
        assert r.status_code == 201, r.text
        assert [(x["direction"], x["amount"], x["purpose"]) for x in r.json()["rows"]] == [("out", "500.00", "Комиссия")]
        # PDF — понятная подсказка
        r = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": aid}, files={"file": ("v.pdf", b"%PDF-1.4", "application/pdf")})
        assert r.status_code == 422 and "1С" in r.json()["detail"]
        # MT940 на счёт в CNY
        cny = _account(c, run + "c", "CN12345678901234", "CNY")
        r = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": cny}, files={"file": ("stmt.sta", MT940.encode(), "text/plain")})
        assert r.status_code == 201, r.text
        assert r.json()["rows_valid"] == 2 and r.json()["mapping"]["format"].startswith("MT940")
