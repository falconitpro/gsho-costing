"""One replaceable ticket per position. Never lock the deal during a model call."""

from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import select, update, text
from ..models import TechnicalPilot as Job, Position, RateSetting, User
from ..core.auth import CurrentUser
from ..core.roles import Role
from . import (
    tech_pilot,
    technical_case as tc,
    ai_gateway,
    settings_service,
    tech_neighbors,
    tech_intake,
)

KEY = "technical.pilot"
TASK = "deal_factory_check"


def policy(db):
    row = db.scalar(
        select(RateSetting)
        .where(RateSetting.key == KEY, RateSetting.valid_to.is_(None))
        .order_by(RateSetting.valid_from.desc())
    )
    return (
        dict(version=row.id, **row.value)
        if row
        else dict(version="0", mode="local", aliases={})
    )


def change(db, user, cmd, s):
    import re

    db.execute(text("SELECT pg_advisory_xact_lock(81523311)"))
    state = policy(db)
    tc.check(cmd.version == state.pop("version"), "Настройки изменились", 409)
    if cmd.mode:
        state["mode"] = cmd.mode
    else:
        r = s["rows"].get(cmd.key)
        tc.check(
            r
            and tech_intake.learnable(cmd.key, r, cmd.alias)
            and re.fullmatch("[а-яА-ЯёЁa-zA-Z一-鿿 /().-]+", cmd.alias),
            "Укажите технический термин без реквизитов",
        )
        key = tech_neighbors.alias_id(s["profile"], cmd.alias)
        aliases = state["aliases"] = dict(state["aliases"])
        if cmd.remove:
            tc.check(aliases.get(key) == cmd.key, "Связь не найдена")
            del aliases[key]
        else:
            tc.check(
                key not in aliases and len(aliases) < 2000,
                "Термин уже есть или словарь заполнен",
            )
            aliases[key] = cmd.key
    settings_service.set_value(
        db,
        KEY,
        state,
        user.id,
        "Режим анализа" if cmd.mode else "Связь словаря: " + cmd.key,
    )


def enqueue(db, pos, revision, user, manual=False):
    config = policy(db)
    if not manual and config["mode"] == "off":
        return
    job = db.get(Job, pos.id)
    if not job:
        job = Job(position_id=pos.id)
        db.add(job)
    job.result = {
        "cache": (job.result or {}).get("cache", {}),
        "manual": manual,
        "permit": config["version"] if config["mode"] in ("ai", "semantic") else None,
    }
    job.actor = user.id
    job.revision = revision
    job.at = datetime.now(timezone.utc)
    job.state = "pending"
    job.ticket = str(uuid4())


def review_pairs(rows, fields):
    from .tech_facts import clarification

    pairs = {}
    for f in fields:
        fact = f.get("fact")
        if not fact or fact["lane"] != "ask":
            continue
        keys = [link["key"] for link in fact["links"]]
        note = clarification([rows[k] for k in keys if k in rows])
        if len(keys) == 2 and note and note == fact["reason"]:
            pairs[fact["id"]] = dict(members=keys, reason=note)
    return list(pairs.values())


def legacy_checks(db, p, rev, data):
    """Read only. Recheck the original and calculation before downgrading a legacy warning."""
    from .tech_facts import clarification
    from .tech_bridge import plan

    rows = rev.snapshot["rows"]
    candidates = [
        set(d["members"])
        for d in data.get("decisions", [])
        if d["kind"] == "conflict"
        and not d["resolved"]
        and len(d["members"]) == 2
        and clarification([rows[k] for k in d["members"] if k in rows])
    ]
    if not candidates:
        return []
    return [
        x
        for x in review_pairs(rows, plan(db, p, rev)["fields"])
        if set(x["members"]) in candidates
    ]


def presentation(db, p, rev, stored):
    """Project both the UI and books without changing a stored analysis or approval."""
    from collections import Counter

    data = {k: v for k, v in stored.items() if k not in ("base", "cache")}
    if "checks" not in data:
        data["checks"] = legacy_checks(db, p, rev, data)
    elif any(
        "common.model" in d["members"] and d["kind"] == "conflict" and not d["resolved"]
        for d in data.get("decisions", [])
        if not any("common.model" in c["members"] for c in data["checks"])
    ):
        data["checks"] = [
            *data["checks"],
            *(
                c
                for c in legacy_checks(db, p, rev, data)
                if "common.model" in c["members"]
            ),
        ]
    from .tech_choices import project

    from .tech_bridge import plan

    project(data, rev.snapshot["rows"], lambda: plan(db, p, rev)["fields"])
    if not data["checks"]:
        return data
    checks = {key: c for c in data["checks"] for key in c["members"]}
    data["decisions"] = [
        d
        for d in data.get("decisions", [])
        if d["kind"] != "conflict"
        or not any(set(c["members"]) == set(d["members"]) for c in data["checks"])
    ]
    prompts = {
        "common.model": "Подтвердите тип, модель и исполнение. / 请确认设备类型、型号及配置。",
        "battery.soc": "Уточните диапазон SOC в % и отдельно полезную энергию в кВт·ч. / 请注明 SOC 范围（%）及可用能量（kWh）。",
    }
    questions = {
        k: next(prompts[m] for m in c["members"] if m in prompts)
        for k, c in checks.items()
    }
    data["items"] = [
        {
            **x,
            "kind": "partial",
            "label": "Уточнить у завода",
            "route": "detail",
            "technical": checks[x["key"]]["reason"],
            "question": questions[x["key"]] if x.get("question") else "",
        }
        if x["key"] in checks and x["kind"] in ("partial", "conflict")
        else x
        for x in data["items"]
    ]
    data["counts"] = dict(Counter(x["kind"] for x in data["items"]))
    data["streams"] = dict(Counter(x["route"] for x in data["items"]))
    packets = []
    for packet in data.get("packets", []):
        keys = packet["keys"]
        extra = list(dict.fromkeys(questions[k] for k in keys if k in questions))
        if extra and all(k in checks for k in keys):
            packet = {
                **packet,
                "route": "detail",
                "question": " ".join(extra),
                "specifics": [],
                "suggestions": [],
            }
        elif extra:
            packet = {**packet, "specifics": [*extra, *packet.get("specifics", [])]}
        packets.append(packet)
    data["packets"] = packets
    return data


