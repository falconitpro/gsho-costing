"""Независимая техническая карта. Расчёт и старые спецификации не изменяются."""
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import re
from uuid import uuid4

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select

from ..models import Factory, LegalProfile, ProductionSite, TechnicalRevision as Rev
from . import tech_profiles as profiles
from .offers_service import req_status

IDENTITY = {
    "maker": ("Завод-изготовитель", "制造商"), "brand": ("Торговая марка", "品牌"),
    "country": ("Страна производства", "生产国"), "site": ("Производственная площадка", "生产地址"),
}
DOCS = {"offer": "Техническое предложение", "contract": "Спецификация к договору",
        "register": "Реестр отклонений", "factory": "Приложение к заказу / 订货技术附件",
        "internal": "Ведомость Берг-Хаус"}
TITLES = {"fact": "Факт без требования", "missing": "Нет ответа", "verify": "Нет подтверждения", "review": "Сверить вручную",
          "match": "Совпало", "diff": "Отклонение", "internal": "Внутри БХ",
          "alternative": "Дозапрос", "accept": "Принято", "offer": "Только КП",
          "agreed": "Урегулировано", "local": "Дооснащение", "reject": "Невыполнимо",
          "site": "На проверке ЗГД", "blocked": "Конфликт профиля"}


def check(ok, detail, status=422):
    if not ok:
        raise HTTPException(status, detail)


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def latest(db, pid):
    return db.scalar(select(Rev).where(Rev.position_id == pid).order_by(Rev.revision.desc()).limit(1))


def known(r):
    """Значение строки позиции либо подсказка, перенесённая из выбранной модели. Подсказка не является ответом завода."""
    return (r.value_ru or "").strip() or (r.value_zh or "").strip() or str(((getattr(r, "source_ref", None) or {}).get("prefill") or {}).get("value") or "").strip()


def source(pos):
    return [dict(id=r.id, name_ru=r.name_ru, name_zh=r.name_zh, unit=r.unit, section=r.section,
                 customer_requirement_ru=r.customer_requirement_ru or r.customer_requirement_zh,
                 required=r.required, local_ru=r.local_ru, value=r.value_ru or r.value_zh or known(r),
                 ref={k: v for k, v in (r.source_ref or {}).items() if k in ("file", "sheet", "page", "quote", "key", "field")})
            for r in sorted(pos.tech_param_rows, key=lambda x: (x.no, x.id))
            if r.required or r.customer_requirement_ru or r.customer_requirement_zh or r.local_ru or (getattr(r, "source_ref", None) or {}).get("prefill")]


def fingerprint(pos):
    # Новая внутренняя опция без требования клиента не является редакцией ТЗ.
    client = [r for r in source(pos) if r["customer_requirement_ru"] or r["required"]]
    return digest([pos.model, pos.qty, pos.machine_type, pos.factory_id, pos.trademark, pos.execution_id, client])


def card(db, f):
    site = db.get(ProductionSite, f.id)
    legal = db.scalar(select(LegalProfile).where(LegalProfile.owner_kind == "factory",
                      LegalProfile.owner_id == f.id, LegalProfile.is_default.is_(True)).order_by(LegalProfile.id))
    return dict(id=f.id, maker=f.name, brand=next(iter(f.trademarks or []), ""),
                country=site.country if site else (legal.country if legal else "") or f.country,
                site=site.address if site else (legal.actual_address if legal else "") or f.address)


ALIASES = {"модель машины": "common.model", "модель": "common.model", "габаритная ширина": "common.width",
           "ширина машины": "common.width", "ширина": "common.width", "длина машины": "common.length",
           "высота машины": "common.height", "грузоподъемность": "common.payload", "полезная нагрузка": "common.payload",
           "грузоподъемность машины": "common.payload",
           "клиренс": "common.clearance", "дорожный просвет": "common.clearance"}


def norm(value):
    return " ".join(value.casefold().replace("ё", "е").split()).strip(" :.")


def comparison_sheet(path, filename):
    """Только однозначная пара «требование ТЗ» и отдельный столбец ответа.
    Иначе оставляем обычный разбор с предпросмотром, без угадывания колонок.
    """
    if not filename.lower().endswith((".xlsx", ".xlsm")):
        return None
    try:
        book = load_workbook(path, data_only=True)
    except Exception:
        return None
    if len(book.worksheets) != 1:
        return None
    sheet = book.active
    bounds = []
    for area in sheet.merged_cells.ranges:
        c = area.min_col
        if area.min_row > 15 or area.max_col != c + 1 or sheet.max_column != c + 2:
            continue
        title = norm(str(sheet.cell(area.min_row, c).value or ""))
        other = norm(str(sheet.cell(area.min_row, c + 2).value or ""))
        if title.startswith(("требование по тз", "требования по тз", "требования заказчика")) and any(
            word in other for word in ("берг-хаус", "предложение поставщика", "ответ поставщика")
        ):
            bounds.append((area.max_row + 1, c))
    if len(bounds) != 1:
        return None
    start, col = bounds[0]
    check(sheet.max_row <= 300, "Разделите сравнительный лист на части до 300 строк")
    lines = []
    section = ""
    for n in range(start, sheet.max_row + 1):
        cells = [str(x.value).strip() if x.value is not None else "" for x in sheet[n]]
        name, value = cells[col - 1:col + 1]
        if not name and not value:
            section = " ".join(x for x in cells[:col - 1] if x) or section
            continue
        label = f"{filename} · {sheet.title} · {n}"
        if section:
            label += " · " + section[:120]
        if not name or not value:
            name, value = f"Условие строки {n}", name or value
        context = re.sub(r"^[\d.]+\s+", "", section).strip(" :")
        if context and any(term in norm(context) for term in ("клети", "выработок", "гарантийн", "условия поставки")):
            name = context[:120] + ": " + name
        lines.append((label, name + " | " + value))
    return lines or None


