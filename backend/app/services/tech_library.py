"""Versioned, internal additions to machine profiles. No mutation of existing cards."""
import re
from datetime import datetime, timezone
from uuid import uuid4
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select, text

from ..models import RateSetting
from . import technical_case as tc, settings_service

KEY = "technical.profile_fields"


class Change(BaseModel):
    version: str
    action: Literal["add", "archive", "restore"]
    code: str = ""
    profiles: list[str] = Field(default_factory=list, max_length=50)
    name: str = Field("", max_length=200)
    zh: str = Field("", max_length=200)
    en: str = Field("", max_length=200)
    unit: str = Field("", max_length=24)
    section: str = Field("", max_length=80)
    critical: bool = False
    token: str = ""


def current(db):
    row = db.scalar(select(RateSetting).where(RateSetting.key == KEY, RateSetting.valid_to.is_(None))
                    .order_by(RateSetting.valid_from.desc()))
    return dict(version=row.id, fields=row.value) if row else dict(version="0", fields=[])


def prepare(db, cmd, user):
    from .tech_engineering import handbook
    if cmd.token:
        db.execute(text("select pg_advisory_xact_lock(81523310)"))
    state = current(db)
    tc.check(cmd.version == state["version"], "Настройки изменились. Обновите список.", 409)
    rows = list(state["fields"])
    if cmd.action == "add":
        tc.check(cmd.profiles and set(cmd.profiles) <= set(tc.profiles.PROFILES), "Выберите исполнения")
        item = {k: getattr(cmd,k).strip() for k in ("name","zh","en","section","unit")}
        tc.check(re.search("[А-Яа-яЁё]",item["name"]) and re.search("[一-鿿]",item["zh"])
                 and re.search("[a-zA-Z]",item["en"]) and item["section"], "Укажите раздел, названия RU, 中文 и EN")
        for v in item.values():
            tc.check(not re.search(r"[\x00-\x1f]|^[=+@]|маржинальн|маржа|себестоимост|закупочная цена|margin|成本价|利润",v,re.I) and not tc.office_only(v)
                     and not tc.profiles.supplier_only(v), "Только внешние технические поля")
        existing = [*handbook(), *rows]
        tc.check(not any(tc.norm(item["name"]) in [tc.norm(r["name"]), *map(tc.norm,r.get("aliases",[]))]
                         or tc.norm(item["zh"]) == tc.norm(r["zh"]) or tc.norm(item["en"]) == tc.norm(r["en"])
                         for r in existing), "Параметр уже есть в справочнике или архиве")
        item.update(profiles=sorted(set(cmd.profiles)), critical=cmd.critical, archived=False)
        before = None
    else:
        before = next((r for r in rows if r["code"] == cmd.code), None)
        tc.check(before and before["archived"] == (cmd.action == "restore"), "Проверьте выбранное поле", 409)
        item = dict(before, archived=not before["archived"])
    token = tc.digest([user.id, state["version"], cmd.action, item])
    if not cmd.token:
        return dict(before=before, after=item, token=token)
    tc.check(token == cmd.token, "Повторите предпросмотр", 409)
    if before:
        rows.remove(before)
    else:
        item["code"] = "extra." + uuid4().hex
    item.update(author=user.display_name, at=datetime.now(timezone.utc).isoformat())
    settings_service.set_value(db, KEY, [*rows,item], user.id, cmd.action+" "+item["code"])
    return item


def additions(db, profile, inputs):
    for item in current(db)["fields"]:
        if item["archived"] or profile not in item["profiles"]:
            continue
        if any(tc.norm(r.get("name_ru","")) == tc.norm(item["name"]) and
               (r.get("required") or r.get("customer_requirement_ru")) for r in inputs):
            continue
        yield dict(key=item["code"], section=item["section"], name=item["name"], zh=item["zh"],
                   unit=item["unit"], requirement="", required=True, critical=item["critical"])
