"""Входящие запросы: отбор и конвертация в рамках одной транзакции."""
import os
import shutil
import tempfile
import uuid
from collections import Counter, defaultdict
from datetime import date
from datetime import datetime
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select, or_
from starlette.background import BackgroundTask

from .. import adapters
from ..core import clock
from ..core.auth import require_roles
from ..core.files import file_response, safe_filename, check_size
from ..core.roles import Role
from ..db import get_db
from ..models import (Inquiry, InquirySource, Deal, PartRequest, FeedEntry, User, Client,
                      InquiryTarget, Competitor, CompetitorOffer, ClientMachine, DealLostLine)
from ..services import tender_channels as channels, tender_winner
from ..services import tender_inbox as box, tender_source as source
from ..services.contract_recognize import file_text
from ..services.deal_service import audit
from . import deals, parts_requests as parts, documents
from .common import can_see_deal

router = APIRouter(prefix="/api/inquiries", tags=["inquiries"])
sales = Depends(require_roles(Role.MANAGER, Role.CD, Role.GD))
boss = Depends(require_roles(Role.CD, Role.GD))
REASONS = ["Нет подходящего оборудования", "Не соответствует ТЗ", "Цена или рентабельность", "Условия оплаты",
           "Срок поставки", "Юридические риски", "Квалификация", "Нет времени на подготовку", "Непрофильная закупка",
           "Дубль", "Отмена заказчиком", "Другое"]


def load(db, uid, user, revision=None):
    row = db.get(Inquiry, uid, with_for_update=revision is not None)
    if not row or (row.owner and row.owner != user.id and not user.has(Role.CD, Role.GD)):
        raise HTTPException(404, "Лид недоступен")
    if revision is not None and row.revision != revision:
        raise HTTPException(409, "Лид изменён. Обновите карточку")
    return row


def summary(row):
    weights = row.analysis.get("factors", {}).values()
    return {"id": row.id, "revision": row.revision, "owner": row.owner, "state": row.state,
            "source": row.source, "channel": row.notice.get("channel", row.source),
            "points": sum(x[0] for x in weights), "weight": sum(x[1] for x in weights),
            "kind": row.analysis["kind"], "ai": row.analysis["ai"], "at": row.created_at,
            **{k: row.notice[k] for k in ("number", "title", "buyer", "due", "cancelled")}}


def visible(user):
    q = select(Inquiry).where(Inquiry.source.in_([box.SOURCE, "Металл-ИТ", "Bidzaar"]))
    if not user.has(Role.CD, Role.GD):
        q = q.where(or_(Inquiry.owner == user.id, Inquiry.owner.is_(None)))
    return q


@router.get("")
def inbox(db=Depends(get_db), user=sales):
    q = visible(user)
    s = db.get(InquirySource, box.SOURCE)
    r = s.report if s else {}
    return {"rows": [summary(x) for x in db.scalars(q.order_by(Inquiry.updated_at.desc()))],
            "enabled": bool(s and s.enabled), "last_ok": s.last_ok if s else None,
            "terms": s.terms if s else source.TERMS, "reasons": REASONS,
            "report": {**{k: v for k, v in r.items() if k not in ("terms", "queue")},
                       "pending": len(r.get("terms", [])) + len(r.get("queue", {}))}}


class Settings(BaseModel):
    channel: str = box.SOURCE
    enabled: bool
    terms: list[str] = Field(min_length=1, max_length=30)
    run: bool = False


