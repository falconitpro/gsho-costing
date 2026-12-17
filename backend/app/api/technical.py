"""Позиционные снимки и общий комплект сделки. Не отправляет документы."""
from copy import deepcopy
from datetime import date, datetime, timezone
from typing import Literal
import tempfile
from urllib.parse import quote
import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import Role
from ..services.tech_tasks import OPEN
from ..db import get_db
from ..models import TechnicalRelease, Deal, Factory, Position, ProductionSite, TechnicalRevision as Rev
from ..services import technical_case as tc, tech_compare as compare
from ..services.tech_quality import batch_risks, diagnose, question
from ..services import tech_grid, tech_interpret, tech_legacy_sources
from ..services import tech_preflight as pre
from ..services import tech_composite as composite
from ..services import tech_engineering as eng
from ..services import tech_library as library
from ..services.tech_consistency import checks as consistency
from ..services import tech_language as lang
from ..services import tech_translation as tr
from ..services import tech_release as release, tech_intake as ti
from ..services import tech_obligations as obligations, tech_tasks
from ..services.deal_service import audit
from .common import get_deal_or_404, can_see_deal

router = APIRouter(prefix="/api/deals/{deal_id}/technical", tags=["technical"])
sites = APIRouter(prefix="/api/technical-sites", tags=["technical"])
control = APIRouter(prefix="/api/technical-control", tags=["technical"])


class Item(BaseModel):
    component: str = Field("", max_length=160)
    supplemental: bool = False
    remember: bool = False
    key: str = Field("", max_length=128)
    value: str = Field(max_length=4000)
    name: str = Field("", max_length=512)
    unit: str = Field("", max_length=64)
    file: str = Field("", max_length=500)
    quote: str = Field("", max_length=4000)
    internal: bool = False


class Command(BaseModel):
    revision: int
    action: Literal["setup", "requirements", "draft", "decision", "undo_decision", "site", "passport", "confirm", "split", "invite", "primary", "reserve", "critical", "align", "preflight", "language", "translate_review", "site_questions", "manual_hint", "verify_accept", "linked_draft"]
    profile: str = ""
    recipient: str = ""
    manufacturer: str = ""
    details: dict[str, str] = Field(default_factory=dict, max_length=4)
    items: list[Item] = Field(default_factory=list, max_length=500)
    keys: list[str] = Field(default_factory=list, max_length=1000)
    kind: str = ""
    note: str = Field("", max_length=2000)
    client_method: Literal["", "Устно", "Переписка", "Встреча", "Протокол", "Иное"] = ""
    materiality: Literal["", "Критичное", "Существенное", "Незначительное"] = ""
    terms: bool = False
    origin: str = ""
    option: str = ""
    final: str = Field("", max_length=1000)


def scope(db, deal_id, user, write=False):
    if write:
        db.scalar(select(Deal.id).where(Deal.id == deal_id).with_for_update())
    deal = get_deal_or_404(db, deal_id, user)
    tc.check(user.can("tech_params"), "Нет доступа", 403)
    editable = deal.status in OPEN and user.can("tech_params", 2) and (
        user.has(Role.CD, Role.GD) or user.has(Role.MANAGER) and user.is_manager_of(deal.manager_id))
    tc.check(not write or editable, "Редактирование недоступно для роли или стадии сделки", 403)
    return deal, editable


def position(db, deal, pid, lock=False):
    q = select(Position).where(Position.id == pid, Position.deal_id == deal.id)
    pos = db.scalar(q.with_for_update() if lock else q)
    tc.check(pos, "Позиция не найдена", 404)
    return pos


def current(db, pos, revision=None, reset=False):
    rev = tc.latest(db, pos.id)
    if revision is not None:
        tc.check((rev.revision if rev else 0) == revision, "Карта уже изменена. Обновите данные", 409)
    if not reset:
        tc.check(rev and rev.snapshot["base"] == tc.fingerprint(pos), "Требования или состав изменились. Пересоберите карту", 409)
    return rev


def persist(db, deal, pos, s, action, revision, user, commit=True):
    if action != "calc_link":
        s.pop("_transfer", None)
    if revision and any((r.get("answer") or {}).get("linked_from") for r in s["rows"].values()):
        from ..services.tech_linked_review import invalidate_links
        prior = db.get(Rev,(pos.id,revision))
        if prior and prior.snapshot.get("series")==s.get("series"):
            invalidate_links(prior.snapshot,s)
    if revision and action in {"draft","grid","answer","decision","batch_accept"}:
        from ..services.tech_evidence import dependencies
        prior=db.get(Rev,(pos.id,revision))
        if prior:
            dependencies(prior.snapshot,s)
    if s.get("assembly", {}).get("revision") != revision + 1:
        s.pop("assembly", None)
    if action in {"setup", "requirements", "split", "preflight"}:
        eng.extend(s)
        lang.freeze(db,s)
    s["requirements_base"] = compare.requirements_base(pos)
    compare.sync(s)
    db.add(Rev(position_id=pos.id, revision=revision + 1, actor=user.id, author=user.display_name, action=action, snapshot=s))
    from ..services.tech_pilot_queue import enqueue
    enqueue(db,pos,revision+1,user)
    audit(db, user.id, deal.id, "tech_case", pos.id, action, after={"revision": revision + 1, "edition": s["edition"]})
    if commit:
        if action in {"setup", "requirements", "split", "preflight", "language", "site_questions"}:
            tech_tasks.sync(db, deal)
        db.commit()
    return {"revision": revision + 1}


def review_keys(db,pos,revision,s):
    from ..services.tech_exception_review import exceptions
    from ..services.tech_pilot_queue import Job
    job=db.get(Job,pos.id)
    if (job and job.revision==revision and job.state=="done"
            and job.result.get("base")==tc.fingerprint(pos)):
        return exceptions(job.result,s["rows"])
    return set()


def public(s, approved=None, *, compact=False, exceptions=()):
    from ..services.tech_next import recommend
    pending = pre.issues(s["rows"])
    cross = consistency(s["rows"], answers=True)
    client_checks = consistency(s["rows"])
    missing = 0 if compact else sum(1 for r in s["rows"].values() if not r.get("internal")
                  for name,value in [lang.translate(r)] if not name or (lang.RU.search(r["requirement"]) and not value))
    result = {**{k:v for k,v in s.items() if k not in ("rivals","_transfer","_calc_refs","_work_set","_fact_notes")}, "rivals_count":len(s.get("rivals",{})), "rows": [dict(tc.view(r, approved), parts=[] if compact else ti.split_parts(r),
            cross=cross.get(r["key"], (None,))[0],
            clientCheck=client_checks.get(r["key"], (None,))[0],
            warning=pending.get(r["key"], {}).get("reason"), obligation=obligations.describe(r) if not compact and r["requirement"] else None)
            for r in s["rows"].values()], "candidate": tc.candidates(s), "untranslated":missing}
    for row in result["rows"]:
        row["release_ready"] = bool(not row.get("internal") and release.ready_for_proposal(row))
        row["quality"] = diagnose(row)
        row["batch_match"] = bool(tech_grid.eligible(row) and not (
            row["warning"] or row["cross"] or row["clientCheck"] or any(
                x["field"] != "hint" for x in row["quality"])))
        row["question"] = question(row)
    if compact:
        return result
    incomplete = {}
    from ..services.tech_linked_review import hints, related_sources
    from ..services.tech_matching import convert
    links = hints(s["rows"])
    nearby = related_sources(s["rows"])
    result["composites"] = composite.stored(s, incomplete)
    for row in result["rows"]:
        if row.get("internal") or row.get("blocked"):
            continue
        if row["key"] in links and not row.get("previous"):
            row["linked_draft"] = links[row["key"]]
        elif row["key"] in nearby:
            row["nearby"] = nearby[row["key"]]
        value = (row.get("answer") or {}).get("value") or ""
        normalized = convert(value.strip(),row.get("unit") or "")
        if normalized != value.strip():
            row["normalized_value"] = normalized
        designation = composite.designation(row)
        row["concise"]=composite.concise(row)
        if row["key"] in incomplete:
            row["missingParts"] = incomplete[row["key"]]
        from ..services.tech_evidence import advisory
        row["insight"]=tech_interpret.suggestion(row,s["rows"]) or advisory(row,s["rows"])
        row["document"]=tech_interpret.document(row)
        row["bulk_reason"]=tech_interpret.batch_reason(row)
        if row["insight"]:
            row["batch_match"]=False
        if row["key"] in exceptions:
            row["batch_match"]=False
            row["bulk_reason"]=row["bulk_reason"] or "Проверить индивидуально перед КП"
        row["source_group"]=tech_grid.source_group(row)
        row["batch_fact"]=row["key"] not in exceptions and tech_grid.fact(row)
        if designation:
            row["designation"] = designation
        if not (row["insight"] or row["warning"] or row["cross"] or row["clientCheck"] or any(
                i["field"] != "hint" for i in row["quality"])) and row["key"] not in exceptions and composite.fast(row):
            row["fast"] = True
            row["question"] = ("check", "Ответ найден. Сверьте с оригиналом перед принятием.")
    from ..services.tech_evidence import route
    for row in result["rows"]:
        row["worklist"]=route(row)
    result["tasks"] = recommend(result["rows"], result["candidate"], missing)
    result["engineering"] = eng.conclusion(s,result["rows"])
    return result


def workspace_view(db,pos,revision,s,approved=None):
    view=public(s,approved,exceptions=review_keys(db,pos,revision,s))
    return tech_legacy_sources.project(db,pos.id,revision,view)


def heads():
    return select(Rev.position_id, func.max(Rev.revision).label("last")).group_by(Rev.position_id).subquery()


