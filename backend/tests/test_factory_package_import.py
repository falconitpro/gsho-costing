"""D-326: загрузка пакета ЗИП производителя (PAUS → ЕвроХим) на живой PostgreSQL и подбор «вероятно — есть на зав. № …».

Запускается, когда задан DATABASE_URL (в CI — сервис postgres). Без БД — пропускается (кроме чистых функций).
"""
from __future__ import annotations

import io
import os
import random
import string
import tempfile
import uuid

import pytest
from openpyxl import Workbook

from app.services.paus_package import norm_article


def test_norm_article():
    assert norm_article("003099") == norm_article("3099") == "3099"
    assert norm_article(" 01-23.4 ") == "1234"
    assert norm_article("000000") == "000000"


if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Client, ClientMachine, ClientSite, Part, PartApplicability, PartFactoryPrice  # noqa: E402
from app.services.applicability import parts_for_machine  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
CD, MGR = "cd@example.com", "manager@example.com"


def _art() -> str:
    return "".join(random.choices(string.ascii_uppercase, k=6))


def _book(client: str, site: str, model: str, serials: list[str], cat: list[tuple], appl: list[tuple], prices: list[tuple]) -> bytes:
    wb = Workbook()
    wb.active.title = "Сводка"

    def sheet(name, head, rows):
        ws = wb.create_sheet(name)
        ws.append([None])
        ws.append([None, *head])
        for r in rows:
            ws.append([None, *r])
    sheet("1 Парк", ["Клиент", "Площадка", "Марка", "Модель", "Серийный №", "Происхождение", "Источник данных", "Комментарий"],
          [(client, site, "PAUS", model, s, "сторонняя техника", "импорт", "тест") for s in serials])
    sheet("3 Каталог", ["Каталожный №", "Наименование", "Статус наименования", "Производитель", "Ед.", "Кратность", "Источник", "Номер",
                        "Правка наименования", "Наименование в файле PAUS"], cat)
    sheet("4 Применимость", ["Каталожный №", "Марка", "Модель", "Серийный № (с = по)", "Статус", "Уровень", "Вид основания", "Основание"], appl)
    sheet("5 Цены PAUS 2021", ["Каталожный №", "Наименование", "Поставщик", "Цена", "Валюта", "Цена за, кол-во", "Ед.", "Условия",
                               "Действует с", "Источник"], prices)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture(scope="module")
def client():
    seed()
    with TestClient(app) as c:
        yield c


