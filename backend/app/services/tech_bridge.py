"""Только явный перенос из основного ответа. Никаких виз или правок справочника."""

import re
from collections import Counter
from copy import deepcopy

from ..models import Factory
from . import request_fields, tech_evidence, tech_working
from . import technical_case as tc
from .suppliers import is_approved
from .tech_composite import AXLES, BRAKES, label, usable
from .tech_params_service import _field_value, _general_fields

IDENTITY = {
    "factory_id": "Завод для расчёта",
    "model": "Модель",
    "trademark": "Торговая марка",
}


def fingerprint(p):
    # В том числе поля вне tc.fingerprint: параллельный ввод, цена, данные логиста.
    return tc.digest(
        [
            p.id,
            tc.fingerprint(p),
            str(p.unit_price),
            p.currency,
            p.basis,
            p.delivery_point,
            p.production_term,
            p.tech_params,
            p.logistics_params,
            p.equipment_model_id,
            p.logistics,
            p.options,
            sorted(
                (
                    r.id,
                    r.code,
                    r.name_ru,
                    r.unit,
                    r.value_ru,
                    r.value_zh,
                    r.filled_by,
                    r.deviation,
                )
                for r in p.tech_param_rows
            ),
            sorted(
                (x.id, x.name, str(x.cost), str(x.updated_at))
                for x in p.local_option_rows
            ),
        ]
    )


def fact(r):
    a = r.get("answer") or {}
    if not a.get("value") or r.get("blocked") or r.get("internal"):
        return "", "Нет доступного ответа"
    if not a.get("confirmed"):
        return a["value"], "Черновик · подтвердить источник"
    if r.get("decision", {}).get("kind") not in ("accept", "agreed"):
        return a["value"], "Нужно решение по факту завода"
    if r.get("dependency_review") or tech_evidence.issue(r):
        return a["value"], "Проверить исполнение или условия"
    return a["value"].strip(), ""


def components(rows):
    """Разносить только полностью подписанные кортежи, не угадывать марку по пробелу."""
    result = {}
    for key, names in [("axles.model", AXLES), ("common.brakes", BRAKES)]:
        row = rows.get(key, {})
        value, reason = fact(row)
        if reason or not row["answer"].get("file"):
            continue
        parts = [v.partition(":") for v in value.split(";")]
        if tuple(label(k) for k, _, _ in parts) != names or not all(
            sep and usable(v.strip()) for _, sep, v in parts
        ):
            continue
        for k, _, v in parts:
            result[label(k)] = {**row, "answer": {**row["answer"], "value": v.strip()}}
    return result


def changed_links(p, s):
    """Не считать прежнюю проекцию актуальной при смене источника или исполнения."""
    links = s.get("_calc_refs") or {}
    if not links:
        return []
    params = {t.id: t for t in p.tech_param_rows}
    changed = []
    for tid, key in links.items():
        target = params.get(tid)
        row = s["rows"].get(key, {})
        value, why = fact(row)
        if (
            target
            and key in ("axles.model", "common.brakes")
            and label(target.name_ru) in (*AXLES, *BRAKES)
        ):
            value, why = fact(components(s["rows"]).get(label(target.name_ru), {}))
        if target and (
            why or tc.norm(value) != tc.norm(target.value_ru or target.value_zh or "")
        ):
            changed.append(target.name_ru)
    return changed


def scalar(value, unit):
    """Нельзя передать 2,2 м как 2,2 мм и отбросить знак диапазона или допуск."""
    match = re.fullmatch(
        r"([+-]?\d+(?:\s\d{3})*(?:[.,]\d+)?)\s*([^\d\s].*)?", value.strip()
    )
    return bool(match and (not match[2] or tc.norm(match[2]) == tc.norm(unit or "")))