def office_only(name):
    return norm(name).startswith((
        "условие поставки", "условия поставки", "срок предоставления кп", "приоритет выполнения",
        "дата запроса", "условия оплаты", "срок поставки", "утилизационный сбор", "наличие сервисных центров",
        "время реагирования сервисного специалиста", "способность поставщика при выходе",
        "полное сервисное обслуживание", "гарантийные обязательства", "график поставки",
    ))


def merge_profile(rows, raw):
    aliases = {**ALIASES, "страна производства": "id.country", "адрес завода": "id.site",
               "длина (транспортное положение)": "common.length",
               "дорожный просвет (клиренс)": "common.clearance",
               "радиус поворота внешний": "common.turn",
               "объем топливного бака": "diesel.tank",
               "номинальный объем ковша": "lhd.volume", "номинальный объем кузова": "truck.volume",
               "производственная площадка": "id.site", "бренд": "id.brand", "торговая марка": "id.brand",
               "завод-изготовитель": "id.maker", "завод-изготовитель (полное наименование)": "id.maker"}
    for key, field in list(rows.items()):
        if not key.startswith("position.") or field.get("internal") or field.get("blocked"):
            continue
        name = norm(field["name"])
        # Поле карты, выбранное при проверке запроса клиента и подтверждённое вместе с ним.
        alias = aliases.get(name) or (raw.get(key, {}).get("ref") or {}).get("field")
        section = norm(raw.get(key, {}).get("section") or "")
        if any(t in section for t in ("клети", "выработок", "тоннеля", "габариты груза")):
            continue
        if name == "номинальная мощность" and "дизел" in norm(raw[key].get("section") or ""):
            alias = "diesel.power"
        if alias not in rows:
            continue
        target = rows[alias]
        if target.get("legacy") and field.get("hint") and target.get("hint") and field["hint"] != target["hint"]:
            field.update(blocked=True, reason="Разные исходные значения одного параметра")
            continue
        unit = field["unit"]
        if alias == "common.payload" and unit == "кг" and not target.get("legacy"):
            target["unit"] = unit
        if unit not in ("", "—", "-", target["unit"]):
            continue
        if target["requirement"] and field["requirement"] and target["requirement"] != field["requirement"]:
            field.update(blocked=True, reason="Противоречие: " + target["requirement"])
            continue
        if field["requirement"] or not target.get("source"):
            target.update(requirement=field["requirement"] or target["requirement"], source=field["source"],
                          original=field["original"], hint=target.get("hint") or field["hint"])
        target["required"] = target["required"] or field["required"]
        target.setdefault("legacy", []).append(key)
        del rows[key]


def classify(lines, rows):
    names = {}
    for k, r in rows.items():
        if not r.get("internal"):
            label = norm(r["name"])
            names[label] = "" if label in names else k
    names = {**ALIASES, **names}
    output, seen = [], {}
    for label, text in lines:
        if not text.strip():
            continue
        check(len(text) <= 4000 and len(output) < 500, "Разделите источник на части: до 500 строк по 4000 знаков")
        line = text.strip()
        identity = (line, label if " | " in line else "")
        if identity in seen:
            seen[identity]["file"] += "; " + label
            check(len(seen[identity]["file"]) <= 500, "Слишком много повторов. Разделите пакет")
            continue
        parts = line.split(" | ", 1) if " | " in line else re.split(r"\s*(?:[:|]|\s[—–]\s)\s*|\s+(?=(?:не более|не менее|≥|≤|от |до )\s*\d)", line, maxsplit=1, flags=re.I)
        key = names.get(norm(parts[0]), "") if len(parts) == 2 else ""
        internal = profiles.supplier_only(line) or office_only(parts[0])
        if key not in rows or key.startswith("id.") or internal:
            key = ""
        item = dict(key=key, name=parts[0][:512], value=parts[-1] or line, file=label, quote=line,
                    internal=internal)
        seen[identity] = item
        output.append(item)
    return output