@router.post("/source")
def settings(body: Settings, db=Depends(get_db), user=boss):
    if body.channel not in [box.SOURCE, *channels.FEEDS]:
        raise HTTPException(422, "Нет такого канала")
    s = box.configure(db, body.channel)
    terms = list(dict.fromkeys(x.strip() for x in body.terms))
    if any(not 2 <= len(x) <= 80 for x in terms):
        raise HTTPException(422, "Поисковый запрос: от 2 до 80 символов")
    if s.report.get("running") and (body.enabled or body.run):
        raise HTTPException(409, "Идёт сбор. Дождитесь завершения или отключите мониторинг")
    s.enabled, s.terms = body.enabled, terms
    if body.run:
        s.report = box.start(s)
    elif not body.enabled:
        s.report = {**s.report, "running": False, "queue": {}, "terms": []}
    audit(db, user.id, None, "inquiry_source", s.id, "configure", after=body.model_dump())
    db.commit()
    return {"ok": True}


class Import(BaseModel):
    url: str = Field(max_length=1200)


@router.post("/import")
def by_url(body: Import, db=Depends(get_db), user=sales):
    try:
        notice = source.read(body.url)
        row, status = box.ingest(db, notice, user)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except httpx.HTTPError as e:
        raise HTTPException(502, "Извещение недоступно на B2B-Center. Повторите позже") from e
    load(db, row.id, user)
    db.commit()
    return {"id": row.id, "result": status}


class Target(BaseModel):
    id: str = ""
    revision: int = 0
    group: str = Field(default="", max_length=150)
    buyer: str = Field(max_length=255)
    inn: str = Field(default="", pattern=r"^(\d{10}|\d{12})?$")
    site: str = Field(default="", max_length=255)
    channel: str = Field(max_length=80)
    url: str = Field(pattern=r"^https://[a-zA-Z0-9.-]+(/[^ \n]*)?$", max_length=900)
    active: bool = True


@router.post("/targets")
def target(body: Target, db=Depends(get_db), user=boss):
    if not body.buyer.strip() or not body.channel.strip():
        raise HTTPException(422, "Укажите организатора и площадку")
    item = db.get(InquiryTarget, body.id, with_for_update=True) if body.id else InquiryTarget(revision=0)
    if not item or body.revision != item.revision:
        raise HTTPException(409, "Обновите реестр")
    item.data = body.model_dump(exclude={"revision", "id"})
    item.revision += 1
    db.add(item)
    db.flush()
    audit(db, user.id, None, "inquiry_target", item.id, "configure", after=item.data)
    db.commit()
    return {"ok": True}


class Metal(Import):
    text: str = Field(min_length=10, max_length=300000)


@router.post("/metal")
def metal(body: Metal, db=Depends(get_db), user=sales):
    try:
        n = channels.metal(body.url.strip(), body.text)
        old = db.scalar(select(Inquiry).where(Inquiry.source == "Металл-ИТ",
                                              Inquiry.external_id == n["number"]).with_for_update())
        if old:
            load(db, old.id, user)
            if old.notice != n and old.notice.get("original") != n:
                raise HTTPException(409, "Номер уже зарегистрирован. Сверьте срок в существующей карточке")
            return {"id": old.id, "result": "duplicate"}
        row, status = box.ingest(db, n, user, "Металл-ИТ")
        load(db, row.id, user)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    db.commit()
    return {"id": row.id, "result": status}


@router.get("/monitor")
def monitor(db=Depends(get_db), user=sales):
    feeds = []
    for channel, (buyer, url) in channels.FEEDS.items():
        item = db.get(InquirySource, channel)
        r = item.report if item else {}
        feeds.append(dict(channel=channel, buyer=buyer, url=url, enabled=bool(item and item.enabled),
                          terms=item.terms if item else source.TERMS, last=item.last_ok if item else None,
                          running=r.get("running", False), errors=r.get("errors", []), at=r.get("at"),
                          new=r.get("new", 0), duplicate=r.get("duplicate", 0), updated=r.get("updated", 0)))
    targets = [{"id": x.id, "revision": x.revision, **x.data} for x in db.scalars(
        select(InquiryTarget).order_by(InquiryTarget.updated_at.desc()))]
    return {"feeds": feeds, "targets": targets}


def observation(x):
    return next((h["record"] for h in reversed(x.history) if "record" in h), {})


