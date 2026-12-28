"""D-346: карточки контрагентов из выписок, иностранные контрагенты {VO…}, заполнение реквизитов по ИНН. Данные вымышленные."""
from __future__ import annotations

import os
import random
import uuid

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

from app import adapters  # noqa: E402
from app.adapters.company_registry import RegistryUnavailable, inn_valid  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Client, Counterparty, Factory, FinanceTransaction, LegalEntity, RegistryFill  # noqa: E402
from app.services import counterparty_autofill as auto  # noqa: E402
from app.services.finance import counterparties as cps  # noqa: E402
from scripts.seed import run as seed  # noqa: E402
from tests.test_statement_formats_d247 import FD, GD, H, _account  # noqa: E402
from tests.test_statement_upload_d345 import num, up  # noqa: E402


def inn(n=10):
    while True:
        s = "99" + "".join(random.choices("0123456789", k=n - 2))
        if inn_valid(s):
            return s


def tag():
    return uuid.uuid4().hex[:8]


@pytest.fixture()
def c():
    seed()
    with SessionLocal() as db:   # хвосты других прогонов не мешают очереди
        db.execute(delete(RegistryFill))
        db.commit()
    with TestClient(app) as cl:
        yield cl


def stmt(acc, *docs):
    """docs: (направление, наименование, ИНН, назначение, сумма)."""
    s = f"1CClientBankExchange\nВерсияФормата=1.03\nДатаНачала=01.12.2026\nДатаКонца=03.12.2026\nРасчСчет={acc}\nСекцияРасчСчет\nРасчСчет={acc}\nКонецРасчСчет\n"
    for d, name, code, purpose, amount in docs:   # счёт случайный: короткие номера других тестов бывают счетами компаний группы
        our, their = ("Получатель", "Плательщик") if d == "in" else ("Плательщик", "Получатель")
        s += (f"СекцияДокумент=Платежное поручение\nНомер={random.randint(1, 10**6)}\nДата=02.12.2026\nСумма={amount}\n{our}Счет={acc}\n{our}1=ООО Свои\n"
              f"{their}Счет=407028109{random.randint(10**10, 10**11 - 1)}\n{their}1={name}\n{their}ИНН={code}\n{their}КПП=770101001\n{their}Банк1=АО Тест-Банк\n{their}БИК=044525999\n{their}Корсчет=30101810000000000999\n"
              f"Дата{'Поступило' if d == 'in' else 'Списано'}=02.12.2026\nНазначениеПлатежа={purpose}\nКонецДокумента\n")
    return (s + "КонецФайла\n").encode("cp1251")


def load(c, *docs):
    acc = num()
    _account(c, tag(), acc)
    it = up(c, "в.txt", stmt(acc, *docs))[0]
    imp = c.get(f"/api/finance/imports/{it['import_id']}", headers=H(FD)).json()
    r = c.post(f"/api/finance/imports/{it['import_id']}/confirm", headers={**H(FD), "Idempotency-Key": tag()}, json={"rows": [x["n"] for x in imp["rows"]]})
    assert r.status_code == 200, r.text
    return imp, r.json()


def card(code):
    with SessionLocal() as db:
        return db.scalar(select(Counterparty).where(Counterparty.inn == code))


