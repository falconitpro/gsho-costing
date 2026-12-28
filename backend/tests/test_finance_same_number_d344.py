"""D-344: одинаковый номер платёжки — не признак дубля. Импорт, автозагрузка, ручное проведение."""
from __future__ import annotations

import os
import uuid
from decimal import Decimal

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.services.finance import bank_sync as bs  # noqa: E402
from scripts.seed import run as seed  # noqa: E402
from tests.test_statement_formats_d247 import FD, H, OUR, _account  # noqa: E402

HEAD = "Дата;Номер документа;Контрагент;Назначение платежа;Поступление;Списание\n"
A = "05.12.2026;77;ООО Альфа;Оплата по счёту 1;1000,00;\n"
B = "05.12.2026;77;ООО Бета;Оплата по счёту 2;2500,00;\n"
FEE = "06.12.2026;;Банк;Комиссия за платёж;;50,00\n"
FEE_N = "06.12.2026;900;Банк;Комиссия за платёж;;30,00\n"


def KH(tag=""):
    return {**H(FD), "Idempotency-Key": f"d344-{tag}-{uuid.uuid4().hex}"}


def _preview(c, aid, body, head=HEAD):
    r = c.post("/api/finance/imports/preview", headers=H(FD), data={"account_id": aid}, files={"file": ("v.csv", (head + body).encode("cp1251"), "text/csv")})
    assert r.status_code == 201, r.text
    return r.json()


def _confirm(c, p, rows=None):
    return c.post(f"/api/finance/imports/{p['id']}/confirm", headers=KH(), json={} if rows is None else {"rows": rows})


def _st(p):
    return [x["status"] for x in p["rows"]]


def _amounts(c, aid):
    return sorted(Decimal(t["amount"]) for t in c.get(f"/api/finance/transactions?account_id={aid}", headers=H(FD)).json()["items"])


@pytest.fixture()
def acc():
    seed()
    with TestClient(app) as c:
        yield c, _account(c, uuid.uuid4().hex[:8], OUR)


def test_same_number_other_amount_loads_in_one_file_and_later(acc):
    c, aid = acc
    p = _preview(c, aid, A + B)
    assert _st(p) == ["valid", "valid"] and p["summary"]["total"] == {"count": 2, "in": "3500.00", "out": "0.00"}
    assert _confirm(c, p).json()["result"]["created"] == 2
    later = _preview(c, aid, A.replace("1000,00", "1700,00") + A)   # следующая выписка: тот же номер, другая сумма + уже загруженная
    assert _st(later) == ["valid", "duplicate"]
    assert _confirm(c, later).json()["result"]["created"] == 1
    assert _amounts(c, aid) == [1000, 1700, 2500]


def test_identical_rows_all_load_and_reload_adds_nothing(acc):
    c, aid = acc
    p = _preview(c, aid, FEE)
    _confirm(c, p)
    p = _preview(c, aid, FEE * 3 + FEE_N * 2)                        # одна из трёх одинаковых уже проведена
    assert _st(p) == ["duplicate", "valid", "valid", "valid", "valid"]
    assert _confirm(c, p).json()["result"]["created"] == 4
    again = _preview(c, aid, FEE * 3 + FEE_N * 2)
    assert set(_st(again)) == {"duplicate"}
    assert _confirm(c, again).json()["result"]["created"] == 0
    assert _amounts(c, aid) == [30, 30, 50, 50, 50]


def test_possible_duplicate_only_by_explicit_choice(acc):
    c, aid = acc
    _confirm(c, _preview(c, aid, A))
    p = _preview(c, aid, A.replace("05.12", "08.12") + B)
    assert _st(p) == ["review", "valid"] and p["rows_review"] == 1
    assert "05.12.2026" in p["rows"][0]["reason"] and "дата" in p["rows"][0]["reason"]
    done = _confirm(c, p).json()["result"]                          # без выбора строк — только «к загрузке»
    assert done["created"] == 1 and done["undecided"] == 1
    p = _preview(c, aid, A.replace("05.12", "08.12"))
    done = _confirm(c, p, [p["rows"][0]["n"]]).json()["result"]
    assert done["created"] == 1 and done["approved_review"] == [p["rows"][0]["n"]]
    assert _amounts(c, aid) == [1000, 1000, 2500]


def test_other_format_of_number_is_not_loaded_twice(acc):
    c, aid = acc
    _confirm(c, _preview(c, aid, A.replace(";77;", ";№ 77 от 05.12.2026, сч. …000001;")))
    p = _preview(c, aid, A)
    assert _st(p) == ["review"] and "запись номера" in p["rows"][0]["reason"]


def test_two_open_previews(acc):
    """Два предпросмотра открыты сразу: проведённое первым второй не повторяет, похожее — возвращает на решение."""
    c, aid = acc
    p1, p2, p3 = _preview(c, aid, A), _preview(c, aid, A), _preview(c, aid, A.replace("ООО Альфа", "ООО Гамма"))
    assert _confirm(c, p1).json()["result"]["created"] == 1
    assert _confirm(c, p2).json()["result"]["created"] == 0 and _amounts(c, aid) == [1000]
    r = _confirm(c, p3)
    assert r.status_code == 409 and "контрагент" in r.json()["detail"] and _amounts(c, aid) == [1000]


