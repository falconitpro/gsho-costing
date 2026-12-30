"""Единые формы рабочих регистров и правила обязательности для API и интерфейса."""

import re
from datetime import date
from decimal import Decimal

from fastapi import HTTPException

PROOFS = "Доказательства"
PAPERS = "Процессуальные документы"
MONEY = "Финансы"
WRITS = "Исполнение"
INSOLVENCY = "Банкротство"
EXPERIENCE = "Опыт"
DOCS = [
    "Исковое заявление",
    "Встречный иск",
    "Отзыв",
    "Возражения",
    "Письменные пояснения",
    "Ходатайство",
    "Апелляционная жалоба",
    "Кассационная жалоба",
    "Мировое соглашение",
    "Заявление о выдаче исполнительного листа",
    "Заявление о включении в реестр",
    "Жалоба на бездействие пристава",
    "Иное заявление",
]
COSTS = ["Госпошлина", "Представитель", "Экспертиза", "Командировка", "Прочие расходы"]
DEMANDS = [
    "Основной долг",
    "Неустойка",
    "Пени",
    "Проценты",
    "Убытки",
    "Упущенная выгода",
    "Возмещение расходов",
]


def f(key, label, kind="text", required=False):
    return {
        "key": key,
        "label": label,
        "type": "select" if isinstance(kind, list) else kind,
        "required": required,
        "choices": kind if isinstance(kind, list) else [],
    }


def choice(key, label, *items):
    return f(key, label, list(items), True)


title = f("title", "Наименование", required=True)
amount = f("amount", "Сумма в валюте дела", "money", True)
note = f("note", "Подробности, основание, результат", "area")
day = f("day", "Дата события", "date")
files = f("files", "Материалы и версии", "files")
due = f("due", "Контроль в календаре, 17:00 МСК", "date")
direction = choice("direction", "Направление", "В нашу пользу", "С нас")
FORMS = {}


def register(key, section, label, *fields):
    FORMS[key] = {"section": section, "label": label, "fields": list(fields)}