def test_cards_after_confirm_only(c):
    a, buyer, person = inn(), inn(), inn(12)
    docs = [("out", f"ООО Перевозка {a}", a, "Оплата за перевозку груза", "10.00"), ("out", f"ООО Перевозка {a}", a, "Транспортные услуги", "11.00"),
            ("in", f"АО Рудник {buyer} Р/С 40702810900000000003 в Банк ВТБ (ПАО)", buyer, "Аванс за оборудование", "12.00"),
            ("out", "Иванов Иван Иванович", person, "Под отчет", "13.00"), ("out", "Петров Пётр", "000000000000", "Выплата", "14.00")]
    acc = num()
    _account(c, tag(), acc)
    it = up(c, "в.txt", stmt(acc, *docs))[0]
    assert card(a) is None   # предпросмотр ничего не создаёт
    imp = c.get(f"/api/finance/imports/{it['import_id']}", headers=H(FD)).json()
    assert [r["cp_skip"] for r in imp["rows"]] == ["", "", "", "person", "no_inn"] and "cp_bank" not in imp["rows"][0]
    r = c.post(f"/api/finance/imports/{it['import_id']}/confirm", headers={**H(FD), "Idempotency-Key": tag()}, json={"rows": [1, 2, 3, 4, 5]}).json()
    assert len(r["result"]["counterparties_created"]) == 2
    x, y = card(a), card(buyer)
    assert (x.group, x.source, x.needs_review, x.suggested_kind, x.kpp) == ("carrier", "statement", True, "", "770101001")
    acc = x.bank_details["account"]
    assert len(acc) == 20 and x.bank_details == {"bank": "АО Тест-Банк", "bik": "044525999", "corr_account": "30101810000000000999", "account": acc}
    assert y.name == f"АО Рудник {buyer}" and y.suggested_kind == "client" and y.group != "bank"
    assert card(person) is None and card("000000000000") is None
    _, again = load(c, *docs)
    assert again["result"]["counterparties_created"] == []


def test_foreign_from_vo(c):
    t, mid = tag(), inn()
    tax = "0" + "".join(random.choices("123456789", k=13))
    p = f'{{VO11100}} Предоплата за товар. Получатель ООО "Заря {t}", р/с 1340000{tax[:9]}, INN {tax}. НДС не облагается'
    p2 = f'{{VO21200}} р/с 1110002{tax[:9]}, SWIFT ABCDKG22XXX, beneficiary ОсОО "Ветер {t}", за транспортные услуги'
    imp, r = load(c, ("out", 'ОАО "Промежуточный банк"', mid, p, "10.00"), ("out", 'ОАО "Промежуточный банк"', mid, p, "11.00"),
                  ("out", "MIDDLE BANK CJSC", mid, p2, "12.00"), ("out", "MIDDLE BANK CJSC", mid, "{VO21200} перевод", "13.00"))
    assert [x["cp_payee"] for x in imp["rows"]] == [f'ООО "Заря {t}"'] * 2 + [f'ОсОО "Ветер {t}"', ""] and imp["rows"][3]["cp_skip"] == "fx"
    assert len(r["result"]["counterparties_created"]) == 2 and card(mid) is None   # банк-посредник карточку не получает
    with SessionLocal() as db:
        z = db.scalar(select(Counterparty).where(Counterparty.tax_number == tax))
        v = db.scalar(select(Counterparty).where(Counterparty.name == f'ОсОО "Ветер {t}"'))
        assert z.is_foreign and z.inn == "" and z.needs_review and z.bank_details["account"] == f"1340000{tax[:9]}"
        assert v.is_foreign and v.group == "carrier" and v.bank_details["swift"] == "ABCDKG22XXX"
        assert db.scalar(select(RegistryFill).where(RegistryFill.owner_id.in_([z.id, v.id]))) is None
        zid = z.id
    m = c.get(f"/api/finance/imports/{imp['id']}", headers=H(FD)).json()["rows"]
    assert m[0]["cp_match"]["id"] == zid and m[0]["cp_match"]["foreign"] and m[3]["cp_match"] is None
    d = c.get(f"/api/refs/counterparties/{zid}", headers=H(GD)).json()
    assert c.put(f"/api/refs/counterparties/{zid}", headers=H(GD), json={**d, "inn": inn()}).status_code == 422
    assert c.put(f"/api/refs/counterparties/{zid}", headers=H(GD), json={**d, "name": f"Заря-новая {t}"}).json()["needs_review"] is False
    _, r = load(c, ("out", 'ОАО "Промежуточный банк"', mid, p, "20.00"))
    assert r["result"]["counterparties_created"] == []   # переименованная карточка узнаётся по налоговому номеру
    assert c.post(f"/api/refs/counterparties/{zid}/convert", headers=H(GD), json={"to": "client"}).status_code == 422
    n = c.post(f"/api/refs/counterparties/{zid}/convert", headers=H(GD), json={"to": "factory"})
    assert n.status_code == 200, n.text
    with SessionLocal() as db:
        f = db.get(Factory, n.json()["id"])
        assert f.uscc == tax and f.bank_details["account"].startswith("1340000") and not f.inn


