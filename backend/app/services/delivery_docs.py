"""Проекты документов рейса (вкладка «Поставка», этапы 5а–5б): 10 документов первой очереди; данные — по машинам и местам рейса.

CRM готовит проект из данных сделки и рейса; подписанный оригинал хранится отдельно и при пересборке проекта не меняется.
Пустое поле в проекте — «____» и строка в списке «Не заполнено», чтобы логист видел пропуски до отправки.
"""
from __future__ import annotations

import os
from datetime import date
from app.core.clock import today
from typing import Any, Callable

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.shared import Mm, Pt
from sqlalchemy.orm import Session

from ..models import Batch, Deal
from . import delivery as dv
from .kp_generator import _heading, _run, _table

BLANK = "____"
# подписи граф на втором языке (упаковочный лист, CMR)
L2 = {
    "en": {"Упаковочный лист": "Packing list", "Продавец": "Seller", "Покупатель": "Buyer", "Контракт": "Contract", "Инвойс": "Invoice",
           "Рейс": "Shipment", "Место": "Package", "Маркировка": "Marks", "Упаковка": "Packing", "Содержимое": "Contents", "Кол-во": "Qty",
           "Д×Ш×В, м": "L×W×H, m", "Объём, м³": "Volume, m³", "Нетто, кг": "Net, kg", "Брутто, кг": "Gross, kg", "Итого": "Total",
           "Графа": "Box", "Значение": "Value", "Источник": "Source", "Дата": "Date"},
    "zh": {"Упаковочный лист": "装箱单", "Продавец": "卖方", "Покупатель": "买方", "Контракт": "合同", "Инвойс": "发票", "Рейс": "运次",
           "Место": "件号", "Маркировка": "唛头", "Упаковка": "包装", "Содержимое": "货物", "Кол-во": "数量", "Д×Ш×В, м": "长×宽×高，米",
           "Объём, м³": "体积，立方米", "Нетто, кг": "净重，公斤", "Брутто, кг": "毛重，公斤", "Итого": "合计", "Графа": "栏", "Значение": "内容",
           "Источник": "来源", "Дата": "日期"},
}


class Ctx:
    def __init__(self, db: Session, deal: Deal, b: Batch, tid: str, lang2: str = ""):
        self.db, self.deal, self.b, self.tid = db, deal, b, tid
        self.dd = dv.trip_of(dv.data(b), tid) or {"trip": {}, "docs": {}, "places": []}
        self.trip = self.dd["trip"]
        self.label = dv.trip_label(b, tid)
        self.p = dv.parties(db, deal, b)
        ms_all = dv.machines(db, deal, b)
        self.lines = dv.trip_lines(db, deal, b, tid, ms_all)
        self.pos = [p for p, _ in self.lines]
        self.qty = {p.id: n for p, n in self.lines}
        self.ms = [m for m in ms_all if m["trip_id"] == tid]
        self.places = self.dd["places"]
        self.tot = dv.place_totals(self.places)
        self.miles = {m["key"]: m for m in dv.milestones(db, deal, b, tid)}
        self.lang2 = lang2 if lang2 in L2 else ""
        self.missing: list[str] = []

    def v(self, value: Any, label: str) -> str:
        """Значение поля; пустое — в список «Не заполнено» и «____» в документе."""
        if value is None or value == "" or value == [] or value == 0 and label.endswith("кг"):
            if label not in self.missing:
                self.missing.append(label)
            return BLANK
        if isinstance(value, date):
            return value.strftime("%d.%m.%Y")
        if isinstance(value, float):
            return f"{value:,.3f}".rstrip("0").rstrip(".").replace(",", " ")
        return str(value)

    def t(self, ru: str) -> str:
        return f"{ru} / {L2[self.lang2].get(ru, ru)}" if self.lang2 else ru

    def date_of(self, key: str):
        m = self.miles.get(key) or {}
        return m.get("fact") or m.get("forecast") or m.get("plan")

    def cargo(self) -> str:
        return "; ".join(f"{p.machine_type} {p.designation} × {n}" for p, n in self.lines)