def setup(db, pos, cmd, prior, *, inputs=None):
    check(cmd.profile in profiles.PROFILES, "Выберите исполнение")
    f = db.get(Factory, cmd.recipient)
    maker = db.get(Factory, cmd.manufacturer or cmd.recipient)
    check(f and maker and f.is_active and maker.is_active, "Проверьте адресата и изготовителя")
    defaults = card(db, maker)
    inputs = source(pos) if inputs is None else inputs
    data = profiles.preview(cmd.profile, inputs)
    from .tech_library import additions
    data["fields"].extend(additions(db, cmd.profile, inputs))
    raw = {"position." + x["id"]: x for x in inputs}
    rows = {}
    for field in data["fields"] + data["excluded"]:
        key = field["key"]
        old = raw.get(key, {})
        reason = field.get("reason", "")
        internal = bool(old.get("local_ru") or reason == "Внутренние сведения о поставщике" or office_only(field["name"]))
        rows[key] = dict(field, internal=internal, blocked=bool(reason and not internal and field["requirement"]),
                         source=old.get("ref") or {}, hint=old.get("value") or "", original=field["requirement"])
        if old.get("section"):
            rows[key]["section"] = old["section"]
        if reason and not internal and not field["requirement"]:
            del rows[key]
    for k, (ru, zh) in IDENTITY.items():
        value = cmd.details.get(k, "").strip() or defaults[k]
        check(value and len(value) <= 1500, "Заполните поле: " + ru)
        rows["id." + k] = dict(key="id." + k, section="Изготовитель", name=ru, zh=zh, unit="",
                               requirement="", required=True, hint=value, source={}, original="")
    merge_profile(rows, raw)
    rows["common.model"]["hint"] = pos.model
    return dict(profile=cmd.profile, recipient=f.id, recipient_name=f.name, manufacturer=maker.id,
                model=pos.model, qty=pos.qty, base=fingerprint(pos), rows=rows, site_base=defaults,
                edition=(prior or {}).get("edition", 0) + 1, series=str(uuid4()), round=0)


def status(row):
    if row.get("internal"):
        return "internal"
    if row.get("blocked"):
        return "blocked"
    a = row.get("answer") or {}
    if not a.get("value"):
        return "missing"
    if not a.get("confirmed"):
        return "verify"
    if row.get("dependency_review"):
        return "review"
    from .tech_evidence import method
    if method(row):
        return "review"
    if "тягов" in row.get("name","").lower():
        from .tech_interpret import suggestion
        if (suggestion(row,{}) or {}).get("kind")=="power":
            return "review"
    if row.get("derived") and row["key"].startswith("site."):
        from .tech_engineering import site_status
        return site_status(row, a["value"])
    if row.get("key", "").startswith("id.") and norm(a["value"]) != norm(row.get("hint", "")):
        return "review"
    if not row["requirement"]:
        if row["key"].startswith("id.") or row["key"] == "common.model":
            return "review" if norm(a["value"]) != norm(row.get("hint", "")) else "match"
        return "fact"
    from .tech_bounds import compare
    result, _ = compare(a["value"], row["requirement"], row["unit"])
    return {"match": "match", "mismatch": "diff", "fact":"fact"}.get(result, "review")


def options(pos):
    params = {r.id: r for r in pos.tech_param_rows if r.local_ru}
    result = {}
    for o in pos.local_option_rows:
        r = params.get(o.tech_param_id)
        if r and o.cost_approved_by and o.status in ("approved", "ordered", "received", "installed"):
            result[o.id] = dict(name=o.name, parameter=r.name_ru, value=r.value_ru, unit=r.unit,
                                stamp=digest([o.updated_at.isoformat(), r.updated_at.isoformat(), r.id]))
    return result


def view(row, approved=None):
    from .tech_matching import preview
    from .tech_axes import axes
    comparison = preview(row)
    state = status(row)
    decision = row.get("decision", {}).get("kind")
    if decision == "director":
        d = row["decision"]
        ready = bool(d.get("final") and d.get("terms") and state not in ("blocked","internal"))
        return dict(row, preliminary=comparison, state=state, axes=axes(row, comparison, ready, False),
                    label="Утверждено БХ · только КП" + (" · отклонение" if d.get("deviation") else ""),
                    offer=ready, contract=False)
    ready = state in ("match", "fact", "review", "diff") and decision in ("accept", "offer", "agreed")
    if decision == "local":
        d = row["decision"]
        ready = bool(d.get("final") and d.get("stamp") and (approved or {}).get(d.get("option"), {}).get("stamp") == d["stamp"])
    contract = bool(ready and decision != "offer")
    return dict(row, preliminary=comparison, state=state, label=TITLES.get(decision or state), offer=bool(ready),
                contract=contract, axes=axes(row, comparison, bool(ready), contract))


def candidates(s):
    if any(not s["rows"]["id." + k].get("answer", {}).get("confirmed") for k in IDENTITY):
        return {}
    values = {k: s["rows"]["id." + k]["answer"]["value"] for k in IDENTITY}
    if not any(values[k] != s["site_base"][k] for k in ("site", "country")):
        return {}
    return {} if s.get("site_review", {}).get("values") == values else values


