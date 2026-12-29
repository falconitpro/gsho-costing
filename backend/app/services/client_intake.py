"""Пакет 2 «Техники» (CCXXV–CCXLIV): входящий пакет клиента без ручного ввода.

Всё здесь локально и детерминированно: журнал чтения, вид запроса, исполнение машины, привязка требований
к полям карты, дубли и вопросы клиенту. ИИ лишь предлагает разбиение по машинам; при его отказе черновик
строится без него. Ничего не подтверждается и никуда не отправляется.
"""
from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import EquipmentModel, Factory, Position
from . import tech_intake as ti
from . import tech_preflight as pre
from . import technical_case as tc
from .contract_recognize import _norm
from .offers_service import _UNITS

FLAG_PROFILE = "исполнение не определено — выберите"
TEXT_FILE = "Текст письма"
KINDS = {"spec": "Техническое задание", "form": "Опросный лист", "tender": "Тендерная документация",
         "model": "Запрос по модели", "letter": "Письмо", "request": "Запрос"}
# Ключевые сведения, без которых подбор машины невозможен. Только предложение спросить, не требование.
ASK = ("common.payload", "common.width", "common.height", "common.ambient")
EXTRA = (("зарядн станци", "station"), ("зарядн устройств", "device"), ("сменн батаре", "pack"), ("батарейн модул", "pack"),
         ("подъемн", "lift"), ("ножничн", "lift"), ("сервисн", "service"), ("топливозаправ", "service"), ("смазочн", "service"))