def _doc(title: str, sub: str = "", landscape: bool = False):
    doc = Document()
    for s in doc.sections:
        if landscape:
            s.orientation = WD_ORIENT.LANDSCAPE
            s.page_width, s.page_height = s.page_height, s.page_width
        s.left_margin = s.right_margin = Mm(18)
        s.top_margin = s.bottom_margin = Mm(15)
    doc.styles["Normal"].font.size = Pt(10)
    _heading(doc, title, 14)
    if sub:
        _run(doc.add_paragraph(), sub, size=9)
    return doc


def _kv(doc, rows: list[tuple[str, str]]):
    _table(doc, ["Поле", "Значение"], [[a, b] for a, b in rows])
    doc.add_paragraph()


def _sign(doc, *who: str):
    doc.add_paragraph()
    for w in who:
        _run(doc.add_paragraph(), f"{w}: ______________________ / ______________ /   «___» __________ 20__ г.", size=10)


def _footer(doc, c: Ctx):
    p = doc.add_paragraph()
    _run(p, f"Проект CRM от {today().strftime('%d.%m.%Y')}, сделка {c.deal.number}, {c.label}. "
            "Подписанный оригинал хранится отдельно; проект не заменяет документ участника.", size=8)


def _party_line(c: Ctx, p: dict, label: str) -> str:
    bits = [c.v(p.get("name"), f"{label}: наименование"), p.get("address") or c.v("", f"{label}: адрес")]
    if p.get("inn"):
        bits.append(f"ИНН {p['inn']}" + (f", КПП {p['kpp']}" if p.get("kpp") else ""))
    return ", ".join(bits)


# ------------------------------------------------------------------ 3. запрос кода и платежей

def customs_request(c: Ctx):
    doc = _doc("Запрос подтверждения кода ТН ВЭД и расчёта платежей", f"Кому: {c.v(c.trip.get('broker'), 'Таможенный представитель')}. От: {c.p['own']['name'] or BLANK}")
    _kv(doc, [("Импортёр", _party_line(c, c.p["own"], "Импортёр")), ("Изготовитель / продавец", _party_line(c, c.p["factory"], "Завод")),
              ("Страна происхождения", "Китай"), ("Контракт", f"{c.v(c.p['factory_contract'], 'Контракт с заводом: номер')} от {c.v(c.p['factory_contract_date'], 'Контракт с заводом: дата')}"),
              ("Место ввоза (таможня)", c.v(c.trip.get("customs_post"), "Таможня назначения")), ("Ожидаемая дата ДТ", c.v(c.date_of("dt_filed"), "Дата подачи ДТ"))])
    rows = []
    for p in c.pos:
        lg = p.logistics or {}
        kp = dv.kit_parent(p, c.deal.positions) if dv.is_zip(p) else None
        rows.append([f"{p.machine_type} {p.designation}", str(c.qty.get(p.id, p.qty)), f"{p.unit_price:g} {p.currency}" if p.unit_price else BLANK,
                     f"в комплекте с {kp.designation}, одна строка ДТ" if kp else (lg.get("hs_code") or "просим подобрать"),
                     ((lg.get("conformity") or {}).get("type") or "—")])
    _table(doc, ["Товар", "Кол-во", "Цена за ед.", "Код ТН ВЭД (наш вариант)", "Документ соответствия"], rows)
    doc.add_paragraph()
    _run(doc.add_paragraph(), "Просим подтвердить: код ТН ВЭД (10 знаков) с обоснованием; ставки пошлины и НДС; запреты и ограничения, "
                              "технические регламенты; применимость утилизационного сбора (строка перечня постановления № 81 и коэффициент); "
                              "сбор за таможенное оформление; перечень документов для ДТ. ЗИП в комплекте с машиной декларируется одной строкой.", size=10)
    _run(doc.add_paragraph(), "Прилагаем: паспорт и фото таблички, описание функции и комплектности, инвойс (проект), упаковочный лист.", size=10)
    _footer(doc, c)
    return doc


# ------------------------------------------------------------------ 4. заявка на оценку соответствия

