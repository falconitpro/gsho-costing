"""Inline table changes. A proposal draft is neither a factory answer nor a release."""

from datetime import datetime, timezone
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal

from . import technical_case as tc
from .tech_matching import preview


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=128)
    factory: str | None = Field(None, max_length=4000)
    proposal: str | None = Field(None, max_length=1000)
    confirm: Literal["phone", "message", "document", "meeting"] | None = None
    defer: bool = False


class Group(BaseModel):
    source_id: str = Field("", max_length=64)
    pid: str
    revision: int = Field(ge=1)
    edits: list[Edit] = Field(min_length=1, max_length=1000)
    bulk: bool = False
    reviewed: bool = False
    document: str = Field("", max_length=550)
    call: str = Field("", max_length=64)
    contact: str = Field("", max_length=120)


CHANNELS = {
    "phone": "Телефон",
    "message": "Переписка",
    "document": "Документ",
    "meeting": "Встреча",
}


def valid(value):
    return (
        not tc.office_only(value)
        and not tc.profiles.supplier_only(value)
        and not any(ord(c) < 32 and c not in "\n\r\t" for c in value)
    )


def apply(s, edits, by, director, group=None):
    from .tech_composite import usable

    tc.check(len({e.key for e in edits}) == len(edits), "Повтор строки")
    at = datetime.now(timezone.utc).isoformat()
    for e in edits:
        r = s["rows"].get(e.key)
        tc.check(
            r and not r.get("internal") and not r.get("blocked"), "Строка недоступна"
        )
        d = r.get("decision") or {}
        tc.check(
            not d
            or (d["kind"] == "alternative" and e.factory is not None)
            or (
                director
                and d["kind"] == "director"
                and e.confirm
                and e.factory is None
                and e.proposal is None
            ),
            "Сначала пересмотрите принятое решение",
            409,
        )
        a = r.get("answer") or {}
        if e.defer:
            tc.check(
                group
                and group.call
                and not d
                and not a.get("confirmed")
                and not e.confirm
                and e.factory is None
                and e.proposal is None,
                "Отложить можно только открытый вопрос разговора",
            )
            r["follow_call"] = dict(
                by=by, at=at, contact=group.contact, call=group.call
            )
            continue
        tc.check(
            e.confirm or e.factory is not None or e.proposal is not None, "Нет правок"
        )
        if e.factory is not None:
            v = e.factory.strip()
            tc.check(
                v and valid(v) and v != a.get("value"), "Введите новое значение завода"
            )
            if a:
                r["previous"] = {
                    k: a.get(k) for k in ("value", "confirmed", "file", "round")
                }
            a = r["answer"] = dict(
                value=v,
                confirmed=False,
                by=by,
                origin="grid",
                file="",
                evidence="",
                at=at,
                round=s.get("round", 0),
            )
            r.pop("decision", None)
        if e.confirm:
            value = a.get("value", "")
            tc.check(
                value
                and not a.get("confirmed")
                and a.get("confirmation") != "Нет / 否"
                and (
                    usable(value)
                    or tc.norm(value) in {"да", "нет", "есть", "отсутствует"}
                )
                and (preview(r) or {}).get("result") != "variants",
                "Укажите одно конкретное значение для подтверждения",
            )
            a.update(
                confirmed=True,
                checked_by=by,
                checked_at=at,
                channel=e.confirm,
                checked_via=CHANNELS[e.confirm],
            )
            r.pop("decision", None)
            r.pop("follow_call", None)
        if group and group.call and (e.confirm or e.factory is not None):
            a.update(call=group.call, contact=group.contact)
        if e.proposal is not None:
            v = e.proposal.strip()
            tc.check(
                not r.get("derived") and (not v or valid(v)),
                "Проверьте значение для КП",
            )
            if v and v != a.get("value"):
                r["proposal_draft"] = dict(value=v, by=by, at=at)
            else:
                r.pop("proposal_draft", None)


def source_group(row, *, legacy=False):
    """Одна загрузка, одна редакция ответа. Не присваивает допуск."""
    from .tech_interpret import source
    a = row.get("answer") or {}
    if (row.get("bulk_reason") != "" or not row.get("document")
            or a.get("origin") not in ("draft","xlsx")
            or not (legacy or a.get("upload") or a.get("round"))
            or (row.get("preliminary") or preview(row) or {}).get("result") in ("mismatch","variants","unknown")
            or row.get("previous") or row.get("insight")
            or not a.get("value") or a.get("confirmed")
            or row.get("dependency_review") or row.get("translation")
            or row.get("key","").startswith("id.") or row.get("key")=="common.model"):
        return ""
    name, rnd, origin, _ = source(row)
    return tc.digest([name,rnd,origin]) if name else ""


def fact(row):
    """Подтверждённый заводом параметр без предела клиента, не совпадение с ТЗ."""
    from .tech_bounds import region, BOUND
    from .tech_evidence import issue
    a = row.get("answer") or {}
    unit = row.get("unit") or ""
    value = (a.get("value") or "").strip()
    if (not unit or not a.get("confirmed") or not a.get("file")
            or a.get("origin") not in ("draft","xlsx","manual_check")
            or a.get("confirmation")=="Нет / 否" or len(value)>64 or issue(row)
            or row.get("requirement") or tc.status(row)!="fact"
            or row["key"].startswith(("id.","site.")) or row["key"]=="common.model"
            or any(row.get(k) for k in ("critical","decision","derived","follow_call",
                "proposal_draft","dependency_review","translation","missingParts","insight",
                "cross","warning","clientCheck","previous"))
            or any(i["field"]!="hint" for i in row.get("quality",[]))):
        return False
    match = BOUND.fullmatch(value)
    if not match or match[1] or len(match[2])>18 or (not match[3] and a.get("origin")!="xlsx"):
        return False
    span, target = region(value,unit), region("1",unit)
    return bool(span and target and span[0]==target[0] and span[1]==span[2] and span[1]>0)


def eligible(row):
    from .tech_evidence import issue
    a = row.get("answer") or {}
    return (
        not issue(row)
        and not row.get("decision")
        and not row.get("follow_call")
        and not row.get("proposal_draft")
        and not row.get("critical")
        and a.get("confirmation") != "Нет / 否"
        and tc.status(row) == "match"
        and (
            not row.get("requirement") or (preview(row) or {}).get("result") == "match"
        )
    )
