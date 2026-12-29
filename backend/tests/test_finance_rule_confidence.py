"""Проверяем подсказки независимо от базы и без создания проводок."""
from types import SimpleNamespace

import pytest

from app.services.finance import categories as c


@pytest.mark.parametrize("party,purpose,code,level", [
    ("Банк", "Комиссия за перечисления по зарплатному договору", "bank", "high"),
    ("Банк", "Комиссия за перевод на счета физлиц по зарплатному проекту", "bank", "high"),
    ("Банк", "Комиссия за перевод под отчет", "bank", "high"),
    ("Банк", "Комиссия за выдачу кредита", "bank", "high"),
    ("Банк", "Комиссия за покупку валюты", "bank", "high"),
    ("Банк", "Комиссия за размещение депозита", "bank", "high"),
    ("Банк", "Сумма НДС по комиссии: осуществление вал.контроля поставки", "bank", "high"),
    ("Банк", "Плата за пакет услуг", "bank", "high"),
    ("Банк", "Выплата заработной платы без комиссии", "payroll", "medium"),
    ("Банк", "Зарплата по реестру. Комиссия не взимается", "payroll", "medium"),
    ("Банк", "Выдача под отчёт по зарплатному договору", "accountable", "low"),
    ("Банк", "Возврат займа", "loan_out", "medium"),
    ("Банк", "Уплата процентов", "interest", "medium"),
    ("Банк", "{VO12345} Предоплата по договору поставки", "supplier", "low"),
    ("", "Банковская комиссия за перевод зарплаты", "bank", "high"),
    ("Агент", "Комиссия агента за доставку товара", "logistics", "low"),
    ("Казначейство", "Аванс в счет будущих таможенных платежей", "logistics", "medium"),
    ("Казначейство", "НДФЛ за месяц", "payroll_tax", "high"),
    ("Казначейство", "Единый налоговый платеж", "taxes", "medium"),
    ("Казначейство", "Государственная пошлина за рассмотрение иска к ФТС", "taxes", "medium"),
    ("Поставщик", "Поставка оборудования", "supplier", "medium"),
    ("Сервис", "За услуги связи", "it", "medium"),
    ("Сервис", "Аренда склада", "rent", "medium"),
    ("Сервис", "Командировка", "travel", "medium"),
    ("Сервис", "Страховая премия по договору", "insurance", "medium"),
    ("Сервис", "Автомойка", "transport", "medium"),
    ("Сервис", "Услуги по уборке", "office", "medium"),
    ("Сервис", "Платёж по договору лизинга", "leasing", "medium"),
    ("Сервис", "Услуги по рекламе", "marketing", "medium"),
    ("Сервис", "Юридические услуги", "legal", "medium"),
])
def test_outgoing(party, purpose, code, level):
    tx = SimpleNamespace(counterparty_name=party, purpose=purpose, direction="out")
    result, confidence, reason = c.suggest(tx, None)
    assert (result, confidence) == (code, level)
    assert reason


@pytest.mark.parametrize("purpose,code", [
    ("Возврат комиссии за зарплатный проект", "refund_in"),
    ("Оплата по аккредитиву", "clients"),
    ("Платёж по внутрироссийскому аккредитиву", "clients"),
    ("Выдача кредита", "loan_in"),
    ("Заём по договору", "loan_in"),
    ("Кредиторская задолженность за запчасти по договору", "clients"),
    ("Выплата процентов по депозиту", "interest_in"),
    ("Комиссия банка", "none"),
])
def test_incoming(purpose, code):
    tx = SimpleNamespace(counterparty_name="Банк", purpose=purpose, direction="in")
    assert c.guess(tx, None) == code


def test_priority_and_reason():
    tx = SimpleNamespace(id="t", origin_type="import", direction="out", counterparty_name="Банк",
                         purpose="Комиссия за размещение депозита")
    resolver = object.__new__(c.Resolver)
    resolver.manual, resolver.budget, resolver.legs, resolver.rules = {}, {}, set(), {}
    resolver.explain, resolver.reasons = True, {}
    resolver.catalog = {"bank": {}, "insurance": {}, "fx": {}}
    assert resolver.of(tx, None, "", "") == ("bank", "auto")
    assert resolver.reasons["t"]["confidence"] == "high"
    resolver.legs.add("t")
    assert resolver.of(tx, None, "", "") == ("fx", "auto")
    resolver.manual["t"] = "insurance"
    assert resolver.of(tx, None, "", "") == ("insurance", "manual")