def analyze(db, job):
    from ..api.technical import scope, current
    from .access_service import acting_for, perms_for
    from .tech_bridge import plan

    u = db.get(User, job.actor)
    p = db.get(Position, job.position_id)
    if not u or not u.is_active or u.password_must_change or not p:
        return None
    user = CurrentUser(
        u.id,
        u.email,
        u.display_name,
        {Role(r) for r in u.roles},
        u.observer_scope or {},
        perms_for(db, u),
        acting_for(db, u),
    )
    deal, editable = scope(db, p.deal_id, user)
    if not editable or deal.archived_at:
        return None
    rev = current(db, p, job.revision)
    config = policy(db)
    mode = config["mode"]
    if mode == "off" and not job.result.get("manual"):
        return None
    approved = tc.options(p)
    rows = {
        k: tc.view(r, approved)
        for k, r in rev.snapshot["rows"].items()
        if not r.get("internal")
    }
    linked = {}
    fields = []
    if deal.status.value in ("draft", "rework"):
        fields = plan(db, p, rev)["fields"]
        for field in fields:
            fact = field.get("fact")
            if fact:
                for link in fact["links"]:
                    linked[link["key"]] = fact
    route = ai_gateway.route(ai_gateway.config(db), TASK)
    permitted = mode in ("ai", "semantic") and config["version"] == job.result.get(
        "permit"
    )

    from .tech_choices import Traced

    trace = {}

    def provider(second=False):
        tc.check(
            policy(db)["version"] == job.result.get("permit")
            and db.scalar(select(Job.ticket).where(Job.position_id == p.id))
            == job.ticket,
            "Остановлено",
        )
        return Traced(
            lambda: ai_gateway.llm_for(
                db, user.id, "deal_spec_layout" if second else TASK
            ),
            trace,
            "codes",
        )

    result = tech_pilot.build(
        rows,
        job.result.get("cache", {}),
        provider if permitted else None,
        route,
        linked,
    )
    from . import tech_resolution, tech_semantics
    from ..models import TechnicalRevision

    prior = db.get(TechnicalRevision, (p.id, job.revision - 1))
    previous = prior.snapshot if prior else {}
    same = all(
        previous.get(k) == rev.snapshot.get(k)
        for k in ("recipient", "profile", "model", "edition")
    )
    tech_resolution.resolve(
        result, rows, linked, previous.get("rows") if same else None
    )
    result["archive"] = tech_neighbors.archive_search(
        db, p, rev.snapshot, result["items"]
    )
    if (
        mode == "semantic"
        and config["version"] == job.result.get("permit")
        and not result["failed"]
    ):
        result["cache"].update(
            {
                k: v
                for k, v in job.result.get("cache", {}).items()
                if k.startswith("context:")
            }
        )
        tech_semantics.analyze(
            result,
            rows,
            lambda second: provider(second).stage("second" if second else "terms"),
            [route, ai_gateway.route(ai_gateway.config(db), "deal_spec_layout")],
        )
    result.update(
        aiTrace=trace,
        checks=review_pairs(rev.snapshot["rows"], fields),
        runMode=mode,
        permitted=permitted,
        model=ai_gateway.model_key(route["model"]) if result["ai"] else "",
        base=tc.fingerprint(p),
    )
    return result


def drain():
    from ..db import SessionLocal

    with SessionLocal() as db:
        jobs = db.scalars(
            select(Job).where(Job.state == "pending").order_by(Job.at).limit(3)
        ).all()
        tickets = [(j.position_id, j.ticket) for j in jobs]
    for pid, ticket in tickets:
        with SessionLocal() as db:
            job = db.get(Job, pid)
            if not job or job.ticket != ticket or job.state != "pending":
                continue
            try:
                result = analyze(db, job)
                state = "done" if result else "skipped"
            except Exception:  # noqa: BLE001 - do not persist any customer text in errors
                db.rollback()
                state, result = "error", None
            db.execute(
                update(Job)
                .where(Job.position_id == pid, Job.ticket == ticket)
                .values(state=state, result=result or {}, at=datetime.now(timezone.utc))
            )
            db.commit()
