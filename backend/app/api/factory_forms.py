"""Одноразовая форма конкретной редакции. Публичный ответ не меняет техкарту."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from secrets import token_urlsafe
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse
from openpyxl import load_workbook
from pydantic import BaseModel, Field
from sqlalchemy import select

from . import technical as api
from .public_quote import _throttle
from ..models import FactoryForm, Deal, Position
from ..services import technical_case as tc

router = APIRouter()
path = "/api/deals/{deal_id}/technical/{pid}/factory-form"
public = "/api/public/factory-form"


def now():
    return datetime.now(timezone.utc)


def record(form, action, author):
    form.events = [*(form.events or []), dict(action=action, author=author, at=now().isoformat())]


def status(form):
    return dict(enabled=bool(form and form.enabled), answered=bool(form and form.response),
                expires=form.expires if form and form.digest and form.expires > now() else None,
                events=form.events if form else [])


@router.get(path)
def state(deal_id: str, pid: str, revision: int, download: bool = False,
          db=Depends(api.get_db), user=Depends(api.get_current_user)):
    deal, edit = api.scope(db, deal_id, user)
    tc.check(edit, "Нет доступа", 403)
    pos = api.position(db, deal, pid)
    form = db.get(FactoryForm, (pos.id, revision))
    if download:
        tc.check(form and form.response, "Ответ не найден", 404)
        return api.excel(form.response, f"Ответ-завода-R{revision}")
    return status(form)


class Action(BaseModel):
    revision: int
    action: Literal["enable", "disable", "issue", "revoke"]
    days: int = Field(default=7, ge=1, le=14)


@router.post(path)
def change(deal_id: str, pid: str, body: Action, db=Depends(api.get_db), user=Depends(api.get_current_user)):
    deal, _ = api.scope(db, deal_id, user, True)
    pos = api.position(db, deal, pid, True)
    snap = api.current(db, pos, body.revision).snapshot
    form = db.get(FactoryForm, (pid, body.revision), with_for_update=True)
    token = ""
    if body.action in ("enable", "disable"):
        tc.check(user.has(api.Role.GD), "Только ЗГД", 403)
        if not form:
            form = FactoryForm(position_id=pid, revision=body.revision)
            db.add(form)
        form.enabled = body.action == "enable"
        if not form.enabled:
            form.digest = None
    else:
        tc.check(form and form.enabled and not form.response, "Форма закрыта", 409)
        if body.action == "issue":
            tc.check(not status(form)["expires"], "Сначала отзовите действующую ссылку", 409)
            tc.rfq(snap, pid, False)
            from ..services.machine_binding import require
            require([pos])
            token = token_urlsafe(32)
            form.digest = sha256(token.encode()).hexdigest()
            form.expires = now() + timedelta(days=body.days)
        else:
            form.digest = None
    record(form, body.action, user.display_name)
    api.audit(db, user.id, deal.id, "technical", pid, "factory_form_" + body.action, after={"revision": body.revision})
    db.commit()
    return {**status(form), "link": public + "#" + token if token else ""}


class Line(BaseModel):
    value: str = Field(default="", max_length=2000)
    basis: str = Field(min_length=1, max_length=2000)
    confirmation: Literal["Да / 是", "Нет / 否"]


class Submission(BaseModel):
    code: str = Field(min_length=40, max_length=60)
    rows: dict[str, Line] | None = Field(default=None, min_length=1, max_length=1000)


@router.get(public + ".js")
def script():
    return Response(Path(__file__).with_name("factory_form.js").read_bytes(), media_type="application/javascript")


@router.get(public)
def page():
    return HTMLResponse(Path(__file__).with_name("factory_form.html").read_text(encoding="utf-8"),
                        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                 "X-Frame-Options": "DENY"})


@router.post(public)
def respond(body: Submission, request: Request, response: Response, db=Depends(api.get_db)):
    _throttle(request)
    response.headers["Cache-Control"] = "no-store"
    digest = sha256(body.code.encode()).hexdigest()
    pid = db.scalar(select(FactoryForm.position_id).where(FactoryForm.digest == digest))
    tc.check(pid, "Форма закрыта / 表单已关闭", 410)
    deal = db.scalar(select(Deal).join(Position, Position.deal_id == Deal.id).where(Position.id == pid).with_for_update(of=Deal))
    tc.check(deal and not deal.deleted_at and deal.status in api.OPEN, "Форма закрыта / 表单已关闭", 410)
    pos = api.position(db, deal, pid, True)
    form = db.scalar(select(FactoryForm).where(FactoryForm.digest == digest).with_for_update())
    tc.check(form and form.enabled and form.expires > now() and not form.response, "Форма закрыта / 表单已关闭", 410)
    s = api.current(db, pos, form.revision).snapshot
    fields = tc.questionnaire(s, False)["fields"]
    if body.rows is None:
        return dict(model=s["model"], fields=[{k: f.get(k) for k in (
            "key", "name", "zh", "unit", "requirement", "requirement_zh", "hint", "confirm_hint", "question")} for f in fields])
    tc.check(set(body.rows) <= {f["key"] for f in fields}, "Неизвестная строка / 未知参数")
    book = load_workbook(BytesIO(tc.rfq(s, pid, False)))
    for n, f in enumerate(fields, 3):
        line = body.rows.get(f["key"])
        if not line:
            continue
        tc.check(line.basis.strip() and (line.value.strip() or (f.get("confirm_hint") and line.confirmation == "Да / 是")),
                 "Укажите значение и основание / 请填写实际值和依据")
        for col, value in zip("HIJ", (line.value, line.basis, line.confirmation)):
            tc.put(book.active[f"{col}{n}"], value.strip())
    content = tc.save(book)
    tc.check(len(content) <= 2_000_000, "Ответ слишком большой / 文件过大", 413)
    tc.inspect(s, pid, False, content)
    form.response, form.digest, form.enabled = content, None, False
    record(form, "received", "Ответ по ссылке")
    api.audit(db, None, deal.id, "technical", pid, "factory_form_received", after={"revision": form.revision, "count": len(body.rows)})
    db.commit()
    return {"received": True}