def manual_hint(s, items, by):
    """Наши значения для столбца K. Не заменяют ответ, решение или карточку завода."""
    keys = {i.key for i in items}
    check(0 < len(items) == len(keys) <= 4, "Выберите поля без повторов")
    check(len(keys) == 1 or keys <= {"id." + k for k in IDENTITY}, "Вместе меняются только реквизиты")
    changes = []
    for item in items:
        row = s["rows"].get(item.key)
        check(row and not any(row.get(k) for k in ("internal", "blocked", "derived")), "Поле недоступно")
        check(not row.get("decision") and not (row.get("answer") or {}).get("confirmed"),
              "Нельзя заменить данные после решения или подтверждения", 409)
        value = item.value.strip()
        check(value and len(value) <= 1500 and not profiles.supplier_only(value)
              and not office_only(value) and not any(ord(c) < 32 and c not in "\n\r\t" for c in value),
              "Укажите значение для завода без внутренних сведений, до 1500 знаков")
        if value != row.get("hint") or not row.get("manual_by"):
            changes.append((row, value))
    check(changes, "Нет изменений")
    if any(row.get("hint") != value for row, value in changes):
        s["edition"] += 1
    for row, value in changes:
        row.update(hint=value, manual_by=by)
        row.pop("passport", None)


def amend(s, cmd, by):
    rows = s["rows"]
    upload = str(uuid4())
    check(cmd.items and len({i.key for i in cmd.items if i.key}) == sum(bool(i.key) for i in cmd.items), "Пустой набор или повтор ключа")
    changed = False
    for item in cmd.items:
        if getattr(item, "supplemental", False):
            from .tech_reply import additional
            check(cmd.action == "draft", "Дополнения доступны только для черновика ответа")
            additional(s, item, by)
            changed = True
            continue
        key = item.key or "custom." + str(uuid4())
        val = item.value.strip()
        if not item.key:
            check(item.name.strip() and cmd.action == "requirements", "Нужно название нового требования")
            if any(k.startswith("custom.") and r.get("name") == item.name and r.get("requirement") == val
                   and r.get("source", {}).get("file") == item.file and r["source"].get("quote") == (item.quote or val)
                   and bool(r.get("internal")) == bool(item.internal) for k,r in rows.items()):
                continue
            rows[key] = dict(key=key, section="Особые требования", name=item.name, zh="", unit=item.unit,
                             required=True, original=item.quote or val, requirement="", source={}, hint="")
        check(key in rows, "Нет такой характеристики")
        row = rows[key]
        if cmd.action == "requirements":
            check(not row.get("derived"), "Измените исходное условие объекта, а не расчётный вопрос")
            check(val and not key.startswith("id."), "Измените изготовителя через настройки комплекта")
            internal = item.internal or profiles.supplier_only(row["name"] + " " + val) or office_only(row["name"]) or bool(row.get("internal"))
            if val == row["requirement"] and internal == bool(row.get("internal")):
                continue
            test = profiles.preview(s["profile"], [dict(id=key, name_ru=row["name"], required=True, customer_requirement_ru=val)])
            row.update(requirement=val, internal=internal, source=dict(file=item.file, quote=item.quote or val, author=by),
                       blocked=bool(test["blocking"] or row.get("blocked")) and not internal)
            row.pop("tracking", None)
            row.pop("checked", None)
            row.pop("requirement_zh", None)
            row.pop("translation", None)
            row.pop("returned_translation", None)
            prior = row.pop("answer", None)
            if prior and not internal:
                row["previous"] = {k: prior.get(k) for k in ("value", "confirmed", "file", "round")}
            else:
                row.pop("previous", None)
            row.pop("decision", None)
        else:
            check(not row.get("internal") and not row.get("blocked"), "Строка не для завода")
            check(val and item.file.strip(), "Для ответа укажите значение и источник")
            check(not profiles.supplier_only(item.quote+" "+val),"Статус поставщика заполняет Берг-Хаус")
            if row.get("answer"):
                row["previous"] = {k:row["answer"].get(k) for k in ("value","confirmed","file","round")}
            row["answer"] = dict(value=val, confirmed=False, evidence=item.quote, file=item.file, by=by, origin="draft", upload=upload)
            row.pop("decision", None)
        changed = True
    check(changed, "Нет изменений")
    if cmd.action == "requirements":
        s["edition"] += 1


