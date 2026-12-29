"""D-263: договор из назначения платежа банковской выписки — распознавание, сверка с реестром, решения по строке,
внесение «не подтверждён» при проведении, напоминания (3 рабочих дня — ответственному, 7 — ЗГД), подтверждение; роль «Бухгалтер»."""
from __future__ import annotations

import os
import tempfile
import uuid
from datetime import date, timedelta

import pytest

from app.services.finance import contract_refs as crf


def test_parse_and_norm():
    p = crf.parse("Оплата по договору № 45-П от 14.03.2026 за ковш. В т.ч. НДС 20%")
    assert (p["number"], p["on"]) == ("45-П", "2026-03-14")
    assert crf.parse("Аванс по договору поставки №12/24 от 01.02.24")["number"] == "12/24"
    assert crf.parse("Аванс по договору поставки №12/24 от 01.02.24")["on"] == "2024-02-01"
    assert crf.parse("Оплата по дог. К-RU-2026-001 по счёту 15")["number"] == "К-RU-2026-001"
    assert crf.parse("по контракту 2026-CN-15")["number"] == "2026-CN-15"
    assert crf.parse("Оплата за ковш по спец. № 3 к дог. № 45-П")["number"] == "45-П"
    assert crf.parse("Оплата по договору от 5 марта 2026 г.") == {"number": "", "on": "2026-03-05", "raw": "договору от 5 марта 2026"}
    assert crf.parse("Оплата по счёту № 123 от 01.12.2026") is None                 # счёт — не договор
    assert crf.parse("Налог на прибыль, КБК 18210101011011000110, по договору 5") is None
    assert crf.parse("Договор") is None and crf.parse("") is None
    assert crf.norm("№ 45-П") == crf.norm("45/п") and crf.norm("К-1") == crf.norm("K 1") and crf.norm("45 Р") == crf.norm("45-p")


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

ACC, PAY, LAW = "accountant@example.com", "payroll@example.com", "lawyer@example.com"


def _doc(num: str, inn: str, amount: str, purpose: str, payer: bool = True) -> str:
    if payer:   # поступление от контрагента
        return f"""СекцияДокумент=Платежное поручение
Номер={num}
Дата=01.12.2026
Сумма={amount}
ПлательщикСчет=40702810100000000001
ПлательщикИНН={inn}
Плательщик1=АО "Контрагент {inn}"
ПолучательСчет={OUR}
ДатаПоступило=02.12.2026
НазначениеПлатежа={purpose}
КонецДокумента
"""
    return f"""СекцияДокумент=Платежное поручение
Номер={num}
Дата=02.12.2026
Сумма={amount}
ПлательщикСчет={OUR}
ПолучательСчет=40702810200000000002
ПолучательИНН={inn}
Получатель1=ООО "Поставщик {inn}"
ДатаСписано=02.12.2026
НазначениеПлатежа={purpose}
КонецДокумента
"""


def _file(docs: list[str]) -> bytes:
    return ("1CClientBankExchange\nВерсияФормата=1.03\n" + f"РасчСчет={OUR}\n" + "".join(docs) + "КонецФайла\n").encode("cp1251")