def plan(db, p, rev):
    from .rfq_import import NUMERIC_CODES

    s = rev.snapshot
    rows = s["rows"]
    fields = []
    fac = db.get(Factory, s["recipient"])
    old = db.get(Factory, p.factory_id) if p.factory_id else None
    valid = bool(fac and fac.is_active and is_approved(fac))

    def add(key, title, before, after, reason="", src="", same=None):
        equal = tc.norm(before) == tc.norm(after) if same is None else same
        state = (
            "empty"
            if not after
            else "same"
            if before and equal
            else "conflict"
            if before
            else "review"
            if reason
            else "fill"
        )
        fields.append(
            dict(
                key=key,
                title=title,
                before=before,
                after=after,
                state=state,
                reason=reason,
                source=src,
            )
        )

    add(
        "factory_id",
        IDENTITY["factory_id"],
        old.name if old else p.factory_id or "",
        fac.name if fac else s["recipient_name"],
        "" if valid else "Завод неактивен или не согласован",
        "Основной адресат карты",
        p.factory_id == s["recipient"],
    )
    for key, code, limit in [
        ("model", "common.model", 255),
        ("trademark", "id.brand", 128),
    ]:
        row = rows.get(code, {})
        value, reason = fact(row)
        if len(value) > limit or re.search(r"[;\n]| / ", value):
            reason = "Уточнить единственное обозначение"
        add(
            key,
            IDENTITY[key],
            getattr(p, key) or "",
            value,
            reason,
            (row.get("answer") or {}).get("file", ""),
        )
    blocked = not valid or any(i["state"] == "conflict" for i in fields)
    if (p.execution_id or p.equipment_model_id) and any(
        i["state"] == "fill" for i in fields
    ):
        blocked = True
    refs = {}
    for key, r in rows.items():
        for link in [key, *r.get("legacy", [])]:
            if link.startswith("position."):
                refs.setdefault(link, []).append(r)
    codes = Counter(t.code for t in p.tech_param_rows)
    parts = components(rows)
    names = Counter(label(t.name_ru) for t in p.tech_param_rows)
    for t in sorted(p.tech_param_rows, key=lambda t: (t.no, t.id)):
        if t.local_ru or not t.required:
            continue
        key = "position." + t.id
        matches = refs.get(key, [])
        row = matches[0] if len(matches) == 1 else {}
        name = label(t.name_ru)
        if (
            not (row.get("answer") or {}).get("value")
            and not row.get("blocked")
            and not row.get("internal")
            and not row.get("decision")
            and name in parts
            and names[name] == 1
            and len(matches) <= 1
            and not t.customer_requirement_ru
            and not t.customer_requirement_zh
        ):
            row = parts[name]
        value, reason = fact(row)
        if t.unit not in ("", "-", "—", row.get("unit")) or t.deviation:
            reason = "Сверить единицы или решение по отклонению"
        if t.code and (
            codes[t.code] > 1
            or t.code.startswith(("0.", "12.", "13.", "14."))
            or t.code == "1.1"
        ):
            reason = "Отдельная сверка кода поля"
        if t.code == "1.2" and (value != fields[1]["after"] or fields[1]["reason"]):
            reason = "Сверить модель с позицией"
        if value and t.code:
            if t.code in NUMERIC_CODES and not scalar(value, t.unit):
                reason = "Нужна одна величина в единицах позиции, без оговорок"
            for store in [
                p.tech_params or {},
                p.logistics_params or {},
                ((p.tech_params or {}).get("_rfq") or {}).get("fields") or {},
            ]:
                entry = store.get(t.code)
                if entry is not None and (
                    not isinstance(entry, dict)
                    or entry.get("value")
                    not in (None, "", value, _field_value(t.code, value))
                ):
                    reason = "Значение уже задано в опроснике или логистике"
        add(
            key,
            t.name_ru,
            t.value_ru or t.value_zh or "",
            value,
            reason,
            (row.get("answer") or {}).get("file", ""),
        )
        fields[-1]["row"] = row.get("key", "")
        f = fields[-1]
        if (
            t.code == "1.1"
            and f["state"] == "conflict"
            and not t.deviation
            and not tech_evidence.issue(row)
        ):
            hint = tech_working.compare_type(
                f["before"], value, p.model or fields[1]["after"]
            )
            if hint:
                f.update(state="review", reason=hint, typeOnly=True)
    if blocked:
        for item in fields:
            if item["state"] == "fill":
                item.update(
                    state="review",
                    reason="Сначала сверить поставщика, модель и исполнение",
                )
    missing = request_fields.missing(request_fields.get(db)["calc"], vars(p))
    from .tech_archive import collect
    editions = tech_working.project(fields, s, blocked, collect(db,p,rows))
    counts = Counter(i["state"] for i in fields)
    allow_edition = (
        not blocked
        and not p.execution_id
        and not p.equipment_model_id
        and not any(
            ((p.logistics_params or {}).get(k) or {}).get("value") not in (None, "")
            for k in ("1.14", "1.15")
        )
    )
    impacts = [
        name
        + ": изменился источник ранее перенесённого значения. Сверить позицию и расчёт"
        for name in changed_links(p, s)
    ]
    seen = set()
    for r in rows.values():
        if r.get("internal"):
            continue
        if r.get("dependency_review"):
            impacts.append(r["name"] + ": перепроверить после изменения исполнения")
        if r.get("key") in {
            "common.payload",
            "truck.volume",
            "common.length",
            "common.width",
            "common.height",
            "common.mass",
        } and tech_evidence.issue(r):
            impacts.append(
                r["name"] + ": сверить исполнение, транспортные данные и цену"
            )
        if r.get("decision", {}).get("kind") == "local":
            oid = r["decision"].get("option")
            if oid and oid in seen:
                impacts.append(
                    r["name"]
                    + ": одна опция БХ связана с несколькими строками, не дублировать стоимость"
                )
            seen.add(oid)
    for o in p.local_option_rows:
        if not o.cost or not o.supplier_lead_days:
            impacts.append(o.name + ": уточнить затраты и срок БХ")
        if o.needs_install and not o.install_days:
            impacts.append(o.name + ": уточнить срок монтажа с сервисом")
    if blocked:
        impacts.insert(
            0, "Сверить основной вариант в сравнении заводов и в составе сделки"
        )
    if "Цена за единицу" in missing:
        impacts.append("Запросить цену выбранного исполнения, валюту и базис поставки")
    stamp = fingerprint(p)
    model_row = rows.get("common.model", {})
    candidate = bool(
        not blocked
        and not p.model
        and not p.execution_id
        and not p.equipment_model_id
        and fields[1]["state"] == "review"
        and not model_row.get("decision")
        and not tech_evidence.issue(model_row)
        and not model_row.get("blocked")
        and (model_row.get("answer") or {}).get("origin") == "draft"
        and (model_row.get("answer") or {}).get("file")
        and re.fullmatch(
            r"[A-Za-z]{1,10}-?\d{2,6}(?:[A-Za-z][A-Za-z0-9]*)?", fields[1]["after"]
        )
    )
    undo = rev.action == "calc_link" and s.get("_transfer", {}).get("stamp") == stamp
    token = tc.digest(
        [
            rev.revision,
            stamp,
            str(p.updated_at),
            fields,
            editions,
            allow_edition,
            missing,
            impacts,
            s["recipient"],
        ]
    )
    return dict(
        token=token,
        revision=rev.revision,
        fields=fields,
        count=counts["fill"],
        editions=editions,
        allowEdition=allow_edition,
        working=counts["working"],
        drafts=counts["draft"],
        available=sum(bool(i["after"]) and not i["before"] for i in fields[3:]),
        candidate=candidate,
        conflicts=counts["conflict"],
        review=counts["review"],
        missing=missing,
        pending=sum(not i["before"] for i in fields[3:]),
        undo=undo,
        undoWork=undo and "work" in s.get("_transfer",{}),
        batch=s.get("_transfer",{}).get("batch") if undo else None,
        impacts=impacts,
        recipient=s["recipient_name"],
        alternatives=len(s.get("rivals", {})),
        qty=p.qty,
        currency=p.currency,
        comparison=[
            dict(name=b["recipient_name"], model=b.get("model", ""))
            for b in s.get("rivals", {}).values()
        ],
    )


