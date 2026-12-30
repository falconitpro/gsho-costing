"""«Ставки и нормативы» с историей: действующее значение ключа = запись с valid_to IS NULL."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import RateSetting

from .request_fields import FIELDS as _REQUEST_FIELDS   # обязательные поля заявки (D-069)

DEFAULTS: dict[str, Any] = {
    "margin_threshold_pct": 3.0,
    "client_request_cd_approval": True,   # D-316: список позиций из ТЗ после менеджера подтверждает КД или ЗГД; выключено — менеджер сам
    "contacts_consent_required": False,   # D-184: отметка о согласии на обработку ПДн у контактов клиентов (152-ФЗ) — включается после решения юриста
    # причины возврата на доработку (аудит 19.11.2026): код — для статистики, не меняется; block — кому обычно возвращают ("" — любому)
    "rework_reasons": [
        {"code": "request_data", "title": "Неполные данные заявки или клиента", "block": "manager"},
        {"code": "spec", "title": "Комплектация или требования клиента не те", "block": "manager"},
        {"code": "factory_price", "title": "Нет ответа завода или цена завода устарела", "block": "manager"},
        {"code": "payment_terms", "title": "Условия оплаты клиента не заданы или нереальны", "block": "manager"},
        {"code": "route", "title": "Логистика: маршрут или условия поставки", "block": "logistics"},
        {"code": "freight", "title": "Логистика: нет ставки перевозчика или она устарела", "block": "logistics"},
        {"code": "customs", "title": "Таможня: код ТН ВЭД, пошлина, утилизационный сбор", "block": "logistics"},
        {"code": "service", "title": "Сервис: нет расчёта или неверная наработка", "block": "service"},
        {"code": "price_margin", "title": "Цена или маржа — пересмотреть", "block": "pricing"},
        {"code": "fx", "title": "Курс, сценарий или сроки платежей", "block": "pricing"},
        {"code": "other", "title": "Другое (пояснить в комментарии)", "block": ""},
    ],
    "margin_threshold_scale": [],
    "logistics_tech_fields": None,     # какие характеристики видит логист (D-073): выбирает ЗГД в блоке логистики
    "logistics_carriers": [],          # логистические компании для запросов на расчёт (D-073): правят логист и ЗГД
    "request_header_rows": None,       # шапка заявки (D-071): правится редактором шаблонов («Каталог → Шаблоны → Шапка заявки»)
    "request_required_fields": {"create": ["machine_type", "qty"], "calc": ["factory", "model", "qty", "unit_price", "currency"]},   # D-069
    "file_scan_bypass": None,          # ручной обход антивируса (D-068): {until, reason, by, since}; задаётся только экраном безопасности      # порог маржи по стоимости сделки (D-067): [{up_to_rub, pct}], пусто — «Порог маржи» для всех
    "scenario_dk": {"pessimistic": 5.0, "optimistic": -3.0},
    "scenario_dt": {"pessimistic": 30, "optimistic": -10},
    "use_historical_volatility": True,
    "vol_multipliers": {"pessimistic": 1.0, "optimistic": 0.6},
    "fx_weights": {"forward": 0.4, "trend": 0.3, "expert": 0.3},
    "fx_history_years": 3,
    "key_rate_pct": 16.0,
    "pboc_rate_pct": 3.1,
    "foreign_rates_pct": {"CNY": 3.1, "USD": 4.5, "EUR": 2.5},
    "fx_expert_points": {},
    "financing_rate_pct": 18.0,
    "deposit_rate_pct": None,
    "conversion_fee_pct": 0.5,
    "transfer_fee": {"mode": "fixed", "fixed_rub": 3000.0, "pct": 0.1},
    "external_commission_pct": 2.0,    # внешняя комиссия, % от цены клиента
    "manager_commission_pct": 0.0,     # комиссия менеджера, % от себестоимости
    "cd_commission_pct": 0.0,          # комиссия КД, % от себестоимости
    "door_to_door_border_pct": 10.0,   # единая стоимость доставки завод → клиент: доля до границы РФ, % (остальное — по РФ)
    "util_base_rate_rub": 172_500.0,   # утилизационный сбор: базовая ставка (самоходная техника), ₽
    # таможенный сбор за ДТ при ввозе (постановление Правительства РФ № 1637 в ред. № 1638, с 01.01.2026): [{up_to_rub, fee_rub}], последняя строка — без предела
    "customs_fee_scale": [{"up_to_rub": 200_000, "fee_rub": 1231}, {"up_to_rub": 450_000, "fee_rub": 2462}, {"up_to_rub": 1_200_000, "fee_rub": 4924},
                          {"up_to_rub": 2_700_000, "fee_rub": 13541}, {"up_to_rub": 4_200_000, "fee_rub": 18465}, {"up_to_rub": 5_500_000, "fee_rub": 21344},
                          {"up_to_rub": 10_000_000, "fee_rub": 49240}, {"up_to_rub": None, "fee_rub": 73860}],
    "util_coefficients": [],           # коэффициенты по виду техники и коду ТН ВЭД: [{hs_prefix, machine_type, coefficient, comment}]
    "guarantee_rate_pct": 3.0,
    "service_labor_cost_rate": 0,      # D-273: ставка ФОТ сервиса, ₽ за час инженера (0 — не задана) — себестоимость наряда до блока «Персонал»
    "service_payment_days": 10,        # D-273: срок оплаты сервисного акта, если в договоре не указан
    "sales_vat_pct": 22.0,             # НДС с продажи: цена предложения с НДС ↔ без НДС, цены конкурентов (D-066)
    "import_vat_in_cost": False,
    "overhead_scale": [{"up_to_rub": 50_000_000, "pct": 5.0}, {"up_to_rub": 200_000_000, "pct": 4.0}, {"up_to_rub": None, "pct": 3.0}],
    "overhead_actual_pct_last_year": None,
    "warranty_reserve_pct_by_type": {"default": 1.5},
    "unplanned_reserve_pct": 3.0,
    "labour_rates_rub_per_hour": {"engineer_1": 3500, "engineer_2": 2800, "mechanic": 2000},
    "region_norms": {"default": {"travel_rub": 30000, "lodging_rub_per_day": 4000, "per_diem_rub": 1500, "travel_hours": 16}},
    "hours_per_month_by_type": {"default": 400},
    "cash_gap_limit_rub": None,
    "gd_deal_limit_rub": None,
    "price_deviation_pct": 10.0,
    "logistics_deviation_pct": 15.0,
    "fd_visa_escalation_days": 1,
    "plan_fact_deviation_pct": 10.0,
    "plan_fact_date_days": 5,           # D-322: отклонение срока от снимка плана, дней — задача указать причину
    "plan_fact_margin_pp": 2.0,         # D-322: отклонение маржи от снимка плана, п.п.
    "sla_days": {"logistics": 1, "service": 2, "cd": 1, "fd": 1, "gd": 1, "manager_rework": 1},
    "legal_ai": {"provider": "yandexgpt", "model": ""},
    "contract_penalty_defaults": {},   # типовые неустойки для новых договоров (ЗГД); пусто = правила юридического блока
    "contract_gd_threshold": 100000,   # договоры дороже (в рублях) согласует ЗГД
    "memo_gd_threshold": 20000,        # D-356: записки на сумму больше (в рублях) последним визирует ЗГД
    "workplace_blocks": {},   # рабочее место: обязательные блоки по ролям {role: [codes]} — задаёт ЗГД
    "waiting_check_days": 5,   # ожидание результата после КП: через сколько рабочих дней напомнить менеджеру уточнить решение клиента
    "kp_fx_clause_pct": 5.0,
    "kp_validity_days": 30,
    # запасные части (ТЗ запчастей, раздел 6): порог маржи по себестоимости строки, минимум маржи КП, допуск КД
    "parts_margin_bands": [{"up_to_rub": 10_000, "pct": 40.0}, {"up_to_rub": 100_000, "pct": 30.0}, {"up_to_rub": None, "pct": 20.0}],
    "parts_min_margin_kp_rub": 5000.0,
    "parts_cd_tolerance_pp": 5.0,
    "parts_kp_validity_days": 30,
    "parts_to_reminder_days": 30,
    "parts_sla_kp_days": 2,
    "parts_sla_po_confirm_days": 5,
    "commissioning_days": 5,
    # задача 1: типовые схемы оплаты (пока КД не задал условия) и БГ на аванс
    "default_client_payment_scheme": [
        {"no": 1, "share_pct": 30, "event": "contract", "offset_days": 0},
        {"no": 2, "share_pct": 70, "event": "border", "offset_days": 5, "offset_kind": "working", "via": "lc"},
    ],
    "default_factory_payment_scheme": [
        {"no": 1, "share_pct": 30, "event": "factory_contract", "offset_days": 14, "offset_kind": "working"},
        {"no": 2, "share_pct": 70, "event": "readiness", "offset_days": 14, "offset_kind": "working"},
    ],
    "advance_guarantee_cost": {"enabled": True, "mode": "annual_pct", "value": 3.0},
    "lc_opening_days": 14,
    "factory_contract_lag_days": 10,
    "rf_holidays": [],                 # дополнительные нерабочие дни/переносы, ISO-даты
    # задача 3: сроки
    "delivery_reserve_pct": 10.0,
    "rf_delivery_days_default": 5,
    # задача 6: опции РФ
    "local_options_order_reserve_days": 14,
    "service_trip_vat_pct": 22.0,       # D-312: НДС в нормативах выездов (проезд, проживание) — входит в норматив, к вычету
    "engineer_pay_mode": "salary",      # D-312: salary — оклад (постоянные расходы); hourly — за закрытые часы по ставке
    "engineer_hour_rate_rub": None,     # D-312: ставка за 1 закрытый час (режим hourly)
    "install_crew_size": 2,             # D-312: бригада своей службы на монтаж опции РФ
    # задача 4: переводчик
    "translator_provider": "yandex",   # yandex | console
    # задача 9: бренд подачи КП по умолчанию
    "kp_brand_default": "factory",
    "approval_ladder": [
        {"name": "Коммерческая", "role": "cd", "condition": "always", "sla_days": 1},
        {"name": "Финансовая", "role": "fd", "condition": "margin_below_threshold|cash_gap_above_limit", "sla_days": 1},
        {"name": "ЗГД", "role": "gd", "condition": "deal_above_gd_limit|fd_declined|overhead_override", "sla_days": 1},
    ],
}


def expert_points(value: Any) -> dict[str, list[dict]]:
    """Экспертные точки курса в едином виде {валюта: [{on, rate}]}; принимает и старую запись {валюта: {дата: курс}}."""
    out: dict[str, list[dict]] = {}
    for cur, pts in (value or {}).items():
        if isinstance(pts, dict):
            pts = [{"on": d, "rate": r} for d, r in pts.items()]
        rows = []
        for p in pts or []:
            try:
                rows.append({"on": str(p["on"])[:10], "rate": float(p["rate"])})
            except (KeyError, TypeError, ValueError):
                continue
        if rows:
            out[str(cur).upper()[:3]] = sorted(rows, key=lambda x: x["on"])
    return out


def util_reference(s: dict[str, Any], hs_code: str = "", machine_type: str = "") -> dict[str, Any]:
    """Подсказка по утилизационному сбору: базовая ставка и коэффициент по коду ТН ВЭД (длиннейшее совпадение начала) и типу машины."""
    hs = (hs_code or "").replace(" ", "")
    mt = (machine_type or "").strip().lower()
    best, best_score = None, (-1, -1)
    for row in s.get("util_coefficients") or []:
        pref = str(row.get("hs_prefix") or "").replace(" ", "")
        rmt = str(row.get("machine_type") or "").strip().lower()
        if pref and not hs.startswith(pref):
            continue
        if rmt and rmt not in mt:
            continue
        score = (len(pref), len(rmt))
        if score > best_score:
            best, best_score = row, score
    return {"base_rate_rub": float(s.get("util_base_rate_rub") or 0), "coefficient": float(best["coefficient"]) if best and best.get("coefficient") not in (None, "") else None,
            "rule": best}


def get_all(db: Session) -> dict[str, Any]:
    rows = db.scalars(select(RateSetting).where(RateSetting.valid_to.is_(None), ~RateSetting.key.startswith("office."),
                                              RateSetting.key.notin_(["technical.profile_fields","technical.pilot"]))).all()
    out = dict(DEFAULTS)
    for r in rows:
        out[r.key] = r.value
    return out


def get(db: Session, key: str) -> Any:
    return get_all(db).get(key)


def set_value(db: Session, key: str, value: Any, user_id: str | None, comment: str = "") -> RateSetting:
    now = datetime.now(timezone.utc)
    for r in db.scalars(select(RateSetting).where(RateSetting.key == key, RateSetting.valid_to.is_(None))).all():
        r.valid_to = now
    row = RateSetting(key=key, value=value, changed_by=user_id, comment=comment, valid_from=now)
    db.add(row)
    return row


def history(db: Session, key: str) -> list[RateSetting]:
    return db.scalars(select(RateSetting).where(RateSetting.key == key).order_by(RateSetting.valid_from.desc())).all()


# ------------------------------------------------------------------ описание настроек для экрана «Настройки»
# type: number | bool | select | object (поля fields) | dict (свободные ключи → число) | table (строки с колонками columns) | dates | json
_PM = [{"key": "pessimistic", "label": "Пессимистичный"}, {"key": "optimistic", "label": "Оптимистичный"}]
_EVENTS = [
    {"value": "contract", "label": "подписание контракта"}, {"value": "client_prepayment", "label": "аванс клиента"},
    {"value": "lc_opened", "label": "открытие аккредитива"}, {"value": "factory_contract", "label": "контракт с заводом"},
    {"value": "factory_prepayment", "label": "аванс заводу"}, {"value": "readiness", "label": "готовность на заводе"},
    {"value": "shipment", "label": "отгрузка"}, {"value": "border", "label": "пересечение границы (CMR)"},
    {"value": "declaration", "label": "выпуск ДТ"}, {"value": "delivery", "label": "поставка клиенту"},
    {"value": "commissioning", "label": "ПНР"}, {"value": "runtime", "label": "наработка"},
]
_SCHEME_COLS = [
    {"key": "share_pct", "label": "Доля, %", "type": "number"},
    {"key": "event", "label": "Событие", "type": "select", "options": _EVENTS},
    {"key": "offset_days", "label": "Через, дней", "type": "number"},
    {"key": "offset_kind", "label": "Дни", "type": "select", "options": [{"value": "calendar", "label": "календарные"}, {"value": "working", "label": "рабочие"}]},
    {"key": "via", "label": "Способ", "type": "select", "options": [{"value": "transfer", "label": "перевод"}, {"value": "lc", "label": "аккредитив"}]},
]

META: dict[str, dict] = {
    "rework_reasons": {"group": "Возвраты на доработку", "title": "Причины возврата", "type": "table",
                       "help": "Список, из которого КД, ФД и ЗГД выбирают причину при возврате сделки на доработку. «Код» — для статистики: у существующей строки его не меняйте, "
                               "новой строке дайте новый код латиницей. «Кому обычно» — какой блок предлагается первым. Строку «other» (Другое) не удаляйте: для неё комментарий обязателен.",
                       "columns": [{"key": "title", "label": "Причина", "type": "text"},
                                   {"key": "block", "label": "Кому обычно", "type": "select", "options": [{"value": "", "label": "любому"}, {"value": "manager", "label": "менеджер"},
                                       {"value": "logistics", "label": "логист"}, {"value": "service", "label": "сервис"}, {"value": "pricing", "label": "КД"}, {"value": "gd", "label": "ЗГД"}]},
                                   {"key": "code", "label": "Код (для статистики)", "type": "text"}]},
    # Маржа и визы
    "margin_threshold_pct": {"group": "Маржа и визы", "title": "Порог маржи", "unit": "%", "type": "number",
                             "help": "Если маржа сделки ниже порога, нужна виза финансового директора."},
    "request_required_fields": {"group": "Заявка", "title": "Обязательные поля позиции", "type": "required_fields",
                                "help": "«При создании» — без этих полей позицию нельзя сохранить (при ручном вводе известны только требования клиента). "
                                        "«Перед расчётом» — без них заявку нельзя отправить на расчёт (обычно данные из ответа завода). "
                                        "Обязательное при создании обязательно и перед расчётом. Обязательные технические характеристики — в «Каталог → Шаблоны технических характеристик».",
                                "options": [{"value": k, "label": t} for k, (t, _c) in _REQUEST_FIELDS.items()]},
    "margin_threshold_scale": {"group": "Маржа и визы", "title": "Порог маржи по стоимости сделки", "type": "table",
                               "help": "Разный порог для сделок разной стоимости (цена без НДС, ₽): первая подходящая строка «до»; последняя строка с пустым «до» — «свыше». Пусто — для всех сделок действует «Порог маржи».",
                               "columns": [{"key": "up_to_rub", "label": "Цена сделки до, ₽ (без НДС)", "type": "number", "nullable": True}, {"key": "pct", "label": "Порог маржи, %", "type": "number"}]},
    "cash_gap_limit_rub": {"group": "Маржа и визы", "title": "Лимит кассового разрыва", "unit": "₽", "type": "number", "nullable": True,
                           "help": "Кассовый разрыв больше лимита требует визы ФД. Пусто — лимита нет."},
    "gd_deal_limit_rub": {"group": "Маржа и визы", "title": "Сумма сделки для визы ЗГД", "unit": "₽", "type": "number", "nullable": True,
                          "help": "Сделки дороже этой суммы визирует заместитель генерального директора (ЗГД). Пусто — не требуется."},
    "approval_ladder": {"group": "Маржа и визы", "title": "Ступени визации", "type": "table",
                        "help": "Порядок виз и условия, при которых ступень включается.",
                        "columns": [{"key": "name", "label": "Ступень", "type": "text"},
                                    {"key": "role", "label": "Кто визирует", "type": "select", "options": [{"value": "cd", "label": "КД"}, {"value": "fd", "label": "ФД"}, {"value": "gd", "label": "ЗГД"}]},
                                    {"key": "condition", "label": "Условие (служебное)", "type": "text"},
                                    {"key": "sla_days", "label": "Срок, раб. дн.", "type": "number"}]},
    # Сценарии и курс
    "scenario_dk": {"group": "Сценарии и прогноз курса", "title": "Отклонение курса в сценариях", "unit": "%", "type": "object", "fields": _PM,
                    "help": "На сколько процентов курс в сценарии отличается от базового (пессимистичный — дороже)."},
    "scenario_dt": {"group": "Сценарии и прогноз курса", "title": "Сдвиг сроков в сценариях", "unit": "дн.", "type": "object", "fields": _PM,
                    "help": "Задержка (+) или ускорение (−) производства и поставки относительно базового сценария."},
    "use_historical_volatility": {"group": "Сценарии и прогноз курса", "title": "Учитывать историческую волатильность курса", "type": "bool",
                                  "help": "Расширять диапазон сценариев по фактическим колебаниям курса за прошлые годы."},
    "vol_multipliers": {"group": "Сценарии и прогноз курса", "title": "Множители волатильности", "type": "object", "fields": _PM,
                        "help": "Какую часть исторической волатильности добавлять к сценарию."},
    "fx_weights": {"group": "Сценарии и прогноз курса", "title": "Веса методов прогноза курса", "type": "object",
                   "fields": [{"key": "forward", "label": "Форвард"}, {"key": "trend", "label": "Тренд и сезонность"}, {"key": "expert", "label": "Экспертная оценка"}],
                   "help": "Доли методов в итоговом прогнозе, в сумме 1 (например 0,4 / 0,3 / 0,3)."},
    "fx_history_years": {"group": "Сценарии и прогноз курса", "title": "Глубина истории курса", "unit": "лет", "type": "number"},
    "fx_expert_points": {"group": "Сценарии и прогноз курса", "title": "Экспертные точки курса", "type": "expert_points",
                         "help": "Ожидаемый курс валюты к рублю на даты (например, по прогнозу банков). Участвует в прогнозе с весом «Экспертная оценка»."},
    "kp_fx_clause_pct": {"group": "Сценарии и прогноз курса", "title": "Оговорка о курсе в КП", "unit": "%", "type": "number",
                         "help": "При изменении курса больше чем на эту величину цена КП пересматривается (текст в КП)."},
    # Стоимость денег и банк
    "key_rate_pct": {"group": "Стоимость денег и банк", "title": "Ключевая ставка ЦБ РФ", "unit": "%", "type": "number"},
    "pboc_rate_pct": {"group": "Стоимость денег и банк", "title": "Ставка Народного банка Китая", "unit": "%", "type": "number"},
    "foreign_rates_pct": {"group": "Стоимость денег и банк", "title": "Ставки по валютам (для форварда)", "unit": "%", "type": "dict", "key_label": "Валюта"},
    "financing_rate_pct": {"group": "Стоимость денег и банк", "title": "Ставка финансирования", "unit": "% годовых", "type": "number",
                           "help": "Стоимость денег для кассового разрыва."},
    "deposit_rate_pct": {"group": "Стоимость денег и банк", "title": "Ставка размещения", "unit": "% годовых", "type": "number", "nullable": True,
                         "help": "Доход на свободные деньги. Пусто — не учитывается."},
    "conversion_fee_pct": {"group": "Стоимость денег и банк", "title": "Комиссия за конвертацию", "unit": "%", "type": "number"},
    "transfer_fee": {"group": "Стоимость денег и банк", "title": "Комиссия за перевод", "type": "object",
                     "fields": [{"key": "mode", "label": "Как считать", "type": "select", "options": [
                                    {"value": "fixed", "label": "фиксированная сумма"}, {"value": "pct", "label": "процент от суммы"},
                                    {"value": "both", "label": "процент + фиксированная сумма"}]},
                                {"key": "fixed_rub", "label": "Фиксированная сумма, ₽"}, {"key": "pct", "label": "Процент от суммы перевода, %"}],
                     "help": "За каждый платёж заводу и каждый валютный платёж."},
    "external_commission_pct": {"group": "Комиссии", "title": "Внешняя комиссия", "unit": "% от цены клиента", "type": "number",
                                "help": "Статья 18 себестоимости; выплачивается вместе с оплатами клиента. Меняют КД или ЗГД."},
    "manager_commission_pct": {"group": "Комиссии", "title": "Комиссия менеджера", "unit": "% от себестоимости", "type": "number",
                               "help": "Статья 19: от суммы статей 1–17. Меняют КД или ЗГД."},
    "cd_commission_pct": {"group": "Комиссии", "title": "Комиссия КД", "unit": "% от себестоимости", "type": "number",
                          "help": "Статья 20: от суммы статей 1–17. Меняет ЗГД."},
    "door_to_door_border_pct": {"group": "Таможня и утилизационный сбор", "title": "Единая стоимость доставки: доля до границы РФ", "unit": "%", "type": "number",
                                "help": "Если логист вводит доставку завод → клиент одной суммой: эта доля — до границы РФ (входит в таможенную стоимость), "
                                        "остальное — от границы до клиента. Меняют КД или ЗГД."},
    "util_base_rate_rub": {"group": "Таможня и утилизационный сбор", "title": "Утилизационный сбор: базовая ставка", "unit": "₽", "type": "number",
                           "help": "Постановление Правительства РФ № 81 (самоходные машины). Подставляется логисту; сбор на одну машину = базовая ставка × коэффициент. Проверьте действующую редакцию."},
    "customs_fee_scale": {"group": "Таможня и утилизационный сбор", "title": "Таможенный сбор за ДТ: шкала", "type": "table",
                          "columns": [{"key": "up_to_rub", "label": "Таможенная стоимость до, ₽ (пусто — без предела)"}, {"key": "fee_rub", "label": "Сбор, ₽"}],
                          "help": "Один сбор на декларацию: в расчёте — на партию по её таможенной стоимости, делится между позициями партии. "
                                  "Постановление Правительства РФ № 1637 в редакции № 1638 (с 01.01.2026). Логист может ввести сумму вручную."},
    "util_coefficients": {"group": "Таможня и утилизационный сбор", "title": "Коэффициенты утилизационного сбора", "type": "table",
                          "columns": [{"key": "hs_prefix", "label": "Код ТН ВЭД (начало)", "type": "text"}, {"key": "machine_type", "label": "Вид техники (тип машины)", "type": "text"},
                                      {"key": "coefficient", "label": "Коэффициент"}, {"key": "comment", "label": "Основание / комментарий", "type": "text"}],
                          "help": "Подсказка логисту: коэффициент выбирается по коду ТН ВЭД (самое длинное совпадение начала кода) и типу машины. Логист может изменить."},
    "guarantee_rate_pct": {"group": "Стоимость денег и банк", "title": "Ставка банковской гарантии (прочие)", "unit": "% годовых", "type": "number"},
    "advance_guarantee_cost": {"group": "Стоимость денег и банк", "title": "Банковская гарантия на аванс клиента", "type": "object",
                               "help": "Расход в статье 13, если в условиях клиента есть аванс. КД может изменить в сделке.",
                               "fields": [{"key": "enabled", "label": "Учитывать", "type": "bool"},
                                          {"key": "mode", "label": "Способ расчёта", "type": "select",
                                           "options": [{"value": "one_time_pct", "label": "разовый % от аванса"}, {"value": "annual_pct", "label": "% годовых до поставки"}, {"value": "fixed", "label": "фиксированная сумма, ₽"}]},
                                          {"key": "value", "label": "Значение"}]},
    # НДС
    "service_labor_cost_rate": {"group": "Сервис", "title": "Ставка ФОТ инженера (себестоимость наряда)", "unit": "₽/ч", "type": "number"},
    "service_payment_days": {"group": "Сервис", "title": "Срок оплаты сервисного акта, если в договоре не указан", "unit": "дн.", "type": "number"},
    "sales_vat_pct": {"group": "НДС", "title": "НДС с продажи", "unit": "%", "type": "number",
                      "help": "Пересчёт цены «с НДС ↔ без НДС»; в денежном потоке — НДС в оплатах клиента и платежи НДС в бюджет 28-го числа трёх месяцев после квартала (D-121)."},
    "client_request_cd_approval": {"group": "Заявка", "title": "Список позиций из ТЗ подтверждает КД или ЗГД", "type": "bool",
                                   "help": "D-316. Включено: менеджер отправляет разобранный запрос клиента на подтверждение, позиции создаются после визы КД или ЗГД. Выключено: позиции создаёт менеджер."},
    "contacts_consent_required": {"group": "Персональные данные", "title": "Требовать отметку о согласии у контактов клиентов", "type": "bool",
                                  "help": "152-ФЗ (D-184). Выключено: хранятся рабочие телефон и почту, основание — договор с клиентом. Включено: новый контакт сохраняется только с датой и источником согласия."},
    "import_vat_in_cost": {"group": "НДС", "title": "Ввозной НДС — расход (не возмещается)", "type": "bool",
                           "help": "Выключено: ввозной НДС уплачивается на дату ДТ и принимается к вычету в квартале ввоза — влияет на кассовый разрыв и стоимость денег."},
    # Накладные и резервы
    "overhead_scale": {"group": "Накладные и резервы", "title": "Шкала накладных расходов", "type": "table",
                       "help": "Процент накладных от себестоимости в зависимости от суммы сделки. Пустая граница — «и выше».",
                       "columns": [{"key": "up_to_rub", "label": "Сумма сделки до, ₽", "type": "number", "nullable": True}, {"key": "pct", "label": "Накладные, %", "type": "number"}]},
    "overhead_actual_pct_last_year": {"group": "Накладные и резервы", "title": "Фактические накладные прошлого года", "unit": "%", "type": "number", "nullable": True,
                                      "help": "Справочно, для сравнения со шкалой."},
    "warranty_reserve_pct_by_type": {"group": "Сервис", "title": "Расходы на гарантийные случаи", "unit": "% от цены завода", "type": "dict", "key_label": "Тип машины",
                                     "help": "Статья 15 себестоимости; меняется по типу машины и по каждой позиции в блоке сервиса. Ориентир: производители "
                                             "тяжёлой техники закладывают на гарантию в среднем ≈1,4 % выручки; по умолчанию 1,5 % от цены завода. "
                                             "«default» — для типов, которых нет в списке."},
    "unplanned_reserve_pct": {"group": "Накладные и резервы", "title": "Резерв на непредвиденные расходы", "unit": "%", "type": "number"},
    # Сервис
    "labour_rates_rub_per_hour": {"group": "Сервис", "title": "Ставки работ сервиса", "unit": "₽/ч", "type": "object",
                                  "fields": [{"key": "engineer_1", "label": "Инженер 1 категории"}, {"key": "engineer_2", "label": "Инженер 2 категории"}, {"key": "mechanic", "label": "Механик"}]},
    "region_norms": {"group": "Сервис", "title": "Нормативы выездов по регионам", "type": "dict_table", "key_label": "Регион",
                     "columns": [{"key": "travel_rub", "label": "Проезд, ₽"}, {"key": "lodging_rub_per_day", "label": "Проживание, ₽/сут"},
                                 {"key": "per_diem_rub", "label": "Суточные, ₽"}, {"key": "travel_hours", "label": "В пути, ч"}],
                     "help": "Для каждого региона: проезд, проживание в сутки, суточные (₽), часы в пути. «default» — для остальных."},
    "hours_per_month_by_type": {"group": "Сервис", "title": "Наработка в месяц по типу машины", "unit": "м·ч", "type": "dict", "key_label": "Тип машины"},
    "commissioning_days": {"group": "Сервис", "title": "Длительность ПНР", "unit": "дн.", "type": "number"},
    # Контроль отклонений
    "price_deviation_pct": {"group": "Контроль отклонений", "title": "Отклонение цены завода от истории", "unit": "%", "type": "number",
                            "help": "Больше — менеджер обязан написать комментарий."},
    "logistics_deviation_pct": {"group": "Контроль отклонений", "title": "Отклонение логистики от истории", "unit": "%", "type": "number",
                                "help": "Больше — логист обязан написать комментарий."},
    "plan_fact_deviation_pct": {"group": "Контроль отклонений", "title": "Допустимое отклонение план/факт", "unit": "%", "type": "number"},
    "plan_fact_date_days": {"group": "Контроль отклонений", "title": "Отклонение срока от плана на подписании — задача указать причину", "unit": "дн.", "type": "number"},
    "plan_fact_margin_pp": {"group": "Контроль отклонений", "title": "Отклонение маржи от плана на подписании — задача указать причину", "unit": "п.п.", "type": "number"},
    "fd_visa_escalation_days": {"group": "Контроль отклонений", "title": "Виза ФД: передать ЗГД, если нет ответа", "unit": "раб. дн.", "type": "number",
                                "help": "ФД не завизировал и не отказал за это число рабочих дней — виза переходит ЗГД (D-112). 0 — не передавать."},
    # Сроки
    "contract_penalty_defaults": {"group": "Юридический блок", "title": "Типовые неустойки для новых договоров", "type": "json",
                                  "help": "По умолчанию: просрочка поставки 0,1 % в день, не более 5 %; просрочка оплаты 0,1 % в день; общая ответственность до 10 % цены. Меняет ЗГД."},
    "contract_gd_threshold": {"group": "Юридический блок", "title": "Порог визы ЗГД по договорам", "unit": "₽", "type": "number",
                              "help": "Договоры с ценой выше порога (в пересчёте на рубли) и без цены согласует ЗГД. Юрист и ФД согласуют всегда, КД — закупки под заказы клиентов."},
    "memo_gd_threshold": {"group": "Документооборот", "title": "Порог визы ЗГД по служебным запискам", "unit": "₽", "type": "number",
                          "help": "Записку на сумму больше порога последним визирует ЗГД. Валюта пересчитывается по курсу ЦБ; если курса нет, виза ЗГД нужна. Отправленные записки не меняются."},
    "workplace_blocks": {"group": "Рабочее место", "title": "Обязательные блоки главной страницы по ролям", "type": "json",
                         "help": "Задаёт ЗГД на главной странице («Настроить блоки»); закреплённые блоки сотрудник скрыть не может."},
    "legal_ai": {"group": "Юридический блок", "title": "ИИ-анализ договоров: провайдер и модель", "type": "json",
                 "help": "Меняется ЗГД в «Юридический блок → Правила». Ключи — только в backend/.env."},
    "waiting_check_days": {"group": "Сроки и календарь", "title": "Напоминание уточнить решение клиента после КП", "unit": "раб. дн.", "type": "number",
                           "help": "Через сколько рабочих дней после отправки КП (и после каждого уточнения без даты) менеджеру ставится задача уточнить статус у клиента."},
    "sla_days": {"group": "Сроки и календарь", "title": "Сроки выполнения задач (SLA)", "unit": "раб. дн.", "type": "object",
                 "fields": [{"key": "logistics", "label": "Логист"}, {"key": "service", "label": "Сервис"}, {"key": "cd", "label": "КД"},
                            {"key": "fd", "label": "ФД"}, {"key": "gd", "label": "ЗГД"}, {"key": "manager_rework", "label": "Доработка менеджером"}]},
    "kp_validity_days": {"group": "Сроки и календарь", "title": "Срок действия КП", "unit": "дн.", "type": "number"},
    # Запасные части
    "parts_margin_bands": {"group": "Запасные части", "title": "Порог маржи по себестоимости строки", "type": "table",
                           "columns": [{"key": "up_to_rub", "label": "Себестоимость строки до, ₽", "type": "number", "nullable": True},
                                       {"key": "pct", "label": "Порог маржи, %", "type": "number"}],
                           "help": "Цена ниже порога — виза КД (в пределах допуска) или ФД."},
    "parts_min_margin_kp_rub": {"group": "Запасные части", "title": "Минимальная маржа КП", "unit": "₽", "type": "number",
                                "help": "Если маржа по строкам меньше — в КП добавляется строка «Обработка заказа» на разницу."},
    "parts_cd_tolerance_pp": {"group": "Запасные части", "title": "Допуск КД ниже порога маржи", "unit": "п. п.", "type": "number",
                              "help": "Ниже порога не более чем на допуск — утверждает КД, больше — ФД."},
    "parts_kp_validity_days": {"group": "Запасные части", "title": "Срок действия КП и мягкого резерва", "unit": "дн.", "type": "number"},
    "parts_to_reminder_days": {"group": "Запасные части", "title": "Напоминание менеджеру о ТО машины клиента — за", "unit": "дн.", "type": "number"},
    "parts_sla_kp_days": {"group": "Запасные части", "title": "Норматив: КП клиенту после заявки", "unit": "дн.", "type": "number",
                          "help": "По аварийной заявке («машина стоит») норматив вдвое короче и уведомляется КД."},
    "parts_sla_po_confirm_days": {"group": "Запасные части", "title": "Норматив: подтверждение заказа поставщиком", "unit": "дн.", "type": "number"},
    "lc_opening_days": {"group": "Сроки и календарь", "title": "Открытие аккредитива после контракта (план)", "unit": "дн.", "type": "number"},
    "factory_contract_lag_days": {"group": "Сроки и календарь", "title": "Контракт с заводом после контракта с клиентом", "unit": "дн.", "type": "number"},
    "delivery_reserve_pct": {"group": "Сроки и календарь", "title": "Резерв к сроку поставки в КП", "unit": "%", "type": "number",
                             "help": "Срок для клиента = расчётный × (1 + резерв), с округлением до целой недели."},
    "rf_delivery_days_default": {"group": "Сроки и календарь", "title": "Доставка по РФ после выпуска ДТ (по умолчанию)", "unit": "дн.", "type": "number"},
    "local_options_order_reserve_days": {"group": "Сроки и календарь", "title": "Запас при заказе опций РФ", "unit": "дн.", "type": "number"},
    "service_trip_vat_pct": {"group": "Сервис", "title": "НДС в нормативах выездов (проезд, проживание)", "unit": "%", "type": "number",
                             "help": "Нормативы проезда и проживания вводятся с НДС. Входящий НДС не входит в себестоимость и принимается к вычету "
                                     "в квартале оплаты. Суточные и работа инженеров — без НДС. 0 — нормативы без НДС."},
    "engineer_pay_mode": {"group": "Сервис", "title": "Оплата своих инженеров по умолчанию", "type": "select",
                          "options": [{"value": "salary", "label": "оклад (в постоянных расходах)"}, {"value": "hourly", "label": "за закрытые часы по ставке"}],
                          "help": "Оклад: работы инженеров входят в себестоимость сделки, но не в платёжный календарь (зарплата уже в постоянных расходах). "
                                  "За закрытые часы: часы × ставка за 1 час, оплата после закрытия месяца работ. Меняется в расчёте сервиса позиции."},
    "engineer_hour_rate_rub": {"group": "Сервис", "title": "Ставка за 1 закрытый час инженера", "unit": "₽/ч", "type": "number",
                               "help": "Для оплаты за закрытые часы: полная стоимость часа для компании (с взносами)."},
    "install_crew_size": {"group": "Сервис", "title": "Бригада на монтаж опции РФ", "unit": "чел.", "type": "number"},
    "rf_holidays": {"group": "Сроки и календарь", "title": "Дополнительные нерабочие дни", "type": "dates",
                    "help": "Переносы и праздники сверх производственного календаря, по одной дате в строке (ГГГГ-ММ-ДД)."},
    # Условия оплаты
    "default_client_payment_scheme": {"group": "Условия оплаты по умолчанию", "title": "Типовая схема оплаты клиента", "type": "table", "columns": _SCHEME_COLS,
                                      "help": "Применяется в расчёте, пока КД не задал условия в сделке."},
    "default_factory_payment_scheme": {"group": "Условия оплаты по умолчанию", "title": "Типовая схема оплаты заводу", "type": "table", "columns": _SCHEME_COLS},
    # Интеграции и КП
    "translator_provider": {"group": "Интеграции и КП", "title": "Переводчик", "type": "select",
                            "options": [{"value": "yandex", "label": "Яндекс Переводчик"}, {"value": "console", "label": "не подключён (только глоссарий)"}]},
    "kp_brand_default": {"group": "Интеграции и КП", "title": "Подача КП по умолчанию", "type": "select",
                         "options": [{"value": "factory", "label": "под маркой завода"}, {"value": "company", "label": "под брендом компании"}]},
}
GROUP_ORDER = ["Заявка", "Маржа и визы", "Возвраты на доработку", "Комиссии", "Условия оплаты по умолчанию", "Стоимость денег и банк", "Сценарии и прогноз курса", "НДС",
               "Накладные и резервы", "Сервис", "Таможня и утилизационный сбор", "Контроль отклонений", "Сроки и календарь", "Документооборот", "Интеграции и КП"]


# служебные ключи: не показываются на экране «Настройки» и не меняются через него (только своим действием с подтверждением)
INTERNAL_KEYS = {"file_scan_bypass", "request_header_rows", "logistics_tech_fields", "logistics_carriers"}


def meta() -> dict:
    """Описание всех ключей для экрана настроек; ключи без описания — в группу «Прочее» (тип json)."""
    items = {k: {"key": k, **META.get(k, {"group": "Прочее", "title": k, "type": "json"})} for k in DEFAULTS if k not in INTERNAL_KEYS}
    return {"groups": GROUP_ORDER + ["Прочее"], "items": items}


def customs_fee(customs_value_rub: float, scale: list | None) -> float:
    """Таможенный сбор за ДТ по шкале (на декларацию)."""
    rows = [r for r in (scale or DEFAULTS["customs_fee_scale"]) if isinstance(r, dict) and r.get("fee_rub") not in (None, "")]
    if customs_value_rub <= 0 or not rows:
        return 0.0
    rows.sort(key=lambda r: float("inf") if r.get("up_to_rub") in (None, "") else float(r["up_to_rub"]))
    for r in rows:
        lim = r.get("up_to_rub")
        if lim in (None, "") or customs_value_rub <= float(lim):
            return float(r["fee_rub"])
    return float(rows[-1]["fee_rub"])
