"""Оперативное распределение количества по строкам принятого КП."""
from collections import Counter
from datetime import date
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from ..core.roles import Role
from ..core.workflow import DealStatus
from .accepted_kp import active
from .execution_service import client_signed


class Group(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    line: int = Field(strict=True, gt=0)
    qty: int = Field(strict=True, gt=0)
    label: str = Field(min_length=1, max_length=100)
    planned_delivery: date | None = None
    service_hours: int | None = Field(default=None, strict=True, ge=0, le=100000)


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    snapshot: str = Field(min_length=1, max_length=180)
    revision: int = Field(strict=True, ge=0)
    reason: str = Field(min_length=3, max_length=500)
    groups: list[Group] = Field(min_length=1, max_length=500)


def editor(user, deal):
    return user.has(Role.CD, Role.GD) or (user.has(Role.MANAGER) and user.is_manager_of(deal.manager_id))


def snapshot_key(a):
    return ":".join([a["source_id"], a["variant_id"], a["sha256"]])


def writable(deal):
    return deal.status == DealStatus.CONTRACT and not client_signed(deal) and not deal.execution_started


def view(deal, user):
    a = active(deal)
    if not a:
        return None
    key = snapshot_key(a)
    plan = deal.machine_group_plan or {}
    if plan and plan["snapshot"] != key:
        return None
    lines = [{k: row[k] for k in ("n", "designation", "qty")} for row in a["offer"]["items"]]
    return {"snapshot": key, "revision": plan.get("revision", 0), "lines": lines,
            "editable": writable(deal) and editor(user, deal), "groups": plan.get("groups", [])}


def update(deal, body):
    a = active(deal)
    if not a or not writable(deal):
        raise HTTPException(409, "Группы меняются только по принятому КП до подписания клиентом")
    key = snapshot_key(a)
    plan = deal.machine_group_plan or {}
    if body.snapshot != key or body.revision != plan.get("revision", 0) or plan.get("snapshot", key) != key:
        raise HTTPException(409, "Основание или версия плана изменились. Обновите карточку")
    expected = {r["n"]: r["qty"] for r in a["offer"]["items"]}
    counts = Counter()
    labels = set()
    for row in body.groups:
        label = (row.line, row.label.casefold())
        if label in labels:
            raise HTTPException(422, "Названия групп одной позиции должны различаться")
        labels.add(label)
        counts[row.line] += row.qty
    if dict(counts) != expected:
        raise HTTPException(422, "По каждой строке КП нужно распределить ровно принятое количество машин")
    return {**body.model_dump(mode="json"), "revision": body.revision + 1}