def test_manual_post_warns_and_can_be_forced(acc):
    c, aid = acc
    _confirm(c, _preview(c, aid, A))

    def draft(amount):
        r = c.post("/api/finance/transactions", headers=KH(), json={"account_id": aid, "direction": "in", "amount": amount, "currency": "RUB",
                                                                  "booked_at": "2026-12-09T12:00:00+03:00", "external_ref": "77"})
        assert r.status_code in (200, 201), r.text
        return r.json()["id"]
    assert c.post(f"/api/finance/transactions/{draft('1200.00')}/post", headers=KH(), json={}).status_code == 200   # другая сумма
    t = draft("1000.00")
    r = c.post(f"/api/finance/transactions/{t}/post", headers=KH(), json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "possible_duplicate"
    assert c.post(f"/api/finance/transactions/{t}/post?force=true", headers=KH(), json={}).json()["status"] == "posted"


def test_1c_own_transfer_written_twice():
    from app.services.finance import statement_formats as sf
    doc = ("СекцияДокумент=Платежное поручение\nНомер={n}\nДата=05.12.2026\nСумма=100.00\nПлательщикСчет=" + OUR + "\nПолучательСчет={to}\n"
           "ДатаСписано=05.12.2026\nНазначениеПлатежа=перевод\nКонецДокумента\n")
    own2 = "40702810900000000099"
    txt = "1CClientBankExchange\nКодировка=Windows\nРасчСчет=" + OUR + "\nРасчСчет=" + own2 + "\n" + doc.format(n=5, to=own2) * 2 + doc.format(n=6, to="40702810200000000002") * 2 + "КонецФайла\n"
    rows = sf.parse_1c(txt.encode("cp1251"), OUR)["rows"]
    assert [bool(r.get("suspect")) for r in rows] == [False, True, False, False]


def test_1c_vtb_own_transfer_from_both_sides():
    """Файл ВТБ «все счета»: перевод между своими счетами записан от имени каждого счёта, при конвертации суммы — в разных валютах."""
    from app.services.finance import statement_formats as sf
    cny = "40702156900000000099"

    def doc(n, amount, payer, payee, date_key):
        return (f"СекцияДокумент=Платежное поручение\nНомер={n}\nДата=05.12.2026\nСумма={amount}\nПлательщикСчет={payer}\nПолучательСчет={payee}\n"
                f"{date_key}=05.12.2026\nНазначениеПлатежа=конверсия\nКонецДокумента\n")

    def sec(acc, i, o):
        return f"СекцияРасчСчет\nРасчСчет={acc}\nВсегоПоступило={i}\nВсегоСписано={o}\nКонецРасчСчет\n"

    def parse(extra="", ours=OUR):
        txt = (f"1CClientBankExchange\nРасчСчет={OUR}\nРасчСчет={cny}\n" + sec(OUR, "0.00", "1150.00") + sec(cny, "100.00", "0.00")
               + doc(7, "100.00", OUR, cny, "ДатаПоступило") + doc(7, "1150.00", OUR, cny, "ДатаСписано") + extra)
        return sf.parse_1c(txt.encode("cp1251"), ours)
    rub, yuan = parse(), parse(ours=cny)
    assert [(r["direction"], str(r["amount"])) for r in rub["rows"]] == [("out", "1150.00")] and rub["bank_totals_ok"] and not rub["warnings"]
    assert [(r["direction"], str(r["amount"])) for r in yuan["rows"]] == [("in", "100.00")] and yuan["bank_totals_ok"]
    one_sided = parse(doc(8, "5.00", OUR, cny, "ДатаПоступило"))        # своей записи нет — операция не теряется, расхождение видно
    assert len(one_sided["rows"]) == 2 and not one_sided["bank_totals_ok"] and "1 155,00" in one_sided["warnings"][0]


def test_auto_load_keeps_disputed_rows_visible(acc, monkeypatch):
    c, aid = acc
    from app.db import SessionLocal
    from app.models import Counterparty, NotificationLog
    from app.services.finance import counterparties as cps
    with SessionLocal() as db:
        if not any((cps.index(db, ["7728168971"]).get("7728168971") or {}).values()):
            db.add(Counterparty(name="ООО «Демо-Перевозчик»", inn="7728168971", group="logistics"))
            db.commit()
    from app.core.clock import today

    def fetch(self, conn, number, day):
        if day != today():
            return []
        T = lambda amount, ref: bs.Txn(day, "out", Decimal(amount), "ООО Демо-Перевозчик", "7728168971", "Перевозка", ref)  # noqa: E731
        return [T("500", "9"), T("700", "9"), T("20", "10"), T("20", "10")]
    monkeypatch.setattr(bs.DemoProvider, "fetch", fetch)
    c.put(f"/api/finance/bank-connections/{aid}", headers=H(FD), json={"provider": "demo", "enabled": True})
    title = next(a for a in c.get("/api/finance/accounts", headers=H(FD)).json()["items"] if a["id"] == aid)["title"]

    def notes():
        with SessionLocal() as db:
            return db.query(NotificationLog).filter(NotificationLog.text.like(f"%«{title}»%")).count()
    c.post(f"/api/finance/bank-connections/{aid}/sync", headers=H(FD))
    first = notes()
    res = c.post(f"/api/finance/bank-connections/{aid}/sync", headers=H(FD)).json()["result"]
    assert res["error"] == "" and res["auto_posted"] == 0 and first and notes() == first   # то же содержимое — без нового уведомления
    p = c.get(f"/api/finance/imports/{res['batches'][-1]}", headers=H(FD)).json()
    assert _st(p) == ["duplicate", "duplicate", "duplicate", "review"] and "повторяется" in p["rows"][3]["reason"]
    assert 20 in _amounts(c, aid) and {500, 700} <= set(_amounts(c, aid))