def conformity_app(c: Ctx):
    doc = _doc("Заявка на проведение оценки соответствия", "ТР ТС 010/2011 «О безопасности машин и оборудования». Форма — по бланку органа по сертификации")
    _kv(doc, [("Заявитель", _party_line(c, c.p["own"], "Заявитель")), ("Изготовитель", _party_line(c, c.p["factory"], "Изготовитель")),
              ("Контракт (партия)", f"{c.v(c.p['factory_contract'], 'Контракт с заводом: номер')}")])
    rows = []
    for p in c.pos:
        if dv.is_zip(p) and dv.kit_parent(p, c.deal.positions):
            continue
        lg = p.logistics or {}
        conf = lg.get("conformity") or {}
        sn = ", ".join(m["serial"] for m in c.ms if m["position_id"] == p.id and m["serial"])
        rows.append([f"{p.machine_type} {p.designation}", lg.get("hs_code") or c.v("", f"{p.designation}: код ТН ВЭД"), conf.get("type") or c.v("", f"{p.designation}: вид документа"),
                     conf.get("scheme") or c.v("", f"{p.designation}: схема"), str(c.qty.get(p.id, p.qty)), sn or "рейс"])
    _table(doc, ["Продукция", "Код ТН ВЭД", "Вид", "Схема", "Кол-во", "Зав. номера"], rows)
    _sign(doc, "Заявитель")
    _footer(doc, c)
    return doc


# ------------------------------------------------------------------ 7 и 8. поручение экспедитору, заявка перевозчику

def _transport_rows(c: Ctx) -> list[tuple[str, str]]:
    return [("Пункт погрузки", c.v(c.p["pickup"], "Адрес погрузки (завод)")), ("Пункт выгрузки", c.v(c.p["delivery"], "Адрес доставки")),
            ("Маршрут", c.b.route or BLANK), ("Готовность к погрузке", c.v(c.date_of("ready"), "Дата готовности")),
            ("Окно погрузки", c.trip.get("loading_window") or "по согласованию"), ("Окно выгрузки", c.trip.get("unloading_window") or "по согласованию"),
            ("Груз", c.cargo() or BLANK), ("Мест", c.v(c.tot["places"], "Места: количество")),
            ("Брутто, кг", c.v(c.tot["gross_kg"], "Места: брутто, кг")), ("Объём, м³", c.v(c.tot["volume_m3"] or None, "Места: габариты")),
            ("Особые условия", c.trip.get("special") or "негабарит/тяжеловес — по параметрам мест; перегрузы — только с согласия отправителя")]


def forwarder_order(c: Ctx):
    doc = _doc("Поручение экспедитору", f"№ {c.deal.number}-{c.label} от {today().strftime('%d.%m.%Y')}")
    _kv(doc, [("Клиент", _party_line(c, c.p["own"], "Клиент экспедитора")), ("Экспедитор", c.v(c.trip.get("forwarder"), "Экспедитор")),
              *_transport_rows(c), ("Страхование", f"{(c.b.items or {}).get('insurance_pct') or 0} % от стоимости груза" + (f", полис {c.trip['insurance_policy']}" if c.trip.get("insurance_policy") else "")),
              ("Документы, передаваемые с грузом", "инвойс, упаковочный лист, CMR, экспортная декларация, документ соответствия"),
              ("Услуги", "перевозка до пункта выгрузки, контроль границы, уведомление о прибытии на СВХ")])
    _sign(doc, "Клиент", "Экспедитор (принял)")
    _footer(doc, c)
    return doc


def carrier_order(c: Ctx):
    doc = _doc("Заявка перевозчику", f"№ {c.deal.number}-{c.label} от {today().strftime('%d.%m.%Y')}")
    fr = (c.b.items or {}).get("door_to_door") or (c.b.items or {}).get("intl_freight") or {}
    _kv(doc, [("Заказчик (грузоотправитель)", _party_line(c, c.p["own"], "Заказчик")), ("Перевозчик", c.v(c.trip.get("carrier"), "Перевозчик")),
              ("Договор", c.trip.get("contract") or "по договору перевозки"), *_transport_rows(c),
              ("Транспортное средство", f"{c.trip.get('vehicle') or BLANK} / прицеп {c.trip.get('trailer') or BLANK} (заполняет перевозчик)"),
              ("Водитель", c.trip.get("driver") or "заполняет перевозчик"), ("Ставка", f"{fr.get('amount') or BLANK} {fr.get('currency') or ''}".strip()),
              ("Плательщик фрахта", c.p["own"]["name"] or BLANK)])
    _sign(doc, "Заказчик", "Перевозчик")
    _footer(doc, c)
    return doc


