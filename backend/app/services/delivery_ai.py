"""Вкладка «Поставка», этап 6: ИИ читает входящий документ рейса и готовит черновик для логиста.

Документы: коммерческий инвойс, ДС/СС, экспортная декларация КНР, ДТ, ДТС-1, выписка ЭПСМ и подписанная CMR.
Файл — тот, что логист приложил к документу или вехе рейса (PDF, DOCX, XLSX, скан или фото; сканы — через распознавание).

Что получает логист (ничего не сохраняется, пока он не нажмёт «Применить» или «Сохранить сверку»):
  rows       — строки сверки: «В документе» заполнено, итог предложен по правилам без ИИ (совпадает / расхождение / —);
  trip       — поля рейса (номер и дата инвойса, CMR, ДТ, тягач, прицеп, водитель, перевозчик) — только отличающиеся от CRM;
  machines   — заводской номер, номер и модель двигателя, мощность, год изготовления по машинам рейса;
  milestones — факты вех по датам документа (погрузка по CMR, граница, экспорт, ДТ подана, выпуск), только прошедшие и пустые.
Проверка без ИИ: каждое значение должно встречаться в тексте файла (номера — без учёта пробелов и дефисов, числа — с учётом
«1 350» и «2,5»), иначе оно помечается «нет в файле» и не предлагается к применению по умолчанию.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Optional

from ..core.clock import today

MAX_CHARS = 60000
CODES = ("invoice", "conformity_doc", "export_decl", "dt", "dts", "epsm", "cmr")

OCR_PROMPT = ("Это страницы транспортного или таможенного документа (инвойс, упаковочный лист, CMR, декларация, ДТ, выписка ЭПСМ, "
              "сертификат). Перепиши текст дословно на языке оригинала, таблицы — построчно через « | », номера, даты, числа и единицы "
              "без изменений. Штампы и отметки — отдельной строкой «[Штамп: …]». Нечитаемое — [неразборчиво]. Только текст.")

_MACHINE = ("\"machines\": [{\"model\": модель, \"serial\": заводской номер / VIN / PIN, \"engine_no\": номер двигателя, "
            "\"engine_model\": модель двигателя, \"power_kw\": мощность двигателя в кВт числом, \"year\": год изготовления}] — "
            "по каждой машине, если указаны; ЗИП и запчасти — не машины")
SCHEMA: dict[str, str] = {
    "invoice": ("{\"number\", \"date\", \"seller\": продавец, \"buyer\": покупатель, \"amount\": итоговая сумма числом, \"currency\": код валюты, "
                "\"contract\": номер контракта, \"items\": [{\"name\", \"model\", \"qty\"}], " + _MACHINE + "}"),
    "conformity_doc": ("{\"number\": регистрационный номер, \"date\": дата регистрации, \"type\": \"ДС\" или \"СС\", \"scheme\": схема (например 1с), "
                       "\"valid_until\": действует до, \"applicant\": заявитель, \"models\": модели в области действия, \"regulation\": технический регламент}"),
    "export_decl": ("{\"number\": номер декларации, \"date\": дата выпуска или подачи, \"places\": количество мест числом, "
                    "\"gross_kg\": вес брутто, кг числом, \"goods\": товар и количество одной строкой}"),
    "dt": ("{\"number\": регистрационный номер ДТ (вида 10702070/011226/5012345), \"filed\": дата регистрации ДТ, \"release\": дата выпуска "
           "(«выпуск разрешён»), \"hs\": [{\"goods\", \"code\": код ТН ВЭД 10 цифр}], \"goods\": товары и количество одной строкой, "
           "\"payments\": пошлина, НДС и сбор за ДТ одной строкой, " + _MACHINE + "}"),
    "dts": "{\"number\", \"date\", \"method\": номер метода определения таможенной стоимости, \"customs_value\": таможенная стоимость числом с валютой}",
    "epsm": ("{\"numbers\": [номера выписок], \"date\", \"status\": статус (действующий, погашен …), "
             "\"machines\": [{\"model\", \"serial\": заводской номер / PIN, \"epsm_no\": номер выписки этой машины}]}"),
    "cmr": ("{\"number\": номер CMR, \"date\": дата составления / погрузки (графа 21), \"carrier\": перевозчик (графа 16), "
            "\"vehicle\": госномер тягача, \"trailer\": госномер прицепа, \"driver\": водитель, \"border\": дата отметки таможни "
            "на границе или \"\", \"places\": количество мест числом, \"gross_kg\": брутто, кг числом}"),
}
TITLES = {"invoice": "коммерческий инвойс", "conformity_doc": "декларация (сертификат) соответствия ЕАЭС", "export_decl": "экспортная декларация КНР",
          "dt": "декларация на товары (ДТ) РФ", "dts": "декларация таможенной стоимости ДТС-1", "epsm": "выписка из электронного паспорта самоходной машины (ЭПСМ)",
          "cmr": "международная товарно-транспортная накладная CMR"}
# дата документа → веха рейса (факт)
MS_DATES = {"cmr": [("date", "picked"), ("border", "border")], "export_decl": [("date", "export")], "dt": [("filed", "dt_filed"), ("release", "release")]}
TRIP_MAP = {"invoice": [("number", "invoice_no"), ("date", "invoice_date")], "dt": [("number", "dt_no")],
            "cmr": [("number", "cmr_no"), ("date", "cmr_date"), ("carrier", "carrier"), ("vehicle", "vehicle"), ("trailer", "trailer"), ("driver", "driver")]}
TRIP_TITLES = {"invoice_no": "Инвойс №", "invoice_date": "Инвойс, дата", "dt_no": "ДТ рейса", "cmr_no": "CMR №", "cmr_date": "CMR, дата",
               "carrier": "Перевозчик", "vehicle": "Тягач, госномер", "trailer": "Прицеп", "driver": "Водитель"}
MACHINE_MAP = [("serial", "serial", "Заводской №"), ("engine_no", "engine_no", "№ двигателя"), ("engine_model", "engine_model", "Модель двигателя"),
               ("power_kw", "power_kw", "Мощность, кВт"), ("year", "manufactured", "Изготовлена")]


def _s(v: Any, n: int = 300) -> str:
    if isinstance(v, (list, tuple)):
        v = ", ".join(_s(x, n) for x in v if x not in (None, ""))
    elif isinstance(v, dict):
        v = " ".join(_s(x, n) for x in v.values() if x not in (None, ""))
    return re.sub(r"\s+", " ", str(v if v is not None else "")).strip()[:n]


def _alnum(s: Any) -> str:
    return re.sub(r"[^0-9a-zа-яё\u4e00-\u9fff]", "", str(s or "").lower())


def _date(v: Any) -> Optional[date]:
    s = _s(v, 40)
    for rx, order in ((r"(\d{4})[-./年](\d{1,2})[-./月](\d{1,2})", "ymd"), (r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", "dmy"),
                      (r"(\d{1,2})[./](\d{1,2})[./](\d{2})\b", "dmy2")):
        m = re.search(rx, s)
        if m:
            a, b, c = (int(x) for x in m.groups())
            try:
                return date(a, b, c) if order == "ymd" else date(c if order == "dmy" else 2000 + c, b, a)
            except ValueError:
                return None
    return None


def _num(v: Any) -> Optional[float]:
    """Первое число строки: «1 200 000», «1,200,000.00», «52 540,5», «2.5»."""
    m = re.search(r"\d[\d\s ,.]*", _s(v, 80))
    if not m:
        return None
    t = re.sub(r"[\s ]", "", m.group(0)).strip(",.")
    if "," in t and "." in t:
        t = t.replace(",", "") if t.rfind(".") > t.rfind(",") else t.replace(".", "").replace(",", ".")
    elif t.count(",") > 1:
        t = t.replace(",", "")
    elif t.count(".") > 1:
        t = t.replace(".", "")
    else:
        t = t.replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def _date_in(d: date, text: str) -> bool:
    flat = re.sub(r"\s", "", text)
    forms = {d.strftime("%d.%m.%Y"), d.strftime("%d.%m.%y"), d.isoformat(), d.strftime("%d/%m/%Y"), d.strftime("%Y/%m/%d"), d.strftime("%Y.%m.%d"),
             d.strftime("%d%m%y"), f"{d.year}年{d.month}月{d.day}日", f"{d.year}年{d.month:02d}月{d.day:02d}日", d.strftime("%d-%m-%Y")}
    return any(f in flat for f in forms)


def found(value: Any, text: str) -> bool:
    """Значение подтверждается текстом файла: дата — в любой обычной записи; номер — без пробелов и дефисов; числа — все."""
    s = _s(value)
    if not s:
        return True
    d = _date(s)
    if d and len(re.sub(r"\D", "", s)) >= 6 and len(s) <= 12:
        return _date_in(d, text)
    a = _alnum(s)
    if a and a in _alnum(text):
        return True
    words = [w for w in re.split(r"[\s,;]+", s) if len(_alnum(w)) >= 3]
    if not re.search(r"\d", s):        # текст (продавец, перевозчик) — достаточно большинства слов
        return bool(words) and sum(1 for w in words if _alnum(w) in _alnum(text)) * 2 >= len(words)
    flat = _alnum(text)
    for w in re.split(r"[\s,;:×]+", s):
        if not re.search(r"\d", w):
            continue
        dw = _date(w) if re.fullmatch(r"[\d./-]{6,10}", w) else None
        if not (_date_in(dw, text) if dw else _alnum(w) in flat):
            return False
    return sum(1 for w in words if _alnum(w) in flat or re.fullmatch(r"[\d./-]{6,10}", w)) * 2 >= len(words)


# ------------------------------------------------------------------ сравнение с ожидаемым (без ИИ)

def _models_ok(expected: str, actual: str) -> Optional[bool]:
    parts = [p.strip() for p in expected.split(",") if "×" in p]
    if not parts:
        return None
    a = _alnum(actual)
    nums = re.findall(r"\d+", actual)
    for p in parts:
        name, _, n = p.rpartition("×")
        if _alnum(name) not in a or n.strip() not in nums:
            return False
    return True


_CUR = {"usd": "USD", "$": "USD", "долл": "USD", "cny": "CNY", "rmb": "CNY", "¥": "CNY", "юан": "CNY", "eur": "EUR", "€": "EUR", "евро": "EUR",
        "rub": "RUB", "руб": "RUB", "₽": "RUB"}


def _currency(s: str) -> str:
    low = (s or "").lower()
    return next((v for k, v in _CUR.items() if k in low), "")


def compare(key: str, expected: str, actual: str) -> str:
    """Предлагаемый итог строки сверки: ok — совпадает, diff — расхождение, "" — решает логист."""
    if not actual or expected in ("", "—") or expected.startswith(("внесите", "сверить")):
        return ""
    if key == "serials":
        e = {_alnum(x) for x in expected.split(",") if _alnum(x)}
        a = {_alnum(x) for x in re.split(r"[,;\n]", actual) if _alnum(x)}
        return "" if not e or not a else ("ok" if e == a else "diff")
    if key == "models" or key == "scope":
        r = _models_ok(expected, actual)
        return "" if r is None else ("ok" if r else "diff")
    if key in ("amount", "places", "gross", "value"):
        ce, ca = _currency(expected), _currency(actual)
        if ce and ca and ce != ca:
            return ""                                                     # другая валюта — пересчёт решает логист
        e, a = _num(expected), _num(actual)
        if e is None or a is None:
            return ""
        return "ok" if abs(e - a) <= max(0.5, abs(e) * 0.005) else "diff"
    if key == "valid":
        e, a = _date(expected), _date(actual)
        return "" if not e or not a else ("ok" if a >= e else "diff")
    if key == "hs":
        e = set(re.findall(r"\d{10}", expected))
        a = set(re.findall(r"\d{10}", re.sub(r"\s", "", actual)))
        return "" if not e else ("ok" if e <= a else "diff")
    if key == "contract":
        e, a = _alnum(expected), _alnum(actual)
        return "ok" if e and (e in a or a in e) else "diff"
    if key == "status":
        return "ok" if "действ" in actual.lower() or "valid" in actual.lower() else "diff"
    if key == "method":
        return "ok" if re.search(r"\b1\b", actual) else "diff"
    if key in ("seller", "applicant"):
        e, a = _alnum(expected), _alnum(actual)
        return "ok" if e and a and (e in a or a in e) else ""          # имена на разных языках — решает логист
    if key == "reg":
        return "ok" if _alnum(expected) in _alnum(actual) else "diff"
    if key == "type":
        e = (expected.split() or [""])[0].upper()
        return "ok" if e and e in actual.upper() else "diff"
    return ""


# ------------------------------------------------------------------ строки сверки из ответа модели

def _fmt_d(v: Any) -> str:
    d = _date(v)
    return d.strftime("%d.%m.%Y") if d else _s(v, 40)


def _actuals(code: str, r: dict) -> dict[str, str]:
    ms = [m for m in (r.get("machines") or []) if isinstance(m, dict)]
    serials = ", ".join(_s(m.get("serial"), 60) for m in ms if _s(m.get("serial")))
    num_date = _s(r.get("number"), 80) + (f" от {_fmt_d(r.get('date'))}" if _s(r.get("date")) else "")
    if code == "invoice":
        items = [i for i in (r.get("items") or []) if isinstance(i, dict)]
        models = ", ".join(f"{_s(i.get('model') or i.get('name'), 80)} × {_s(i.get('qty'), 10)}" for i in items if _s(i.get("model") or i.get("name")))
        amount = _s(r.get("amount"), 40) + (f" {_s(r.get('currency'), 8)}" if _s(r.get("currency")) else "")
        return {"number": num_date, "seller": _s(r.get("seller")), "amount": amount.strip(), "models": models, "serials": serials, "contract": _s(r.get("contract"), 80)}
    if code == "conformity_doc":
        return {"number": _s(r.get("number"), 80), "type": f"{_s(r.get('type'), 10)} {_s(r.get('scheme'), 10)}".strip(), "valid": _fmt_d(r.get("valid_until")),
                "scope": _s(r.get("models")), "applicant": _s(r.get("applicant")), "reg": _s(r.get("regulation"), 80)}
    if code == "export_decl":
        return {"number": num_date, "places": _s(r.get("places"), 20), "gross": _s(r.get("gross_kg"), 20), "models": _s(r.get("goods"))}
    if code == "dt":
        hs = ", ".join(f"{_s(h.get('goods'), 80)}: {_s(h.get('code'), 14)}" for h in (r.get("hs") or []) if isinstance(h, dict) and _s(h.get("code")))
        return {"number": _s(r.get("number"), 80), "release": _fmt_d(r.get("release")), "hs": hs, "models": _s(r.get("goods")), "serials": serials,
                "payments": _s(r.get("payments"))}
    if code == "dts":
        return {"method": _s(r.get("method"), 40), "value": _s(r.get("customs_value"), 60)}
    if code == "epsm":
        return {"number": _s(r.get("numbers"), 200), "status": _s(r.get("status"), 60), "serials": serials}
    return {}


def _match_machines(rec: list[dict], ms: list[dict]) -> list[tuple[dict, dict]]:
    """Сопоставление машин документа с машинами рейса: по заводскому номеру, затем по порядку среди машин без номера."""
    pairs, used = [], set()
    rest = []
    for r in rec:
        sn = _alnum(r.get("serial"))
        m = next((m for m in ms if sn and _alnum(m.get("serial")) == sn and id(m) not in used), None)
        if m is not None:
            used.add(id(m))
            pairs.append((r, m))
        else:
            rest.append(r)
    free = [m for m in ms if id(m) not in used and not m.get("serial")]
    if rest and len(rest) <= len(free):
        pairs.extend(zip(rest, free))
    return pairs


def build(code: str, raw: dict, text: str, check_rows: list[dict], trip: dict, ms: list[dict], milestones: list[dict]) -> dict:
    """Черновик для логиста из ответа модели. Чистая функция — проверяется тестами без ИИ."""
    act = _actuals(code, raw)
    rows = []
    for row in check_rows:
        a = act.get(row["key"], "")
        ok = found(a, text) if a else True
        rows.append({**row, "actual": a or row.get("actual", ""), "result": compare(row["key"], row["expected"], a) if a and ok else row.get("result", ""),
                     "ai": bool(a), "verified": ok})
    trip_s = []
    for src, field in TRIP_MAP.get(code, []):
        v = _s(raw.get(src), 120)
        if not v:
            continue
        if field.endswith("_date"):
            d = _date(v)
            if not d:
                continue
            v = d.isoformat()
        cur = str(trip.get(field) or "")
        if _alnum(cur) == _alnum(v):
            continue
        trip_s.append({"field": field, "title": TRIP_TITLES[field], "value": v, "current": cur, "verified": found(_fmt_d(v) if field.endswith("_date") else v, text)})
    mach = []
    rec = [m for m in (raw.get("machines") or []) if isinstance(m, dict)]
    for r, m in _match_machines(rec, ms):
        vals = []
        for src, field, title in MACHINE_MAP:
            v = _s(r.get(src), 60)
            if src == "power_kw" and v:
                n = _num(v)
                v = f"{n:g}" if n else ""
            if src == "year" and v:
                y = re.search(r"(19|20)\d{2}", v)
                v = y.group(0) if y else ""
            if not v or _alnum(v) == _alnum(m.get(field)):
                continue
            if field == "manufactured" and str(m.get(field) or "")[:4] == v:
                continue
            vals.append({"field": field, "title": title, "value": v, "current": str(m.get(field) or ""), "verified": found(v, text)})
        if vals:
            mach.append({"position_id": m["position_id"], "unit_no": m["unit_no"], "label": f"{m.get('designation') or ''} №{m['unit_no']}", "values": vals})
    ms_s = []
    have = {m["key"]: m for m in milestones}
    for src, key in MS_DATES.get(code, []):
        d = _date(raw.get(src))
        cur = have.get(key) or {}
        if not d or d > today() or cur.get("fact"):
            continue
        ms_s.append({"key": key, "title": cur.get("title") or key, "fact": d.isoformat(), "verified": _date_in(d, text)})
    nums = raw.get("numbers")
    number = _s(raw.get("number") or (nums[0] if isinstance(nums, list) and nums else ""), 64)
    d0 = _date(raw.get("date")) or _date(raw.get("release")) or _date(raw.get("filed"))
    return {"rows": rows, "trip": trip_s, "machines": mach, "milestones": ms_s, "unmatched_machines": len(rec) - len(_match_machines(rec, ms)),
            "number": number if found(number, text) else "", "date": d0.isoformat() if d0 else None}


def recognize(db, user_id: Optional[str], code: str, text: str) -> tuple[dict, str]:
    """Вызов модели (задача шлюза delivery_doc). → (сырой JSON, модель)."""
    from . import ai_gateway as gw
    llm = gw.llm_for(db, user_id, "delivery_doc")
    raw = llm.complete_json(
        "Ты логист и таможенный специалист импорта горной техники из Китая в РФ. Выписываешь данные документа строго по тексту. Отвечай только JSON.",
        f"Документ — {TITLES[code]}. Текст (может быть на русском, английском или китайском):\n<<<\n{text[:MAX_CHARS]}\n>>>\n\n"
        f"Верни JSON вида {SCHEMA[code]}. Даты — в формате ГГГГ-ММ-ДД. Номера и названия переписывай как в документе, ничего не исправляй "
        "и не придумывай; чего нет в документе — пустая строка или пустой список.",
        max_tokens=6000)
    if not isinstance(raw, dict):
        raise ValueError("Модель вернула не JSON — повторите")
    return raw, getattr(llm, "model", "")