def test_foreign_group_company_has_no_card(c):
    t = tag()
    with SessionLocal() as db:
        e = LegalEntity(code=t[:8], name=f'ООО "Группа {t}"')
        db.add(e)
        db.commit()
        rows = [{"counterparty": "BANK", "counterparty_inn": "", "direction": "out", "purpose": f'{{VO11100}} Получатель ООО "Группа {t}", р/с 1340000000000001'}]
        try:
            assert auto.create_from_rows(db, None, rows) == []
            assert cps.resolve(db, rows)[0]["match"]["kind"] == "own"
        finally:
            db.rollback()
            db.delete(db.get(LegalEntity, e.id))
            db.commit()


def test_backfill_old_statements(c):
    a, t = inn(), tag()
    load(c, ("out", f"ООО Старое {a}", a, "Аренда офиса", "10.00"), ("out", "BANK X", inn(), f'{{VO21200}} beneficiary Old {t} LLC, invoice 1', "11.00"))
    with SessionLocal() as db:
        db.execute(delete(Counterparty).where((Counterparty.inn == a) | (Counterparty.name == f"Old {t} LLC")))   # как будто загружено до обновления
        db.commit()
        assert auto.backfill(db) >= 2
        db.commit()
        assert auto.backfill(db) == 0
        assert db.scalar(select(Counterparty).where(Counterparty.name == f"Old {t} LLC")).is_foreign
        assert db.scalar(select(Counterparty).where(Counterparty.inn == a)).group == "lease"


class _Reg:
    name = "test"

    def __init__(self, data=None, error=""):
        self.data, self.error, self.calls = data or {}, error, 0

    def find_by_inn(self, code):
        self.calls += 1
        if self.error:
            raise RegistryUnavailable(self.error)
        return [type("P", (), {"as_dict": lambda s, d=d: d})() for d in self.data.get(code, [])]


def _found(code, **kw):
    return {"inn": code, "name": "ООО Реестр", "full_name": "Общество Реестр", "kpp": "770201001", "ogrn": "1027700000000", "address": "г Москва", "director": "Сидоров С.С.",
            "status": "ACTIVE", "okved": "49.41", "source": "dadata", "raw": {"branch_type": "MAIN"}, **kw}


def test_registry_fill_only_empty(c, monkeypatch):
    a, b, gone = inn(), inn(), inn()
    load(c, ("out", f"ООО Из выписки {a}", a, "Аренда", "1.00"), ("out", f"ООО Нет {gone}", gone, "Аренда", "2.00"))
    with SessionLocal() as db:
        cl = Client(name=f"Клиент {b}", inn=b, address="Адрес вручную")
        db.add(cl)
        db.commit()
        cid = cl.id
        auto.enqueue_missing(db)
        db.commit()
    codes = (a, b, gone)
    with SessionLocal() as db:
        db.execute(delete(RegistryFill).where(RegistryFill.inn.notin_(codes)))
        db.commit()
    down = _Reg(error="капча")
    monkeypatch.setattr(adapters, "company_registry", lambda *a, **k: down)
    assert auto.drain() == 0 and down.calls == 1 and auto.drain() == 0 and down.calls == 1   # сбой — вся очередь ждёт
    with SessionLocal() as db:
        for q in db.scalars(select(RegistryFill)).all():
            q.next_at = None
        db.commit()
    monkeypatch.setattr(adapters, "company_registry", lambda *x, **k: _Reg({a: [_found(a, kpp="1", raw={"branch_type": "BRANCH"}), _found(a)], b: [_found(b)]}))
    assert auto.drain() == 3
    x = card(a)
    assert (x.name, x.full_name, x.kpp, x.ogrn, x.okved, x.needs_review) == ("ООО Реестр", "Общество Реестр", "770101001", "1027700000000", "49.41", True)
    with SessionLocal() as db:
        cl = db.get(Client, cid)
        assert cl.address == "Адрес вручную" and cl.name == f"Клиент {b}" and cl.ogrn == "1027700000000" and cl.registry_checked_at
        assert db.scalar(select(RegistryFill.status).where(RegistryFill.inn == gone)) == "not_found"