def decide(s, cmd, by, manager):
    check(cmd.keys and len(set(cmd.keys)) == len(cmd.keys), "Выберите строки без повторов")
    if cmd.kind == "director":
        check(manager,"Только КД или ЗГД",403)
        check(len(cmd.keys)==1 and cmd.terms and cmd.option in ("","deviation"),"Подтвердите решение по одной строке")
        row = s["rows"].get(cmd.keys[0])
        check(row and not row.get("derived") and (status(row) in ("missing","verify","review")
              or (status(row) in ("match","diff","fact") and row.get("proposal_draft"))),
              "Выберите неуточнённую характеристику")
        check((row.get("decision") or {}).get("kind") in (None,"alternative","director"),
              "Строка уже согласована",409)
        value=cmd.final.strip()
        from .tech_composite import usable
        check(value and not profiles.supplier_only(value) and not office_only(value)
              and (usable(value) or norm(value) in {"есть","нет","да"})
              and not any(ord(c)<32 and c not in "\n\r\t" for c in value),
              "Укажите конкретное значение без служебных сведений")
        from .tech_matching import preview
        result=preview(dict(row,answer={"value":value})) or {}
        check(result.get("result")!="variants","Выберите одно исполнение")
        actual = row.get("answer") or {}
        deviation=cmd.option=="deviation"
        check(deviation or (result.get("result")!="mismatch" and actual.get("confirmation")!="Нет / 否"
              and (not actual.get("value") or norm(actual["value"])==norm(value))),
              "Есть расхождение с ТЗ или ответом завода. Отметьте отклонение либо исправьте значение.")
        row.pop("proposal_draft", None)
        row.pop("dependency_review", None)
        row["decision"]=dict(kind="director", by=by, authority="director", final=value, terms=True, deviation=deviation,
                             note=cmd.note.strip(), at=datetime.now(timezone.utc).isoformat())
        s["edition"]+=1
        return
    if cmd.kind == "accept" and len(cmd.keys) > 1:
        from .tech_evidence import issue
        check(not any(issue(s["rows"].get(k,{})) for k in cmd.keys), "Проверьте условия и методику отдельно",409)
        from .tech_quality import batch_risks
        check(not batch_risks(s["rows"], cmd.keys),
              "Есть замечания к данным. Проверьте строки по отдельности", 409)
    for key in cmd.keys:
        row = s["rows"].get(key)
        check(row is not None, "Характеристика не найдена")
        state = status(row)
        kind = cmd.kind
        check(not row.get("proposal_draft") or kind not in ("accept", "offer", "agreed"),
              "Сначала рассмотрите или сбросьте черновик КП", 409)
        check(kind in ("accept", "alternative", "offer", "agreed", "reject", "local"), "Неизвестное решение")
        check(state not in ("internal", "blocked"), "Проверьте назначение строки")
        if kind == "accept":
            check(state in ("match", "fact") or (manager and state == "review"), "Для неоднозначного ответа нужна виза КД или ЗГД", 403)
        elif kind in ("offer", "agreed"):
            check(manager and state in ("review", "diff"), "Нужны подтверждение завода и виза КД или ЗГД", 403)
            check(cmd.terms, "Подтвердите допустимость отклонения или урегулирование с клиентом")
            if getattr(cmd, "materiality", "") or getattr(cmd, "client_method", ""):
                check(cmd.note.strip(), "Укажите основание оценки или договорённости")
        elif kind in ("reject", "local"):
            check(cmd.note.strip(), "Укажите причину или состав дооснащения")
        elif kind == "alternative":
            check(cmd.note.strip() and not profiles.supplier_only(cmd.note), "Укажите вопрос заводу без внутренних данных")
        if row.get("decision", {}).get("kind") in ("agreed", "offer", "director") and not manager:
            check(False, "Пересмотр визы доступен КД или ЗГД", 403)
        if kind in ("local", "reject"):
            row.pop("proposal_draft", None)
        if kind in ("accept","agreed","offer","local"):
            row.pop("dependency_review",None)
        row["decision"] = dict(kind=kind, by=by, authority="director" if manager else "specialist",
                               note=cmd.note, terms=cmd.terms, at=datetime.now(timezone.utc).isoformat())
        if kind in ("offer", "agreed"):
            row["decision"].update(client_method=getattr(cmd, "client_method", ""),
                                   materiality=getattr(cmd, "materiality", ""))


def needs_follow_up(row):
    kind = (row.get("decision") or {}).get("kind")
    return not row.get("internal") and not row.get("blocked") and (
        kind in ("alternative","director") or (not kind and (bool(row.get("follow_call")) or status(row) in ("missing", "verify"))))