def test_statement_contract_flow():
    seed()
    run = uuid.uuid4().hex[:5] + "7"   # номер договора без единой цифры не распознаётся
    inn_a, inn_b, inn_c = _inn10(), _inn10(), _inn10()
    with TestClient(app) as c:
        aid = _account(c, run, OUR)
        # в реестре уже есть договор с контрагентом A: № 45-П от 14.03.2026
        ex = c.post("/api/legal/contracts", headers=H(GD), json={"kind": "client_supply", "cp_kind": "other", "cp_name": "АО А", "cp_inn": inn_a,
                                                                "cp_number": f"45-П{run}", "signed_on": "2026-03-14"})
        assert ex.status_code == 201, ex.text
        exid = ex.json()["id"]
        docs = [_doc("1", inn_a, "1000.00", f"Оплата по договору № 45-п{run} от 14.03.2026"),                 # найден точно (регистр не важен)
                _doc("2", inn_b, "2000.00", f"Аванс по договору № 77/{run} от 01.11.2026"),                   # нет в реестре → «Позже»
                _doc("3", inn_b, "3000.00", f"Доплата по дог. 77/{run}"),                                     # та же ссылка — тот же договор
                _doc("4", inn_c, "400.00", f"Перевозка по контракту ТЭ-{run} от 10.10.2026", payer=False),    # внесут сейчас
                _doc("5", inn_c, "50.00", f"Возврат по соглашению {run}9", payer=False),                      # «Это не договор»
                _doc("6", inn_a, "60.00", "Оплата по счёту № 5 от 01.12.2026")]                               # ссылки нет
        r = c.post("/api/finance/imports/preview", headers=H(ACC), data={"account_id": aid}, files={"file": ("kl_to_1c.txt", _file(docs), "text/plain")})
        assert r.status_code == 201, r.text      # бухгалтер грузит выписку (D-263)
        b = r.json()
        rows = {x["n"]: x for x in b["rows"]}
        assert rows[1]["contract"]["status"] == "found" and rows[1]["contract"]["contract"]["id"] == exid
        assert rows[2]["contract"]["status"] == "missing" and rows[2]["contract"]["ref"]["number"] == f"77/{run}"
        assert rows[4]["contract"]["status"] == "missing" and "contract" not in rows[6]
        # решения по строкам
        assert c.post(f"/api/finance/imports/{b['id']}/rows/2/contract", headers=H(ACC), json={"action": "later"}).status_code == 200
        r = c.post(f"/api/finance/imports/{b['id']}/rows/5/contract", headers=H(ACC), json={"action": "not_contract"})
        assert r.status_code == 200 and {x["n"]: x for x in r.json()["rows"]}[5]["contract"]["choice"] == "not_contract"
        r = c.post(f"/api/finance/imports/{b['id']}/rows/4/contract/create", headers=H(ACC),
                   data={"kind": "logistics", "subject": "Перевозка ковша"}, files={"file": ("скан.pdf", b"%PDF-1.4 scan", "application/pdf")})
        assert r.status_code == 200, r.text
        cc = r.json()["created_contract"]
        assert cc["new"] and cc["cp_number"] == f"ТЭ-{run}"
        # бухгалтер — ответственный (поставщик, выписку грузил он): данные и скан есть — подтверждён сразу
        assert cc["unconfirmed"] is False
        assert c.post("/api/finance/imports/preview", headers=H("observer@example.com"), data={"account_id": aid},
                      files={"file": ("kl_to_1c.txt", _file(docs), "text/plain")}).status_code == 403
        # проведение
        r = c.post(f"/api/finance/imports/{b['id']}/confirm", headers={**H(ACC), "Idempotency-Key": f"k-{run}"}, json={})
        assert r.status_code == 200, r.text
        reg = r.json()["result"]["contracts_registered"]
        assert [x["number"] for x in reg] == [f"77/{run}"]                        # один договор на две строки
        txs = c.get(f"/api/finance/transactions?account_id={aid}", headers=H(FD)).json()["items"]
        by_amount = {t["amount"]: t for t in txs}
        assert by_amount["1000.00"]["contract"]["id"] == exid
        assert by_amount["2000.00"]["contract"]["id"] == by_amount["3000.00"]["contract"]["id"] and by_amount["2000.00"]["contract"]["unconfirmed"]
        assert by_amount["400.00"]["contract"]["id"] == cc["id"] and by_amount["50.00"]["contract"] is None and by_amount["60.00"]["contract"] is None
        uid = by_amount["2000.00"]["contract"]["id"]
        k = c.get(f"/api/legal/contracts/{uid}", headers=H(ACC)).json()                 # бухгалтер видит договор из выписки
        assert k["unconfirmed"] and k["status"] == "active" and k["source"] == "bank_statement" and k["finance_url"] is None
        assert "подписанный скан" in k["confirm_missing"] and len(k["statement_payments"]) == 2
        # «Мои задачи» ответственного (выписку грузил бухгалтер — он и ответственный: контрагент не клиент)
        tasks = c.get("/api/tasks/my", headers=H(ACC)).json()
        assert any(t["kind"] == "contract_unconfirmed" and uid in t["url"] for t in tasks)
        # подтверждение: не хватает данных — 422; бухгалтер дозаполняет и прикладывает скан; подтверждает юрист
        assert c.post(f"/api/legal/contracts/{uid}/confirm", headers=H(LAW)).status_code == 422
        assert c.put(f"/api/legal/contracts/{uid}", headers=H(ACC), json={"subject": "Поставка ковша", "signed_on": "2026-11-01"}).status_code == 200
        assert c.post(f"/api/legal/contracts/{uid}/files", headers=H(ACC), data={"kind": "signed_scan"},
                      files={"file": ("d.pdf", b"%PDF-1.4", "application/pdf")}).status_code == 201
        assert c.post(f"/api/legal/contracts/{uid}/confirm", headers=H("manager@example.com")).status_code in (403, 404)
        r = c.post(f"/api/legal/contracts/{uid}/confirm", headers=H(LAW))
        assert r.status_code == 200, r.text
        assert r.json()["unconfirmed"] is False
        assert not any(uid in t["url"] for t in c.get("/api/tasks/my", headers=H(ACC)).json() if t.get("kind") == "contract_unconfirmed")


