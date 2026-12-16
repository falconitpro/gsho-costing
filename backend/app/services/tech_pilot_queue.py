"""One replaceable ticket per position. Never lock the deal during a model call."""

from datetime import datetime, timezone
import os
from fastapi import HTTPException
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
SECOND = "deal_spec_layout"
RESERVE = "yandexgpt-lite/latest"


def recovery_enabled():
    return os.getenv("TECH_PILOT_RECOVERY") == "1"


def routes_for(db):
    cfg = ai_gateway.config(db)
    return [ai_gateway.route(cfg, t) for t in (TASK, SECOND)]


def reserve_allowed(routes):
    return all(
        r["provider"] == "yandex"
        and ai_gateway.model_key(r["model"]) != "yandexgpt-lite"
        for r in routes
    )


def continuation(job, config, pos, routes):
    if not job or job.state not in ("done", "error"):
        return None
    data = job.result or {}
    if not data.get("failed") or data.get("_scope") != scope_key(
        pos, job.revision, config, routes
    ):
        return None
    return tc.digest([job.ticket, job.revision, "continue"])


def scope_key(pos, revision, config, routes):
    return tc.digest(
        [pos.id, revision, tc.fingerprint(pos), config["version"], routes, "v3"]
    )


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
    if cmd.reserve is not None:
        tc.check(
            not cmd.mode and not cmd.key and not cmd.alias,
            "Измените одну настройку за раз",
        )
        if cmd.reserve:
            tc.check(
                recovery_enabled(), "Сначала разрешите восстановление на сервере", 409
            )
            routes = routes_for(db)
            tc.check(
                state["mode"] in ("ai", "semantic") and reserve_allowed(routes),
                "Резерв доступен только для основных маршрутов Yandex без Lite",
            )
            state["reserve"] = tc.digest([routes, RESERVE])
        else:
            state.pop("reserve", None)
    elif cmd.mode:
        state["mode"] = cmd.mode
        state.pop("reserve", None)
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
        "Резерв анализа"
        if cmd.reserve is not None
        else "Режим анализа"
        if cmd.mode
        else "Связь словаря: " + cmd.key,
    )