def clarification(row, prior=False):
    """Не цитируем переписку, внутренние визы и источники."""
    if not needs_follow_up(row):
        return "", ""
    d = row.get("decision", {})
    if d.get("kind") == "director":
        return "Значение БХ", "Подтвердите или исправьте значение K. Внесите ответ в H. / 请核对或更正 K 列预填值，在 H 列填写实际值。"
    if d.get("kind") == "alternative":
        check(not profiles.supplier_only(d["note"]), "Уберите статус поставщика из вопроса")
        return "Вопрос менеджера", d["note"]
    a = row.get("answer", {})
    if a.get("confirmation") == "Нет / 否":
        return "Завод не подтвердил", "Предложите доступный вариант и укажите отличие от ТЗ. / 请提供可行方案并说明与要求的差异。"
    if not a.get("value"):
        if row.get("hint"):
            return "Проверить подсказку", "Подтвердите или исправьте значение K. Внесите ответ в H. / 请核对或更正 K 列预填值，在 H 列填写实际值。"
        if row.get("unit"):
            return "Нет значения", "Укажите фактическое значение в единицах столбца E. / 请按 E 列单位填写实际参数。"
        return "Нет значения", "Укажите фактическое исполнение и соответствие требованию. / 请说明实际配置及是否符合要求。"
    from .tech_matching import preview
    check_result = {} if prior else (preview(row) or {})
    if check_result.get("result") == "variants":
        return "Варианты АКБ", "Разделите исполнения: для каждой АКБ укажите ёмкость, нагрузку и время работы. / 请按电池配置分别注明容量、载重和续航时间。"
    if check_result.get("result") == "mismatch":
        if row.get("key")=="common.clearance":
            return "Проверить просвет", "Укажите минимальный просвет с полной нагрузкой и точку замера на чертеже. Возможна ли комплектация по ТЗ? / 请注明满载最小离地间隙及图纸测量点，能否满足要求？"
        return "Проверить отличие", "Подтвердите гарантированное значение и предложите исполнение в пределах ТЗ. / 请确认保证值并提供符合要求的配置。"
    if not a.get("evidence"):
        return "Нет источника", "Повторите значение, укажите основание в I и подтвердите в J. / 请重填实际值，在 I 列注明依据并在 J 列确认。"
    return "Нет подтверждения", "Укажите значение и источник повторно, подтвердите в J. / 请重新填写实际值及依据，并在 J 列确认。"


def questionnaire(s, follow, legacy=False, previous=False, prior=False, classic=False, unlinked=False):
    from .tech_language import translate
    from .tech_linked_review import hints
    linked=hints(s["rows"]) if follow and not (unlinked or legacy or previous or prior or classic) else {}
    fields = []
    for r in s["rows"].values():
        check(not r.get("blocked") or r.get("internal"), "Сначала разберите конфликт профиля", 409)
        if r.get("internal"):
            continue
        decision = r.get("decision", {})
        if follow and not needs_follow_up(r):
            continue
        field = {k: r[k] for k in ("key", "name", "section", "zh", "unit", "requirement")}
        if not legacy:
            field["zh"], translated = translate(r)
            if translated:
                field["requirement_zh"] = translated
        field.update(required=True, hint=r.get("hint", ""), question=decision.get("note", "") if decision.get("kind") == "alternative" else "")
        if decision.get("kind")=="director":
            field["hint"]=decision["final"]
        if not follow and not classic and not legacy and field["hint"] and not decision and not r.get("answer"):
            from .tech_composite import usable
            value = field["hint"]
            if (usable(value) and not r.get("critical") and not r.get("follow_call")
                    and not office_only(value) and not profiles.supplier_only(value)):
                field.update(confirm_hint=True, question="Если K верно, укажите основание в I и подтвердите в J. Исправления в H. / 如 K 正确，请在 I 填写依据并在 J 确认；否则在 H 填写正确值。")
        if follow and not legacy and not previous:
            field["question"] = clarification(r, prior=prior)[1]
            if not prior and not classic:
                from .tech_evidence import confirmation_only
                value=(r.get("answer") or {}).get("value")
                if (confirmation_only(r) and value and not decision and (r.get("answer") or {}).get("origin") in ("draft","grid","xlsx")
                        and not office_only(value) and not profiles.supplier_only(value)):
                    field.update(hint=value,confirm_hint=True,
                        question="Если K верно, заполните I и J. Если нет, укажите в H верное значение. / 如 K 正确，请填写 I 和 J 确认；否则在 H 填写正确值。")
                if draft:=linked.get(r["key"]):
                    candidate=dict(r,answer=dict(value=draft["value"]))
                    if confirmation_only(candidate):
                        field.update(hint=draft["value"],confirm_hint=True,
                            question="Если K верно, проверьте методику по ТЗ, заполните I и J. Исправления в H. / 请核对测量方法；如 K 正确，填写 I 和 J，否则在 H 更正。")
        fields.append(field)
    check(fields, "Нет открытых вопросов", 409)
    return dict(title=profiles.PROFILES[s["profile"]][0], profile=s["profile"],
                version=f'R{s["edition"]}.{s["round"]}', series=s["series"], follow=follow, fields=fields)


def put(cell, value):
    cell.value = str(value or "")
    cell.data_type = "s"
    cell.alignment = Alignment(wrap_text=True, vertical="top")


def save(book):
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


