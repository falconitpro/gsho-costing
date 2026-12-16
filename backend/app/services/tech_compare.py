"""Один набор требований, раздельные ответы, независимые серии запросов заводам."""

from copy import deepcopy
from uuid import uuid4
from sqlalchemy import select
from ..models import Factory, FactoryOffer
from . import technical_case as tc

META = (
    "supplemental",
    "recipient",
    "manufacturer",
    "recipient_name",
    "site_base",
    "series",
    "round",
    "site_review",
    "model",
)
PRIVATE = ("answer", "decision", "hint", "hint_origin", "passport", "previous", "manual_by", "proposal_draft", "follow_call")


def pack(s):
    return {
        **{k: s[k] for k in META if k in s},
        "values": {
            k: {field: r[field] for field in PRIVATE if field in r}
            for k, r in s["rows"].items()
        },
    }


def project(s, factory):
    if not factory or factory == s["recipient"]:
        return s
    source = s.get("rivals", {}).get(factory)
    tc.check(source, "Завод не входит в сравнение", 404)
    result = {
        k: v for k, v in s.items() if k not in (*META, "rows", "rivals", "reserve")
    }
    result.update({k: source[k] for k in META if k in source})
    result["rows"] = {}
    for key, row in s["rows"].items():
        copy = {k: v for k, v in row.items() if k not in PRIVATE}
        copy.update(deepcopy(source["values"].get(key, {})))
        result["rows"][key] = copy
    return result


def requirements_base(pos):
    return tc.digest([pos.qty, pos.machine_type, pos.execution_id, tc.source(pos)])


def aligns(pos, s):
    if (
        not s
        or s.get("requirements_base") != requirements_base(pos)
        or s["recipient"] != pos.factory_id
    ):
        return False
    model, brand = (
        s["rows"][k].get("answer", {}) for k in ("common.model", "id.brand")
    )
    return bool(
        model.get("confirmed")
        and brand.get("confirmed")
        and tc.norm(model["value"]) in (tc.norm(pos.model), tc.norm(pos.designation))
        and (not pos.trademark or tc.norm(pos.trademark) == tc.norm(brand["value"]))
    )


def sync(s):
    # Изменение ТЗ сбрасывает ответы на изменённые строки сразу у всех.
    for bid in s.get("rivals", {}).values():
        for key in list(bid["values"]):
            row = s["rows"].get(key)
            if not row or row.get("internal"):
                del bid["values"][key]
            elif bid.get("requirements", {}).get(key) != row.get("requirement"):
                bid["values"][key] = {
                    k: v for k, v in bid["values"][key].items() if k == "hint"
                }
        bid["requirements"] = requirements(s)


def requirements(s):
    return {k: r.get("requirement") for k, r in s["rows"].items()}


def pos_type(s):
    return tc.profiles.PROFILES[s["profile"]][0]


def change(db, s, cmd, director):
    bids = s.setdefault("rivals", {})
    fid = cmd.recipient
    if cmd.action == "invite":
        tc.check(
            fid and fid != s["recipient"] and fid not in bids and len(bids) < 9,
            "Завод уже добавлен или достигнут предел 10 адресатов",
        )
        recipient = db.get(Factory, fid)
        maker = db.get(Factory, cmd.manufacturer or fid)
        tc.check(
            recipient and maker and recipient.is_active and maker.is_active,
            "Выберите действующий завод",
        )
        base = tc.card(db, maker)
        values = {}
        for k, (title, _) in tc.IDENTITY.items():
            text = cmd.details.get(k, "").strip() or base[k]
            tc.check(text and len(text) <= 1500, "Заполните: " + title)
            values["id." + k] = {"hint": text}
        values["common.model"] = {"hint": cmd.final.strip()}
        bids[fid] = dict(
            recipient=fid,
            recipient_name=recipient.name,
            manufacturer=maker.id,
            model=cmd.final.strip() or pos_type(s),
            series=str(uuid4()),
            round=0,
            site_base=base,
            values=values,
            requirements=requirements(s),
        )
        return
    tc.check(director, "Выбор завода и критичности доступен КД или ЗГД", 403)
    if cmd.action == "critical":
        tc.check(
            len(cmd.keys) == 1 and cmd.keys[0] in s["rows"], "Выберите характеристику"
        )
        row = s["rows"][cmd.keys[0]]
        tc.check(
            row["requirement"] and not row.get("internal"), "Укажите требование клиента"
        )
        row["critical"] = cmd.terms
        return
    if cmd.action == "reserve" and not fid:
        s.pop("reserve", None)
        return
    tc.check(fid in bids, "Выберите дополнительный завод")
    if cmd.action == "reserve":
        s["reserve"] = fid
        return
    selected = project(s, fid)
    tc.check(
        any(r.get("answer", {}).get("confirmed") for r in selected["rows"].values()),
        "Нет подтверждённых ответов завода",
    )
    tc.check(cmd.terms, "Подтвердите смену технической карты")
    old = s["recipient"]
    bids[old] = dict(pack(s), requirements=requirements(s))
    del bids[fid]
    if s.get("reserve") == fid:
        s["reserve"] = old
    s.pop("site_review", None)
    s.pop("supplemental", None)
    s.update(selected)