@router.get("/insights")
def insights(db=Depends(get_db), user=sales):
    rows = db.scalars(visible(user).order_by(Inquiry.created_at.desc())).all()
    groups, reasons, fleet, outcomes = defaultdict(Counter), Counter(), [], []
    ids = {l["id"] for x in rows for l in x.links if not l["parts"]}
    staff = user.has(Role.CD, Role.GD)
    deals_seen = set()
    for d in db.scalars(select(Deal).where(Deal.id.in_(ids), Deal.deleted_at.is_(None))):
        if not can_see_deal(user, d):
            continue
        deals_seen.add(d.id)
        who, price, cur = tender_winner.legacy(d.winner)
        outcomes.append(dict(number=d.number, result="Частично" if d.outcome_partial else
                             {"won":"Победа","lost":"Проигрыш"}.get(d.outcome,"В работе"),
                             winner=who or d.competitor, reason=d.outcome_reason,
                             price=(price or d.competitor_price) if staff else None,
                             currency=(cur or d.competitor_currency) if staff else "",
                             vat=d.winner.get("vat_included") if staff and price else None))
    offers = []
    if staff:
        for o, number, name in db.execute(select(CompetitorOffer, Deal.number, Competitor.name)
                .join(Deal, Deal.id == CompetitorOffer.deal_id)
                .outerjoin(Competitor, Competitor.id == CompetitorOffer.competitor_id)
                .where(Deal.id.in_(deals_seen), CompetitorOffer.deleted_at.is_(None))):
            offers.append(dict(number=number, name=name, equipment=o.equipment or o.model,
                               amount=o.amount, currency=o.currency, vat=o.vat_included, on=o.on))
    for num, pos in db.execute(select(Deal.number, DealLostLine).join(Deal, Deal.id == DealLostLine.deal_id)
                               .where(Deal.id.in_(deals_seen))):
        if pos.winner:
            who, price, cur = tender_winner.legacy(pos.winner)
            outcomes.append(dict(number=num, result="Позиция", reason=pos.name + ": " + pos.reason, winner=who,
                                 price=price if staff else None, currency=cur if staff else "",
                                 vat=pos.winner.get("vat_included") if staff else None))
    repeats = defaultdict(list)
    for x in rows:
        g = groups[x.notice.get("channel", x.source)]
        g["total"] += 1
        g["linked"] += bool(x.links)
        g["rejected"] += x.state == "rejected"
        if x.state == "rejected":
            reasons[next((h["reason"] for h in reversed(x.history) if h["action"] == "Не участвуем"), "Не указано")] += 1
        rec = observation(x)
        if rec:
            fleet.append({**rec, "id": x.id, "number": x.external_id, "buyer": x.notice["buyer"],
                          "matches": None})
        tokens = {box.norm(t["value"]) for t in x.analysis.get("traces", [])}
        if rec.get("model"):
            tokens.add(box.norm(rec["model"]))
        for key in tokens:
            if key:
                repeats[(box.norm(x.notice["buyer"]), key)].append(x)
    recurring = []
    for (_, key), hits in repeats.items():
        if len(hits) > 1:
            recurring.append(dict(buyer=hits[0].notice["buyer"], model=key.upper(),
                                  leads=[{"id": x.id, "number": x.external_id} for x in hits]))
    if staff and fleet:
        keys = {x["client"] for x in fleet if x["confirmed"]}
        stock = Counter((client, box.norm(site), box.norm(model)) for client, site, model in db.execute(
            select(ClientMachine.client_id, ClientMachine.site, ClientMachine.model)
            .where(ClientMachine.client_id.in_(keys), ClientMachine.active.is_(True))))
        for rec in fleet:
            if rec["confirmed"]:
                rec["matches"] = stock[(rec["client"], box.norm(rec["site"]), box.norm(rec["model"]))]
    return dict(groups=groups, reasons=reasons, fleet=fleet, recurring=recurring, offers=offers,
                outcomes=outcomes, today=clock.today())