# ------------------------------------------------------------------ 12. упаковочный лист

def packing_list(c: Ctx):
    doc = _doc(c.t("Упаковочный лист"), f"№ PL-{c.deal.number}-{c.label} · {today().strftime('%d.%m.%Y')} · перевод заводского упаковочного листа; оригинал завода не меняется",
               landscape=True)
    _kv(doc, [(c.t("Продавец"), _party_line(c, c.p["factory"], "Продавец")), (c.t("Покупатель"), _party_line(c, c.p["own"], "Покупатель")),
              (c.t("Контракт"), c.v(c.p["factory_contract"], "Контракт с заводом: номер")),
              (c.t("Инвойс"), f"{c.v(c.trip.get('invoice_no'), 'Инвойс: номер')} от {c.v(dv._d(c.trip.get('invoice_date')), 'Инвойс: дата')}"), (c.t("Рейс"), c.label)])
    rows = []
    for i, pl in enumerate(c.places, 1):
        dims = "×".join(c.v(pl.get(k), f"Место {i}: габариты") for k in ("length_m", "width_m", "height_m"))
        vol = float(pl.get("length_m") or 0) * float(pl.get("width_m") or 0) * float(pl.get("height_m") or 0)
        rows.append([str(i), pl.get("marks") or BLANK, pl.get("packaging") or BLANK, pl.get("contents") or BLANK, str(pl.get("qty") or 1), dims,
                     f"{vol:.2f}" if vol else BLANK, c.v(pl.get("net_kg"), f"Место {i}: нетто, кг"), c.v(pl.get("gross_kg"), f"Место {i}: брутто, кг")])
    if not rows:
        c.missing.append("Места рейса (вкладка «Машины и места»)")
    rows.append([c.t("Итого"), "", "", "", str(c.tot["places"]), "", f"{c.tot['volume_m3']:.2f}", f"{c.tot['net_kg']:g}", f"{c.tot['gross_kg']:g}"])
    _table(doc, ["№", c.t("Маркировка"), c.t("Упаковка"), c.t("Содержимое"), c.t("Кол-во"), c.t("Д×Ш×В, м"), c.t("Объём, м³"), c.t("Нетто, кг"), c.t("Брутто, кг")], rows)
    _footer(doc, c)
    return doc


# ------------------------------------------------------------------ 13. инструкция перевозчику и CMR

