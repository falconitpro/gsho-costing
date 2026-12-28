"""D-345: одно поле «Выписки» — счёт определяется по номеру в файле; нет точного совпадения — выбирает человек. Данные вымышленные."""
from __future__ import annotations

import io
import os
import random
import uuid

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import Workbook  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import FinanceAccount  # noqa: E402
from app.services.finance import statement_formats as sf  # noqa: E402
from scripts.seed import run as seed  # noqa: E402
from tests.test_statement_formats_d247 import CAMT, FD, H, MT940, _account  # noqa: E402


def num(cur="810"):
    return f"40702{cur}9" + "".join(random.choices("0123456789", k=11))


def onec(*accounts, docs=()):
    head = "1CClientBankExchange\nВерсияФормата=1.03\nДатаНачала=01.12.2026\nДатаКонца=03.12.2026\n" + "".join(f"РасчСчет={a}\n" for a in accounts)
    head += "".join(f"СекцияРасчСчет\nРасчСчет={a}\nКонецРасчСчет\n" for a in accounts)
    body = "".join(f"СекцияДокумент=Платежное поручение\nНомер={n}\nДата=02.12.2026\nСумма={s}\nПлательщикСчет={p}\nПлательщик1=ООО Плательщик\nПлательщикБанк1=АО Банк-А\n"
                   f"ПолучательСчет={r}\nПолучатель1=ООО Получатель\nПолучательБанк1=АО Банк-Б\nДатаСписано=02.12.2026\nДатаПоступило=02.12.2026\nНазначениеПлатежа=Оплата\nКонецДокумента\n" for n, s, p, r in docs)
    return (head + body + "КонецФайла\n").encode("cp1251")


def xlsx(*rows):
    wb = Workbook()
    for r in rows:
        wb.active.append(list(r))
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


HEAD = ("Дата", "Номер документа", "Контрагент", "Назначение платежа", "Поступление", "Списание")
OP = ("05.12.2026", "77", "ООО Альфа", "Оплата", "1000,00", "")


def up(c, name, content, who=FD):
    r = c.post("/api/finance/imports/upload", headers=H(who), files={"file": (name, content, "application/octet-stream")})
    assert r.status_code == 201, r.text
    return r.json()["items"]


@pytest.fixture()
def c():
    seed()
    with TestClient(app) as cl:
        yield cl


def tag():
    return uuid.uuid4().hex[:8]


def test_1c_all_accounts_one_file(c):
    a, b, idle, alien, ext = num(), num(), num(), num(), num()
    ia, ib = _account(c, tag(), a), _account(c, tag(), b)
    _account(c, tag(), idle)
    items = up(c, "выписка.txt", onec(a, b, idle, alien, docs=[(1, "100.00", ext, a), (2, "40.00", b, ext), (1, "7.00", ext, alien)]))
    by = {x["number"]: x for x in items}
    assert [by[n]["status"] for n in (a, b, idle, alien)] == ["ready", "ready", "empty", "unknown"]
    assert by[a]["account_id"] == ia and by[b]["account_id"] == ib
    assert by[a]["summary"]["total"] == {"count": 1, "in": "100.00", "out": "0.00"} and by[b]["summary"]["total"]["out"] == "40.00"
    assert (by[a]["bank"], by[a]["currency"], by[a]["from"], by[a]["to"]) == ("Сбербанк", "RUB", "2026-12-01", "2026-12-03") and by[a]["company"].startswith("Компания")
    # предпросмотр ничего не проводит; подтверждение без перечня строк загружает готовые, повтор файла — «уже есть»
    assert c.get(f"/api/finance/transactions?account_id={ia}", headers=H(FD)).json()["total"] == 0
    r = c.post(f"/api/finance/imports/{by[a]['import_id']}/confirm", headers={**H(FD), "Idempotency-Key": tag()}, json={})
    assert r.json()["result"]["created"] == 1
    again = next(x for x in up(c, "снова.txt", onec(a, docs=[(1, "100.00", ext, a)])))
    assert again["summary"]["duplicate"]["count"] == 1 and again["summary"]["valid"]["count"] == 0


def test_no_account_then_created(c):
    n, ext = num(), num()
    aid = _account(c, tag(), n)
    with SessionLocal() as db:
        db.get(FinanceAccount, aid).status = "archived"
        db.commit()
    x, = up(c, "a.txt", onec(n, docs=[(5, "10.00", ext, n)]))
    assert x["status"] == "no_account" and x["bank_profile_id"] and x["legal_entity_id"] and "import_id" not in x