@router.get("/{uid}")
def detail(uid: str, db=Depends(get_db), user=sales):
    row = load(db, uid, user)
    candidates = []
    ids = row.analysis["clients"]
    for d in db.scalars(select(Deal).where(Deal.deleted_at.is_(None), Deal.archived_at.is_(None),
                                           or_(Deal.client_id.in_(ids), Deal.tender_number == row.external_id))):
        if can_see_deal(user, d):
            candidates.append({"number": d.number, "label": d.site, "client": d.client_id,
                               "exact": d.tender_number == row.external_id})
    for p in db.scalars(select(PartRequest).where(PartRequest.client_id.in_(ids), PartRequest.closed == "")):
        if parts._can_see(user, p):
            candidates.append({"number": p.number, "label": p.machine, "client": p.client_id, "exact": False})
    similar = []
    for x in db.scalars(visible(user).where(Inquiry.id != uid, Inquiry.source != row.source)):
        if (box.norm(x.notice["title"]) == box.norm(row.notice["title"]) or
                (box.norm(x.notice["buyer"]) == box.norm(row.notice["buyer"]) and x.external_id == row.external_id)):
            similar.append({"id": x.id, "label": x.source + " № " + x.external_id})
    targets = [t.data for t in db.scalars(select(InquiryTarget)) if t.data["active"] and
               (box.norm(t.data["buyer"]) == box.norm(row.notice["buyer"]) or
                (len(t.data["site"]) >= 4 and t.data["site"].casefold() in row.notice["title"].casefold()))]
    return {**summary(row), "notice": row.notice, "analysis": row.analysis, "links": row.links,
            "similar": similar, "targets": targets, "observation": observation(row),
            "history": row.history, "candidates": candidates,
            "documents": [{k: d[k] for k in ("name", "category", "id", "status")} for d in row.documents]}


class Observation(BaseModel):
    revision: int
    model: str = Field(min_length=2, max_length=100)
    site: str = Field(min_length=2, max_length=255)
    proof: str = Field(min_length=5, max_length=500)
    follow: date | None = None
    client: str = ""
    confirmed: bool = False


@router.post("/{uid}/observe")
def observe(uid: str, body: Observation, db=Depends(get_db), user=sales):
    row = load(db, uid, user, body.revision)
    if len(body.proof.strip()) < 5 or not body.model.strip() or not body.site.strip():
        raise HTTPException(422, "Укажите объект, модель и основание")
    if body.confirmed:
        if not user.has(Role.CD, Role.GD):
            raise HTTPException(403, "Подтверждает КД или ЗГД")
        if not db.get(Client, body.client):
            raise HTTPException(422, "Подтвердите конечного клиента")
    elif observation(row).get("confirmed") and not user.has(Role.CD, Role.GD):
        raise HTTPException(403, "Изменение подтверждённой записи доступно руководителю")
    row.owner = row.owner or user.id
    box.event(row, user, "Парк подтверждён" if body.confirmed else "Наблюдение по парку",
              record=body.model_dump(mode="json", exclude={"revision"}), comment=body.proof)
    db.commit()
    return {"ok": True}


class Deadline(BaseModel):
    revision: int
    due: datetime
    proof: str = Field(min_length=5, max_length=500)
    cancelled: bool = False


@router.post("/{uid}/deadline")
def deadline(uid: str, body: Deadline, db=Depends(get_db), user=sales):
    row = load(db, uid, user, body.revision)
    if (not row.notice.get("preview") and row.source != "Металл-ИТ") or row.links or row.state == "rejected":
        raise HTTPException(409, "Недоступно для этой закупки")
    if not body.due.tzinfo or len(body.proof.strip()) < 5:
        raise HTTPException(422, "Нужны часовой пояс и основание")
    due = body.due.astimezone(clock.MSK).isoformat()
    box.event(row, user, "Срок сверен на ЭТП", before={"due":row.notice["due"]}, comment=body.proof)
    row.notice = {**row.notice, "due":due, "cancelled":body.cancelled, "verified_by": user.id}
    row.owner = row.owner or user.id
    row.analysis = box.analyze(db, row.notice, row.documents, user.id)
    db.commit()
    return {"ok": True}