def cmr_fields(c: Ctx) -> list[tuple[str, str, str]]:
    marks = "; ".join(pl.get("marks") or "" for pl in c.places if pl.get("marks")) or BLANK
    pack = ", ".join(dict.fromkeys(pl.get("packaging") or "" for pl in c.places if pl.get("packaging"))) or BLANK
    hs = ", ".join(dict.fromkeys((p.logistics or {}).get("hs_code") or "" for p in c.pos if (p.logistics or {}).get("hs_code"))) or BLANK
    return [
        ("1", "Отправитель", c.v(c.p["factory"]["name_en"] or c.p["factory"]["name"], "Отправитель") + ", " + c.v(c.p["factory"]["address"], "Отправитель (завод): адрес"), "сторона договора перевозки; по умолчанию — завод"),
        ("2", "Получатель", c.v(c.p["own"]["name"], "Получатель") + ", " + c.v(c.p["own"]["address"], "Получатель: адрес"), "инструкция импортёра"),
        ("3", "Место доставки", c.v(c.p["delivery"], "Адрес доставки"), "адрес доставки сделки"),
        ("4", "Место и дата принятия груза", f"{c.v(c.p['pickup'], 'Адрес погрузки (завод)')}, {c.v(c.date_of('picked'), 'Дата погрузки')}", "площадка завода, веха «Забрано»"),
        ("5", "Прилагаемые документы", f"инвойс {c.v(c.trip.get('invoice_no'), 'Инвойс: номер')}, упаковочный лист, экспортная декларация", "документы рейса"),
        ("6", "Знаки и номера", marks, "места рейса"), ("7", "Количество мест", c.v(c.tot["places"], "Места: количество"), "места рейса"),
        ("8", "Род упаковки", pack, "места рейса"), ("9", "Наименование груза", c.cargo() or BLANK, "позиции рейса"),
        ("10", "Статистический номер", hs, "код ТН ВЭД позиций (по бланку перевозчика)"),
        ("11", "Вес брутто, кг", c.v(c.tot["gross_kg"], "Места: брутто, кг"), "сумма по местам"),
        ("12", "Объём, м³", c.v(c.tot["volume_m3"] or None, "Места: габариты"), "габариты мест"),
        ("13", "Указания отправителя", f"таможня: {c.v(c.trip.get('customs_post'), 'Таможня назначения')}; представитель: {c.v(c.trip.get('broker'), 'Таможенный представитель')}; склад: {c.v(c.trip.get('svh'), 'СВХ')}", "данные рейса"),
        ("14", "Возврат / оплата (по бланку)", "не применяется", "зависит от бланка перевозчика"),
        ("15", "Условия оплаты", "фрахт оплачивает получатель по договору", "условия перевозки"),
        ("16", "Перевозчик", c.v(c.trip.get("carrier"), "Перевозчик") + (f", {c.trip['carrier_address']}" if c.trip.get("carrier_address") else ""), "данные рейса"),
        ("17", "Последующие перевозчики", "—", "по факту передачи"),
        ("18", "Оговорки перевозчика", "вносит перевозчик при приёме", "не заполняется заранее"),
        ("19", "Особые согласованные условия", c.trip.get("special") or "—", "данные рейса"),
        ("20", "Подлежит оплате", "по данным перевозчика", "перевозчик"),
        ("21", "Составлена в / дата", f"{c.p['pickup'] or BLANK}, {c.date_of('picked').strftime('%d.%m.%Y') if c.date_of('picked') else BLANK}", "место и дата погрузки"),
        ("22", "Подпись отправителя", "при погрузке", "отправитель"), ("23", "Подпись перевозчика", f"водитель {c.trip.get('driver') or BLANK}", "перевозчик"),
        ("24", "Груз получен", "при выгрузке, с отметками о расхождениях", "получатель"),
    ]


def cmr(c: Ctx):
    doc = _doc("Инструкция перевозчику и проект CMR" + ({"en": " / Instructions to carrier, draft CMR", "zh": " / 承运人指示及CMR草稿"}.get(c.lang2, "")),
               f"CMR № {c.trip.get('cmr_no') or BLANK}. Перевозка подчиняется Конвенции КДПГ (CMR). Нумерация граф 14, 15, 19, 20 — по бланку перевозчика")
    _table(doc, [c.t("Графа"), "Смысл", c.t("Значение"), c.t("Источник")], [list(r) for r in cmr_fields(c)])
    _sign(doc, "Отправитель", "Перевозчик")
    _footer(doc, c)
    return doc


# ------------------------------------------------------------------ 20. опись пакета представителю

def package_inventory(c: Ctx):
    doc = _doc("Опись пакета документов для таможенного представителя", f"{c.label}. Кому: {c.trip.get('broker') or BLANK}")
    rows, n_ok = [], 0
    for r in dv.doc_rows(c.db, c.deal, c.b, c.tid):
        if r["code"] in ("package_inventory", "transfer_act", "etrn_data") or r["status"] == "na":
            continue
        ok = bool(r["files"]) and r["status"] not in ("",)
        n_ok += ok
        rows.append([r["title"], r["number"] or "—", ", ".join(f["name"] for f in r["files"]) or "—", "в пакете" if ok else "ожидается"])
    rows.insert(0, ["Контракт со спецификацией", c.p["factory_contract"] or "—", "—", "в пакете" if c.p["factory_contract"] else "ожидается"])
    _table(doc, ["Документ", "Номер", "Файлы", "Состояние"], rows)
    _run(doc.add_paragraph(), f"В пакете {n_ok + bool(c.p['factory_contract'])} из {len(rows)}. Пакет можно отправить неполным — опись показывает, чего ждать.", size=9)
    _footer(doc, c)
    return doc