def columns(db, pos, s, costs):
    from .tech_selection import compare_bids
    from .tech_consistency import checks
    from .tech_preflight import issues

    client_flags = set(issues(s["rows"])) | set(checks(s["rows"]))
    offers = db.scalars(
        select(FactoryOffer)
        .where(
            FactoryOffer.deal_id == pos.deal_id,
            FactoryOffer.source_position_id == pos.id,
            FactoryOffer.mirror_of_id.is_(None),
            FactoryOffer.status.in_(["answered", "selected"]),
        )
        .order_by(FactoryOffer.updated_at.desc())
    ).all()
    result = []
    for fid in [s["recipient"], *s.get("rivals", {})]:
        bid = project(s, fid)
        flags = client_flags | set(checks(bid["rows"], True))
        cells = {}
        stats = dict(
            total=0,
            empty=0,
            confirmed=0,
            requirements=0,
            matched=0,
            critical=0,
            other=0,
            clarify=0,
            pending=0,
            unresolved=0,
            conflicts=0,
        )
        approved = tc.options(pos)
        for key, r in bid["rows"].items():
            if r.get("internal"):
                continue
            a = r.get("answer", {})
            state = tc.status(r)
            stats["total"] += 1
            stats["empty"] += int(not a.get("value"))
            stats["confirmed"] += int(bool(a.get("confirmed")))
            stats["requirements"] += int(bool(r["requirement"]))
            stats["matched"] += int(
                bool(r["requirement"]) and state == "match" and key not in flags
            )
            stats["unresolved"] += int(
                bool(r.get("critical"))
                and state != "diff"
                and (state != "match" or key in flags)
            )
            stats["clarify"] += int(tc.needs_follow_up(r))
            stats["pending"] += int(not tc.view(r, approved)["offer"])
            if state == "diff":
                stats["critical" if r.get("critical") else "other"] += 1
            old = r.get("previous") or {}
            conflict = bool(
                old.get("confirmed")
                and a.get("confirmed")
                and tc.norm(old["value"]) != tc.norm(a["value"])
                and tc.req_status(a["value"], old["value"], r["unit"]) != "match"
            )
            stats["conflicts"] += int(conflict or key in flags)
            if conflict and key not in flags and r["requirement"] and state == "match":
                stats["matched"] -= 1
                stats["unresolved"] += int(bool(r.get("critical")))
            cells[key] = dict(
                flagged=key in flags,
                conflict=conflict,
                value=a.get("value", ""),
                file=a.get("file", ""),
                evidence=a.get("evidence", ""),
                state=state,
                label=tc.TITLES[state],
                previous=r.get("previous"),
                round=a.get("round"),
            )
        model = cells.get("common.model", {}).get("value") or bid["model"]
        exact = [
            o
            for o in offers
            if o.factory_id == fid and tc.norm(o.model) == tc.norm(model)
        ]
        selected = (
            exact[0]
            if exact
            else pos
            if fid == pos.factory_id and model == pos.model
            else None
        )
        term = (selected.production_term or {}) if selected else {}
        unit = {
            "calendar_days": "кал. дн.",
            "working_days": "раб. дн.",
            "weeks": "нед.",
        }.get(term.get("unit"))
        duration = (
            str(term.get("date") or "")
            if term.get("unit") == "date"
            else (f"{term['value']} {unit}" if unit and term.get("value") else "")
        )
        price = None
        if costs:
            if exact and exact[0].unit_price:
                price = dict(
                    amount=exact[0].unit_price,
                    currency=exact[0].currency,
                    basis=exact[0].basis,
                )
            elif (
                not exact
                and fid == pos.factory_id
                and model == pos.model
                and pos.unit_price
            ):
                price = dict(
                    amount=pos.unit_price, currency=pos.currency, basis=pos.basis
                )
        result.append(
            dict(
                id=fid,
                name=bid["recipient_name"],
                model=model,
                cells=cells,
                stats=stats,
                duration=duration,
                term=term,
                price=price,
                reserve=fid == s.get("reserve"),
                site=tc.candidates(bid),
                rounds=bid["round"],
            )
        )
    return compare_bids(result, pos.qty)