def quotes(db, p, rev):
    """Сравнивать цены только по конкретной позиции. Никакого отбора по всей сделке."""
    from sqlalchemy import select
    from ..models import FactoryOffer

    s = rev.snapshot
    row = s["rows"].get("common.model", {})
    model = (row.get("answer") or {}).get("value") or p.model
    if (
        not model
        or (p.factory_id and p.factory_id != s["recipient"])
        or (p.model and tc.norm(p.model) != tc.norm(model))
        or row.get("blocked")
        or row.get("dependency_review")
        or tech_evidence.issue(row)
    ):
        return []
    offers = db.scalars(
        select(FactoryOffer)
        .where(
            FactoryOffer.deal_id == p.deal_id,
            FactoryOffer.source_position_id == p.id,
            FactoryOffer.factory_id == s["recipient"],
            FactoryOffer.mirror_of_id.is_(None),
            FactoryOffer.route_id.is_(None),
            FactoryOffer.end_supplier_id.is_(None),
            FactoryOffer.status.in_(["answered", "selected"]),
            FactoryOffer.unit_price > 0,
        )
        .order_by(FactoryOffer.updated_at.desc(), FactoryOffer.id)
    )
    return [
        dict(
            id=o.id,
            model=o.model,
            amount=str(o.unit_price),
            currency=o.currency,
            basis=o.basis,
            updated=o.updated_at.isoformat(),
            sameTerms=p.currency == o.currency and p.basis == o.basis,
            samePrice=bool(
                p.unit_price
                and p.unit_price == o.unit_price
                and p.currency == o.currency
            ),
        )
        for o in offers
        if tc.norm(o.model) == tc.norm(model)
        and not o.chain
        and not o.mirror_state
        and (not o.selected_deal_id or o.selected_deal_id == p.deal_id)
    ]