# ------------------------------------------------------------------ 23. расчёт утилизационного сбора (№ 81)

def util_calc(c: Ctx):
    doc = _doc("Расчёт суммы утилизационного сбора", "Постановление Правительства РФ № 81 (форма расчёта). Один расчёт — на одну машину и одну ДТ; раздел ФТС не заполняется")
    _kv(doc, [("1.1 Таможенный орган", c.v(c.trip.get("customs_post"), "Таможня назначения")), ("1.2 Дата", today().strftime("%d.%m.%Y")),
              ("1.3–1.7 Плательщик", _party_line(c, c.p["own"], "Плательщик") + (f", ОГРН {c.p['own']['ogrn']}" if c.p["own"].get("ogrn") else "")),
              ("1.8 ДТ", ", ".join(dv.dt_numbers(c.trip, c.ms)) or "при наличии")])
    for m in [x for x in c.ms if x["util_applies"]]:
        lbl = f"{m['designation']} №{m['unit_no']}"
        base, k = float(m["util_base_rate_rub"] or 172500), m["util_coefficient"]
        fee = round(base * float(k), 2) if k not in (None, "") else None
        _run(doc.add_paragraph(), f"Машина: {m['machine_type']} {m['designation']}, единица {m['unit_no']}" + (f", ДТ {m.get('dt_no') or c.trip.get('dt_no')}" if (m.get("dt_no") or c.trip.get("dt_no")) else ""), bold=True)
        _table(doc, ["Графа", "Значение"], [
            ["1 Код позиции перечня № 81", c.v(m["util_list_code"], f"{lbl}: строка перечня № 81")],
            ["2 Перевозочный документ", f"CMR {c.v(c.trip.get('cmr_no'), 'CMR: номер')} от {c.v(dv._d(c.trip.get('cmr_date')), 'CMR: дата')}"],
            ["3 PIN / заводской номер", c.v(m["pin"] or m["serial"], f"{lbl}: заводской номер")], ["4 Марка", m["trademark"] or BLANK], ["5 Модель", m["model"]],
            ["6 Дата изготовления", c.v(m["manufactured"], f"{lbl}: дата изготовления")], ["7 Мощность, кВт", c.v(m["power_kw"], f"{lbl}: мощность")],
            ["8 Модель и номер двигателя", f"{c.v(m['engine_model'], f'{lbl}: модель двигателя')} / {c.v(m['engine_no'], f'{lbl}: номер двигателя')}"],
            ["9 Тип двигателя", c.v(m["engine_type"], f"{lbl}: тип двигателя")], ["10 Рабочий объём, см³", m["displacement_cm3"] or "—"],
            ["11 Грузоподъёмность, т", m["capacity_t"] or "—"], ["12 Базовая ставка, руб.", f"{base:,.0f}".replace(",", " ")],
            ["13 Коэффициент", c.v(k, f"{lbl}: коэффициент")], ["14 Уплачено ранее", "—"],
            ["15 Начислено, руб.", f"{fee:,.2f}".replace(",", " ") if fee is not None else BLANK], ["16 К уплате, руб.", f"{fee:,.2f}".replace(",", " ") if fee is not None else BLANK],
            ["17 Паспорт (ПСМ / ЭПСМ)", "при наличии"]])
        doc.add_paragraph()
    if not any(x["util_applies"] for x in c.ms):
        _run(doc.add_paragraph(), "Утилизационный сбор по машинам рейса не начисляется.", size=10)
    _sign(doc, "Плательщик (подписант)")
    _footer(doc, c)
    return doc


# ------------------------------------------------------------------ 25. данные для ЭТрН