def test_reminders_and_projection():
    seed()
    from app.db import SessionLocal
    from app.models import NotificationLog as Notification, User
    from app.services.finance.obligations import eligible
    with SessionLocal() as db:
        u = db.query(User).filter(User.email == ACC).one()
        gd = db.query(User).filter(User.email == GD).one()
        c, new = crf.register(db, u.id, inn=_inn10(), cp_name="ООО Тест", direction="expense", number=f"R-{uuid.uuid4().hex[:5]}", on=date(2026, 11, 2),
                              own_entity_id=None)
        assert new and c.unconfirmed and c.curator_id == u.id
        c.payment_terms = [{"no": 1, "share_pct": 100, "event": "contract", "offset_days": 5, "offset_kind": "calendar"}]
        assert not eligible(c)                                                # не в платёжном календаре, пока не подтверждён
        c.unconfirmed_since = date(2026, 12, 1)   # вторник
        db.commit()
        n0 = db.query(Notification).filter(Notification.user_id == u.id, Notification.channel == "app").count()
        crf.check_unconfirmed(db, date(2026, 12, 3)); db.flush()                          # 2 рабочих дня — рано
        assert db.query(Notification).filter(Notification.user_id == u.id, Notification.channel == "app").count() == n0
        crf.check_unconfirmed(db, date(2026, 12, 4)); db.flush()                          # 3 рабочих дня — напоминание ответственному
        assert db.query(Notification).filter(Notification.user_id == u.id, Notification.channel == "app").count() == n0 + 1
        crf.check_unconfirmed(db, date(2026, 12, 7)); db.flush()                          # следующий рабочий день — без повтора
        assert db.query(Notification).filter(Notification.user_id == u.id, Notification.channel == "app").count() == n0 + 1
        for x in db.query(Notification).filter(Notification.user_id == u.id, Notification.read_at.is_(None)).all():   # прочитал, но не сделал
            x.read_at, x.status = x.at, "read"
        db.flush()
        crf.check_unconfirmed(db, date(2026, 12, 8)); db.flush()                          # через 2 рабочих дня — повтор
        assert db.query(Notification).filter(Notification.user_id == u.id, Notification.channel == "app").count() == n0 + 2
        g0 = db.query(Notification).filter(Notification.user_id == gd.id, Notification.channel == "app").count()
        crf.check_unconfirmed(db, date(2026, 12, 10)); db.flush()                         # 7 рабочих дней — ЗГД
        crf.check_unconfirmed(db, date(2026, 12, 11)); db.flush()
        assert db.query(Notification).filter(Notification.user_id == gd.id, Notification.channel == "app").count() == g0 + 1
        db.commit()
        crf.confirm(db, c, gd.id)
        assert eligible(c)
        db.rollback()


def test_payroll_and_accountant_rights():
    seed()
    from app.core.roles import Role, effective_perms
    for r in (Role.ACCOUNTANT, Role.PAYROLL):
        p = effective_perms([r])
        assert p["finance_section"] >= 1 and p["execution_payments"] == 2
    assert effective_perms([Role.ACCOUNTANT])["cost"] == 0 and effective_perms([Role.ACCOUNTANT])["price"] == 0
    with TestClient(app) as c:
        assert c.get("/api/finance/meta", headers=H(PAY)).status_code == 200
        r = c.post("/api/refs/clients", headers=H(ACC), json={"name": f"ООО Бух {uuid.uuid4().hex[:4]}", "inn": _inn10()})
        assert r.status_code == 201, r.text
        w = c.get("/api/workplace", headers=H(ACC))
        assert w.status_code == 200
