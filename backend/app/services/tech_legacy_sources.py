"""Привязка старых строк к редакции внесения. Только проекция для сверки."""

import re

from sqlalchemy import text

from . import tech_grid
from . import technical_case as tc

# От БД получаем только ключи с точно совпавшим ответом, не полные снимки.
# Равенство JSONB проверяет в том числе исходную ссылку, цитату и автора.
_HISTORY = text("""
    WITH wanted AS MATERIALIZED (
        SELECT jsonb_object_agg(r.key, r.value -> 'answer') AS answers
        FROM technical_revisions t, jsonb_each(t.snapshot -> 'rows') AS r
        WHERE t.position_id=:pid AND t.revision=:revision AND r.key = ANY(:keys)
    )
    SELECT revision, action,
           snapshot ->> 'series' AS series,
           snapshot ->> 'recipient' AS recipient,
           snapshot ->> 'manufacturer' AS manufacturer,
           snapshot ->> 'profile' AS profile,
           ARRAY(
              SELECT r.key FROM jsonb_each(snapshot -> 'rows') AS r
              WHERE r.value -> 'answer' = (SELECT answers FROM wanted) -> r.key
           ) AS matching
    FROM technical_revisions
    WHERE position_id = :pid AND revision <= :upto
    ORDER BY revision DESC LIMIT 32
""")


def history_pages(db, pid, revision, keys):
    for upto in range(revision, 0, -32):
        yield from db.execute(
            _HISTORY, {"pid": pid, "revision": revision, "keys": keys, "upto": upto}
        ).mappings()


def trace(scope, revision, keys, history):
    """Только непрерывные серии до перехода из другой записи в draft."""
    pending = set(keys)
    found = {}
    newer = None
    for item in history:
        if item["revision"] != revision or any(item[k] != scope[k] for k in scope):
            break
        matching = set(item["matching"])
        if newer and newer["action"] == "draft":
            for key in pending - matching:
                found[key] = newer["revision"]
        pending.intersection_update(matching)
        if not pending:
            break
        newer = item
        revision -= 1
    return found


def project(db, pid, revision, view):
    scope = {k: view.get(k) for k in ("series", "recipient", "manufacturer", "profile")}
    if not all(scope.values()):
        return view
    candidates = {}
    for r in view["rows"]:
        a = r.get("answer") or {}
        if (
            a.get("origin") != "draft"
            or a.get("upload")
            or a.get("round")
            or not tech_grid.source_group(r, legacy=True)
        ):
            continue
        parts = (a.get("file") or "").split(" · ")
        if (
            len(parts) < 3
            or not parts[1].strip()
            or not parts[0].lower().endswith((".xlsx", ".xlsm", ".xls"))
            or not re.fullmatch(
                r"[A-Z]{1,3}[1-9]\d{0,6}(?:(?: → |, )[A-Z]{1,3}[1-9]\d{0,6})*", parts[2]
            )
        ):
            continue
        candidates[r["key"]] = r
    if not candidates:
        return view
    history = history_pages(db, pid, revision, list(candidates))
    for key, version in trace(scope, revision, candidates, history).items():
        r = candidates[key]
        name, sheet = (r["answer"]["file"].split(" · "))[:2]
        r["source_group"] = tc.digest(["legacy", pid, scope, version, name, sheet])
        r["document"] = f"{name} · {sheet} · внесено в v{version}"
    return view