def rfq(s, pid, follow):
    check(not any(r.get("translation") for r in s["rows"].values()),"Перевод ожидает проверки КД или ЗГД",409)
    from .tech_preflight import issues
    pending = issues(s["rows"])
    check(not pending, f"Сначала проверьте спорные требования: {len(pending)}. Откройте «Запрос заводу».", 409)
    data = questionnaire(s, follow)
    from .tech_evidence import confirmation_only
    fields = data["fields"]
    def deviation(f):
        row=s["rows"][f["key"]]
        return follow and (status(row)=="diff" or (row.get("answer") or {}).get("confirmation")=="Нет / 否")
    if follow:
        fields=sorted(fields,key=lambda f:0 if deviation(f) else 2 if f.get("confirm_hint") or confirmation_only(s["rows"][f["key"]]) else 1)
    book = load_workbook(BytesIO(profiles.workbook(dict(data,fields=fields), pid)))
    ws = book.active
    # The importer checks the entire original set by key, independent of display order.
    put(ws["E1"],profiles.token(data,pid))
    put(ws["D1"], "Берг-Хаус · " + s["recipient_name"] + " · " + str(s["qty"]) + " шт.")
    for col, label in (("K", "Предварительно / 预填，请重新确认"), ("L", "Уточнение / 补充问题")):
        ws.column_dimensions[col].width = 44
        put(ws[col + "2"], label)
        ws[col + "2"].fill = PatternFill("solid", fgColor="173654")
        ws[col + "2"].font = Font(color="FFFFFF", bold=True)
    for i, r in enumerate(fields, 3):
        put(ws[f"K{i}"], r["hint"])
        put(ws[f"L{i}"], r["question"])
    ws.auto_filter.ref = f"A2:L{ws.max_row}"
    ws.row_dimensions[1].height = 52
    ws.row_dimensions[2].height = 44
    from .tech_rfq_layout import format_rfq
    format_rfq(book, s["model"], follow)
    if follow or any(f.get("confirm_hint") for f in fields):
        ws.column_dimensions["M"].width=34
        put(ws["M2"],"Действие / 操作")
        ws.auto_filter.ref=f"A2:M{ws.max_row}"
        total=0
        differences=sum(deviation(f) for f in fields)
        for i,f in enumerate(fields,3):
            confirm=not deviation(f) and (f.get("confirm_hint") or (follow and confirmation_only(s["rows"][f["key"]])))
            total+=int(confirm)
            put(ws[f"M{i}"],"3 · Отклонение / 偏差" if deviation(f) else "2 · Подтвердить / 确认" if confirm else "1 · Ответить / 答复")
            ws[f"M{i}"].fill=PatternFill("solid",fgColor="FCE4E4" if deviation(f) else "DCF2EA" if confirm else "E7F0FA")
        put(ws["M1"],f"Вопросы / 问题: {len(fields)-total-differences} · Сверка / 确认: {total} · Откл. / 偏差: {differences}")
        progress=book["Готовность 进度"]
        if any(f.get("confirm_hint") for f in fields):
            put(ws["H1"],"Сверьте K и L. Исправления в H / 请核对 K、L，修改填在 H")
            guide=book["Инструкция 说明"]
            put(guide["B2"],"В строках с разрешением в L подтвердите K через I и J без повторного ввода. В остальных строках и для исправлений заполните H.")
            put(guide["C2"],"如 L 允许，可填写 I、J 确认 K，无需重复填写。其余项目及更正请填写 H。")
            end=ws.max_row
            progress["B4"]=f"""=COUNTIFS('Опросник'!H3:H{end},"<>",'Опросник'!I3:I{end},"<>",'Опросник'!J3:J{end},"Да / 是")+COUNTIFS('Опросник'!H3:H{end},"",'Опросник'!I3:I{end},"<>",'Опросник'!J3:J{end},"Да / 是",'Опросник'!L3:L{end},"Если K верно,*")"""
            progress["B3"]=f"""=COUNTBLANK('Опросник'!H3:H{end})-COUNTIFS('Опросник'!H3:H{end},"",'Опросник'!I3:I{end},"<>",'Опросник'!J3:J{end},"Да / 是",'Опросник'!L3:L{end},"Если K верно,*")"""
        progress.append(["Ответить / 答复",len(fields)-total-differences])
        progress.append(["Подтвердить / 确认",total])
        progress.append(["Отклонение / 偏差",differences])
        from .tech_rfq_groups import append
        append(book,data,profiles.token(data,pid))
    return save(book)