QTY = re.compile(r"(?<![\d.,])(\d{1,3})\s*(?:шт|ед\b|единиц|компл|машин)", re.IGNORECASE)
WORDS = {"одна": 1, "одну": 1, "один": 1, "две": 2, "два": 2, "три": 3, "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10}
QTY_WORD = re.compile(r"\b(" + "|".join(WORDS) + r")\s+(?:шт|единиц|машин|комплект)", re.IGNORECASE)   # количество словами — всегда на проверку человеку
MACHINE = re.compile(r"\bпдм\b|погрузочно[- ]доставоч|самосвал|буров|анкер|зарядн|перевозк\w* (?:людей|персонала)|подъ[её]мн|сервисн", re.IGNORECASE)


# ------------------------------------------------------------------ журнал чтения и вид запроса

def journal(files: list[dict], segs: list[dict], unread: list[dict]) -> list[dict]:
    """По каждому файлу: сколько частей и знаков прочитано, что распознано со скана и что осталось непрочитанным."""
    out = []
    for f in files:
        own = [s for s in segs if s["file"] == f["name"]]
        read = [s for s in own if not s.get("skipped")]
        lost = [u for u in unread if u["file"] == f["name"]]
        out.append({"file": f["name"], "parts": len(read), "chars": sum(len(s["text"]) for s in read), "ocr": sum(bool(s.get("ocr")) for s in read),
                    "pages": f.get("pages"), "sheets": f.get("sheets"), "unread": len(lost),
                    "status": "не прочитан" if not read else "прочитан частично" if lost else "прочитан"})
    return out


def kind(segs: list[dict], items: list[dict]) -> str:
    """Вид входящего: формального ТЗ может не быть — письмо, опросный лист, закупочная документация или только модель."""
    names = " ".join(s["file"] for s in segs).lower()
    head = _norm(" ".join(s["text"][:3000] for s in segs if not s.get("skipped")))[:20000]
    reqs = sum(len(i.get("requirements") or []) for i in items)
    if "опросн" in names or "опросный лист" in head:
        return "form"
    if re.search(r"тендер|закупочн|документаци\w+ о закупке|извещение о проведении|лот №", names + " " + head):
        return "tender"
    if re.search(r"техническ\w+ задани|техническ\w+ требовани|\bтз\b", names + " " + head):
        return "spec"
    if items and not reqs and all(i.get("proposed_model") for i in items):
        return "model"
    return "letter" if all(s["file"] == TEXT_FILE or s["file"].lower().endswith(".eml") for s in segs) else "request"


# ------------------------------------------------------------------ исполнение машины

def profile(item: dict, proposed: str = "") -> str:
    """Исполнение по описанию машины; привод — в том числе по названиям требований. Неоднозначно — пусто."""
    title = " ".join(str(item.get(k) or "") for k in ("client_text", "machine_type", "proposed_model"))
    names = " ".join(str(r.get("name") or "") for r in item.get("requirements") or [])
    found = pre.suggest(title) or pre.suggest(title + " " + names)
    if not found:
        text = re.sub(r"(ая|ое|ый|ые|ой|ого|ых|ую|ое|ное|ные)\b", "", pre.norm(title))
        hits = {code for term, code in EXTRA if term in text}
        found = hits.pop() if len(hits) == 1 else ""
    return found or (proposed if proposed in tc.profiles.PROFILES else "")


# ------------------------------------------------------------------ привязка требований к полям карты

def fields(code: str, db: Session | None = None) -> dict[str, dict]:
    if code not in tc.profiles.PROFILES:
        return {}
    rows = {f["key"]: f for f in tc.profiles.preview(code, [])["fields"]}
    if db is not None:
        from .tech_library import additions
        for f in additions(db, code, []):
            rows.setdefault(f["key"], f)
    return rows


# Частые формулировки клиентов, которых нет в названиях полей карты. Ключ выбирается по физической величине значения.
CLIENT = (
    (r"^(грузоподъемность|нагрузка) (платформы|люльки|корзины)$", {"": "lift.load"}),
    (r"^высота подъема$", {"": "lift.height"}),
    (r"емкост\w* .*(батаре|акб|аккумулятор)|энергоемкост|энерги\w* (батаре|акб)", {"энергия": "battery.energy", "заряд": "battery.capacity"}),
    (r"напряжени\w* .*(батаре|акб|аккумулятор)", {"": "battery.voltage"}),
    (r"(время|продолжительност\w*|длительност\w*) (полно\w* )?заряд", {"": "charger.duration"}),
    (r"температур\w* (эксплуатац|окружающ|рабоч|воздух|примен)|диапазон\w* (рабочих )?температур|климатическ\w* исполнен", {"": "common.ambient"}),
    (r"(снаряженн|эксплуатационн|собственн)\w* масс|масса (снаряженн|эксплуатационн|собственн|без груза)", {"": "common.curb_mass"}),
    (r"полн\w* масс|масса с грузом", {"": "common.gross_mass"}),
    (r"скорост\w* .*(уклон|подъем)", {"": "common.speed_grade"}),
    (r"(тип|химия|химическ\w* состав|электрохими\w*) .*(батаре|акб|аккумулятор|ячеек)", {"": "battery.chemistry"}),
    (r"(ресурс|срок службы|количество циклов|число циклов) .*(батаре|акб|аккумулятор)|циклическ\w* ресурс", {"": "battery.life"}),
    (r"мощност\w* зарядн", {"": "charger.power"}),
    (r"мощност\w* (дизел|двс|двигател)", {"": "diesel.power"}),
    (r"(емкост|объем)\w* топливн\w* бак", {"": "diesel.tank"}),
    (r"расход\w* топлив", {"": "diesel.fuel"}),
    (r"(число|количество) (посадочн\w* )?(мест|пассажир)", {"": "personnel.seats"}),
    (r"глубин\w* бурени", {"": "drill.depth"}),
    (r"диаметр\w* (бурени|шпур|скважин)", {"": "drill.diameter"}),
    (r"высот\w* подъем\w* (платформ|люльк|корзин)", {"": "lift.height"}),
    (r"длин\w* (питающ\w* )?кабел", {"": "cable.length"}),
)
_UNIT_RE = re.compile(r"(?<![\w·])(" + "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True)) + r")(?![\w·])")
COMMERCIAL = re.compile(r"срок\w* (поставк|изготовлен|отгрузк)|гаранти|услови\w* (оплат|поставк)|предоплат|базис\w* поставк|инкотермс|incoterms"
                        r"|шеф-?монтаж|пуско-?наладк|обучени\w* персонал", re.IGNORECASE)


def _unit(r: dict) -> str:
    unit = (r.get("unit") or "").strip()
    if unit:
        return unit
    found = _UNIT_RE.findall(str(r.get("value") or ""))
    return found[-1] if found else ""


_NUM = r"[+\-−–]?\s?\d+(?:[.,]\d+)?"
_TIME = {"ч": 60.0, "час": 60.0, "часа": 60.0, "часов": 60.0, "мин": 1.0, "минут": 1.0, "с": 1 / 60, "сек": 1 / 60}


def _fmt(x: float) -> str:
    return f"{round(x, 1):g}".replace(".", ",")


def _hint(value: str, unit: str) -> str:
    """Подсказка по единицам: общая сверка плюс случаи, которые клиенты пишут по-своему (диапазон температур, часы, градусы уклона)."""
    text = " ".join(value.split())
    span = re.fullmatch(fr"(?:от\s*)?({_NUM})\s*(?:°\s?[CС])?\s*(?:до|…|\.\.\.)\s*({_NUM})\s*°\s?[CС]", text, re.I) if unit == "°C" else None
    if span:
        lo, hi = (float(re.sub(r"[−–]", "-", x).replace(",", ".").replace(" ", "")) for x in span.groups())
        return "" if lo < hi else "Проверьте границы диапазона"
    m = re.fullmatch(fr"(не менее|не более|до|от|≤|≥|<=|>=)?\s*({_NUM})\s*([a-zа-я°%]+)\.?", text, re.I)
    if m:
        op, num, src = (m[1] + " ") if m[1] else "", float(m[2].replace(",", ".").replace("−", "-").replace("–", "-").replace(" ", "")), m[3].lower()
        if unit in _TIME and src in _TIME and _TIME[src] != _TIME[unit]:
            return f"В единицах карты: {op}{_fmt(num * _TIME[src] / _TIME[unit])} {unit}"
        if unit == "%" and src in ("град", "градусов", "градуса", "°") and 0 < num < 45:
            import math
            return f"В единицах карты: {op}{_fmt(math.tan(math.radians(num)) * 100)} % (уклон {_fmt(num)}°)"
    return ti.measurement(value, unit)


def terms(segs: list[dict]) -> list[dict]:
    """Коммерческие условия в тексте клиента (срок, гарантия, оплата) — не технические требования; показываются отдельно."""
    out, seen = [], set()
    for s in segs:
        if s.get("skipped"):
            continue
        for line in s["text"].splitlines():
            line = " ".join(line.split())
            if 6 <= len(line) <= 300 and COMMERCIAL.search(line) and _norm(line) not in seen:
                seen.add(_norm(line))
                out.append({"quote": line, "file": s["file"], "page": s.get("page"), "sheet": s.get("sheet") or ""})
    return out[:12]


def canon(reqs: list[dict], code: str, db: Session | None = None) -> list[dict]:
    """Каждому требованию — поле карты (если оно однозначно) и подсказка по единицам. Текст требования не меняется."""
    rows = fields(code, db)
    exact: dict[str, str] = {}
    for k, r in rows.items():
        label = tc.norm(r["name"])
        exact[label] = "" if label in exact else k
    from .tech_phrases import TERMS
    for k, terms in TERMS.items():
        for t in terms:
            exact.setdefault(tc.norm(t), k)
    probe = [dict(key=exact.get(tc.norm(r["name"]), "") or tc.ALIASES.get(tc.norm(r["name"]), ""), name=r["name"],
                  value=r["value"], quote=r.get("quote") or r["value"]) for r in reqs]
    for p in probe:
        if p["key"] not in rows or not ti.eligible(p["key"], rows[p["key"]]):
            p["key"] = ""
    if rows:
        ti.proposals(probe, rows)
    for r, p in zip(reqs, probe):
        key = "" if p.get("conflict") and p.get("method") != "exact" else p.get("key") or ""
        unit = _unit(r)
        if not key and not p.get("conflict"):
            name, sort = tc.norm(r["name"]), (_UNITS.get(unit) or ("",))[0]
            hit = next((by for pat, by in CLIENT if re.search(pat, name)), None)
            cand = (hit.get(sort) or hit.get("")) if hit else ""
            key = cand if cand in rows and ti.eligible(cand, rows[cand]) else ""
        target = (rows.get(key) or {}).get("unit") or ""
        if key and unit in _UNITS and target in _UNITS and _UNITS[unit][0] != _UNITS[target][0]:
            key = ""   # другая физическая величина — не то поле
        r["field"] = key
        r["field_name"] = rows[key]["name"] if key else ""
        r["hint"] = _hint(str(r["value"]), target or unit) if (target or unit) else ""
    return reqs


def duplicates(items: list[dict]) -> list[dict]:
    """Одно и то же поле названо в ТЗ дважды с разными значениями — противоречие, а не выбор системы."""
    out = []
    for it in items:
        groups: dict[str, list[dict]] = {}
        for r in it.get("requirements") or []:
            groups.setdefault(r.get("field") or r["key"].split(" ·")[0], []).append(r)
        for group in groups.values():
            if len({_norm(r["value"]) for r in group}) < 2:
                continue
            for r in group:
                r["disputed"] = True
            out.append({"id": uuid.uuid4().hex[:12], "auto": "dup", "resolved": False, "comment": "", "by": None, "at": None,
                        "text": f"{it['client_text'][:120]}: «{group[0].get('field_name') or group[0]['name']}» указано по-разному — "
                                + " и ".join(f"«{r['value']}»" for r in group[:4]),
                        "quotes": [{"quote": r.get("quote") or r["value"], "file": r.get("file", ""), "page": r.get("page"),
                                    "sheet": r.get("sheet", ""), "verified": bool(r.get("verified"))} for r in group[:6]]})
    return out


def common(raw: dict, segs: list[dict]) -> list[dict]:
    """Условия объекта, названные один раз для всех машин: источник сверяется так же, как у требований машины."""
    from .client_request import _key, locate
    from .deal_spec import _nums_ok
    full = "\n".join(s["text"] for s in segs if not s.get("skipped"))
    out, seen = [], set()
    for r in (raw.get("common") or [])[:60]:
        if not isinstance(r, dict):
            continue
        name, value = str(r.get("name") or "").strip()[:200], str(r.get("requirement") or "").strip()[:500]
        key = _key(name)
        if not name or not value or key in seen:
            continue
        seen.add(key)
        quote = str(r.get("quote") or "")[:500]
        src = locate(quote, segs)
        ok = src is not None and _nums_ok(value, full)
        out.append({"key": key, "name": name, "unit": str(r.get("unit") or "")[:40], "value": value, "quote": quote,
                    "file": (src or {}).get("file", ""), "page": (src or {}).get("page"), "sheet": (src or {}).get("sheet", ""),
                    "required": bool(r.get("required")), "disputed": False, "verified": ok,
                    "note": "" if ok else ("цитата не найдена в файлах" if src is None else "числа требования не найдены в ТЗ")})
    return out


def spread(req: Any, rows: list[dict]) -> int:
    """Общие условия → в каждую машину, где такого параметра ещё нет. → сколько строк добавлено."""
    added = 0
    for it in req.items:
        if it.removed:
            continue
        have = {r["key"] for r in it.requirements or []}
        new = [{**r, "shared": True} for r in rows if r["key"] not in have]
        if new:
            it.requirements = [dict(r) for r in it.requirements or []] + new
            added += len(new)
    return added


def _group(r: dict) -> str:
    return r.get("field") or r["key"].split(" ·")[0]


def sync_disputes(req: Any) -> None:
    """Пересчитать спорные строки и автоматические противоречия версии после разбора и каждой правки.
    Решение сохраняется, пока набор значений прежний; если строки приведены к одному значению, спор снимается сам."""
    rest = [dict(c) for c in req.conflicts or [] if c.get("auto") != "dup"]
    old = {(c.get("item"), c.get("group")): dict(c) for c in req.conflicts or [] if c.get("auto") == "dup"}
    auto = []
    for it in req.items:
        reqs = [dict(r) for r in it.requirements or []]
        groups: dict[str, list[dict]] = {}
        for r in reqs:
            groups.setdefault(_group(r), []).append(r)
        for name, rows in groups.items():
            values = list(dict.fromkeys(_norm(r["value"]) for r in rows))
            prev = old.pop((it.id, name), None)
            hot = len(values) > 1 and not it.removed
            same = bool(prev) and prev.get("values") == values
            for r in rows:
                r["disputed"] = hot and not (same and prev.get("resolved"))
            if hot and same:
                auto.append(prev)
            elif hot:
                shown = list(dict.fromkeys(r["value"] for r in rows))
                auto.append({"id": uuid.uuid4().hex[:12], "auto": "dup", "item": it.id, "group": name, "values": values, "options": shown[:6],
                             "resolved": False, "comment": "", "by": None, "at": None,
                             "text": f"{it.client_text[:120]}: «{rows[0].get('field_name') or rows[0]['name']}» указано по-разному — "
                                     + " и ".join(f"«{v}»" for v in shown[:4]),
                             "quotes": [{"quote": r.get("quote") or r["value"], "file": r.get("file", ""), "page": r.get("page"),
                                         "sheet": r.get("sheet", ""), "verified": bool(r.get("verified"))} for r in rows[:6]]})
                if prev and prev.get("resolved"):
                    auto.append(prev)   # прежнее решение остаётся в истории
            elif prev and prev.get("resolved"):
                auto.append(prev)
        it.requirements = reqs
    req.conflicts = rest + auto + [c for c in old.values() if c.get("resolved")]


def choose(req: Any, conflict: dict, value: str) -> list[dict]:
    """Одно нажатие по автоматическому противоречию: остаётся выбранное значение, остальные строки поля убираются. → убранные строки."""
    it = next((i for i in req.items if i.id == conflict.get("item")), None)
    if it is None or _norm(value) not in (conflict.get("values") or []):
        return []
    keep, gone = [], []
    for r in it.requirements or []:
        (gone if _group(r) == conflict.get("group") and _norm(r["value"]) != _norm(value) else keep).append(dict(r))
    it.requirements = keep
    return gone


# ------------------------------------------------------------------ разбор без ИИ

SYN = ((r"погрузочно[- ]доставочн\w*\s+машин\w*", "пдм"), (r"аккумуляторн\w*\s+батаре\w*|аккумулятор\w*|батарейн\w*|\bbev\b", "акб"),
       (r"автосамосвал\w*", "самосвал"), (r"ё", "е"))
STOP = {"на", "для", "с", "и", "по", "в"}
FLAG_ORDER = "требования отнесены по порядку текста — проверьте состав"
FLAG_PROSE = "требования из свободного текста без ИИ не извлечены — внесите их или повторите разбор с ИИ"


def _stems(text: str) -> set[str]:
    t = text.lower()
    for pat, to in SYN:
        t = re.sub(pat, to, t)
    return {w[:5] for w in re.findall(r"[a-zа-я0-9]+", t) if w not in STOP and len(w) >= 3}


def machine_type(text: str, types: list[str]) -> str:
    """Вид техники из каталога по названию клиента: все слова вида есть в названии и такой вид один. Иначе — пусто, выбирает человек."""
    have = _stems(text)
    best: list[tuple[int, str]] = []
    for t in types:
        need = _stems(t)
        if need and need <= have:
            best.append((len(need), t))
    if not best:
        return ""
    top = max(n for n, _ in best)
    hit = [t for n, t in best if n == top]
    return hit[0] if len(hit) == 1 else ""


def local_parse(segs: list[dict], machine_types: list[str]) -> dict:
    """Черновик без модели: строки с названием машины и количеством; пары «параметр — значение» относятся к машине, названной выше."""
    low = sorted(((t.lower(), t) for t in machine_types if len(t) >= 4), key=lambda x: -len(x[0]))   # короткая запись каталога не должна совпадать с любой строкой
    items: list[dict] = []
    head: list[dict] = []   # пары до первой машины
    cur: dict | None = None
    for s in segs:
        if s.get("skipped"):
            continue
        for line in s["text"].splitlines():
            line = " ".join(line.split())
            if not 4 <= len(line) <= 400:
                continue
            q = QTY.search(line) or QTY_WORD.search(line)
            mt = next((name for key, name in low if key in line.lower()), "")
            if q and (mt or MACHINE.search(line)):
                text = re.sub(r"[\s|—–:,-]+$", "", line[:q.start()]) or line
                text = re.sub(r"^\s*(?:№\s*)?\d{1,3}\s*(?:[.)]|\|)\s*", "", text) or text   # номер пункта или строки таблицы
                text = re.sub(r"\s*\|\s*$", "", text).replace(" | ", " ") or text
                tail = [x for x in re.split(r"(?<=[.!?])\s+", text) if MACHINE.search(x) or any(k in x.lower() for k, _ in low)]
                text = tail[-1] if tail else text   # приветствие и вводные фразы — не название машины
                cur = next((i for i in items if _norm(i["client_text"]) == _norm(text)), None)
                if cur is None:
                    cur = {"client_text": text[:300], "machine_type": mt or machine_type(text, machine_types), "model": "", "qty": WORDS.get(q[1].lower()) or int(q[1]),
                           "qty_quote": line, "site": "", "quote": line, "requirements": []}
                    items.append(cur)
                continue
            if COMMERCIAL.search(line):
                continue   # срок, гарантия, оплата — условия сделки, а не характеристика машины
            parts = line.split(" | ") if " | " in line else re.split(r"\s*(?::|\s[—–]\s)\s*", line, maxsplit=1)
            parts = [p for p in parts if p.strip()]
            if len(parts) >= 2 and 3 <= len(parts[0]) <= 120 and re.search(r"\d|не менее|не более|наличие|да\b|нет\b", parts[-1], re.IGNORECASE) \
                    and not re.fullmatch(r"[\d\s.,]+", parts[0]):
                unit = parts[1] if len(parts) == 3 and len(parts[1]) <= 12 else ""
                name = parts[0]
                tail = re.fullmatch(r"(.{3,}?)\s*(?:,\s*|\()([^,()]{1,12})\)?", name)
                if not unit and tail and _UNIT_RE.fullmatch(tail[2].strip()):
                    name, unit = tail[1], tail[2].strip()   # «Грузоподъёмность, т» — единица названа в вопросе; цитата хранит исходную строку
                if name.lower() in ("параметр", "вопрос", "наименование", "показатель", "характеристика"):
                    continue   # шапка таблицы
                (head if cur is None else cur["requirements"]).append(
                    {"name": name[:200], "unit": unit, "requirement": parts[-1][:500], "quote": line, "required": False})
    if not items:
        lines = [" ".join(x.split()) for s in segs if not s.get("skipped") for x in s["text"].splitlines() if len(x.strip()) >= 8]
        first = next((x for x in lines if QTY.search(x)), lines[0] if lines else "")   # машина названа только моделью — строка с количеством
        q = QTY.search(first)
        if q:
            text = re.sub(r"[\s|—–:,-]+$", "", first[:q.start()]) or first
            items.append({"client_text": (re.split(r"(?<=[.!?])\s+", text)[-1] or text)[:300], "machine_type": machine_type(text, machine_types), "model": "",
                          "qty": int(q[1]), "qty_quote": first, "site": "", "quote": first, "requirements": []})
        elif first:
            items.append({"client_text": first[:300], "machine_type": next((n for k, n in low if k in first.lower()), "") or machine_type(first, machine_types),
                          "model": "", "qty": None, "qty_quote": "", "site": "", "quote": first, "requirements": []})
    shared: list[dict] = []
    size = sum(len(s["text"]) for s in segs if not s.get("skipped"))
    if len(items) == 1:
        items[0]["requirements"] = (head + items[0]["requirements"])[:200]
        if not items[0]["requirements"] and size >= 250:   # длинный текст без единой пары «параметр — значение»
            items[0]["_flags"] = [FLAG_PROSE]
    else:
        shared = head   # названо до первой машины — условие для всех; разносит менеджер одним нажатием
        for it in items:
            it["requirements"] = it["requirements"][:200]
            if it["requirements"]:
                it["_flags"] = [FLAG_ORDER]
    return {"items": items, "conflicts": [], "total_qty": None, "total_quote": "", "_model": "", "_local": True, "common": shared, "summary": ""}


def spot(db: Session, items: list[dict]) -> None:
    """Разбор без модели: клиент назвал модель из каталога — подставляем её; два разных названия в строке — не выбираем."""
    names = {m.model.strip(): m.machine_type for m in db.scalars(select(EquipmentModel).where(EquipmentModel.status == "approved")).all()
             if len(m.model.strip()) >= 4 and re.search(r"\d", m.model)}
    from .machine_binding import by_name
    for it in items:
        text = f"{it.get('client_text') or ''} {it.get('quote') or ''}".lower()
        hit = {n for n in names if re.search(r"(?<![\w-])" + re.escape(n.lower()) + r"(?![\w-])", text)}
        if len(hit) == 1 and not it.get("model"):
            it["model"] = next(iter(hit))
            known = by_name(db, names[it["model"]])      # D-352: тип модели — только если он в каталоге
            it["machine_type"] = it.get("machine_type") or (known.name if known else "")


# ------------------------------------------------------------------ экран проверки: только исключения

def review(req: Any) -> dict:
    """Что закрыто автоматически, а что требует решения человека. Основание — у каждой строки."""
    rows, auto, check = {}, 0, 0
    live = [i for i in req.items if not i.removed]
    for it in live:
        why = list(it.flags or [])
        if not it.qty:
            why.append("не указано количество")
        marks = []
        for n, r in enumerate(it.requirements or []):
            reason = ("спорное: в ТЗ указано по-разному" if r.get("disputed") else
                      (r.get("note") or "не подтверждено текстом") if r.get("quote") and not r.get("verified") else
                      r.get("hint") if (r.get("hint") or "").startswith(("Проверьте", "Сверьте", "Единица не указана")) else "")
            if reason:
                marks.append({"no": n, "reason": reason})
                check += 1
            else:
                auto += 1
        rows[it.id] = {"check": list(dict.fromkeys(why)), "reqs": marks}
    shared = (getattr(req, "analysis", None) or {}).get("common") or {}
    waiting = sum(c.get("decision") == "pending" for c in req.changes or [])
    simple = sum(c.get("decision") == "pending" and plain(c) for c in req.changes or [])
    return {"machines": len(live), "units": sum(i.qty or 0 for i in live), "requirements": auto + check, "auto": auto, "check": check,
            "linked": sum(bool(r.get("field")) for i in live for r in i.requirements or []),
            "attention": sum(bool(v["check"]) for v in rows.values()), "conflicts": sum(not c.get("resolved") for c in req.conflicts or []),
            "changes": waiting, "simple": simple, "unread": 0 if req.incomplete_ack_by else len(req.unread or []), "items": rows,
            "common": 0 if shared.get("state") else len(shared.get("rows") or [])}


def plain(ch: dict) -> bool:
    """Отличие новой редакции, которое можно принять вместе с другими: источник найден, ничего не удаляется."""
    k = ch.get("kind")
    if k == "add":
        return bool((ch.get("item") or {}).get("source", {}).get("verified")) and not (ch.get("item") or {}).get("flags")
    if k == "field":
        return bool((ch.get("source") or {}).get("verified"))
    if k in ("req_add", "req_change"):
        return bool((ch.get("new") or {}).get("verified")) and not (ch.get("new") or {}).get("disputed")
    return False


# ------------------------------------------------------------------ вопросы клиенту

def _where(q: dict) -> str:
    return ", ".join(x for x in (q.get("file") or "", f"стр. {q['page']}" if q.get("page") else "", f"лист «{q['sheet']}»" if q.get("sheet") else "") if x)


def questions(req: Any, db: Session | None = None) -> dict:
    """Черновик вопросов клиенту по тому, что система не вправе решить сама. Письмо не отправляется."""
    out: list[dict] = []
    for c in req.conflicts or []:
        if not c.get("resolved"):
            quotes = [f"«{q['quote']}»" + (f" ({_where(q)})" if _where(q) else "") for q in c.get("quotes") or [] if q.get("quote")]
            out.append({"kind": "conflict", "text": f"{c['text']}. Просим подтвердить верное значение."
                                                    + (" В документах: " + "; ".join(quotes) + "." if quotes else "")})
    for it in req.items:
        if it.removed:
            continue
        title = it.client_text[:160]
        if not it.qty:
            out.append({"kind": "qty", "text": f"{title}: сколько единиц требуется?"})
        if not getattr(it, "profile", ""):
            out.append({"kind": "profile", "text": f"{title}: уточните тип машины и привода (дизельный, аккумуляторный, кабельный)."})
        for r in it.requirements or []:
            hint = r.get("hint") or ""
            if hint.startswith("Единица не указана"):
                out.append({"kind": "unit", "text": f"{title}: «{r['name']} — {r['value']}» — в каких единицах указано значение?"})
            elif hint.startswith("Проверьте границы"):
                out.append({"kind": "bound", "text": f"{title}: «{r['name']} — {r['value']}» — уточните допустимые пределы."})
        known = {r.get("field") for r in it.requirements or []}
        rows = fields(getattr(it, "profile", ""), db)
        missing = [rows[k]["name"] for k in ASK if k in rows and k not in known]
        if missing and it.requirements:
            out.append({"kind": "missing", "text": f"{title}: в запросе не указано — {'; '.join(missing).lower()}. Просим сообщить, если есть ограничения."})
    if req.unread and not req.incomplete_ack_by:
        pages = "; ".join(f"{u['file']}" + (f", стр. {u['page']}" if u.get("page") else "") for u in (req.unread or [])[:10])
        out.append({"kind": "unread", "text": f"Часть документов не читается: {pages}. Просим направить читаемую копию."})
    letter = ""
    if out:
        letter = ("Добрый день!\n\nБлагодарим за запрос. Чтобы подготовить точное техническое предложение, просим уточнить:\n\n"
                  + "\n".join(f"{n}. {q['text']}" for n, q in enumerate(out, 1)) + "\n\nС уважением,")
    return {"items": out, "letter": letter}


# ------------------------------------------------------------------ подбор моделей из базы

def _key(name: str) -> str:
    return _norm(name)


def _values(rows: list) -> list[dict]:
    """Строки с известным значением: из исполнения каталога (словари) или из позиции прошлой сделки (записи)."""
    out = []
    for r in rows or []:
        get = r.get if isinstance(r, dict) else (lambda k, d="", _r=r: getattr(_r, k, d))
        name, value = str(get("name_ru") or "").strip(), str(get("value_ru") or "").strip()
        if name and value and not get("local_ru", False) and str(get("code") or "") not in ("1.1", "1.2"):
            out.append({"name": name, "unit": str(get("unit") or ""), "value": value, "code": str(get("code") or "")})
    return out


def fit(reqs: list[dict], rows: list[dict], code: str, db: Session | None = None) -> dict:
    """Насколько известные характеристики модели закрывают требования клиента. Только сопоставимые строки:
    одно поле карты или одно название. Несопоставимое считается «нет данных», а не соответствием."""
    from .tech_bounds import compare
    have = canon([{"name": r["name"], "unit": r["unit"], "value": r["value"]} for r in rows], code, db)
    by_field = {r["field"]: r for r in reversed(have) if r.get("field")}
    by_name = {_key(r["name"]): r for r in reversed(have)}
    ok, off, none = 0, [], []
    for q in reqs:
        if not str(q.get("value") or "").strip():
            continue
        hit = by_field.get(q.get("field") or "") if q.get("field") else None
        hit = hit or by_name.get(_key(q["name"]))
        if hit is None:
            none.append(q["name"])
            continue
        unit = hit["unit"] or _unit(q)
        state = compare(hit["value"], str(q["value"]), unit)[0]
        if state == "match":
            ok += 1
        elif state == "mismatch":
            off.append({"name": q["name"], "requirement": str(q["value"]), "value": f"{hit['value']} {hit['unit']}".strip() if hit["unit"] and hit["unit"] not in hit["value"] else hit["value"]})
        else:
            none.append(q["name"])
    return {"ok": ok, "off": off, "none": none, "total": ok + len(off) + len(none)}


def _candidates(db: Session, deal_id: str, machine_type: str, code: str = "", visible=None) -> list[dict]:
    from ..models import Deal, EquipmentExecution
    out: dict[tuple, dict] = {}
    names = {f.id: f.name for f in db.scalars(select(Factory)).all()}
    for m in db.scalars(select(EquipmentModel).where(func.lower(EquipmentModel.machine_type) == machine_type.lower(), EquipmentModel.status == "approved")).all():
        best = max((e for e in db.scalars(select(EquipmentExecution).where(EquipmentExecution.model_id == m.id, EquipmentExecution.status == "approved")).all()),
                   key=lambda e: len(_values(e.tech_params)), default=None)
        rows = _values(best.tech_params) if best else []
        out[(m.model.strip().lower(), m.factory_id)] = {
            "ref": f"m:{m.id}", "model": m.model, "factory": names.get(m.factory_id, ""), "factory_id": m.factory_id, "trademark": m.trademark or "",
            "catalog": True, "deals": 0, "profile": pre.suggest(f"{machine_type} {m.model}"), "rows": rows,
            "origin": f"каталог · исполнение «{best.name}»" if rows else ""}
    past = db.execute(select(Position, Deal).join(Deal, Deal.id == Position.deal_id)
                      .where(func.lower(Position.machine_type) == machine_type.lower(), Position.model != "", Position.deal_id != deal_id,
                             Position.factory_id.is_not(None))   # без изготовителя — это ещё запрос клиента, а не поставка
                      .order_by(Position.created_at.desc())).all()
    seen: set[tuple] = set()
    for pos, deal in past:
        if visible is None or not visible(deal):
            continue
        number = deal.number
        key = (pos.model.strip().lower(), pos.factory_id)
        row = out.setdefault(key, {"ref": f"p:{pos.id}", "model": pos.model, "factory": names.get(pos.factory_id, ""), "factory_id": pos.factory_id,
                                   "trademark": pos.trademark or "", "catalog": False, "deals": 0,
                                   "profile": pre.suggest(f"{machine_type} {pos.model}"), "rows": [], "origin": ""})
        if (key, pos.deal_id) not in seen:
            seen.add((key, pos.deal_id))
            row["deals"] += 1
        if not row["rows"]:   # самая свежая сделка с заполненными характеристиками
            rows = _values(pos.tech_param_rows)
            if rows:
                row.update(rows=rows, origin=f"сделка {number}", ref=row["ref"] if row["catalog"] and row["rows"] else f"p:{pos.id}")
    return [r for r in out.values() if not code or not r["profile"] or r["profile"] == code]


def models(db: Session, deal_id: str, machine_type: str, code: str = "", reqs: list[dict] | None = None, visible=None) -> list[dict]:
    """Модели того же вида техники из каталога и прошлых сделок с оценкой по требованиям клиента. Это подсказка
    для выбора: известные характеристики не являются ответом завода и подтверждаются заново."""
    if not machine_type:
        return []
    out = []
    for r in _candidates(db, deal_id, machine_type, code, visible):
        f = fit(reqs or [], r["rows"], code or r["profile"], db)
        out.append({k: v for k, v in r.items() if k != "rows"} | {"carry": len(r["rows"]), "fit": {"ok": f["ok"], "off": len(f["off"]), "none": len(f["none"]), "total": f["total"]},
                                                                 "deviations": f["off"][:6]})
    # Сначала модели, по которым есть что сравнить; среди них — меньше отклонений, затем больше совпадений.
    return sorted(out, key=lambda r: (not (r["fit"]["ok"] or r["fit"]["off"]), r["fit"]["off"], -r["fit"]["ok"], -r["deals"], not r["catalog"], r["model"]))[:12]


def pick(db: Session, deal_id: str, machine_type: str, code: str, ref: str, visible=None) -> dict | None:
    """Выбранная в подборе модель: откуда возьмутся известные значения при создании позиции."""
    r = next((c for c in _candidates(db, deal_id, machine_type, code, visible) if c["ref"] == ref), None)
    return r and {"ref": r["ref"], "model": r["model"], "factory": r["factory"], "factory_id": r["factory_id"] or "", "trademark": r["trademark"],
                  "origin": r["origin"], "carry": len(r["rows"])}


def prefill(db: Session, pos: Position, chosen: dict, user_id: str | None) -> int:
    """Известные значения выбранной модели → подсказки к пустым строкам новой позиции. Это не ответ завода:
    в карте значение попадает в «подсказку» и считается закрытым только после подтверждения завода."""
    from ..models import Deal, EquipmentExecution
    kind, _, oid = (chosen.get("ref") or "").partition(":")
    if kind == "m":
        best = max((e for e in db.scalars(select(EquipmentExecution).where(EquipmentExecution.model_id == oid, EquipmentExecution.status == "approved")).all()),
                   key=lambda e: len(_values(e.tech_params)), default=None)
        rows = _values(best.tech_params) if best else []
    else:
        src = db.get(Position, oid) if kind == "p" else None
        rows = _values(src.tech_param_rows) if src is not None and src.deal_id != pos.deal_id and db.get(Deal, src.deal_id) is not None else []
    if not rows:
        return 0
    code = (pos.tech_params or {}).get("_profile") or ""
    have = canon([{"name": r["name"], "unit": r["unit"], "value": r["value"]} for r in rows], code, db)
    by_field = {h["field"]: h for h in reversed(have) if h.get("field")}
    by_name = {_key(h["name"]): h for h in reversed(have)}
    n, used = 0, set()
    for row in pos.tech_param_rows or []:
        if (row.value_ru or "").strip() or (row.value_zh or "").strip() or row.local_ru:
            continue
        ref = row.source_ref or {}
        hit = (by_field.get(ref.get("field")) if ref.get("field") else None) or by_name.get(_key(row.name_ru or ""))   # код шаблона не сравниваем: в разных редакциях шаблона он означает разное
        if hit is None or (row.unit and hit["unit"] and row.unit in _UNITS and hit["unit"] in _UNITS and _UNITS[row.unit][0] != _UNITS[hit["unit"]][0]):
            continue
        value = hit["value"] if not hit["unit"] or hit["unit"] == row.unit or hit["unit"] in hit["value"] else f"{hit['value']} {hit['unit']}"
        # Значение не пишется в строку позиции: КП, спецификация и сверка отклонений читают её как факт.
        row.source_ref = {**ref, "prefill": {"value": value, "origin": chosen.get("origin") or "", "model": chosen.get("model") or "", "confirmed": False}}
        used.add(id(hit))
        n += 1
    # Известное значение для поля карты, которого нет среди строк позиции: добавляем строку-подсказку без требования.
    from ..models import PositionTechParam
    last = max([r.no for r in pos.tech_param_rows or []] or [0])
    taken = {(r.source_ref or {}).get("field") for r in pos.tech_param_rows or []} | {_key(r.name_ru or "") for r in pos.tech_param_rows or []}
    for h in have:
        if id(h) in used or not h.get("field") or by_field.get(h["field"]) is not h or h["field"] in taken or _key(h["name"]) in taken:
            continue
        last += 1
        row = PositionTechParam(position_id=pos.id, no=last, name_ru=h["name"], unit=h["unit"], section="Дополнительные параметры", source="catalog", filled_by=user_id,
                                source_ref={"field": h["field"], "prefill": {"value": h["value"], "origin": chosen.get("origin") or "", "model": chosen.get("model") or "", "confirmed": False}})
        db.add(row)
        pos.tech_param_rows.append(row)
        n += 1
    return n