register(
    "proof",
    PROOFS,
    "Обстоятельство",
    f("title", "Что нужно доказать", required=True),
    choice("party", "Кто доказывает", "Мы", "Оппонент", "Обе стороны", "Третье лицо"),
    choice(
        "strength",
        "Достаточность",
        "Нет доказательств",
        "Частично",
        "Спорно",
        "Подтверждено",
        "Опровергнуто",
    ),
    files,
    f("against", "Опровергающие материалы", "files"),
    f("gap", "Чего не хватает, противоречия", "area"),
    note,
    due,
)
register(
    "plan",
    PROOFS,
    "Стратегия",
    title,
    choice(
        "variant",
        "Вариант",
        "Основная",
        "Альтернативная",
        "Переговоры",
        "Подготовка к заседанию",
    ),
    f("position", "Доводы и цель", "area", True),
    f("objections", "Аргументы другой стороны", "area"),
    f("response", "Ответ, вопросы и дальнейшие действия", "area"),
    files,
    due,
)
register(
    "paper",
    PAPERS,
    "Проект документа",
    f("title", "Вид документа", DOCS, True),
    f("addressee", "Суд или адресат", required=True),
    f("parties", "Стороны, адреса и реквизиты", "area", True),
    f("facts", "Обстоятельства и обоснование", "area", True),
    f("request", "Просительная часть или условия соглашения", "area", True),
    f("signer", "Подписант", required=True),
    f("poa", "Доверенность", "poa"),
    f("authority", "Основание и специальные полномочия", "area", True),
    files,
    f(
        "checked",
        "Сверены реквизиты, полномочия, пошлина, копии и комплект приложений",
        "check",
    ),
    due,
)
register(
    "money",
    MONEY,
    "Требование или расход",
    f("title", "Статья", DEMANDS + COSTS, True),
    direction,
    f("amount", "Фиксированная сумма (если нет расчёта)", "money"),
    f("principal", "База для расчёта", "money"),
    f("rate", "Ставка, %", "rate"),
    f("period", "Вид ставки", ["За день", "Годовая / 365", "Годовая / 366"]),
    f("start", "С даты включительно", "date"),
    f("end", "По дату включительно", "date"),
    f("cap", "Предельная сумма", "money"),
    f("basis", "Основание и период начисления", required=True),
    files,
)
register(
    "award",
    MONEY,
    "Присуждено",
    f("title", "Акт и требование", required=True),
    direction,
    amount,
    day,
    files,
    note,
)
register(
    "payment",
    MONEY,
    "Фактическое исполнение",
    f("title", "Подтверждение оплаты", required=True),
    direction,
    f("transaction", "Проведённая операция", "transaction"),
    f("amount", "Без привязки к банку: сумма", "money"),
    day,
    files,
    note,
)
register(
    "scenario",
    MONEY,
    "Сценарий и мировое",
    choice("title", "Сценарий", "Базовый", "Оптимистичный", "Негативный"),
    direction,
    f("amount", "Ожидаемая сумма до поправок", "money", True),
    f("win", "Вероятность успеха, %", "percent", True),
    f("collect", "Исполнение при успехе, %", "percent", True),
    f("cost", "Будущие расходы", "money"),
    f("day", "Дата прогноза", "date", True),
    f("offer", "Сумма мирового соглашения", "money"),
    f("offer_day", "Дата оплаты по мировому", "date"),
    f("discount", "Годовая ставка простого дисконтирования, %", "rate"),
    note,
)
register(
    "writ",
    WRITS,
    "Исполнительный лист",
    f("title", "Номер листа или заявления", required=True),
    direction,
    f("effective", "Вступление решения в силу", "date"),
    f("requested", "Дата обращения за листом", "date"),
    f("received", "Дата получения", "date"),
    f("location", "Где оригинал, кто хранит", required=True),
    choice(
        "state",
        "Состояние",
        "Запрошен",
        "Получен",
        "Предъявлен в банк",
        "Предъявлен в ФССП",
        "Возвращён",
        "Исполнен",
        "Прекращено",
    ),
    f("filed", "Дата предъявления", "date"),
    f("number", "Номер производства"),
    f("bailiff", "Банк / пристав, подразделение и контакты"),
    f("amount", "Сумма листа (не прибавляется к присуждённому)", "money"),
    files,
    note,
    due,
)
register(
    "action",
    WRITS,
    "Действие и имущество",
    title,
    f("parent", "Исполнительный лист", "writ", True),
    choice(
        "type",
        "Действие",
        "Запрос",
        "Ответ",
        "Имущество",
        "Арест",
        "Обжалование бездействия",
        "Возврат",
        "Повторное предъявление",
        "Иное",
    ),
    day,
    note,
    files,
    due,
)
register(
    "installment",
    WRITS,
    "График исполнения",
    title,
    f("parent", "Исполнительный лист", "writ", True),
    amount,
    f("due", "Срок платежа, 17:00 МСК", "date", True),
    f("paid", "Связать с оплатой", "payment"),
    note,
)
register(
    "procedure",
    INSOLVENCY,
    "Процедура",
    f("title", "Должник, ИНН", required=True),
    choice(
        "state",
        "Стадия",
        "Проверка заявления",
        "Наблюдение",
        "Оздоровление",
        "Внешнее управление",
        "Конкурсное производство",
        "Реструктуризация",
        "Реализация имущества",
        "Мировое соглашение",
        "Прекращено",
        "Завершено",
    ),
    f("manager", "Управляющий, СРО и контакты"),
    f("publication", "Публикация и номер"),
    day,
    files,
    note,
    due,
)
proc = f("parent", "Процедура", "procedure", True)
register(
    "creditor",
    INSOLVENCY,
    "Требование кредитора",
    f("title", "Кредитор", required=True),
    proc,
    f("our", "Наша компания", "check"),
    choice(
        "state",
        "Статус",
        "Заявлено",
        "Включено",
        "Оспаривается",
        "Отказано",
        "Погашено",
    ),
    f("queue", "Очередь (положительное число)", "order", True),
    amount,
    f("secured", "Залог / особый режим", "check"),
    f("paid_amount", "Уже распределено", "money"),
    f("votes", "Голоса по реестру", "money"),
    files,
    note,
    due,
)
register(
    "estate",
    INSOLVENCY,
    "Масса и торги",
    title,
    proc,
    choice(
        "state",
        "Состояние",
        "Оценка",
        "Торги",
        "Продано",
        "Средства к распределению",
        "Исключено",
    ),
    amount,
    f("deduction", "Расходы и удержания", "money"),
    f("lot", "Лот, площадка и покупатель"),
    day,
    note,
    files,
    due,
)
register(
    "meeting",
    INSOLVENCY,
    "Собрание и голосование",
    title,
    proc,
    day,
    f("agenda", "Повестка, наша позиция", "area", True),
    f("yes", "За", "money"),
    f("no", "Против", "money"),
    f("abstain", "Воздержались", "money"),
    note,
    files,
    due,
)
register(
    "relationship",
    INSOLVENCY,
    "История отношений",
    title,
    proc,
    choice(
        "type",
        "Событие",
        "Договор",
        "Поставка",
        "Платёж",
        "Обеспечение",
        "Переписка",
        "Запрос управляющего",
        "Ответ управляющему",
        "Иное",
    ),
    f("day", "Дата события", "date", True),
    f("parties", "Участники и связи"),
    f("amount", "Сумма сделки, справочно", "money"),
    f("grounds", "Обычность условий, встречное исполнение, рыночность", "area"),
    files,
    note,
    due,
)
register(
    "dispute",
    INSOLVENCY,
    "Обособленный спор",
    title,
    proc,
    choice(
        "type",
        "Предмет",
        "Оспаривание сделки",
        "Субсидиарная ответственность",
        "Возражения кредитора",
        "Защита третьего лица",
        "Требование управляющего",
        "Иное",
    ),
    f("parties", "Участники и их роли"),
    f("exposure", "Риск для компании, руководителей, связанных лиц", "area"),
    f("related", "Связанное дело", "case"),
    day,
    files,
    note,
    due,
)
register(
    "lesson",
    EXPERIENCE,
    "Вывод по делу",
    title,
    choice(
        "cause",
        "Первопричина",
        "Договор",
        "Оплата",
        "Поставка",
        "Сервис",
        "Техника",
        "Документы",
        "Персонал",
        "Иное",
    ),
    f("outcome", "Итог и аргументы", "area", True),
    f(
        "prevent",
        "Как избежать повторения, поправка к договору или процессу",
        "area",
        True,
    ),
    files,
    due,
)