def enqueue(db, pos, revision, user, manual=False):
    config = policy(db)
    if not manual and config["mode"] == "off":
        return
    job = db.get(Job, pos.id)
    if not job:
        job = Job(position_id=pos.id)
        db.add(job)
    prior = job.result or {}
    key = scope_key(pos, revision, config, routes_for(db))
    job.result = {
        "cache": prior.get("cache", {}) if prior.get("_scope", key) == key else {},
        "_scope": key,
        "_carry": prior.get("_carry", {}) if prior.get("_scope") == key else {},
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


def presentation(db, p, rev, stored, routes=None):
    """Project both the UI and books without changing a stored analysis or approval."""
    from collections import Counter

    data = {
        k: v
        for k, v in stored.items()
        if k not in ("base", "cache") and not k.startswith("_")
    }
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
    from .tech_exception_review import review

    if data.get("items"):
        review(data, rev.snapshot["rows"], stored.get("cache") or {}, routes)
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


class Cancelled(Exception):
    """Only non-sensitive reason codes are permitted."""


def actor(db, actor_id):
    from .access_service import acting_for, perms_for

    u = db.get(User, actor_id)
    if not u or not u.is_active or u.password_must_change:
        return None
    return CurrentUser(
        u.id,
        u.email,
        u.display_name,
        {Role(r) for r in u.roles},
        u.observer_scope or {},
        perms_for(db, u),
        acting_for(db, u),
    )


def ensure_current(db, pid, ticket, revision, actor_id, version, base, publish=False):
    from ..api.technical import current, scope

    p = db.get(Position, pid)
    user = actor(db, actor_id)
    if not p or not user:
        raise Cancelled("STALE_JOB")
    try:
        deal, editable = scope(db, p.deal_id, user, write=publish)
        if publish:
            db.refresh(p)
        if (
            not editable
            or deal.archived_at
            or p.deal_id != deal.id
            or tc.fingerprint(p) != base
        ):
            raise Cancelled("STALE_JOB")
        current(db, p, revision)
    except HTTPException:
        raise Cancelled("STALE_JOB") from None
    if policy(db)["version"] != version:
        raise Cancelled("POLICY_CHANGED")
    if not db.scalar(
        select(Job.ticket).where(
            Job.position_id == pid,
            Job.ticket == ticket,
            Job.revision == revision,
            Job.actor == actor_id,
            Job.state == "pending",
        )
    ):
        raise Cancelled("STALE_JOB")


def checkpoint_writer(db, guard_args, job, old, carry):
    """Short conditional writes, never hold a position lock across gateway calls."""
    from sqlalchemy.orm import Session

    pid, ticket, *_ = guard_args
    data = dict(job.result, _started=True)
    saved = data["cache"] = dict(old)
    partial = dict(carry.get("first", {}))
    data["_carry"] = {**carry, "first": partial}

    def save(stage, values):
        if stage == "codes":
            saved.update(values)
        elif stage == "terms":
            partial.update(values)
        else:
            for k, v in values.items():
                saved[k] = [partial.pop(k), v]
        with Session(db.get_bind()) as fresh:
            ensure_current(fresh, *guard_args)
            changed = fresh.execute(
                update(Job)
                .where(
                    Job.position_id == pid, Job.ticket == ticket, Job.state == "pending"
                )
                .values(result=data)
            )
            if changed.rowcount != 1:
                raise Cancelled("STALE_JOB")
            fresh.commit()

    return save


def select_model(db, uid, task, recovery, reserve):
    if not (recovery.enabled and recovery.depth == 2 and reserve):
        return ai_gateway.llm_for(db, uid, task)
    cfg = ai_gateway.guard(db, uid, task)
    routes = [ai_gateway.route(cfg, t) for t in (TASK, SECOND)]
    if not reserve_allowed(routes) or tc.digest([routes, RESERVE]) != reserve:
        raise Cancelled("POLICY_CHANGED")
    model = ai_gateway.build("yandex", RESERVE)
    recovery.reserve_used = True
    return ai_gateway.Metered(model, db, uid, task)


def analyze(db, job, publish=False):
    from ..api.technical import scope, current
    from .tech_bridge import plan
    from .tech_validation import Recovery
    from sqlalchemy.orm import Session

    user = actor(db, job.actor)
    p = db.get(Position, job.position_id)
    if not user or not p:
        return None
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
    routes = routes_for(db)
    route = routes[0]
    permitted = mode in ("ai", "semantic") and config["version"] == job.result.get(
        "permit"
    )

    from .tech_choices import Traced

    trace = {}
    guard_args = (
        p.id,
        job.ticket,
        job.revision,
        job.actor,
        config["version"],
        tc.fingerprint(p),
    )
    recovery = Recovery(enabled=recovery_enabled())
    scope_id = scope_key(p, job.revision, config, routes)
    if publish and job.result.get("_scope", scope_id) != scope_id:
        raise Cancelled("POLICY_CHANGED")
    reserve = config.get("reserve")
    if not reserve_allowed(routes) or reserve != tc.digest([routes, RESERVE]):
        reserve = None

    def provider(second=False):
        task = SECOND if second else TASK
        with Session(db.get_bind()) as fresh:
            ensure_current(fresh, *guard_args)
            if ai_gateway.route(ai_gateway.config(fresh), task) != routes[int(second)]:
                raise Cancelled("POLICY_CHANGED")
        return Traced(
            lambda: select_model(db, user.id, task, recovery, reserve),
            trace,
            "codes",
        )

    old = job.result.get("cache")
    if not isinstance(old, dict):
        old = {}
    carry = job.result.get("_carry") or {}
    if publish and permitted:
        recovery.checkpoint = checkpoint_writer(db, guard_args, job, old, carry)
        # Mark the ticket before any paid call. A hard restart cannot reset the
        # per-ticket budget or repeat work on the user's behalf.
        recovery.checkpoint("codes", {})
    result = tech_pilot.build(
        rows,
        old,
        provider if permitted else None,
        [route, reserve] if reserve else route,
        linked,
        recovery,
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
    if mode == "semantic" and permitted:
        result["cache"].update(
            {k: v for k, v in old.items() if k.startswith("context:")}
        )
        tech_semantics.analyze(
            result,
            rows,
            lambda second: provider(second).stage("second" if second else "terms"),
            [routes, reserve] if reserve else routes,
            recovery,
            carry,
        )
    result["_scope"] = scope_id
    if any(s.get("reserveCalls") for s in recovery.report["stages"].values()):
        result["reserveModel"] = ai_gateway.model_key(RESERVE)
    result.update(
        aiTrace=trace,
        checks=review_pairs(rev.snapshot["rows"], fields),
        runMode=mode,
        permitted=permitted,
        model=ai_gateway.model_key(route["model"]) if result["ai"] else "",
        base=tc.fingerprint(p),
    )
    if publish:
        db.expire_all()
        ensure_current(db, *guard_args, publish=True)
        if permitted:
            cfg = ai_gateway.config(db)
            if [
                ai_gateway.route(cfg, t) for t in (TASK, "deal_spec_layout")
            ] != routes or cfg.get("stopped"):
                raise Cancelled("POLICY_CHANGED")
    return result


def process_ticket(pid, ticket):
    from ..db import SessionLocal

    with SessionLocal() as db:
        # Serialize model calls per machine without locking edits or re-enqueue.
        if not db.scalar(
            text("SELECT pg_try_advisory_xact_lock(81523312, hashtext(:pid))"),
            {"pid": pid},
        ):
            return
        job = db.get(Job, pid)
        if not job or job.ticket != ticket or job.state != "pending":
            return
        try:
            if job.result.get("_started"):
                state, result = (
                    "error",
                    dict(job.result, failed=True, reason="INTERRUPTED"),
                )
            else:
                result = analyze(db, job, publish=True)
                state = "done" if result else "skipped"
        except Cancelled as exc:
            db.rollback()
            state, result = "skipped", {"reason": exc.args[0]}
        except Exception:  # noqa: BLE001 - do not persist any customer text in errors
            db.rollback()
            saved = db.get(Job, pid)
            data = saved.result if saved and saved.ticket == ticket else {}
            state, result = (
                "error",
                {
                    **{k: data[k] for k in ("cache", "_carry", "_scope") if k in data},
                    "reason": "INTERNAL_ERROR",
                    "failed": True,
                },
            )
        db.execute(
            update(Job)
            .where(Job.position_id == pid, Job.ticket == ticket, Job.state == "pending")
            .values(state=state, result=result or {}, at=datetime.now(timezone.utc))
        )
        db.commit()


def drain():
    from ..db import SessionLocal

    with SessionLocal() as db:
        tickets = db.execute(
            select(Job.position_id, Job.ticket)
            .where(Job.state == "pending")
            .order_by(Job.at)
            .limit(3)
        ).all()
    for pid, ticket in tickets:
        process_ticket(pid, ticket)