def inspect(s, pid, follow, content, summary=None):
    data = questionnaire(s, follow)
    try:
        result = profiles.review(content, data, pid)
    except ValueError as exc:
        if not str(exc).startswith("Файл не от этого опросника"):
            raise HTTPException(422, str(exc)) from exc
        for variant in ([{"unlinked":True},{"classic":True},{"prior": True}, {"previous": True}, {"legacy": True}] if follow else [{"classic": True}, {"legacy": True}]):
            try:
                result = profiles.review(content, questionnaire(s, follow, **variant), pid)
                break
            except ValueError as older:
                if not str(older).startswith("Файл не от этого опросника"):
                    raise HTTPException(422, str(older)) from older
            except Exception as older:
                raise HTTPException(422, str(exc)) from older
        else:
            raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(422, "Не удалось прочитать ответ Excel") from exc
    changes = []
    counts = dict(total=len(result["rows"]), blank=0, retained=0, same=0, added=0, changed=0)
    for r in result["rows"]:
        row = s["rows"][r["key"]]
        old = row.get("answer") or {}
        if not r["value"] and old.get("value"):
            check(r["confirmation"] != "Нет / 否",
                  r["name"] + ": завод отозвал подтверждение без замены. Уточните значение перед загрузкой.", 409)
            counts["retained"] += 1
            continue
        if not r["value"] and r["confirmation"] != "Нет / 否":
            counts["blank"] += 1
            continue
        check(len(r["value"]) <= 4000 and len(r["evidence"]) <= 4000, "Слишком длинное значение")
        a = {k: r[k] for k in ("value", "evidence", "confirmed", "confirmation")}
        if r.get("supplier_group"):
            a["supplier_group"]=r["supplier_group"]
        if all(old.get(k) == v for k, v in a.items()):
            counts["same"] += 1
            continue
        counts["changed" if old else "added"] += 1
        changes.append(dict(key=r["key"], name=r["name"], previous=old.get("value", ""),
                            prior=status(row), answer=a, state=status(dict(row, answer=a))))
    if summary is not None:
        summary.update(counts)
    check(changes, "Нет новых ответов")
    return changes


def apply_answer(s, changes, file, by):
    s["round"] += 1
    for item in changes:
        row = s["rows"][item["key"]]
        if row.get("answer"):
            row["previous"] = {k:row["answer"].get(k) for k in ("value","confirmed","file","round")}
        row["answer"] = dict(item["answer"], file=file, by=by, round=s["round"], origin="xlsx")
        row.pop("decision", None)


def document(cases, kind, number, as_book=False):
    check(kind in DOCS, "Неизвестная форма")
    wb = Workbook()
    wb.remove(wb.active)
    for pos, rev in cases:
        s = rev.snapshot
        approved = options(pos)
        ws = wb.create_sheet("Позиция " + str(len(wb.worksheets) + 1))
        ws.append(["БЕРГ-ХАУС", DOCS[kind], s["recipient_name"] if kind == "factory" else number,
                   pos.model, f"{pos.qty} шт.", f"R{s['edition']} · v{rev.revision}"])
        ws.append(["№", "Параметр / 参数", "Ед.", "Требование", "Значение", "Примечание"])
        count = 0
        missing = 0
        for row in s["rows"].values():
            r = view(row, approved)
            if kind != "internal" and r.get("internal"):
                continue
            if kind == "register" and not r.get("decision",{}).get("deviation") and r["state"] != "diff" and r.get("decision", {}).get("kind") not in ("offer", "agreed", "local", "reject"):
                continue
            local = r.get("decision", {}).get("kind") == "local"
            if local and kind == "factory":
                continue
            if kind in ("offer", "contract", "factory") and not r["offer" if kind == "offer" else "contract"]:
                missing += 1
                continue
            count += 1
            note = r["label"] if kind in ("internal", "register") else ""
            if kind == "internal":
                note += " · " + r.get("decision", {}).get("note", "") + " · " + r.get("answer", {}).get("evidence", "")
            elif kind == "offer" and r.get("decision", {}).get("kind") == "offer":
                note = "Отклонение · предложено без согласия клиента"
            name = r["name"] + ("\n" + r["zh"] if kind == "factory" else "")
            value = r.get("answer", {}).get("value", "")
            if kind=="offer":
                from .tech_composite import concise
                value=concise(r) or value
            if r.get("decision",{}).get("kind")=="director":
                value=r["decision"]["final"]
                if kind=="offer":
                    note="Требует подтверждения изготовителя" + (" · отклонение" if r["decision"].get("deviation") else "")
            if local and kind in ("offer", "contract"):
                value, note = r["decision"]["final"], "С учётом дооснащения"
            ws.append([count, name, r["unit"], r["requirement"], value, note])
            if r["state"] == "diff":
                ws.cell(ws.max_row, 6).font = Font(color="AF2332", bold=True)
        ws.insert_rows(2)
        ws["A2"] = f"ЧЕРНОВИК · Не для отправки · включено {count} · не готово {missing}" + (" · Площадка на проверке ЗГД" if candidates(s) else "")
        ws.merge_cells("A2:F2")
        for i, width in enumerate((17, 44, 15, 38, 38, 41), 1):
            ws.column_dimensions[get_column_letter(i)].width = width
        for line in ws:
            for cell in line:
                if cell.value is not None:
                    put(cell, cell.value)
                    if cell.row <= 3:
                        cell.fill = PatternFill("solid", fgColor="163654")
                        cell.font = Font(bold=True, color="FFFFFF")
        ws.freeze_panes = "B4"
        ws.print_title_rows = "1:3"
        ws.page_setup.orientation = "landscape"
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
    return wb if as_book else save(wb)