def test_similar_number_is_not_matched(c):
    n, ext = num(), num()
    _account(c, tag(), n)
    other = n[:-1] + str((int(n[-1]) + 1) % 10)
    x, = up(c, "a.txt", onec(other, docs=[(5, "10.00", ext, other)]))
    assert x["status"] == "unknown" and "account_id" not in x


def test_same_number_in_two_companies_asks(c):
    n, ext = num(), num()
    ids = {_account(c, tag(), n), _account(c, tag(), n)}
    x, = up(c, "a.txt", onec(n, docs=[(5, "10.00", ext, n)]))
    assert x["status"] == "choose" and set(x["options"]) == ids


def test_tables(c):
    n = num()
    aid = _account(c, tag(), n)
    x, = up(c, "t.xlsx", xlsx(("Выписка по счёту", n), HEAD, OP))
    assert (x["status"], x["account_id"], x["from"], x["summary"]["total"]["count"]) == ("ready", aid, "2026-12-05", 1)
    spaced = f"{n[:5]} {n[5:8]} {n[8]} {n[9:13]} {n[13:]}"
    assert up(c, "t.csv", f"Счёт {spaced}\n{';'.join(HEAD)}\n{';'.join(OP)}\n".encode("cp1251"))[0]["account_id"] == aid
    # номера нет или их два в шапке — выбирает человек
    assert up(c, "t.xlsx", xlsx(HEAD, OP))[0]["status"] == "choose"
    assert up(c, "t.xlsx", xlsx(("Счета", n, num()), HEAD, OP))[0]["status"] == "choose"
    # счёт контрагента в единственной строке — не наш счёт
    assert up(c, "t.xlsx", xlsx(HEAD, (*OP[:2], f"ООО Альфа {n}", *OP[3:])))[0]["status"] == "choose"
    # заголовки не распознаны — счёт известен, колонки сопоставляет человек
    y, = up(c, "t.xlsx", xlsx(("Выписка по счёту", n), ("Колонка 1", "Колонка 2"), ("а", "б")))
    assert y["status"] == "choose" and y.get("options") in ([aid], [])


def test_mt940_and_camt_several_accounts(c):
    p, q = "CN" + "".join(random.choices("0123456789", k=14)), "CN" + "".join(random.choices("0123456789", k=14))
    ia = _account(c, tag(), p, "CNY")
    body = MT940.split("{4:\n")[1].replace("-}", "")
    two = body.replace("CN12345678901234", p) + body.replace("CN12345678901234", q + "CNY").replace("250000,00", "9,00")
    x, y = up(c, "s.sta", two.encode())
    assert (x["status"], x["account_id"], x["currency"], x["summary"]["total"]) == ("ready", ia, "CNY", {"count": 2, "in": "250000.00", "out": "3800.50"})
    assert y["status"] == "unknown"
    # выбран счёт, которого в файле нет, — чужие операции на него не попадают
    r = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": _account(c, tag(), "CN99999999999999", "CNY"), "number": q}, files={"file": ("s.sta", two.encode(), "text/plain")})
    assert r.status_code == 422 and "несколько счетов" in r.text
    e, f = "DE" + "".join(random.choices("0123456789", k=20)), "DE" + "".join(random.choices("0123456789", k=20))
    ie = _account(c, tag(), e, "EUR")
    st = CAMT.split("<Stmt>")[1].split("</Stmt>")[0]
    acct = "<Stmt><Acct><Id><IBAN>{}</IBAN></Id><Ccy>EUR</Ccy><Svcr><FinInstnId><Nm>Bank</Nm></FinInstnId></Svcr></Acct>"
    xml = CAMT.replace("<Stmt>" + st + "</Stmt>", acct.format(e) + st + "</Stmt>" + acct.format(f) + st.replace("1500.00", "2.00") + "</Stmt>")
    x, y = up(c, "c.xml", xml.encode())
    assert (x["status"], x["account_id"], x["summary"]["total"]["out"]) == ("ready", ie, "1500.00") and y["status"] == "unknown"


def test_errors_and_rights(c):
    assert up(c, "e.txt", b"")[0]["status"] == "error"
    r = c.post("/api/finance/imports/upload", headers=H("manager@example.com"), files={"file": ("a.txt", b"x", "text/plain")})
    assert r.status_code in (401, 403), r.text


def test_same_account():
    n = "40702810938000012345"
    assert sf.same_account(n, n) and sf.same_account(f"044525225/{n}", n) and sf.same_account(n + "RUB", n) and sf.same_account("40702 810 9 38000012345", n)
    assert not sf.same_account(n[:-1], n) and not sf.same_account(n, n[-5:]) and not sf.same_account("", "")
    assert sf.currency_of(n) == "RUB" and sf.currency_of("DE89370400440532013000") == ""