@router.post("/{uid}/files")
def attach(uid: str, revision: int = Form(...), category: Literal["client_spec", "contract_form", "tender"] = Form(...),
           file: UploadFile = File(...), db=Depends(get_db), user=sales):
    row = load(db, uid, user, revision)
    if row.state in ("converted", "rejected") or not user.can("legal_docs"):
        raise HTTPException(403, "Загрузка недоступна")
    check_size(file, 15 * 1024 * 1024)
    name = safe_filename(file.filename)
    if not name.lower().endswith((".docx", ".pdf", ".txt", ".xlsx")) or len(row.documents) >= 6:
        raise HTTPException(422, "До шести файлов PDF, DOCX, XLSX или TXT на лид")
    key = uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, name)
        with open(path, "wb") as f:
            shutil.copyfileobj(file.file, f)
        if name.lower().endswith(".xlsx"):
            from openpyxl import load_workbook
            try:
                book = load_workbook(path, read_only=True, data_only=True)
                text = "\n".join(sheet.title + "!" + str(i) + ": " + " | ".join(str(x)[:300] for x in line if x is not None)
                                 for sheet in book.worksheets[:6] for i, line in enumerate(sheet.iter_rows(max_row=200, max_col=20, values_only=True), 1)
                                 if any(line))
                book.close()
            except Exception:
                text = ""
        else:
            text = file_text(path)
        stored = adapters.storage().upload(path, "inquiries/" + uid, "08_legal", key + os.path.splitext(name)[1])
    status = "Не прочитан" if not text.strip() else "Фрагмент" if len(text) > 10000 or name.lower().endswith(".xlsx") else "Прочитан"
    row.documents = [*row.documents, {"id": key, "name": name, "path": stored.path, "text": text[:10000].replace("\x00", ""),
                                     "status": status, "category": category}]
    row.owner = row.owner or user.id
    box.event(row, user, "Добавлен файл: " + name)
    row.analysis = box.analyze(db, row.notice, row.documents, user.id)
    db.commit()
    return {"ok": True}


@router.get("/{uid}/files/{key}")
def download(uid: str, key: str, db=Depends(get_db), user=sales):
    row = load(db, uid, user)
    doc = next((x for x in row.documents if x["id"] == key), None)
    if not doc or not user.can("legal_docs"):
        raise HTTPException(404, "Документ недоступен")
    tmp = tempfile.mkdtemp()
    try:
        path = adapters.storage().download(doc["path"], os.path.join(tmp, doc["name"]))
        return file_response(path, doc["name"], False, BackgroundTask(shutil.rmtree, tmp))
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


class Decision(BaseModel):
    revision: int
    action: Literal["take", "watch", "reject", "assign", "reopen", "analyze"]
    manager: str = ""
    reason: str = ""
    comment: str = Field(default="", max_length=1000)


@router.post("/{uid}/decision")
def decide(uid: str, body: Decision, db=Depends(get_db), user=sales):
    row = load(db, uid, user, body.revision)
    a = body.action
    if row.state == "converted" or (row.state == "rejected") != (a == "reopen"):
        raise HTTPException(409, "Решение недоступно в этом статусе")
    if a == "assign":
        if not user.has(Role.CD, Role.GD):
            raise HTTPException(403, "Назначает КД или ЗГД")
        m = db.get(User, body.manager)
        if not m or not m.is_active or "manager" not in m.roles:
            raise HTTPException(422, "Выберите действующего менеджера")
        row.owner = m.id
    elif a == "reject":
        if body.reason not in REASONS or (body.reason == "Другое" and not body.comment.strip()):
            raise HTTPException(422, "Укажите причину отказа")
    elif a == "analyze":
        row.analysis = box.analyze(db, row.notice, row.documents, user.id)
    if a != "analyze":
        if not row.owner or a == "take":
            row.owner = user.id
        row.state = {"watch": "watch", "reject": "rejected"}.get(a, "review")
    title = {"watch": "Наблюдать", "take": "Взято в работу", "assign": "Назначен менеджер",
             "reject": "Не участвуем", "reopen": "Возвращено в работу", "analyze": "Повторный анализ"}[a]
    box.event(row, user, title + (": " + m.display_name if a == "assign" else ""),
              owner=row.owner, reason=body.reason, comment=body.comment)
    db.commit()
    return {"ok": True}