def require(condition, message):
    if not condition:
        raise HTTPException(422, message)


def parse(kind, values):
    require(kind in FORMS, "Неизвестный раздел")
    out = {}
    for field in FORMS[kind]["fields"]:
        k, t = field["key"], field["type"]
        v = values.get(k)
        if t == "files":
            v = v or []
            require(
                isinstance(v, list)
                and len(v) <= 50
                and all(isinstance(x, str) and 0 < len(x) <= 36 for x in v),
                "Проверьте приложения",
            )
            out[k] = list(dict.fromkeys(v))
            continue
        if t == "check":
            out[k] = v is True
            continue
        require(v is None or isinstance(v, str), "Нужна строка: " + field["label"])
        v = (v or "").strip()
        require(v or not field["required"], "Заполните: " + field["label"])
        require(
            len(v) <= (30000 if t == "area" else 500)
            and not re.search(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]", v),
            "Проверьте текст: " + field["label"],
        )
        if v:
            if t == "select":
                require(v in field["choices"], "Выберите из списка: " + field["label"])
            if t == "date":
                try:
                    v = date.fromisoformat(v).isoformat()
                except ValueError:
                    raise HTTPException(422, "Проверьте дату")
            if t in ("money", "rate", "percent", "order"):
                v = "".join(v.split()).replace(",", ".")
                require(
                    re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,6})?", v),
                    "Проверьте число: " + field["label"],
                )
                if t == "money":
                    require(
                        Decimal(v).as_tuple().exponent >= -2,
                        "Допускаются только копейки",
                    )
                if t == "percent":
                    require(Decimal(v) <= 100, "Вероятность вне 0–100%")
                if t == "order":
                    require(
                        v.isdigit() and 0 < int(v) <= 999,
                        "Очередь: целое число от 1 до 999",
                    )
                    v = str(int(v))
        out[k] = v
    return out