def test_review_and_convert(c):
    a, b = inn(), inn()
    load(c, ("in", f"АО Покупатель {a}", a, "Аванс", "1.00"), ("out", f"ООО Завод {b}", b, "За запчасти", "2.00"))
    r = c.get("/api/refs/counterparties?review=true", headers=H(GD)).json()
    assert r["review_count"] >= 2 and all(x["needs_review"] for x in r["items"])
    assert c.post(f"/api/refs/counterparties/{card(b).id}/reviewed", headers=H(GD), json={}).json()["needs_review"] is False
    old = card(a).id
    n = c.post(f"/api/refs/counterparties/{old}/convert", headers=H(GD), json={"to": "client"})
    assert n.status_code == 200, n.text
    with SessionLocal() as db:
        cl = db.get(Client, n.json()["id"])
        assert cl.inn == a and cl.requisites[0]["bik"] == "044525999" and db.get(Counterparty, old).is_active is False
        tx = db.scalar(select(FinanceTransaction).where(FinanceTransaction.counterparty_inn == a))
        assert cps.resolve(db, [{"counterparty": "", "counterparty_inn": a, "direction": tx.direction}])[0]["match"]["kind"] == "client"
    assert c.post(f"/api/refs/counterparties/{old}/archive?active=true", headers=H(GD)).status_code == 409   # ИНН уже у клиента
    f = c.post(f"/api/refs/counterparties/{card(b).id}/convert", headers=H(GD), json={"to": "factory"})
    assert f.status_code == 200, f.text


def test_supplier_type_both_ways(c):
    a = inn()
    load(c, ("out", f"ООО Запчасть {a}", a, "За запчасти", "2.00"))
    cid = card(a).id
    conv = lambda k: c.post(f"/api/refs/counterparties/{cid}/convert", headers=H(GD), json={"to": "factory", "supplies": k})   # noqa: E731
    assert conv([]).status_code == 422
    fid = conv(["parts"]).json()["id"]
    with SessionLocal() as db:
        f = db.get(Factory, fid)
        assert f.supplies == ["parts"] and f.bank_details["bik"] == "044525999"
        f.contacts = [{"name": "Пётр", "email": "p@example.com", "primary": True}]
        db.commit()
    back = c.post(f"/api/refs/counterparties/from-factory/{fid}", headers=H(GD), json={"group": "parts_supplier"})
    assert back.status_code == 200 and back.json()["id"] == cid, back.text
    assert fid not in [n["id"] for n in c.get("/api/refs/factory-changes", headers=H(GD)).json()["new"]]
    x = card(a)
    assert x.is_active and x.group == "parts_supplier" and x.email == "p@example.com" and x.bank_details["bik"] == "044525999"
    with SessionLocal() as db:
        assert cps.resolve(db, [{"counterparty": "", "counterparty_inn": a, "direction": "out"}])[0]["match"]["kind"] == "other"   # архивный поставщик не перекрывает
    d = c.get(f"/api/refs/counterparties/{cid}", headers=H(GD)).json()
    assert c.put(f"/api/refs/counterparties/{cid}", headers=H(GD), json={**d, "comment": "x"}).status_code == 200
    f = c.get(f"/api/refs/factories/{fid}", headers=H(GD)).json()
    assert c.put(f"/api/refs/factories/{fid}", headers=H(GD), json={**f, "is_active": True}).status_code == 409
    again = conv(["gsho", "parts"])
    assert again.status_code == 200 and again.json()["id"] == fid   # вернулась прежняя карточка
    with SessionLocal() as db:
        f = db.get(Factory, fid)
        assert f.is_active and f.supplies == ["gsho", "parts"] and f.contacts[0]["name"] == "Пётр"


def test_used_supplier_stays(c):
    from app.models import EquipmentModel
    with SessionLocal() as db:
        f = Factory(name=f"Завод {tag()}", supplies=["gsho"])
        db.add(f)
        db.flush()
        db.add(EquipmentModel(factory_id=f.id, machine_type="LHD", model=tag()))
        db.commit()
        fid = f.id
    r = c.post(f"/api/refs/counterparties/from-factory/{fid}", headers=H(GD), json={"group": "other"})
    assert r.status_code == 409 and "каталоге" in r.json()["detail"]