class VerifiedRow(BaseModel):
    name: str = Field(min_length=1, max_length=512)
    qty: float = Field(gt=0, le=100000000, allow_inf_nan=False)
    unit: str = Field(min_length=1, max_length=16)


class VerifiedList(BaseModel):
    revision: int
    rows: list[VerifiedRow] = Field(min_length=1, max_length=500)
    reference: str = Field(min_length=3, max_length=300)


@router.post("/{uid}/verify")
def verify(uid: str, body: VerifiedList, db=Depends(get_db), user=sales):
    row = load(db, uid, user, body.revision)
    n = row.notice
    if row.links or row.state == "rejected" or (n["complete"] and not n.get("manual")):
        raise HTTPException(409, "Ручная сверка доступна для неполной закупки до распределения позиций")
    if n["total"] and len(body.rows) != n["total"]:
        raise HTTPException(422, "Число строк должно совпадать с извещением")
    if any(not x.name.strip() or not x.unit.strip() for x in body.rows) or len(body.reference.strip()) < 3:
        raise HTTPException(422, "Укажите источник, наименование и единицы измерения")
    items = [{**x.model_dump(), "no": str(i)} for i, x in enumerate(body.rows, 1)]
    # Ручной ввод не даёт права на частичную подачу.
    row.notice = {**n, "original": n.get("original", n), "manual": body.reference.strip(), "complete": True,
                  "total": len(items), "rows": items, "selective": False}
    row.owner = row.owner or user.id
    row.state = "review"
    box.event(row, user, "Перечень сверен вручную", comment=body.reference, before={"rows": n["rows"]})
    row.analysis = box.analyze(db, row.notice, row.documents, user.id)
    db.commit()
    return {"ok": True}


class Choice(BaseModel):
    no: str
    machine: str = ""
    qty: float = Field(gt=0, le=100000000, allow_inf_nan=False)


class Conversion(BaseModel):
    revision: int
    kind: Literal["gsho", "parts", "link"]
    client: str
    contact: str = Field(default="", max_length=255)
    site: str = Field(default="", max_length=255)
    number: str = ""
    items: list[Choice] = Field(min_length=1)
    separate: bool = False