@sites.get("/{fid}")
def proposed_sites(fid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    tc.check(user.can("legal_profiles"), "Нет прав на карточку", 403)
    factory = db.get(Factory, fid)
    tc.check(factory, "Завод не найден", 404)
    pending = []
    if user.has(Role.GD) and user.can("tech_params", 2):
        h = heads()
        for r, p, d in db.execute(select(Rev, Position, Deal)
                .join(h, (h.c.position_id == Rev.position_id) & (h.c.last == Rev.revision))
                .join(Position, Position.id == Rev.position_id).join(Deal, Deal.id == Position.deal_id)
                .where((Rev.snapshot["manufacturer"].as_string() == fid) | Rev.snapshot["rivals"].is_not(None))):
            if can_see_deal(user, d) and r.snapshot["base"] == tc.fingerprint(p):
                for target in ["", *r.snapshot.get("rivals", {})]:
                    bid = compare.project(r.snapshot, target)
                    if bid["manufacturer"] == fid and tc.candidates(bid):
                        pending.append(dict(deal=d.id, number=d.number, model=bid["model"], values=tc.candidates(bid)))
    return dict(card=tc.card(db, factory), pending=pending)


def passports(db, user, s, pid):
    from ..services.tech_evidence import issue
    h = heads()
    current_position = db.get(Position, pid)
    results = []
    query = (select(Rev, Position, Deal).join(h, (h.c.position_id == Rev.position_id) & (h.c.last == Rev.revision))
             .join(Position, Position.id == Rev.position_id).join(Deal, Deal.id == Position.deal_id)
             .where(Rev.position_id != pid, Rev.snapshot["profile"].as_string() == s["profile"],
                    Rev.snapshot["manufacturer"].as_string() == s["manufacturer"]).order_by(Rev.at.desc()))
    for rev, p, deal in db.execute(query):
        old = rev.snapshot
        if not can_see_deal(user, deal) or not old["model"] or old["base"] != tc.fingerprint(p):
            continue
        model = old["rows"]["common.model"].get("answer", {})
        maker = old["rows"]["id.maker"].get("answer", {})
        if not model.get("confirmed") or model["value"].casefold() != old["model"].casefold() or not maker.get("confirmed") or maker["value"] != old["site_base"]["maker"]:
            continue
        values = {}
        for key, row in old["rows"].items():
            a = row.get("answer", {})
            if key.startswith(("position.", "custom.", "id.", "site.")) or not a.get("confirmed") or key not in s["rows"]:
                continue
            if row["unit"] != s["rows"][key]["unit"]:
                continue  # Число в паспорте может быть записано без обозначения единицы.
            if row.get("internal") or row.get("blocked") or s["rows"][key].get("internal") or s["rows"][key].get("blocked"):
                continue
            decision = row.get("decision", {}).get("kind", "")
            values[key] = dict(value=a["value"], file=a["file"], evidence=a["evidence"],
                               prior=tc.status(row), decision=decision, eligible=not issue(row) and decision not in ("reject", "alternative","local","director","offer"),
                               compare=tc.status(dict(s["rows"][key], answer=a)))
        if values:
            compatible = (p.execution_id == current_position.execution_id and
                          tc.norm(p.trademark or "") == tc.norm(current_position.trademark or ""))
            results.append(dict(origin=f"{p.id}:{rev.revision}", model=old["model"], date=rev.at, values=values, number=deal.number,
                                compatible=compatible, brand=p.trademark or "",
                                same=old["model"].casefold() == s["model"].casefold()))
        if len(results) == 20:
            break
    return eng.rank(results,s["rows"])


def leads(deal):
    return {"Продажи": deal.manager_id, "Логистика": deal.logistician_id, "Сервис": deal.service_head_id}


@router.get("")
def overview(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.tech_preview import preview
    from ..services.tech_triage import blueprint
    from ..services.tech_impact import consequences, pricing
    deal, editable = scope(db, deal_id, user)
    positions = []
    ids = [p.id for p in deal.positions]
    h = heads()
    revisions = {r.position_id: r for r in db.scalars(select(Rev).join(h,
        (Rev.position_id == h.c.position_id) & (Rev.revision == h.c.last)).where(Rev.position_id.in_(ids)))} if ids else {}
    for pos in deal.positions:
        rev = revisions.get(pos.id)
        stale = bool(rev and rev.snapshot["base"] != tc.fingerprint(pos))
        approved = tc.options(pos) if rev or editable else {}
        if editable and user.has(Role.CD, Role.GD) and user.can("local_options") and user.can("cost"):
            pricing(pos, approved)
        inputs = tc.source(pos)
        intake = pre.summary(pos, inputs)
        if editable and (not rev or stale):
            intake["draft"] = blueprint(pos, intake, rev.snapshot if rev else None)
        positions.append(dict(id=pos.id, model=pos.model or pos.machine_type, qty=pos.qty, factory=pos.factory_id,
                              impact=consequences(pos, rev.snapshot, inputs) if stale else [],
                              intake=intake,
                              preliminary=preview(pos) if not rev or stale else None,
                              revision=rev.revision if rev else 0, stale=stale,
                              align=bool(editable and stale and compare.aligns(pos, rev.snapshot)),
                              options=approved if editable and user.can("local_options") else {},
                              data=(workspace_view(db,pos,rev.revision,rev.snapshot,approved)
                                    if editable and not stale else public(rev.snapshot,approved)) if rev else None))
    restriction = "" if editable else (
        "На этой стадии доступен просмотр. Для новой редакции обратитесь к КД или ЗГД. Менять стадию ради сверки не нужно."
        if deal.status not in OPEN else
        "Изменения доступны ответственному менеджеру, КД или ЗГД с правом редактирования. Передайте им замечания.")
    from ..services.tech_control import events
    states = events(db, [deal.id])
    for item in positions:
        item["dispatch"] = states.get(item["id"])
        item["canFinish"] = can_finish(user, deal)
    return dict(editable=editable, restriction=restriction, director=user.has(Role.CD, Role.GD), gd=user.has(Role.GD), positions=positions,
                calculation=editable and not deal.archived_at and deal.status.value in ("draft","rework"),
                register=dict(people=tech_tasks.people(db, deal, can_see_deal) if editable else {}, me=user.id,
                              canReport=deal.status in OPEN, leads=leads(deal) if editable else {}, categories=obligations.CATEGORIES, teams=obligations.TEAMS, stages=obligations.STATES),
                aliases=eng.search_terms(), profiles={k: v[0] for k, v in tc.profiles.PROFILES.items()}, documents=tc.DOCS,
                factories=[dict(id=f.id, name=f.name) for f in db.scalars(select(Factory).where(Factory.is_active.is_(True)).order_by(Factory.name))] if editable else [])


@router.get("/handbook")
def handbook(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    scope(db,deal_id,user)
    return eng.handbook() + [dict(r, revision=r["at"][:10], aliases=[], units=[],
        rule="Критический" if r["critical"] else "Проверка по ТЗ")
        for r in library.current(db)["fields"] if not r["archived"]]


@control.get("")
def portfolio(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.tech_control import report
    tc.check(user.has(Role.CD, Role.GD) and user.can("tech_params"), "Панель доступна КД и ЗГД", 403)
    return report(db, user, can_see_deal, heads(), public)


@control.get("/followup")
def followup_panel(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.tech_control import followup
    tc.check(user.has(Role.CD, Role.GD) and user.can("tech_params"), "Панель доступна КД и ЗГД", 403)
    return followup(db,user,can_see_deal)


class Dispatch(BaseModel):
    cause: Literal["", "factory", "client", "scope", "internal", "other"] = ""
    action: Literal["sent", "received", "cancel"]
    revision: int
    previous: int = 0
    day: date
    due: date | None = None
    confirmed: bool = False


def can_finish(user, deal):
    from ..core.workflow import OPEN_STATUSES, DealStatus
    return bool(not deal.archived_at and deal.status in OPEN_STATUSES | {DealStatus.WON, DealStatus.CONTRACT}
                and user.can("tech_params",2) and (user.has(Role.GD,Role.CD) or
                user.has(Role.MANAGER) and user.is_manager_of(deal.manager_id)))


@router.post("/{pid}/dispatch")
def dispatch(deal_id: str, pid: str, body: Dispatch, db: Session = Depends(get_db),
             user: CurrentUser = Depends(get_current_user)):
    from ..services.tech_control import register
    db.scalar(select(Deal.id).where(Deal.id==deal_id).with_for_update())
    deal, editable = scope(db, deal_id, user)
    tc.check(can_finish(user,deal) and (editable or body.action!="sent"), "Нет доступа к журналу",403)
    pos = position(db, deal, pid, True)
    rev = current(db, pos, body.revision, reset=body.action != "sent")
    tc.check(rev, "Нет карты", 409)
    result = register(db, user, deal, pos, rev, body)
    db.commit()
    return result


@router.get("/profile-fields")
def profile_fields(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    scope(db, deal_id, user)
    tc.check(user.has(Role.GD) and user.can("tech_params", 2), "Настройки утверждает ЗГД", 403)
    return library.current(db)


@router.post("/profile-fields")
def change_fields(deal_id: str, body: library.Change, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(get_current_user)):
    scope(db, deal_id, user)
    tc.check(user.has(Role.GD) and user.can("tech_params", 2), "Настройки утверждает ЗГД", 403)
    result = library.prepare(db, body, user)
    if body.token:
        audit(db, user.id, None, "technical_profile", result["code"], body.action, after=result)
        db.commit()
    return result


@router.get("/{pid}/option-impact/{oid}")
def option_impact(deal_id: str, pid: str, oid: str, stamp: str, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(get_current_user)):
    from ..services.tech_impact import simulate
    from ..services.deal_calc import build_calc_input
    deal, editable = scope(db, deal_id, user)
    tc.check(editable and user.has(Role.CD,Role.GD) and user.can("cost") and user.can("price")
             and user.can("local_options"), "Недостаточно прав для расчёта", 403)
    pos = position(db, deal, pid)
    tc.check(tc.options(pos).get(oid,{}).get("stamp") == stamp, "Опция изменилась. Обновите данные.", 409)
    try:
        return simulate(build_calc_input(db, deal), pid, oid)
    except (ValueError, KeyError, ArithmeticError) as exc:
        raise HTTPException(422, "Проверьте состав варианта, условия оплаты и курсы в расчёте сделки") from exc


@router.get("/factory/{fid}")
def factory_info(deal_id: str, fid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _, edit = scope(db, deal_id, user)
    factory = db.get(Factory, fid)
    tc.check(edit and factory and factory.is_active, "Карточка недоступна", 403)
    return tc.card(db, factory)


@router.get("/{pid}/history")
def history(deal_id: str, pid: str, version: int = 0, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    position(db, scope(db, deal_id, user)[0], pid)
    if version:
        rev = db.get(Rev, (pid, version))
        tc.check(rev, "Версия не найдена", 404)
        return public(rev.snapshot)
    return [dict(r) for r in db.execute(select(Rev.revision, Rev.action, Rev.author, Rev.at)
            .where(Rev.position_id == pid).order_by(Rev.revision.desc())).mappings()]


@router.get("/{pid}/passports")
def suggestions(deal_id: str, pid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    pos = position(db, scope(db, deal_id, user)[0], pid)
    return passports(db, user, current(db, pos).snapshot, pid)


@router.get("/{pid}/incoming")
def incoming(deal_id: str, pid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..models import Attachment
    deal, edit = scope(db, deal_id, user)
    tc.check(edit, "Недоступно", 403)
    pos = position(db, deal, pid)
    return [dict(id=a.id, name=a.file_name, comment=a.comment, at=a.uploaded_at,
                 url="/api/files/" + a.storage_path) for a in db.scalars(select(Attachment).where(
        Attachment.deal_id == deal.id, Attachment.entity == "position", Attachment.entity_id == pos.id,
        Attachment.category == "tech_incoming").order_by(Attachment.uploaded_at.desc()).limit(100))]


@router.post("/{pid}/incoming")
async def keep_incoming(deal_id: str, pid: str, revision: int = Form(...), files: list[UploadFile] = File(...),
                        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Архив исходников отделён от версий карты, сверки и подтверждения ответов."""
    from .. import adapters
    from ..models import Attachment
    from ..services.deal_service import ensure_folders
    from ..core.files import safe_filename
    from hashlib import sha256
    from pathlib import Path
    from uuid import uuid4
    from starlette.concurrency import run_in_threadpool
    deal, _ = scope(db, deal_id, user, True)
    pos = position(db, deal, pid, True)
    s = current(db, pos, revision).snapshot
    tc.check(0 < len(files) <= 10 and all(f.size and f.size <= 8_000_000 for f in files),
             "До 10 непустых файлов по 8 МБ")
    allowed = {".doc", ".docx", ".pdf", ".xls", ".xlsx", ".xlsm", ".txt", ".csv",
               ".eml", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}
    tc.check(all(Path(f.filename or "").suffix.lower() in allowed for f in files), "Формат не поддерживается")
    note = f'{s["recipient_name"]} · {s["model"]} · v{revision} · исходник без подтверждения'
    saved = 0
    for upload in files:
        raw = await upload.read(8_000_001)
        tc.check(0 < len(raw) <= 8_000_000, "Проверьте размер файла")
        digest = sha256(raw).hexdigest()
        if db.scalar(select(Attachment.id).where(
            Attachment.deal_id == deal.id, Attachment.entity_id == pos.id, Attachment.category == "tech_incoming",
            Attachment.sha256 == digest, Attachment.comment == note)):
            continue
        name = safe_filename(upload.filename, "answer")[:250]
        ensure_folders(db, deal)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ("reply" + Path(name).suffix)
            path.write_bytes(raw)
            try:
                stored = await run_in_threadpool(adapters.storage().upload, str(path), deal.storage_folder,
                                                 "01_rfq", "answer-" + uuid4().hex + path.suffix)
            except Exception as exc:
                raise HTTPException(502, "Не удалось поместить ответ в хранилище сделки") from exc
        db.add(Attachment(deal_id=deal.id, entity="position", entity_id=pos.id, folder="01_rfq",
                          category="tech_incoming", file_name=name, comment=note, storage_path=stored.path,
                          storage_url=stored.url, size=stored.size, sha256=stored.sha256, uploaded_by=user.id))
        db.flush()
        saved += 1
    if saved:
        from ..services.tech_pilot_queue import enqueue
        enqueue(db,pos,revision,user)
        audit(db, user.id, deal.id, "tech_case", pos.id, "incoming", after={"count": saved, "revision": revision})
    db.commit()
    return {"saved": saved, "duplicates": len(files) - saved}


@router.post("/{pid}/intake")
async def intake(deal_id: str, pid: str, revision: int = Form(...), text: str = Form(""), requirements: bool = Form(True),
                 files: list[UploadFile] | None = File(None), db: Session = Depends(get_db),
                 user: CurrentUser = Depends(get_current_user)):
    from .deal_spec import _save_upload
    from ..services import tech_sources as sources
    from ..services import tech_reply
    deal, edit = scope(db, deal_id, user)
    tc.check(edit, "Недоступно", 403)
    s = current(db, position(db, deal, pid), revision).snapshot
    tc.check(len(files or []) <= 10 and len(text) <= 150000, "Слишком большой пакет")
    lines = [(f"Текст · {i}", line) for i, line in enumerate(text.splitlines(), 1)]
    unread = []
    details = {}
    scans = []
    from starlette.concurrency import run_in_threadpool
    from ..services.tech_scan import local_file
    for upload in files or []:
        tc.check(upload.size is not None and upload.size <= 8_000_000, "Файл больше 8 МБ")
        with tempfile.TemporaryDirectory() as tmp:
            path = await _save_upload(upload, tmp)
            name = (upload.filename or "ТЗ")[:200]
            if name.lower().endswith((".xlsx",".xlsm")):
                from ..services import tech_drawings
                drawings,problems=await run_in_threadpool(tech_drawings.inspect,path,name,6-sum(bool(x.get("drawing")) for x in scans))
                scans.extend(drawings)
                unread.extend(problems)
            if name.lower().endswith((".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")):
                fragments, errors = await run_in_threadpool(local_file, path, name)
                unread.extend(errors)
                for fragment in fragments:
                    if isinstance(fragment, dict):
                        scans.append(fragment)
                    else:
                        lines.append(fragment)
                continue
            comparison = tc.comparison_sheet(path, name) if requirements else None
            if comparison:
                lines.extend(comparison)
                continue
            partial = None if requirements else await run_in_threadpool(tech_reply.changed_form,path,name,s,pid,details)
            extracted, errors = partial if partial is not None else await run_in_threadpool(sources.office,path,name,requirements,details)
            unread.extend(errors)
            lines.extend(extracted)
    tc.check(len(lines) <= 3000, "Разделите входящий пакет")
    if not requirements:
        lines, issues = tech_reply.pasted(lines, sources.table, details)
        unread.extend(issues)
    prepared, originals = sources.prepare(lines, reply=not requirements)
    items = tc.classify(prepared, s["rows"])
    for item in items:
        item.update(details.get(item["file"], {}))
    if requirements:
        snapshots = [s]
        for other in deal.positions:
            if other.id != pid:
                prev = tc.latest(db, other.id)
                if prev and prev.snapshot["base"] == tc.fingerprint(other):
                    snapshots.append(prev.snapshot)
        from ..services.tech_review import review, scan_lines
        ti.proposals(items, s["rows"], ti.memory(snapshots, s["profile"]))
        review(items, s["rows"])
        from ..services.tech_matching import requirements as normalize_requirements
        normalize_requirements(items, s["rows"])
        remaining = 500
        for fragment in scans:
            if fragment.get("drawing"):
                continue
            if remaining <= 0:
                break
            fragment["lines"] = scan_lines(fragment, s["rows"])[:remaining]
            remaining -= len(fragment["lines"])
        for item in items:
            category, _, review = obligations.classify(item["name"], item["value"], item["key"])
            item["topic"] = obligations.CATEGORIES[category] + (" · проверить" if review else "")
    else:
        sources.factory(items,s["rows"])
        from ..services.tech_review import scan_lines
        remaining = 500
        for fragment in scans:
            if fragment.get("drawing"):
                continue
            if remaining <= 0:
                break
            fragment["lines"] = scan_lines(fragment, s["rows"])[:remaining]
            remaining -= len(fragment["lines"])
            sources.factory(fragment["lines"],s["rows"])
    sources.annotate(items,originals,s["rows"])
    if not requirements:
        from ..services.tech_matching import related
        related(items,s["rows"])
    tc.check(items or unread or scans, "Нет текста для разбора")
    identity = None if requirements else tech_reply.checks(items, s["rows"], s["model"], s["profile"])
    if identity and not identity.get("warning"):
        items.extend(composite.collect(items,s["rows"]))
        from ..services.tech_evidence import links
        links(items,s["rows"])
        from ..services.tech_drawings import hints
        hints(scans,items,s["rows"])
    if not identity or not identity.get("warning"):
        from ..services import tech_neighbors,tech_pilot_queue
        tech_neighbors.proposals(items,s["rows"],s["profile"],tech_pilot_queue.policy(db)["aliases"])
    return dict(items=items, total=sum(bool(line.strip()) for _, line in lines), unread=unread, scans=scans, identity=identity)


class LinkRequest(BaseModel):
    mode: Literal["requirements","factory"] = "requirements"
    revision: int
    items: list[Item] = Field(min_length=1, max_length=100)


@router.post("/{pid}/suggest-links")
def suggest_links(deal_id: str, pid: str, body: LinkRequest, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(get_current_user)):
    from .deal_spec import _run
    from ..services import ai_gateway
    deal, edit = scope(db, deal_id, user)
    tc.check(edit, "Недоступно", 403)
    s = current(db, position(db, deal, pid), body.revision).snapshot
    from ..services import tech_ai_draft as ai
    task = "deal_factory_check" if body.mode=="factory" else "deal_spec"
    links = _run(lambda: ai.suggest(ai_gateway.llm_for(db,user.id,task),body.items,s["rows"],body.mode))
    audit(db, user.id, deal.id, "technical", pid, "suggest_links",
          after={"items": len(body.items), "links": len(links),"mode":body.mode})
    db.commit()
    return links


class AiSpec(BaseModel):
    revision: int


class PilotSettings(AiSpec):
    version: str
    reserve: bool | None = None
    mode: Literal["off","local","ai","semantic"] | None = None
    key: str = Field("",max_length=150)
    alias: str = Field("",max_length=120)
    remove: bool = False


@router.post("/{pid}/pilot-config")
def pilot_config(deal_id:str,pid:str,body:PilotSettings,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from ..services import tech_pilot_queue as pilot
    tc.check(user.has(Role.GD),"Настройки утверждает ЗГД",403)
    deal,_=scope(db,deal_id,user,True)
    rev=current(db,position(db,deal,pid,True),body.revision)
    pilot.change(db,user,body,rev.snapshot)
    audit(db,user.id,None,"technical",pid,"pilot_config",after={"mode":body.mode,"key":body.key,"remove":body.remove,"reserve":body.reserve})
    db.commit()
    return {"ok":True}


class PilotStart(AiSpec):
    continuation: str | None = Field(None,min_length=64,max_length=64)


@router.post("/{pid}/pilot")
def pilot_start(deal_id:str,pid:str,body:PilotStart,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from ..services import tech_pilot_queue as pilot
    deal,_=scope(db,deal_id,user,True)
    p=position(db,deal,pid,True)
    current(db,p,body.revision)
    if body.continuation:
        job=db.scalar(select(pilot.Job).where(pilot.Job.position_id==pid).with_for_update())
        tc.check(job and job.revision==body.revision and body.continuation==pilot.continuation(job,pilot.policy(db),p,pilot.routes_for(db)),
                 "Результат или настройки изменились. Обновите статус.",409)
    pilot.enqueue(db,p,body.revision,user,True)
    audit(db,user.id,deal.id,"technical",pid,"pilot",after={"revision":body.revision,"continued":bool(body.continuation)})
    db.commit()
    return {"ok":True}


@router.get("/{pid}/pilot-book")
def pilot_book(deal_id:str,pid:str,revision:int,kind:Literal["factory","internal"],db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from ..services import tech_pilot_queue as pilot,tech_resolution_book as books
    deal,editable=scope(db,deal_id,user)
    tc.check(editable,"Нет доступа",403)
    p=position(db,deal,pid)
    rev=current(db,p,revision)
    job=db.get(pilot.Job,pid)
    tc.check(job and job.revision==revision and job.state=="done" and job.result.get("format")==2 and job.result.get("base")==tc.fingerprint(p),"Обновите разбор",409)
    report=pilot.presentation(db,p,rev,job.result,pilot.routes_for(db))
    if kind=="factory":
        return excel(books.factory(rev.snapshot,pid,report),f"Дозапрос {p.model} v{revision}")
    return excel(books.internal(report,revision),f"Внутренний проект {p.model} v{revision}")


@router.get("/{pid}/pilot")
def pilot_status(deal_id:str,pid:str,revision:int,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from ..services import tech_pilot_queue as pilot
    deal,editable=scope(db,deal_id,user)
    tc.check(editable,"Нет доступа",403)
    p=position(db,deal,pid)
    rev=current(db,p,revision)
    config=pilot.policy(db)
    job=db.get(pilot.Job,pid)
    data=dict(state="idle",mode=config["mode"],version=config["version"],aliases=len(config["aliases"]))
    routes=pilot.routes_for(db)
    data["recoveryEnabled"]=pilot.recovery_enabled()
    if user.has(Role.GD):
        data.update(reserveAvailable=pilot.reserve_allowed(routes) and config["mode"] in ("ai","semantic"),
                    reserveApproved=config.get("reserve")==tc.digest([routes,pilot.RESERVE]))
    if job and job.revision==revision:
        data.update(state=job.state,at=job.at)
        token=pilot.continuation(job,config,p,routes)
        if token:
            data["continuation"]=token
        if job.state in ("error","skipped") and job.result.get("reason") in ("INTERNAL_ERROR","STALE_JOB","POLICY_CHANGED","INTERRUPTED"):
            data["reason"]=job.result["reason"]
        if job.state=="done" and job.result.get("base")==tc.fingerprint(p):
            data.update(pilot.presentation(db,p,rev,job.result,routes))
        elif job.state=="done":
            data["state"]="idle"
    return data


class CalcTransfer(BaseModel):
    identity_only: bool=False
    work_keys: list[str] = Field(default_factory=list,min_length=1,max_length=1000)
    use_model: bool = False
    revision: int
    token: str = Field(min_length=64,max_length=64)
    undo: bool = False


def calculation_scope(db,deal_id,pid,user,write=False):
    from .deals import _editable_by_manager
    from ..core.workflow import DealStatus
    deal,editable=scope(db,deal_id,user,write)
    tc.check(editable,"Нет доступа к сверке расчёта",403)
    _editable_by_manager(deal,user)
    tc.check(deal.status in (DealStatus.DRAFT,DealStatus.REWORK),"Перенос доступен в черновике или на доработке",409)
    pos=position(db,deal,pid,write)
    if write:
        from ..models import PositionTechParam
        db.scalars(select(PositionTechParam).where(PositionTechParam.position_id==pid).with_for_update()).all()
    return deal,pos


@router.get("/{pid}/calculation")
def calculation_preview(deal_id:str,pid:str,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from ..services.tech_bridge import plan,quotes
    _,pos=calculation_scope(db,deal_id,pid,user)
    rev=current(db,pos)
    can_trial=user.has(Role.CD,Role.GD) and user.can("cost") and user.can("price")
    return dict(**plan(db,pos,rev),canTrial=can_trial,
                quotes=quotes(db,pos,rev) if can_trial and user.can("factory_offers") else [])


class TrialPrice(BaseModel):
    battery: str = Field("",max_length=32)
    offer: str = Field("",max_length=36)
    updated: str = Field("",max_length=64)
    revision: int
    token: str = Field(min_length=64,max_length=64)
    price: float = Field(gt=0,lt=1e12,allow_inf_nan=False)


@router.post("/{pid}/calculation/trial")
def trial_calculation(deal_id:str,pid:str,body:TrialPrice,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from ..services.tech_bridge import trial,plan,quotes
    from ..services.deal_calc import build_calc_input
    deal,pos=calculation_scope(db,deal_id,pid,user)
    tc.check(user.has(Role.CD,Role.GD) and user.can("cost") and user.can("price"),"Нет доступа к себестоимости",403)
    rev=current(db,pos,body.revision)
    preview=plan(db,pos,rev)
    tc.check(preview["token"]==body.token,"Повторите сверку",409)
    if body.offer:
        tc.check(user.can("factory_offers"),"Нет доступа к ответам заводов",403)
        tc.check(any(o["id"]==body.offer and o["updated"]==body.updated and o["sameTerms"]
                     and float(o["amount"])==body.price for o in quotes(db,pos,rev)),
                 "Цена или условия ответа изменились. Повторите сверку",409)
    try:
        trial_factories={p.id:"trial:"+p.id for p in deal.positions if not p.factory_id}
        trial_factories[pid]=rev.snapshot["recipient"]
        from ..services.tech_working import trial_weight
        result=trial(build_calc_input(db,deal,trial_factories=trial_factories),pid,body.price,trial_weight(preview,body.battery))
        result["working"]=[dict(title=i["title"],value=i["after"],source=i["source"]) for i in preview["fields"] if i["state"]=="working"]
        return result
    except (ValueError, KeyError, ArithmeticError, StopIteration) as exc:
        raise HTTPException(422,"Проверьте состав варианта, условия оплаты и курсы") from exc


@router.post("/{pid}/calculation")
def calculation_transfer(deal_id:str,pid:str,body:CalcTransfer,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from ..services.tech_bridge import plan,transfer
    deal,pos=calculation_scope(db,deal_id,pid,user,True)
    rev=current(db,pos,body.revision)
    preview=plan(db,pos,rev)
    tc.check(body.token==preview["token"],"Расчёт изменился. Повторите сверку",409)
    tc.check(not (body.undo and preview["batch"]),"Отмените общую подборку целиком",409)
    if body.identity_only:
        from ..services.tech_bridge import IDENTITY
        tc.check(not body.undo and not body.work_keys,"Выберите один вид переноса",409)
        preview=dict(preview,fields=[v for v in preview["fields"] if v["key"] in IDENTITY])
    s=deepcopy(rev.snapshot)
    transfer(pos,s,preview,user.id,body.undo,body.use_model,body.work_keys)
    action="calc_undo" if body.undo else "calc_link"
    work_only=bool(body.work_keys or (body.undo and preview["undoWork"]))
    changed=body.work_keys or [x["key"] for x in preview["fields"] if x["state"]=="fill"]
    if body.undo:
        original=rev.snapshot.get("_transfer",{})
        changed=([x["key"] for x in preview["fields"] if x["state"]=="working" and x["key"] not in original.get("work",{})]
                 if work_only else [*original.get("old",{}),*("position."+k for k in original.get("rows",{}))])
    elif body.use_model:
        changed.append("model")
    audit(db,user.id,deal.id,"position",pid,action,after=dict(source=rev.revision,provisional_model=body.use_model,
          work_only=work_only,fields=changed))
    db.flush()
    result=persist(db,deal,pos,s,action,body.revision,user,commit=False)
    db.flush()
    if not work_only:
        tech_tasks.sync(db,deal,existing_only=True)
    db.commit()
    return result


class WorkPart(BaseModel):
    pid:str=Field(min_length=1,max_length=36)
    revision:int=Field(gt=0)
    token:str=Field(min_length=64,max_length=64)
    keys:list[str]=Field(max_length=1000)


class WorkBatch(BaseModel):
    parts:list[WorkPart]=Field(min_length=2,max_length=20)
    undo:bool=False


@router.post("/batch/working")
def working_batch(deal_id:str,body:WorkBatch,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    """Одна транзакция. Ни одна машина не запишется, пока не проверены все."""
    from uuid import uuid4
    from ..services.tech_bridge import plan,transfer
    ids=sorted(item.pid for item in body.parts)
    tc.check(len(set(ids))==len(ids),"Машина указана дважды")
    changes=[]
    batch=None if body.undo else {"id":str(uuid4()),"positions":ids}
    for item in sorted(body.parts,key=lambda x:x.pid):
        tc.check(bool(item.keys)!=body.undo,"Выберите строки каждой машины; для отмены строки не указываются")
        deal,p=calculation_scope(db,deal_id,item.pid,user,True)
        rev=current(db,p,item.revision)
        preview=plan(db,p,rev)
        tc.check(preview["token"]==item.token,"Изменились данные или источник. Повторите общую сверку",409)
        if body.undo:
            batch=batch or preview["batch"]
            tc.check(batch and batch["positions"]==ids and batch==preview["batch"] and preview["undoWork"],
                     "Состав или ревизия общей подборки изменились",409)
        s=deepcopy(rev.snapshot)
        transfer(p,s,preview,user.id,body.undo,False,item.keys)
        if not body.undo:
            s["_transfer"]["batch"]=batch
            s["_transfer"]["batch_keys"]=item.keys
        changed=rev.snapshot["_transfer"]["batch_keys"] if body.undo else item.keys
        changes.append((p,s,item.revision,changed))
    action="calc_undo" if body.undo else "calc_link"
    for p,s,revision,keys in changes:
        audit(db,user.id,deal_id,"position",p.id,action,after=dict(source=revision,work_only=True,batch=batch["id"],fields=keys))
        persist(db,deal,p,s,action,revision,user,commit=False)
    db.commit()
    return dict(positions=len(changes),fields=sum(len(x[3]) for x in changes))


class FactRequest(AiSpec):
    fact:str=Field(min_length=64,max_length=64)
    token:str=Field(min_length=64,max_length=64)


class FactNote(FactRequest):
    values:list[str]=Field(max_length=10)


def fact_scope(db,deal_id,pid,user,body,write=False):
    from ..services.tech_bridge import plan
    deal,p=calculation_scope(db,deal_id,pid,user,write)
    rev=current(db,p,body.revision)
    d=plan(db,p,rev)
    tc.check(body.token==d["token"],"Обновите сверку: изменились исходные данные",409)
    facts={f["fact"]["id"]:f["fact"] for f in d["fields"] if f.get("fact")}
    fact=facts.get(body.fact)
    tc.check(fact and fact["parts"] and fact["lane"] in ("suggest","ask"),"Разнесение недоступно",409)
    tc.check(all(not rev.snapshot["rows"][l["key"]].get("blocked") for l in fact["links"]),"Строка заблокирована",409)
    return deal,p,rev,fact,facts


@router.post("/{pid}/fact-advice")
def fact_advice(deal_id:str,pid:str,body:FactRequest,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from .deal_spec import _run
    from ..services import ai_gateway,tech_facts
    deal,p,_,fact,_=fact_scope(db,deal_id,pid,user,body)
    result=_run(lambda:tech_facts.recommend(ai_gateway.llm_for(db,user.id,"deal_factory_check"),fact["parts"],fact["links"]))
    audit(db,user.id,deal.id,"technical",p.id,"fact_advice",after={"revision":body.revision,"fact":body.fact})
    db.commit()
    return result


@router.post("/{pid}/fact-note")
def fact_note(deal_id:str,pid:str,body:FactNote,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    deal,p,rev,fact,facts=fact_scope(db,deal_id,pid,user,body,True)
    values=[v.strip() for v in body.values]
    tc.check(not values or (len(values)==len(fact["parts"]) and all(0<len(v)<=300 for v in values)),"Проверьте значения черновика")
    s=deepcopy(rev.snapshot)
    notes={k:v for k,v in s.get("_fact_notes",{}).items() if k in facts}
    tc.check(notes.get(body.fact,[])!=values,"Нет изменений",409)
    if values:
        notes[body.fact]=values
    else:
        notes.pop(body.fact)
    s["_fact_notes"]=notes
    return persist(db,deal,p,s,"fact_note",body.revision,user)


class AiRow(AiSpec):
    key:str=Field(min_length=1,max_length=128)


@router.post("/{pid}/ai-row")
def ai_row(deal_id:str,pid:str,body:AiRow,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from .deal_spec import _run
    from ..services import ai_gateway, tech_ai_draft as ai
    deal,edit=scope(db,deal_id,user)
    tc.check(edit,"Нет доступа к подсказкам",403)
    pos=position(db,deal,pid)
    row=current(db,pos,body.revision).snapshot["rows"].get(body.key)
    tc.check(row and not row.get("internal") and not row.get("blocked"),"Строка недоступна",403)
    result=_run(lambda:ai.advice(ai_gateway.llm_for(db,user.id,"deal_factory_check"),tc.view(row,tc.options(pos))))
    audit(db,user.id,deal.id,"technical",pid,"ai_row",after=dict(revision=body.revision,key=body.key,count=len(result["ai"])))
    db.commit()
    return result


@router.post("/{pid}/ai-questions")
def ai_questions(deal_id:str,pid:str,body:AiSpec,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from .deal_spec import _run
    from ..services import ai_gateway, tech_ai_draft as ai
    deal,edit=scope(db,deal_id,user)
    tc.check(edit,"Нет доступа к черновику",403)
    pos=position(db,deal,pid)
    rev=current(db,pos,body.revision)
    rows=release.rows(pos,rev)
    items=_run(lambda:ai.questions(ai_gateway.llm_for(db,user.id,"deal_factory_check"),rows))
    audit(db,user.id,deal.id,"technical",pid,"ai_questions",after=dict(revision=body.revision,count=len(items)))
    db.commit()
    return items


@router.post("/{pid}/ai-spec")
def ai_spec(deal_id:str,pid:str,body:AiSpec,db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from base64 import b64encode
    from .deal_spec import _run
    from ..services import ai_gateway, tech_ai_draft as ai
    deal,edit=scope(db,deal_id,user)
    tc.check(edit and release_access(deal,user),"Нет доступа к внутреннему черновику",403)
    pos=position(db,deal,pid)
    rev=current(db,pos,body.revision)
    rows=[r for r in release.rows(pos,rev) if not r.get("blocked") and not r.get("internal")]
    ordered,order=_run(lambda:ai.organize(ai_gateway.llm_for(db,user.id,"deal_spec_layout"),rows))
    content,ready,pending=ai.workbook(ordered,order,body.revision)
    audit(db,user.id,deal.id,"technical",pid,"ai_spec_preview",
          after=dict(revision=body.revision,grouped=len(order),ready=ready,pending=pending))
    db.commit()
    return dict(file=b64encode(content).decode("ascii"),ready=ready,pending=pending,grouped=len(order))


class Batch(BaseModel):
    pid: str
    revision: int
    keys: list[str] = Field(min_length=1, max_length=1000)


class Tracking(BaseModel):
    routing: dict[str, str] | None = Field(None, max_length=3)
    groups: list[Batch] = Field(min_length=1, max_length=50)
    category: str | None = None
    team: str | None = None
    stage: str | None = None
    assignee_id: str | None = Field(None, max_length=36)
    assignee: str | None = Field(None, max_length=120)
    note: str | None = Field(None, max_length=1000)
    due: str | None = Field(None, max_length=10)


@router.post("/batch/tracking")
def tracking(deal_id: str, body: Tracking, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    db.scalar(select(Deal.id).where(Deal.id == deal_id).with_for_update())
    deal, editable = scope(db, deal_id, user)
    tc.check(deal.status in OPEN, "Стадия не допускает изменения", 403)
    tc.check(len({g.pid for g in body.groups}) == len(body.groups), "Повтор позиции")
    count = sum(len(g.keys) for g in body.groups)
    tc.check(count <= 500, "Выберите не более 500 требований")
    patch = body.model_dump(exclude={"groups", "routing"}, exclude_none=True)
    tc.check(editable or set(patch) <= {"stage", "note"}, "Можно менять только исполнение своих строк", 403)
    if body.routing is not None:
        tc.check(editable, "Назначать задачи может только редактор", 403)
        tc.check(set(patch) == {"due"} and patch["due"] and body.routing, "Укажите общий срок распределения")
        staff = tech_tasks.people(db, deal, can_see_deal)
        tc.check(all(leads(deal).get(name) == uid and uid in staff for name, uid in body.routing.items()),
                 "Состав команды изменился. Обновите реестр", 409)
    if "assignee_id" in patch:
        uid = patch["assignee_id"]
        staff = tech_tasks.people(db, deal, can_see_deal)
        tc.check(not uid or uid in staff, "Сотрудник недоступен для этой сделки")
        patch["assignee"] = staff.get(uid, "")
    for g in body.groups:
        tc.check(len(set(g.keys)) == len(g.keys), "Повтор требования")
        pos = position(db, deal, g.pid, True)
        s = deepcopy(current(db, pos, g.revision).snapshot)
        for key in g.keys:
            row = s["rows"].get(key)
            tc.check(editable or (row and (row.get("tracking") or {}).get("assignee_id") == user.id),
                     "Можно менять только свои строки", 403)
            changes = patch
            if body.routing:
                tc.check(row and row.get("requirement"), "Не найдено требование")
                info = obligations.describe(row)
                uid = body.routing.get(info["team"])
                tc.check(uid and not info["review"] and not info["assignee"] and info["stage"] != "done"
                         and not info["due"], "Строка требует ручного назначения", 409)
                changes = dict(patch, assignee_id=uid, assignee=staff[uid])
            obligations.update(row, changes, user.display_name)
        persist(db, deal, pos, s, "tracking", g.revision, user, commit=False)
    tech_tasks.sync(db, deal)
    db.commit()
    return dict(updated=count)


@router.get("/register/obligations")
def register(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal, _ = scope(db, deal_id, user)
    tc.check(deal.positions, "Нет позиций")
    cases = [(p, current(db, p)) for p in deal.positions]
    return excel(obligations.workbook(cases, deal.number), "BH-Obligations-" + deal.number)


@router.post("/batch/grid")
def edit_grid(deal_id: str, groups: list[tech_grid.Group], db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal, _ = scope(db, deal_id, user, True)
    tc.check(0 < len(groups) == len({g.pid for g in groups}) <= 50, "Проверьте позиции")
    tc.check(len(groups)==1 or sum(bool(e.confirm) for g in groups for e in g.edits)<=1,
             "Подтверждайте группу по одной машине")
    for group in groups:
        pos = position(db, deal, group.pid, True)
        s = deepcopy(current(db, pos, group.revision).snapshot)
        confirmations=[e for e in group.edits if e.confirm]
        if group.bulk or len(confirmations)>1 or group.document or group.source_id:
            tc.check(len(groups)==1 and group.bulk and group.reviewed and len(confirmations)==len(group.edits)
                     and len({e.confirm for e in confirmations})==1
                     and all(e.factory is None and e.proposal is None and not e.defer for e in confirmations),
                     "Подтвердите состав группы одной машины без правок")
            tc.check(confirmations[0].confirm!="document" or group.source_id,
                     "Для сверки выберите одну загрузку документа",409)
            view=workspace_view(db,pos,group.revision,s) if group.source_id else public(
                s,exceptions=review_keys(db,pos,group.revision,s))
            allowed={r["key"] for r in view["rows"] if r.get("bulk_reason")==""
                     and (not group.document or r["document"]==group.document)
                     and (not group.source_id or (r.get("source_group")==group.source_id
                          and group.document and confirmations[0].confirm=="document"))}
            tc.check(all(e.key in allowed for e in confirmations),"Есть исключения. Обновите список.",409)
        tech_grid.apply(s, group.edits, user.display_name, user.has(Role.CD, Role.GD),group)
        persist(db, deal, pos, s, "grid", group.revision, user, commit=False)
    db.commit()
    return {"changed": sum(len(g.edits) for g in groups)}


@router.post("/batch/undo-grid")
def undo_grid(deal_id: str, groups: list[Batch], db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal, _ = scope(db,deal_id,user,True)
    tc.check(0<len(groups)==len({g.pid for g in groups})<=50,"Проверьте позиции")
    for group in groups:
        pos=position(db,deal,group.pid,True)
        rev=current(db,pos,group.revision)
        tc.check(rev.action in ("grid","batch_accept") and rev.actor==user.id,"Можно отменить только свою последнюю правку",409)
        previous=db.get(Rev,(pos.id,rev.revision-1))
        tc.check(previous and previous.snapshot["series"]==rev.snapshot["series"],"Другая редакция карты",409)
        s=deepcopy(rev.snapshot)
        changed={k for k,r in s["rows"].items() if previous.snapshot["rows"].get(k)!=r}
        tc.check(changed and changed==set(group.keys),"Состав изменений не совпадает",409)
        for key in changed:
            s["rows"][key]=deepcopy(previous.snapshot["rows"][key])
        persist(db,deal,pos,s,"undo_grid",rev.revision,user,commit=False)
    db.commit()
    return {"restored":True}


class Acceptance(Batch):
    facts: bool = False


@router.post("/batch/accept")
def matches(deal_id: str, groups: list[Acceptance], db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal, _ = scope(db, deal_id, user, True)
    tc.check(groups and len(groups) == len({g.pid for g in groups}), "Пустой набор или повтор позиции")
    for group in groups:
        pos = position(db, deal, group.pid, True)
        s = deepcopy(current(db, pos, group.revision).snapshot)
        tc.check(not batch_risks(s["rows"], group.keys), "Есть замечания к данным. Проверьте строки по отдельности", 409)
        tc.check(not review_keys(db,pos,group.revision,s).intersection(group.keys),
                 "Есть исключения в разборе. Сверьте строки по отдельности.",409)
        flag = "batch_fact" if group.facts else "batch_match"
        allowed = {r["key"] for r in public(s)["rows"] if r.get(flag)}
        tc.check(set(group.keys)<=allowed, "В пакете есть спорная или уже принятая строка", 409)
        cmd = Command(action="decision", kind="accept", revision=group.revision, keys=group.keys)
        tc.decide(s, cmd, user.display_name, False)
        persist(db, deal, pos, s, "batch_accept", group.revision, user, commit=False)
    db.commit()
    return dict(accepted=sum(len(g.keys) for g in groups))


class SharedRequirements(BaseModel):
    source: Batch
    targets: list[Batch] = Field(min_length=1, max_length=50)


@router.post("/batch/requirements")
def shared(deal_id: str, body: SharedRequirements, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal, _ = scope(db, deal_id, user, True)
    src = body.source
    tc.check(len({src.pid, *(g.pid for g in body.targets)}) == len(body.targets) + 1, "Повтор позиции")
    origin = current(db, position(db, deal, src.pid, True), src.revision).snapshot
    keys = set(src.keys)
    tc.check(len(keys) == len(src.keys) and keys == {k for g in body.targets for k in g.keys}, "Проверьте выбор полей")
    for group in body.targets:
        pos = position(db, deal, group.pid, True)
        dest = deepcopy(current(db, pos, group.revision).snapshot)
        tc.check(dest["profile"] == origin["profile"], "Разные исполнения техники", 409)
        items = []
        for key in group.keys:
            a, b = origin["rows"].get(key), dest["rows"].get(key)
            tc.check(a and b and not key.startswith(("custom.", "position.")) and key != "common.model"
                     and ti.eligible(key, a) and ti.eligible(key, b) and a["unit"] == b["unit"]
                     and a["requirement"] and not (b["requirement"] or b.get("answer") or b.get("decision")),
                     "Перенос разрешён только в пустые поля общего профиля", 409)
            evidence = a.get("source") or {}
            items.append(Item(key=key, value=a["requirement"], file=evidence.get("file") or "",
                              quote=evidence.get("quote") or a["requirement"]))
        tc.amend(dest, Command(revision=group.revision, action="requirements", items=items), user.display_name)
        for key in group.keys:
            row = dest["rows"][key]
            tc.check(ti.eligible(key, row), "Условие не подходит для завода", 409)
            row["source"].update(position=src.pid, revision=src.revision)
        persist(db, deal, pos, dest, "requirements", group.revision, user, commit=False)
    tech_tasks.sync(db, deal)
    db.commit()
    return dict(copied=sum(len(g.keys) for g in body.targets))


class Adjustment(BaseModel):
    key: str = Field(max_length=128)
    field: Literal["requirement", "hint", "name", "unit"]
    value: str = Field(min_length=1, max_length=4000)


class Assembly(BaseModel):
    revision: int = Field(ge=0)
    mode: Literal["setup", "correct"]
    profile: str = ""
    recipient: str = ""
    manufacturer: str = ""
    details: dict[str, str] = Field(default_factory=dict, max_length=4)
    edits: list[Adjustment] = Field(default_factory=list, max_length=500)
    token: str = Field("", max_length=64)
    terms: bool = False


@router.post("/{pid}/assembly")
def assemble(deal_id: str, pid: str, body: Assembly, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.tech_assembly import propose
    apply = bool(body.token)
    deal, editable = scope(db, deal_id, user, apply)
    tc.check(editable, "Для подготовки карты нужны права на изменение", 403)
    pos = position(db, deal, pid, apply)
    fresh = body.mode == "setup"
    rev = current(db, pos, body.revision, fresh)
    s, plan = propose(db, pos, body, rev.snapshot if rev else None, user)
    if not apply:
        return plan
    tc.check(body.terms and (fresh or body.edits), "Подтвердите проверенные изменения")
    tc.check(plan["token"] == body.token, "Состав карты изменился. Повторите предпросмотр", 409)
    return persist(db, deal, pos, s, "setup" if fresh else "preflight", body.revision, user)


@router.post("/{pid}")
def command(deal_id: str, pid: str, body: Command, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal, _ = scope(db, deal_id, user, True)
    pos = position(db, deal, pid, True)
    rev = current(db, pos, body.revision, body.action in ("setup", "align"))
    s = deepcopy(rev.snapshot) if rev else None
    by = user.display_name
    if body.action == "align":
        tc.check(user.has(Role.CD, Role.GD), "Только КД или ЗГД", 403)
        tc.check(s and body.terms and s["base"] != tc.fingerprint(pos) and compare.aligns(pos,s),
                 "Проверьте ТЗ, количество, модель и изготовителя",409)
        s["base"] = tc.fingerprint(pos)
        s["model"] = pos.model
    elif body.action == "setup":
        tc.check(not s or body.terms, "Подтвердите создание новой редакции", 409)
        s = tc.setup(db, pos, body, s)
    elif body.action == "site_questions":
        tc.check(body.terms, "Подтвердите новую редакцию запроса")
        proposal = deepcopy(s)
        eng.extend(proposal)
        added = proposal["rows"].keys() - s["rows"].keys()
        tc.check(added,"Нет новых вопросов по объекту",409)
        for k in sorted(added):
            s["rows"][k]=proposal["rows"][k]
        s["edition"] += 1
    elif body.action in ("invite", "primary", "reserve", "critical"):
        compare.change(db, s, body, user.has(Role.CD, Role.GD))
    elif body.action == "translate_review":
        tc.check(user.has(Role.CD, Role.GD), "Проверку завершает КД или ЗГД",403)
        tr.resolve(db,s,body,user)
    elif body.action == "language":
        tc.check(not any(i.remember for i in body.items) or user.has(Role.CD, Role.GD), "Словарь подтверждает КД или ЗГД",403)
        tr.submit(s,body.items,user)
        if user.has(Role.CD,Role.GD):
            lang.edit(db,s,body,user)
    elif body.action == "verify_accept":
        tc.check(body.kind=="accept" and not body.recipient and not body.note and not body.option and not body.final,
                 "Для сверки доступны только совпадения")
        allowed={r["key"] for r in public(s,exceptions=review_keys(db,pos,body.revision,s))["rows"] if r.get("fast")}
        tc.check(set(body.keys)<=allowed,"Сверьте исключения отдельно",409)
        composite.verify(s,body,by)
    elif body.action == "manual_hint":
        tc.check(not body.recipient or body.recipient == s["recipient"], "Выберите основной завод", 409)
        tc.manual_hint(s, body.items, by)
    elif body.action == "preflight":
        pre.review(s, body.items, by)
    elif body.action == "linked_draft":
        from ..services.tech_linked_review import draft_links
        tc.check(s and body.terms,"Подтвердите перенос только в черновик")
        draft_links(s,body.keys,by)
    elif body.action == "split":
        ti.split(s, body.keys, by)
    elif body.action in ("requirements", "draft"):
        if body.action == "draft":
            tc.check(body.terms or not any(s["rows"].get(i.key,{}).get("answer") or s["rows"].get(i.key,{}).get("decision") for i in body.items),
                     "Подтвердите замену прежнего ответа и снятие визы",409)
        tc.amend(s, body, by)
        for item in body.items:
            if item.remember:
                row = s["rows"].get(item.key)
                tc.check(body.action == "requirements" and row and ti.learnable(item.key, row, item.name)
                         and tc.norm(item.quote).startswith(tc.norm(item.name)) and row["source"].get("quote") == item.quote,
                         "Для запоминания выберите поле профиля и название из исходной строки")
                row["source"]["alias"] = tc.norm(item.name)
    elif body.action == "undo_decision":
        tc.check(rev and rev.action == "decision" and body.terms, "Отменить можно только последнее решение", 409)
        tc.check(rev.actor == user.id or user.has(Role.CD, Role.GD), "Только автор решения, КД или ЗГД", 403)
        previous = db.get(Rev, (pid, rev.revision - 1))
        tc.check(previous and previous.snapshot["series"] == s["series"], "Нет предыдущей версии", 409)
        from ..services.tech_follow import restore
        restore(s, previous.snapshot, body.keys)
    elif body.action == "decision":
        if body.kind=="accept" and len(body.keys)>1:
            tc.check(not review_keys(db,pos,body.revision,s).intersection(body.keys),
                     "Есть исключения в разборе. Сверьте строки по отдельности.",409)
        if body.recipient and body.recipient != s["recipient"]:
            tc.check(body.kind == "alternative", "Сначала выберите основной завод")
            bid = compare.project(s, body.recipient)
            tc.decide(bid, body, by, user.has(Role.CD, Role.GD))
            s["rivals"][body.recipient] = dict(compare.pack(bid), requirements=compare.requirements(s))
        else:
            tc.decide(s, body, by, user.has(Role.CD, Role.GD))
        if body.kind == "local" and (body.option or body.final):
            tc.check(user.has(Role.CD, Role.GD) and user.can("local_options"), "Выпуск с дооснащением требует КД или ЗГД", 403)
            option = tc.options(pos).get(body.option)
            tc.check(option and len(body.keys) == 1 and body.final.strip(), "Укажите итоговое значение и утверждённую опцию")
            row = s["rows"][body.keys[0]]
            param = tc.norm(option["parameter"])
            tc.check(param == tc.norm(row["name"]) or tc.ALIASES.get(param) == row["key"],
                     "Опция утверждена для другой характеристики")
            tc.check(option["value"] and (tc.norm(option["value"]) == tc.norm(body.final) or
                     tc.req_status(body.final, option["value"], option["unit"]) == "match"),
                     "Итог должен совпадать со значением утверждённой опции")
            tc.check(tc.status(row) in ("match", "fact", "diff", "review"), "Нет подтверждения базовой комплектации")
            tc.check(not row["key"].startswith("id.") and not tc.profiles.supplier_only(body.final), "Проверьте параметр")
            tc.check(not row["requirement"] or tc.req_status(body.final, row["requirement"], row["unit"]) == "match",
                     "Результат дооснащения не подтверждает соответствие требованию")
            row["decision"].update(option=body.option, stamp=option["stamp"], final=body.final)
    elif body.action == "confirm":
        tc.check(body.note.strip() and body.terms and len(body.keys) == 1, "Подтвердите сверку с оригиналом и укажите источник")
        row = s["rows"].get(body.keys[0], {})
        a = row.get("answer", {})
        tc.check(row.get("decision",{}).get("kind")!="director" or user.has(Role.CD,Role.GD),
                 "Для пересмотра решения нужен КД или ЗГД",403)
        tc.check(a.get("value") and not a.get("confirmed") and a.get("confirmation") != "Нет / 否", "Требуется новый ответ")
        a.update(confirmed=True, evidence=body.note, checked_by=by, origin="manual_check")
        row.pop("decision", None)
    elif body.action == "passport":
        result = next((x for x in passports(db, user, s, pid) if x["origin"] == body.origin and x["same"]), None)
        tc.check(result, "Паспорт изменился или модель не совпадает", 409)
        tc.check(result["compatible"], "Другая марка или исполнение. Паспорт доступен только для сравнения.", 409)
        tc.check(not any(r.get("answer") for r in s["rows"].values()), "Подсказки доступны только до первого ответа", 409)
        allowed = set(result["safe"]) if body.kind == "safe" else {k for k,v in result["values"].items() if v["eligible"]}
        tc.check(body.keys or body.kind != "safe", "Проверьте состав подсказок")
        selected = set(body.keys) if body.keys else allowed
        tc.check(selected and selected <= allowed, "Выберите доступные характеристики")
        for key in selected:
            entry = result["values"][key]
            s["rows"][key].update(hint=entry["value"], passport=result["origin"])
            s["rows"][key].pop("manual_by", None)
        s["edition"] += 1
    elif body.action == "site":
        tc.check(user.has(Role.GD), "Только ЗГД", 403)
        root = s
        s = compare.project(root, body.recipient)
        candidate = tc.candidates(s)
        tc.check(candidate and body.kind in ("approve", "return"), "Нет предложения для проверки")
        if body.kind == "approve":
            maker = db.scalar(select(Factory).where(Factory.id == s["manufacturer"]).with_for_update())
            tc.check(maker and maker.name == candidate["maker"] and tc.card(db, maker) == s["site_base"],
                     "Изготовитель или карточка изменились. Сначала сверьте реквизиты", 409)
            db.merge(ProductionSite(factory_id=maker.id, address=candidate["site"], country=candidate["country"],
                                    approved_by=user.id, at=datetime.now(timezone.utc)))
        else:
            tc.check(body.note.strip(), "Нужна причина возврата")
            for key in ("id.country", "id.site"):
                s["rows"][key]["decision"] = dict(kind="alternative", by=by, note=body.note)
        s["site_review"] = dict(values=candidate, by=by, kind=body.kind, note=body.note)
        if root is not s:
            root["rivals"][body.recipient] = dict(compare.pack(s), requirements=compare.requirements(root))
            s = root
    return persist(db, deal, pos, s, body.action, body.revision, user)


def excel(content, name):
    encoded = quote(re.sub(r'[^\w. -]', '_', name)[:160] + ".xlsx", safe="")
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + encoded, "Cache-Control": "no-store"})


class QuestionRecord(BaseModel):
    revision: int
    recipient: Literal["factory", "client"]
    lang: Literal["ru", "zh", "en"]
    due: date | None = None


@router.post("/{pid}/question-log")
def save_question_record(deal_id: str, pid: str, body: QuestionRecord,
                         db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.tech_follow import lines
    from ..models import AuditLog
    deal, _ = scope(db, deal_id, user, True)
    pos = position(db, deal, pid, True)
    s = current(db, pos, body.revision).snapshot
    items = list(lines(public(s, tc.options(pos))["rows"], body.recipient))
    tc.check(items, "Нет вопросов", 409)
    record = dict(body.model_dump(mode="json"), count=len(items), author=user.display_name,
                  target=s["recipient_name"] if body.recipient == "factory" else "Клиент",
                  target_id=s["recipient"] if body.recipient == "factory" else deal.client_id,
                  checksum=tc.digest(items))
    last = db.scalar(select(AuditLog).where(AuditLog.deal_id == deal.id, AuditLog.entity == "tech_questions",
        AuditLog.entity_id == pid, AuditLog.action == body.recipient).order_by(AuditLog.id.desc()).limit(1))
    if not last or last.after != record:
        audit(db, user.id, deal.id, "tech_questions", pid, body.recipient, after=record)
        db.commit()
    return record


@router.get("/question-log")
def question_log(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..models import AuditLog
    deal, _ = scope(db, deal_id, user)
    return [dict(row.after, at=row.at, pid=row.entity_id, id=row.id) for row in db.scalars(
        select(AuditLog).where(AuditLog.deal_id == deal.id, AuditLog.entity == "tech_questions")
        .order_by(AuditLog.id.desc()).limit(100))]


@router.get("/{pid}/questions/{recipient}")
def questions(deal_id: str, pid: str, revision: int, recipient: Literal["client", "factory"],
              focus: bool = False,
              db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.tech_follow import workbook
    deal, editable = scope(db, deal_id, user)
    tc.check(editable, "Только для участников подготовки", 403)
    pos = position(db, deal, pid)
    s = current(db, pos, revision).snapshot
    tc.check(not focus or recipient=="factory","Короткий список доступен только для завода")
    data = workbook(public(s, tc.options(pos))["rows"], recipient, pos.model, revision,focus)
    if focus:
        return excel(data,f"{pos.model} — ключевые вопросы v{revision}")
    return excel(data, f"{pos.model} — уточнения {recipient} v{revision}")


@router.get("/{pid}/comparison")
def comparison(deal_id: str, pid: str, revision: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    pos = position(db, scope(db, deal_id, user)[0], pid)
    s = current(db, pos, revision).snapshot
    return compare.columns(db, pos, s, user.can("cost"))


@router.get("/{pid}/shortlist")
def shortlist(deal_id: str, pid: str, revision: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.tech_selection import shortlist as rank
    deal, edit = scope(db, deal_id, user)
    tc.check(edit, "Подбор доступен ответственным за сделку", 403)
    s = current(db, position(db, deal, pid), revision).snapshot
    h = heads()
    query = (select(Rev, Position, Deal).join(h, (h.c.position_id == Rev.position_id) & (h.c.last == Rev.revision))
             .join(Position, Position.id == Rev.position_id).join(Deal, Deal.id == Position.deal_id)
             .where(Deal.id != deal.id, Rev.snapshot["profile"].as_string() == s["profile"])
             .order_by(Rev.at.desc(), Rev.position_id.desc()).limit(100))
    history = ((rev.snapshot, d.number, rev.at) for rev,p,d in db.execute(query)
               if can_see_deal(user,d) and rev.snapshot["base"] == tc.fingerprint(p))
    factories = {f.id:f.name for f in db.scalars(select(Factory).where(Factory.is_active.is_(True)))}
    return rank(s, history, factories)


@router.get("/{pid}/rfq-preview")
def rfq_preview(deal_id: str, pid: str, revision: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    pos = position(db, scope(db, deal_id, user)[0], pid)
    s = current(db, pos, revision).snapshot
    data = tc.questionnaire(s, False)
    clarify = {k:tc.clarification(row) for k,row in s["rows"].items()}
    return dict(title=data["title"], model=s["model"], recipient=s["recipient_name"], qty=s["qty"],
                started=any(r.get("answer") or r.get("decision",{}).get("kind")=="alternative" for r in s["rows"].values()),
                edition=s["edition"], round=s["round"]+1,
                internal=sum(bool(r.get("internal")) for r in s["rows"].values()),
                fields=[dict(f, **eng.glossary(s["rows"][f["key"]]), untranslated=bool(lang.RU.search(f["requirement"]) and not f.get("requirement_zh")),
                             translation=s["rows"][f["key"]].get("translation"),
                             returned=s["rows"][f["key"]].get("returned_translation"),
                             proposal=tr.propose(f["requirement"]) if not f.get("requirement_zh") else "",
                             reason=clarify[f["key"]][0], prompt=clarify[f["key"]][1],
                             follow=bool(clarify[f["key"]][0])) for f in data["fields"]])


@router.get("/{pid}/rfq")
def rfq(deal_id: str, pid: str, revision: int, follow: bool = False, factory: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    pos = position(db, scope(db, deal_id, user)[0], pid)
    s = compare.project(current(db, pos, revision).snapshot, factory)
    label = "Дозапрос" if follow else "Запрос"
    name = f"БХ-{label}-{s['model'][:36]}-{s['recipient_name'][:45]}-R{s['edition']}-раунд-{s['round'] + 1}-{pid[:8]}"
    return excel(tc.rfq(s, pid, follow), name)


@router.post("/{pid}/answer")
def answer(deal_id: str, pid: str, revision: int = Form(...), follow: bool = Form(False), detect: bool = Form(False), apply: str = Form(""), factory: str = Form(""),
           file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal, edit = scope(db, deal_id, user, bool(apply))
    tc.check(edit, "Нет доступа", 403)
    pos = position(db, deal, pid, bool(apply))
    root = deepcopy(current(db, pos, revision).snapshot)
    s = compare.project(root, factory)
    content = file.file.read(2_000_001)
    tc.check(len(content) <= 2_000_000, "Размер файла не должен превышать 2 МБ", 413)
    summary = {}
    try:
        changes = tc.inspect(s, pid, follow, content, summary)
    except HTTPException as exc:
        if not detect or apply or not str(exc.detail).startswith("Файл не от этого опросника"):
            raise
        if not follow and not any(tc.needs_follow_up(r) for r in s["rows"].values()):
            raise
        follow = not follow
        changes = tc.inspect(s, pid, follow, content, summary)
    token = tc.digest([pid, revision, factory, file.filename, follow, tc.sha256(content).hexdigest()])
    if not apply:
        return {"changes": changes, "token": token, "follow": follow, "summary": summary}
    tc.check(token == apply, "Повторите проверку файла", 409)
    tc.apply_answer(s, changes, file.filename, user.display_name)
    if root is not s:
        root["rivals"][factory] = dict(compare.pack(s), requirements=compare.requirements(root))
    return persist(db, deal, pos, root, "answer", revision, user)


@router.get("/documents/{kind}")
def documents(deal_id: str, kind: str, pid: str = "", fmt: Literal["xlsx", "docx", "zip"] = "xlsx",
              db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.technical_documents import render
    deal, _ = scope(db, deal_id, user)
    positions = [position(db, deal, pid)] if pid else deal.positions
    tc.check(positions, "Нет позиций")
    cases = [(pos, current(db, pos)) for pos in positions]
    tc.check(kind in tc.DOCS or (kind == "packet" and fmt == "zip"), "Неизвестный документ")
    tc.check(kind != "factory" or len({(r.snapshot["recipient"], r.snapshot["manufacturer"]) for _, r in cases}) == 1,
             "Для разных адресатов выгрузите приложения отдельно", 409)
    data = render(cases, kind, deal.number, fmt)
    if fmt == "xlsx":
        return excel(data, "BH-" + kind)
    mime = "application/zip" if fmt == "zip" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="BH-{kind}.{fmt}"',
                                                   "Cache-Control": "no-store"})


def release_state(db, deal, pid):
    return release.prepare(db, deal, [position(db,deal,pid)] if pid else sorted(deal.positions,key=lambda p:p.id))


def release_access(deal, user):
    return user.has(Role.GD,Role.CD) or (user.has(Role.MANAGER) and user.is_manager_of(deal.manager_id))


@router.get("/release/status")
def release_status(deal_id: str, pid: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal, _ = scope(db,deal_id,user)
    cases,_,current_info,status = release_state(db,deal,pid)
    status["missingZh"] = [r["name"] for _,_,rows in cases for r in rows if r["offer"] and not lang.translate(r)[0]]
    history = []
    if release_access(deal,user):
        for key,at,author,info in db.execute(select(TechnicalRelease.id,TechnicalRelease.at,TechnicalRelease.author,
                TechnicalRelease.info).where(TechnicalRelease.deal_id==deal.id).order_by(TechnicalRelease.at.desc())):
            if not pid or any(i["id"]==pid for i in info["items"]):
                now={i["id"]:i for i in current_info["items"]}
                changes=[i["model"]+" v"+str(i["revision"])+" → "+("v"+str(now[i["id"]]["revision"]) if i["id"] in now else "нет актуальной карты")
                         for i in info["items"] if (not pid or pid==i["id"]) and now.get(i["id"],{}).get("stamp")!=i["stamp"]]
                history.append(dict(id=key,at=at,author=author,label=info["kp"]["label"],mode=info["mode"],
                                    changes=changes,bilingual=info.get("bilingual",False),
                                    orders=[dict(pid=i["id"],model=i["model"]) for i in info["items"] if info["mode"]=="full" and (not pid or pid==i["id"])],
                                    models=[i["model"]+" v"+str(i["revision"]) for i in info["items"]]))
    return dict(**status,history=history,canTrace=release_access(deal,user),director=user.has(Role.GD,Role.CD) and user.can("tech_params",2))


@router.get("/release/trace")
def trace(deal_id: str, token: str, pid: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal, _ = scope(db,deal_id,user)
    tc.check(release_access(deal,user), "Внутренняя сверка доступна ответственным за сделку",403)
    cases,_,info,status = release_state(db,deal,pid)
    tc.check(status["preview"] and token==status["token"],"Обновите состав комплекта",409)
    return excel(release.trace(cases,info),"Берг-Хаус Сверка "+deal.number)


def archive(data):
    return Response(data,media_type="application/zip",headers={"Cache-Control":"no-store","Content-Disposition":"attachment; filename=BH-tech.zip"})


@router.get("/{pid}/working-spec")
def working_spec(deal_id: str,pid: str,revision: int,db: Session=Depends(get_db),user: CurrentUser=Depends(get_current_user)):
    deal,edit=scope(db,deal_id,user)
    tc.check(edit,"Нет доступа к внутреннему черновику",403)
    pos=position(db,deal,pid)
    rev=current(db,pos,revision)
    wb=release.book([(pos,rev,release.rows(pos,rev))],"spec",deal.number,"")
    return excel(tc.save(wb),f"{pos.model} — рабочая спецификация v{revision}")


@router.get("/release/draft")
def release_draft(deal_id: str, token: str, pid: str = "", bilingual: bool=False, mode: Literal["offer","full"]="full", db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal, _ = scope(db,deal_id,user)
    cases,_,info,status = release_state(db,deal,pid)
    tc.check(status["preview"] and token==status["token"],"Обновите состав комплекта",409)
    return archive(release.packet(cases,mode,dict(info,bilingual=bilingual)))


class Issue(BaseModel):
    bilingual: bool=False
    pid: str = ""
    token: str
    mode: Literal["offer","full"]


@router.post("/release/create")
def issue(deal_id: str, body: Issue, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from ..services.kp_reissue import original
    db.scalar(select(Deal.id).where(Deal.id==deal_id).with_for_update())
    deal,_ = scope(db,deal_id,user)
    tc.check(user.has(Role.GD,Role.CD) and user.can("tech_params",2),"Выпуск доступен КД или ЗГД",403)
    cases,target,info,status = release_state(db,deal,body.pid)
    tc.check(body.token==status["token"],"Карта или КП изменились. Обновите состав",409)
    blockers = status["blockers"] + (status["contract"] if body.mode=="full" else [])
    tc.check(not blockers,"; ".join(blockers),409)
    info["mode"] = body.mode
    if body.bilingual:
        info["bilingual"]=True
    stamp = tc.digest(info)
    existing = db.scalar(select(TechnicalRelease.id).where(TechnicalRelease.deal_id==deal.id,TechnicalRelease.stamp==stamp))
    if existing:
        return dict(id=existing)
    with tempfile.TemporaryDirectory() as directory:
        original(target,directory)
    mark = "БХ · "+stamp[:12].upper()
    data = release.packet(cases,body.mode,info,mark)
    item = TechnicalRelease(deal_id=deal.id,stamp=stamp,author=user.display_name,info=info,content=data)
    db.add(item)
    db.flush()
    audit(db,user.id,deal.id,"technical_release",item.id,"issue",after=dict(mode=body.mode,stamp=stamp,kp=info["kp"]))
    db.commit()
    return dict(id=item.id)


@router.get("/release/compare/{key}")
def compare_release(deal_id:str,key:str,pid:str="",db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    deal,_=scope(db,deal_id,user)
    tc.check(release_access(deal,user),"Нет доступа к комплекту",403)
    old=db.scalar(select(TechnicalRelease.info).where(TechnicalRelease.deal_id==deal.id,TechnicalRelease.id==key))
    tc.check(old,"Выпуск не найден",404)
    cases,_,info,_=release_state(db,deal,pid)
    latest={p.id:rev for p,rev,_ in cases}
    result=[]
    for item in old["items"]:
        ident=item["id"]
        if pid and pid!=ident:
            continue
        before=db.get(Rev,(ident,item["revision"]))
        after=latest.get(ident)
        if not before or not after:
            result.append(item["model"]+": нет актуальной карты или архивного снимка")
            continue
        left,right=before.snapshot["rows"],after.snapshot["rows"]
        for code in dict.fromkeys([*left,*right]):
            a,b=left.get(code,{}),right.get(code,{})
            if (b or a).get("internal"):
                continue
            changes=[]
            for title,read in (
                ("ТЗ",lambda r:r.get("requirement")),
                ("ед.",lambda r:r.get("unit")),
                ("завод",lambda r:(r.get("answer") or {}).get("value")),
                ("подтверждение",lambda r:"да" if (r.get("answer") or {}).get("confirmed") else "нет"),
                ("КП",lambda r:(r.get("decision") or {}).get("final")),
                ("решение",lambda r:tc.TITLES.get((r.get("decision") or {}).get("kind"))),
                ("согласие",lambda r:(r.get("decision") or {}).get("client_method")),
            ):
                if read(a)!=read(b):
                    changes.append(f"{title}: {read(a) or 'нет'} → {read(b) or 'нет'}")
            if not a or not b:
                changes.insert(0,"добавлено" if b else "удалено")
            if changes:
                result.append(item["model"]+" · "+(b or a)["name"]+": "+"; ".join(changes))
    if info["kp"]!=old["kp"]:
        result.append("Изменилось основание КП")
    return dict(changes=result)


@router.post("/release/order/{key}/{pid}")
def check_order(deal_id:str,key:str,pid:str,file:UploadFile=File(...),db:Session=Depends(get_db),user:CurrentUser=Depends(get_current_user)):
    from io import BytesIO
    from zipfile import ZipFile
    deal,_=scope(db,deal_id,user)
    tc.check(release_access(deal,user),"Нет доступа к комплекту",403)
    item=db.scalar(select(TechnicalRelease).where(TechnicalRelease.deal_id==deal.id,TechnicalRelease.id==key))
    tc.check(item and item.info["mode"]=="full","Не найден полный выпуск",404)
    items=item.info["items"]
    index=next((idx for idx,i in enumerate(items,1) if i["id"]==pid),0)
    tc.check(index,"Позиции нет в комплекте",404)
    _,_,info,status=release_state(db,deal,pid)
    tc.check(not status["blockers"] and not status["contract"] and info["kp"]==item.info["kp"]
             and info["items"][0]["stamp"]==items[index-1]["stamp"],"Задание устарело. Сверьте карту и КП",409)
    with ZipFile(BytesIO(item.content)) as z:
        original=z.read(f"Заводу/{index}-{pid[:8]}/factory.xlsx")
    raw=file.file.read(2_000_001)
    tc.check(len(raw)<=2_000_000,"Файл больше 2 МБ")
    try:
        result=release.verify_order(original,raw)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422,"Нужен заполненный файл задания XLSX") from None
    audit(db,user.id,deal.id,"technical_release",item.id,"check_order",
          after=dict(pid=pid,total=result["total"],unresolved=len(result["issues"])))
    db.commit()
    return result


@router.get("/release/archive/{key}")
def release_archive(deal_id: str,key: str,db: Session = Depends(get_db),user: CurrentUser = Depends(get_current_user)):
    deal,_ = scope(db,deal_id,user)
    tc.check(release_access(deal,user),"Нет доступа к комплекту",403)
    data = db.scalar(select(TechnicalRelease.content).where(TechnicalRelease.deal_id==deal.id,TechnicalRelease.id==key))
    tc.check(data,"Выпуск не найден",404)
    return archive(data)
