"""D-265: группы контрагентов хозяйственной деятельности.

Клиенты и поставщики техники — свои справочники (clients, factories). Все прочие стороны платежей и договоров — «Прочие контрагенты»
(таблица counterparties) с группой. Список групп — по умолчанию ниже; ЗГД может дополнить его в настройках (ключ counterparty_groups:
[{key, title}]). Группа подсказывается по назначению платежа и наименованию — человек может выбрать другую.
"""
from __future__ import annotations

import re
from typing import Optional

from sqlalchemy.orm import Session

DEFAULT_GROUPS: list[tuple[str, str]] = [
    ("carrier", "Перевозчики и экспедиторы"),
    ("customs", "Таможенные брокеры и СВХ"),
    ("contractor", "Подрядчики: монтаж, ПНР, ремонт"),
    ("service_partner", "Сервисные партнёры"),
    ("parts_supplier", "Поставщики материалов и комплектующих"),
    ("certification", "Сертификация и испытания"),
    ("lease", "Аренда: офис, склад, техника"),
    ("bank", "Банки и лизинг"),
    ("insurance", "Страхование"),
    ("telecom_it", "Связь, ИТ и программы"),
    ("consulting", "Консалтинг, аудит, юристы"),
    ("marketing", "Реклама и выставки"),
    ("travel", "Командировки: билеты, гостиницы"),
    ("office", "Хозяйственные расходы: канцелярия, клининг, вода"),
    ("utilities", "Коммунальные услуги"),
    ("staff_services", "Обучение, подбор и медосмотры"),
    ("state", "Госорганы и бюджет: ФНС, ФТС, фонды"),
    ("agent", "Агенты и посредники"),
    ("other", "Прочие"),
]

# подсказка группы: (группа, слова в назначении платежа или наименовании)
_HINTS: list[tuple[str, str]] = [
    ("state", r"\bКБК\b|\bУФК\b|ИФНС|налог|страховые взносы|ФТС|таможенн\w* пошлин|таможенн\w* сбор|госпошлин|\bСФР\b|\bФСС\b|казначейств"),
    ("customs", r"таможенн\w* (?:брокер|представит|оформлен)|декларирован|\bСВХ\b|временн\w* хранен"),
    ("carrier", r"перевоз|экспедир|транспортн\w* услуг|доставк|логисти|грузоперевоз|ТЭО|фрахт|автотранспорт"),
    ("lease", r"аренд|субаренд|найм помещ"),
    ("bank", r"\bбанк\b|комисси\w* банк|лизинг|\bРКО\b|обслуживани\w* сч[её]т|ПАО Сбербанк|АО .?Альфа-Банк|ВТБ"),
    ("insurance", r"страхов\w* (?:преми|полис|договор)|\bОСАГО\b|\bКАСКО\b|страхов\w* компан"),
    ("telecom_it", r"связь|интернет|телефон|хостинг|облач|лицензи\w* (?:ПО|программ)|1С|сервер|домен|ИТ-услуг|программн\w* обеспечен"),
    ("consulting", r"консультац|аудит|юридическ\w* услуг|бухгалтерск\w* услуг|оценк\w* (?:имущ|стоим)|нотари"),
    ("marketing", r"реклам|выставк|продвижен|маркетинг|полиграф|печать буклет"),
    ("travel", r"авиабилет|ж/?д билет|билет|гостиниц|прожив|командиров|трансфер"),
    ("utilities", r"электроэнерг|теплоснаб|водоснаб|коммунальн|вывоз (?:мусора|ТКО)"),
    ("office", r"канцеляр|клининг|уборк|питьев\w* вод|хозяйственн|охран"),
    ("staff_services", r"обучени|курс\w* повышен|медосмотр|медицинск\w* осмотр|подбор персонал|кадров\w* агент"),
    ("certification", r"сертифик|декларац\w* соответств|испытан|экспертиз"),
    ("contractor", r"монтаж|пусконалад|\bПНР\b|ремонт|подряд|строительн"),
]


# D-346: по наименованию — сильнее, чем по назначению («АО Банк» с комиссией за перевод — банк, а не перевозчик)
_NAME_HINTS: list[tuple[str, str]] = [
    ("state", r"\bИ?ФНС\b|казначейств|таможенн\w* служб|социальн\w* фонд"),
    ("insurance", r"страхов|ингосстрах|росгосстрах|\bСК\b"),
    ("bank", r"банк\b|банка\b|лизинг"),
    ("telecom_it", r"телеком|мегафон|\bМТС\b|мобильн\w* телесистем|вымпел"),
]


def is_bank(name: str) -> bool:
    return bool(re.search(r"банк|\bbank\b|\bbanka?s?i\b", name or "", re.I))


def groups(db: Optional[Session] = None) -> list[dict]:
    """Список групп: по умолчанию + добавленные ЗГД в настройках (ключ counterparty_groups)."""
    out = [{"key": k, "title": t} for k, t in DEFAULT_GROUPS]
    if db is not None:
        from . import settings_service
        extra = settings_service.get(db, "counterparty_groups") or []
        have = {g["key"] for g in out}
        for x in extra if isinstance(extra, list) else []:
            k, t = str((x or {}).get("key") or "").strip(), str((x or {}).get("title") or "").strip()
            if k and t and k not in have and re.fullmatch(r"[a-z0-9_]{2,32}", k):
                out.insert(len(out) - 1, {"key": k, "title": t})
                have.add(k)
    return out


def titles(db: Optional[Session] = None) -> dict[str, str]:
    return {g["key"]: g["title"] for g in groups(db)}


def guess(*texts: str) -> str:
    """Группа по назначению платежа и наименованию; не узнали — «Прочие»."""
    from .finance.counterparties import clean_name
    name = clean_name(texts[1]) if len(texts) > 1 else ""   # без «Р/С … в Банк …»: банк плательщика — не он сам
    for key, rx in _NAME_HINTS:
        if name and re.search(rx, name, re.I):
            return key
    text = " ".join(t for t in (texts[0] if texts else "", name) if t)
    for key, rx in _HINTS:
        if re.search(rx, text, re.I):
            return key
    return "other"