@router.post("/{uid}/convert")
def convert(uid: str, body: Conversion, db=Depends(get_db), user=sales):
    row = load(db, uid, user, body.revision)
    n = row.notice
    if row.state in ("converted", "rejected") or not n["complete"]:
        raise HTTPException(409, "Лид закрыт или состав позиций не подтверждён")
    due = datetime.fromisoformat(n["due"]) if n["due"] else None
    if body.kind != "link" and (n["cancelled"] or not due or due <= clock.now()):
        raise HTTPException(409, "Проверьте срок и статус на площадке, обновите извещение")
    if not db.get(Client, body.client):
        raise HTTPException(422, "Подтвердите клиента")
    rows = {x["no"]: x for x in n["rows"]}
    used = {no for link in row.links for no in link["items"]}
    selected = {x.no for x in body.items}
    if len(selected) != len(body.items) or not selected <= rows.keys() - used:
        raise HTTPException(409, "Позиции уже обработаны или изменились")
    if selected != rows.keys() and not n["selective"]:
        raise HTTPException(422, "Выборочная подача не подтверждена")
    note = f'{row.source} № {row.external_id} · {n["title"]}\n{n["url"]}\nСрок: {n["due"]}\n'
    if n.get("manual"):
        note += "Перечень сверен вручную: " + n["manual"] + "\n"
    note += "\n".join(f'{x.no}. {rows[x.no]["name"]} · {x.qty:g} {rows[x.no]["unit"]}' for x in body.items)
    note += "\n" + "\n".join(f'{x["note"]} ({x["source"]}: {x["quote"]})' for x in row.analysis["findings"])
    warning = None
    if body.kind == "link":
        target = db.scalar(select(Deal).where(Deal.number == body.number, Deal.deleted_at.is_(None),
                                             Deal.archived_at.is_(None)).with_for_update())
        if target is None:
            target = db.scalar(select(PartRequest).where(PartRequest.number == body.number).with_for_update())
            if target:
                parts._editable(user, target)
        if not target or target.client_id != body.client or not (user.manages(target) or user.has(Role.CD, Role.GD)):
            raise HTTPException(403, "Не найдена доступная сделка данного клиента")
    elif body.kind == "parts":
        target = parts.prepare_request(parts.RequestIn(client_id=body.client, channel="tender", contact=body.contact,
            comment=note, machine=n["title"][:255], lines=[parts.LineIn(raw_name=rows[x.no]["name"][:512],
            qty=x.qty, unit=rows[x.no]["unit"] or "шт") for x in body.items]), db, user)
        if row.owner:
            target.manager_id = row.owner
    else:
        existing = db.scalar(select(Deal.id).where(Deal.tender_number == row.external_id, Deal.tender_platform == row.source,
                                                 Deal.deleted_at.is_(None)))
        if existing and not body.separate:
            raise HTTPException(409, "Найдена сделка по этому номеру. Свяжите её или подтвердите отдельную поставку")
        if any(not x.qty.is_integer() for x in body.items):
            raise HTTPException(422, "Количество машин должно быть целым")
        target, warning = deals.prepare_deal(deals.DealCreate(client_id=body.client, machine_type_id=body.items[0].machine,
            manager_id=row.owner, contact=body.contact, site=body.site, requested_at=clock.today(), kp_due=due.date(),
            kp_due_time=due.strftime("%H:%M"), tender_platform=row.source, tender_number=row.external_id,
            client_payment_wishes=n["fields"].get("Условия оплаты", "")), db, user)
        for x in body.items:
            deals.prepare_position(target.id, deals.PositionIn(machine_type_id=x.machine, qty=int(x.qty),
                                   client_type_text=rows[x.no]["name"]), db, user)
            db.flush()
    is_parts = isinstance(target, PartRequest)
    if is_parts:
        if body.kind == "link":
            target.comment = (target.comment or "") + "\n" + note
    else:
        db.add(FeedEntry(deal_id=target.id, kind="system", subject="Торговые площадки", body=note, user_id=user.id))
        if body.kind != "link":
            for d in row.documents:
                if not user.can("legal_docs") or not documents._can_upload(user, target, d["category"]):
                    raise HTTPException(403, "Нет права перенести документы")
                with tempfile.TemporaryDirectory() as tmp:
                    path = adapters.storage().download(d["path"], os.path.join(tmp, d["name"]))
                    with open(path, "rb") as f:
                        documents._save(db, target, user, UploadFile(f, filename=d["name"]), d["category"], n["url"])
    link = {"number": target.number, "id": target.id, "parts": is_parts, "items": sorted(selected)}
    row.links = [*row.links, link]
    row.owner = row.owner or user.id
    row.state = "converted" if used | selected == rows.keys() else "review"
    box.event(row, user, "Связано: " + target.number, positions=sorted(selected))
    audit(db, user.id, None if is_parts else target.id, "inquiry", row.id, "convert", after=link)
    db.commit()
    return {**link, "warning": warning}