def trial(inp, pid, price, weight=None):
    """Пробный ввод в копии. Прочие позиции и общие статьи расчёта не удаляются."""
    from ..calc.costing import calc_deal

    trial_input = inp.model_copy(deep=True)
    pos = next((p for p in trial_input.positions if p.id == pid), None)
    tc.check(pos and price > 0, "Укажите положительную цену")
    pos.unit_price = price
    if weight is not None:
        tc.check(not pos.weight_kg, "Масса уже задана в логистике", 409)
        pos.weight_kg = weight * pos.qty
    variants = [v for v in trial_input.variants if pid in v.position_ids]
    tc.check(variants, "Сначала включите машину в вариант расчёта")
    trial_input.variants = variants
    calc = calc_deal(trial_input)
    results = []
    for v in variants:
        base = calc.variants[v.id]["base"]
        item = next(x for x in base.positions if x.position_id == pid)
        results.append(
            dict(
                name=v.name,
                cost=item.total_rub,
                missing=sum(
                    p.unit_price <= 0
                    for p in trial_input.positions
                    if p.id in v.position_ids
                ),
            )
        )
    return dict(results=results, warnings=calc.warnings)


def transfer(p, s, preview, uid, undo, use_model=False, work_keys=()):
    tc.check(
        not work_keys or (not undo and not use_model),
        "Рабочий набор принимается отдельно",
        409,
    )
    tc.check(
        not use_model or (not undo and preview["candidate"]),
        "Модель не предложена для расчёта",
        409,
    )
    if undo:
        tc.check(
            preview["undo"], "Позиция изменилась, автоматическая отмена недоступна", 409
        )
        patch = s.pop("_transfer")
        if "work" in patch:
            if patch["work"]:
                s["_work_set"] = patch["work"]
            else:
                s.pop("_work_set", None)
        if patch.get("refs"):
            s["_calc_refs"] = patch["refs"]
        else:
            s.pop("_calc_refs", None)
        for key, value in patch["old"].items():
            setattr(p, key, value)
        for key, delta in patch["stores"].items():
            saved = deepcopy(getattr(p, key))
            for entry in delta:
                store = saved["_rfq"]["fields"] if entry["rfq"] else saved
                if entry["exists"]:
                    store[entry["code"]] = entry["old"]
                else:
                    store.pop(entry["code"], None)
            setattr(p, key, saved)
        for t in p.tech_param_rows:
            if t.id in patch["rows"]:
                t.value_ru, t.filled_by = patch["rows"][t.id]
        s["model"] = patch["model"]
    else:
        changes = {
            i["key"]: i["after"] for i in preview["fields"] if i["state"] == "fill"
        }
        if use_model:
            changes["model"] = preview["fields"][1]["after"]
        if work_keys:
            eligible = {
                i["key"]: i["workId"]
                for i in preview["fields"]
                if i["state"] == "draft"
            }
            tc.check(
                len(set(work_keys)) == len(work_keys)
                and set(work_keys) <= eligible.keys(),
                "Обновите рабочую подборку",
                409,
            )
            s["_transfer"] = dict(
                old={},
                rows={},
                stores={},
                model=s["model"],
                refs=deepcopy(s.get("_calc_refs", {})),
                work=deepcopy(s.get("_work_set", {})),
                stamp=fingerprint(p),
            )
            s["_work_set"] = {
                i["key"]: i["workId"]
                for i in preview["fields"]
                if i["state"] == "working" or i["key"] in work_keys
            }
            return
        tc.check(changes, "Нет однозначных изменений", 409)
        patch = dict(
            old={},
            rows={},
            stores={},
            model=s["model"],
            refs=deepcopy(s.get("_calc_refs", {})),
        )
        source_keys = {i["key"]: i.get("row") for i in preview["fields"]}
        for key in IDENTITY:
            if key in changes:
                patch["old"][key] = getattr(p, key)
                setattr(p, key, s["recipient"] if key == "factory_id" else changes[key])
        if "model" in changes:
            s["model"] = p.model
        tp, lp = deepcopy(p.tech_params or {}), deepcopy(p.logistics_params or {})
        logistics = {f["code"]: f for f in _general_fields() if f.get("is_l")}
        for t in p.tech_param_rows:
            value = changes.get("position." + t.id)
            if not value:
                continue
            patch["rows"][t.id] = [t.value_ru, t.filled_by]
            s.setdefault("_calc_refs", {})[t.id] = source_keys["position." + t.id]
            t.value_ru, t.filled_by = value, uid
            if t.code and re.fullmatch(r"\d+(?:\.\d+)+", t.code):
                entry = dict(
                    code=t.code, name=t.name_ru, unit=t.unit, is_l=t.code in logistics
                )
                stores = [tp]
                if t.code in logistics or t.code in lp:
                    stores.append(lp)
                rfq = (tp.get("_rfq") or {}).get("fields")
                if isinstance(rfq, dict) and t.code in rfq:
                    stores.append(rfq)
                for store in stores:
                    key = "logistics_params" if store is lp else "tech_params"
                    patch["stores"].setdefault(key, []).append(
                        dict(
                            code=t.code,
                            rfq=store is rfq,
                            exists=t.code in store,
                            old=store.get(t.code),
                        )
                    )
                    store[t.code] = {
                        **store.get(t.code, entry),
                        "value": _field_value(t.code, value),
                    }
        for k, v in [("tech_params", tp), ("logistics_params", lp)]:
            if getattr(p, k) != v:
                setattr(p, k, v)
        patch["stamp"] = fingerprint(p)
        s["_transfer"] = patch
    s["base"] = tc.fingerprint(p)