def test_factory_package(client):
    t = uuid.uuid4().hex[:6].upper()
    db = SessionLocal()
    cl = Client(name=f"ЕвроХим-ВолгаКалий {t}", inn=str(random.randint(10**9, 10**10 - 1)))
    db.add(cl)
    db.flush()
    site = ClientSite(client_id=cl.id, name="Гремячинский ГОК")
    db.add(site)
    a_old, a_new, a_cut, a_conf, a_arch = _art(), _art(), _art(), _art(), _art()
    db.add_all([Part(article="00" + a_old[2:], name_ru="Старая карточка", source="moysklad"),     # найдётся без ведущих нулей
                Part(article=a_conf, name_ru="Дубль 1"), Part(article=a_conf, name_ru="Дубль 2", manufacturer="X"),
                Part(article=a_arch, name_ru="Действующая"), Part(article=a_arch, name_ru="Архивный дубль", status="archive")])
    db.commit()
    a_old = "00" + a_old[2:]
    model, s1, s2 = f"UNI 50-3 S BS {t}", f"T{t}.070", f"T{t}.071"
    content = _book(cl.name, "Гремячинский ГОК", model, [s1, s2],
                    cat=[(a_old, "Шайба", "подтверждено файлом", "PAUS", "шт", None, "excel", "", None, "ШАЙБА"),
                         (a_new, "Фильтр", "подтверждено файлом", "PAUS", "шт", 100, "excel", "", None, "ФИЛЬТР"),
                         (a_cut, "Гидроцилиндр рулевого управления", "дополнено — нужно подтвердить", "PAUS", "м", None, "excel", "",
                          "дополнено", "HYDR.-ЦИЛИНДР РУЛЕВОГО УПРАВЛ"),
                         (a_conf, "Болт", "подтверждено файлом", "PAUS", "шт", None, "excel", "", None, "БОЛТ"),
                         (a_arch, "Кольцо", "подтверждено файлом", "PAUS", "шт", None, "excel", "", None, "КОЛЬЦО")],
                    appl=[(a_old, "PAUS", model, s1, "подтверждено", "серийный №", "поставщик", "файл, строка 1"),
                          (a_old, "PAUS", model, s2, "подтверждено", "серийный №", "поставщик", "файл, строка 2"),
                          (a_new, "PAUS", model, s1, "подтверждено", "серийный №", "поставщик", "файл, строка 3"),   # только на s1
                          (a_cut, "PAUS", model, s2, "подтверждено", "серийный №", "поставщик", "файл, строка 4"),
                          (a_new, "PAUS", model, "", "вероятно", "модель", "поставщик", "не грузится"),
                          (a_conf, "PAUS", model, s1, "подтверждено", "серийный №", "поставщик", "конфликт"),
                          (a_arch, "PAUS", model, s1, "подтверждено", "серийный №", "поставщик", "архивный дубль")],
                    prices=[(a_old, "Шайба", "PAUS", 3.1, "EUR", 1, "шт", "EXW завод, Германия", "2021-07-01", "EUROCHEM ab 01.07.2021.xlsx"),
                            (a_new, "Фильтр", "PAUS", 120.5, "EUR", 100, "шт", "EXW завод, Германия", "2021-07-01", "EUROCHEM ab 01.07.2021.xlsx"),
                            (a_cut, "Гидроцилиндр", "PAUS", 0, "EUR", 1, "м", "EXW завод, Германия", "2021-07-01", "EUROCHEM ab 01.07.2021.xlsx")])
    files = lambda: {"file": ("pkg.xlsx", content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}   # noqa: E731
    url = "/api/parts/import/factory-package"
    assert client.post(url, headers=H(MGR), files=files(), data={"dry_run": "true"}).status_code == 403
    r = client.post(url, headers=H(CD), files=files(), data={"dry_run": "true"})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["dry_run"] and len(rep["machines_created"]) == 2 and rep["site"] == "Гремячинский ГОК"
    assert (rep["parts_created"], rep["parts_matched"], rep["parts_conflicts"], rep["names_to_confirm"]) == (2, 2, [a_conf], 1)
    assert (rep["applicability_created"], rep["applicability_not_loaded"], rep["applicability_no_part"]) == (5, 1, 1)
    assert rep["prices_created"] == 2                       # нулевая цена не грузится
    db.expire_all()
    assert db.scalars(select(ClientMachine).where(ClientMachine.serial == s1)).first() is None   # проверка ничего не записала

    rep = client.post(url, headers=H(CD), files=files(), data={"dry_run": "false"}).json()
    assert len(rep["machines_created"]) == 2 and rep["applicability_created"] == 5 and rep["prices_created"] == 2
    db.expire_all()
    m1 = db.scalars(select(ClientMachine).where(ClientMachine.serial == s1)).one()
    assert (m1.manufacturer, m1.model, m1.origin, m1.data_source, m1.site_id, m1.client_id) == ("PAUS", model, "third_party", "import", site.id, cl.id)
    old = db.scalars(select(Part).where(Part.article == a_old)).one()
    assert old.name_ru == "Старая карточка"                 # найденная карточка не перезаписана
    cut = db.scalars(select(Part).where(Part.article == a_cut)).one()
    assert (cut.name_status, cut.name_source, cut.unit, cut.manufacturer, cut.origin_country) == ("needs_check", "HYDR.-ЦИЛИНДР РУЛЕВОГО УПРАВЛ", "м", "PAUS", "Германия")
    new = db.scalars(select(Part).where(Part.article == a_new)).one()
    fp = db.scalars(select(PartFactoryPrice).where(PartFactoryPrice.part_id == new.id)).one()
    assert (fp.price, fp.per_qty, fp.currency, fp.incoterms, fp.place, str(fp.valid_from)) == (120.5, 100, "EUR", "EXW", "Германия", "2021-07-01")
    ap = db.scalars(select(PartApplicability).where(PartApplicability.part_id == new.id)).one()
    assert (ap.other_manufacturer, ap.serial_from, ap.serial_to, ap.status, ap.basis_kind) == ("PAUS", s1, s1, "confirmed", "supplier")

    # повтор — ничего не дублирует
    rep = client.post(url, headers=H(CD), files=files(), data={"dry_run": "false"}).json()
    assert (len(rep["machines_created"]), len(rep["machines_existing"]), rep["parts_created"], rep["applicability_created"], rep["prices_created"]) == (0, 2, 0, 0, 0)
    assert (rep["applicability_existing"], rep["prices_existing"]) == (5, 2)
    act = db.scalars(select(Part).where(Part.article == a_arch, Part.status == "active")).one()
    assert len(db.scalars(select(PartApplicability).where(PartApplicability.part_id == act.id)).all()) == 1

    # подбор: у известной машины чужие детали исключены, у новой машины той же модели — «вероятно, есть на зав. № …»
    got = {p["article"]: p for p in parts_for_machine(db, m1, model)}
    assert set(got) == {a_old, a_new, a_arch} and got[a_new]["status"] == "confirmed"
    m2 = db.scalars(select(ClientMachine).where(ClientMachine.serial == s2)).one()
    assert set(p["article"] for p in parts_for_machine(db, m2, model)) == {a_old, a_cut}
    m3 = ClientMachine(client_id=cl.id, manufacturer="PAUS", model=model, serial=f"T{t}.099")
    got = {p["article"]: p for p in parts_for_machine(db, m3, model)}
    assert set(got) == {a_old, a_new, a_cut, a_arch}
    assert got[a_new]["status"] == "probable" and got[a_new]["seen_on"] == [s1] and got[a_new]["serial_check"]
    assert got[a_old]["seen_on"] == [s1, s2]

    # карточка: цены завода и пометка наименования; подтверждение снимает пометку
    card = client.get(f"/api/parts/catalog/{cut.id}", headers=H(CD)).json()
    assert card["name_status"] == "needs_check" and card["name_status_title"] == "Наименование нужно подтвердить"
    card = client.get(f"/api/parts/catalog/{new.id}", headers=H(CD)).json()
    assert card["factory_prices"][0]["price"] == 120.5
    card = client.post(f"/api/parts/catalog/{cut.id}/confirm-name", headers=H(CD)).json()
    assert card["name_status"] == ""
    db.close()


def test_package_errors(client):
    r = client.post("/api/parts/import/factory-package", headers=H(CD),
                    files={"file": ("x.xlsx", b"not excel", "application/octet-stream")}, data={"dry_run": "true"})
    assert r.status_code == 422