def etrn_data(c: Ctx):
    doc = _doc("Данные для транспортной накладной РФ (ЭТрН)", "Подготовить для оператора ЭДО: накладную оформляют через оператора ИС ЭПД, этот файл её не заменяет")
    _kv(doc, [("Грузоотправитель", _party_line(c, c.p["own"], "Грузоотправитель")), ("Грузополучатель", _party_line(c, c.p["client"], "Грузополучатель")),
              ("Перевозчик", c.v(c.trip.get("carrier"), "Перевозчик")), ("Пункт погрузки", c.v(c.trip.get("svh"), "СВХ (пункт погрузки по РФ)")),
              ("Пункт выгрузки", c.v(c.p["delivery"], "Адрес доставки")), ("Груз", c.cargo() or BLANK), ("Мест", c.v(c.tot["places"], "Места: количество")),
              ("Масса брутто, кг", c.v(c.tot["gross_kg"], "Места: брутто, кг")), ("ТС / прицеп", f"{c.trip.get('vehicle') or BLANK} / {c.trip.get('trailer') or BLANK}"),
              ("Водитель", c.v(c.trip.get("driver"), "Водитель")), ("Сопроводительные документы", f"ДТ {c.trip.get('dt_no') or BLANK}, упаковочный лист")])
    _footer(doc, c)
    return doc


# ------------------------------------------------------------------ 28. акт приёма-передачи

def transfer_act(c: Ctx):
    doc = _doc("Акт приёма-передачи", f"к договору {c.v(c.p['contract'], 'Договор с клиентом: номер')} от {c.v(c.p['contract_date'], 'Договор с клиентом: дата')}")
    _kv(doc, [("Продавец", _party_line(c, c.p["own"], "Продавец")), ("Покупатель", _party_line(c, c.p["client"], "Покупатель")),
              ("Место передачи", c.v(c.p["delivery"], "Адрес доставки"))])
    rows = [[f"{m['machine_type']} {m['designation']}", c.v(m["serial"], f"{m['designation']} №{m['unit_no']}: заводской номер"), m["engine_no"] or "—", "1",
             "; ".join(m["kit"]) or "—"] for m in c.ms]
    _table(doc, ["Техника", "Заводской номер", "Номер двигателя", "Кол-во", "Комплект ЗИП"], rows)
    _run(doc.add_paragraph(), "Техника передана в комплектности по договору. Замечания и расхождения: ______________________________________", size=10)
    _sign(doc, "Передал (продавец)", "Принял (покупатель)")
    _footer(doc, c)
    return doc


BUILDERS: dict[str, Callable[[Ctx], Any]] = {
    "customs_request": customs_request, "conformity_app": conformity_app, "forwarder_order": forwarder_order, "carrier_order": carrier_order,
    "packing_list": packing_list, "cmr": cmr, "package_inventory": package_inventory, "util_calc": util_calc, "etrn_data": etrn_data,
    "transfer_act": transfer_act,
}
LANG_DOCS = {"packing_list", "cmr"}


def preview(db: Session, deal: Deal, b: Batch, tid: str, code: str, lang2: str = "") -> dict:
    """Проверка данных без файла: что не заполнено (и, для CMR, значения граф)."""
    c = Ctx(db, deal, b, tid, lang2)
    BUILDERS[code](c)
    out: dict[str, Any] = {"missing": c.missing}
    if code == "cmr":
        out["fields"] = [{"no": n, "title": t, "value": v, "source": s} for n, t, v, s in cmr_fields(Ctx(db, deal, b, tid))]
    return out


def build(db: Session, deal: Deal, b: Batch, tid: str, code: str, out_dir: str, lang2: str = "") -> tuple[str, list[str]]:
    c = Ctx(db, deal, b, tid, lang2)
    doc = BUILDERS[code](c)
    ver = int(((c.dd["docs"].get(code) or {}).get("version") or 0)) + 1
    name = f"{dv.DOC[code]['title']} — {deal.number} {c.label.replace(',', '')} v{ver}.docx".replace("/", "-")
    path = os.path.join(out_dir, name)
    doc.save(path)
    return path, c.missing
