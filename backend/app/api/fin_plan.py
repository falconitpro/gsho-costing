"""D-284: финансовое планирование — версии плана, ввод плана, отчёт план/факт («Выручка план/факт»).

Права: группа «Финансовое планирование» (fin_plan): 1 — видеть план и факт, 2 — вводить план в черновике.
Утверждает план только ЗГД. Бизнес-логика сделок, финансов и прав других разделов не меняется."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.clock import today as msk_today
from ..core.roles import Role
from ..db import get_db
from ..models import FinPlanVersion
from ..services.finance import plan as svc

router = APIRouter(prefix="/api/finance/plan", tags=["finance-plan"])


def _reader(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.can("fin_plan", 1):
        raise HTTPException(403, "Нет доступа к финансовому планированию")
    return user


def _editor(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.can("fin_plan", 2):
        raise HTTPException(403, "Нет права вводить план")
    return user


def _version(db: Session, vid: str) -> FinPlanVersion:
    v = db.get(FinPlanVersion, vid)
    if v is None:
        raise HTTPException(404, "Версия плана не найдена")
    return v


@router.get("/versions")
def versions(year: Optional[int] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    q = select(FinPlanVersion).order_by(FinPlanVersion.year.desc(), FinPlanVersion.created_at.desc())
    if year:
        q = q.where(FinPlanVersion.year == year)
    from ..services.finance.plan_pnl import items as budget_items
    its = budget_items(db)
    from ..services.finance.plan_cash import ITEMS as CASH
    fin = user.can("finance_section", 1)
    metrics = {**svc.METRICS, **({"cogs": svc.PLAN_EXTRA["cogs"]} if user.can("cost", 1) else {}), "opex": svc.PLAN_EXTRA["opex"], **({"cash": svc.PLAN_EXTRA["cash"]} if fin else {})}
    mlines = {**svc.METRIC_LINES, **({"cogs": list(svc.METRIC_LINES["revenue"])} if user.can("cost", 1) else {}), "opex": [i.code for i in its], **({"cash": list(CASH)} if fin else {})}
    db.commit()
    return {"items": [svc.version_dto(db, v) for v in db.scalars(q).all()], "can_edit": user.can("fin_plan", 2), "can_approve": user.has(Role.GD),
            "metrics": metrics, "lines": {**svc.LINES, **{i.code: i.title for i in its}, **CASH}, "metric_lines": mlines, "months": svc.MONTHS,
            "entities": svc.entities(db), "can_fx": user.has(Role.FD, Role.GD), "fx_hint": svc.fx_hint(db, msk_today())}


class VersionIn(BaseModel):
    year: int
    title: str = ""
    based_on_id: Optional[str] = None
    reason: str = ""
    fx_rates: dict = Field(default_factory=dict)


@router.post("/versions", status_code=201)
def create(body: VersionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    v = svc.create_version(db, user, body.year, body.title, body.based_on_id, body.reason, body.fx_rates)
    db.commit()
    return svc.version_dto(db, v)


@router.get("/versions/{vid}")
def get_version(vid: str, entity_id: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    v = _version(db, vid)
    grid = svc.plan_grid(db, v, entity_id)
    extra = svc.extra_grid(db, v) if not entity_id else {}   # по компании группы — только продажи, выручка и поступления
    if not user.can("cost", 1):
        extra.pop("cogs", None)   # план себестоимости — только при праве «Себестоимость»
    if not user.can("finance_section", 1):
        extra.pop("cash", None)   # БДДС — только с доступом к разделу «Финансы»
    grid = {**grid, **extra}
    return {"version": svc.version_dto(db, v), "grid": {m: {ln: [str(x) if x is not None else None for x in vals] for ln, vals in lines.items()} for m, lines in grid.items()},
            "can_edit": user.can("fin_plan", 2) and v.status == "draft", "can_approve": user.has(Role.GD) and v.status == "draft"}


class LinesIn(BaseModel):
    entity_id: str = ""
    cells: list[dict] = Field(default_factory=list)
    fx_rates: Optional[dict] = None
    comment: Optional[str] = None


@router.put("/versions/{vid}")
def save(vid: str, body: LinesIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    v = _version(db, vid)
    if not user.can("cost", 1) and any(str(c.get("metric")) == "cogs" for c in body.cells):
        raise HTTPException(403, "План себестоимости — при праве «Себестоимость»")
    if not user.can("finance_section", 1) and any(str(c.get("metric")) == "cash" for c in body.cells):
        raise HTTPException(403, "План движения денег — при доступе к разделу «Финансы»")
    if body.entity_id and any(str(c.get("metric")) not in svc.METRICS for c in body.cells):
        raise HTTPException(422, "По компании группы планируются контрактация, выручка и поступления")
    n = svc.save_lines(db, user, v, body.cells, body.fx_rates, body.comment, body.entity_id)
    db.commit()
    return {"changed": n, "version": svc.version_dto(db, v)}


@router.post("/versions/{vid}/approve")
def approve(vid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    if not user.has(Role.GD):
        raise HTTPException(403, "План утверждает ЗГД")
    v = svc.approve(db, user, _version(db, vid))
    db.commit()
    return svc.version_dto(db, v)


@router.get("/report")
def report(year: Optional[int] = None, entity_id: Optional[str] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    today = msk_today()
    out = svc.report(db, user, year or today.year, today, entity_id=entity_id or None)
    out["entities"] = svc.entities(db)
    return out


@router.get("/facts")
def facts(year: Optional[int] = None, metric: str = Query("revenue"), line: Optional[str] = None, month: Optional[int] = None, entity_id: Optional[str] = None,
          db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Расшифровка факта: строки-первоисточники со ссылками (сделка, отгрузка, наряд, операция)."""
    if metric not in svc.METRICS:
        raise HTTPException(422, "Неизвестный показатель")
    y = year or msk_today().year
    rows = [r for r in svc.fact_rows(db, user, y) if r["metric"] == metric and (not line or r["line"] == line) and (not month or r["on"].month == month)
            and (not entity_id or r.get("entity_id") == entity_id)]
    rows.sort(key=lambda r: (r["on"], r["title"]))
    return {"items": [{**r, "on": r["on"].isoformat(), "amount": str(r["amount"]) if r["amount"] is not None else None, "line_title": svc.LINES.get(r["line"], r["line"])}
                      for r in rows], "definition": svc.DEFINITIONS[metric]}


@router.get("/forecast")
def forecast(year: Optional[int] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """D-284, этап 3: портфель и прогноз выполнения плана (три сценария), что влияет на выполнение квартала."""
    today = msk_today()
    return svc.forecast(db, user, year or today.year, today)


# ---------------------------------------------------------------- D-286: отклонения и объяснения («блок ответов»)
from datetime import date as _date  # noqa: E402

from ..models import FinPlanExplanation  # noqa: E402
from ..services.finance import plan_explain as ex  # noqa: E402


@router.get("/explanations")
def explanations(year: Optional[int] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Все объяснения — по праву «Финансовое планирование»; ответственный без права видит только свои."""
    q = select(FinPlanExplanation).order_by(FinPlanExplanation.year.desc(), FinPlanExplanation.month.desc(), FinPlanExplanation.metric)
    if year:
        q = q.where(FinPlanExplanation.year == year)
    rows = db.scalars(q).all()
    if not user.can("fin_plan", 1):
        mine = {user.id} | set(user.acting_for or set())
        rows = [e for e in rows if e.responsible_id in mine]
    return {"items": [ex.dto(db, e, user) for e in rows], "reasons": ex.REASONS,
            "threshold": {"pct": float(ex.THRESHOLD_PCT), "rub": str(ex.THRESHOLD_RUB), "state": "утверждён владельцем 05.12"}}


def _expl(db: Session, eid: str) -> FinPlanExplanation:
    e = db.get(FinPlanExplanation, eid)
    if e is None:
        raise HTTPException(404, "Объяснение не найдено")
    return e


class AnswerIn(BaseModel):
    reason_code: str
    comment: str = ""
    expected_on: Optional[_date] = None
    expected_amount: Optional[str] = None
    measure: str = ""


@router.post("/explanations/{eid}/answer")
def answer(eid: str, body: AnswerIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    e = ex.answer(db, user, _expl(db, eid), body.reason_code, body.comment, body.expected_on, body.expected_amount, body.measure)
    db.commit()
    return ex.dto(db, e, user)


class ReviewIn(BaseModel):
    accept: bool
    comment: str = ""


@router.post("/explanations/{eid}/review")
def review(eid: str, body: ReviewIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if not user.has(Role.GD):
        raise HTTPException(403, "Объяснения проверяет ЗГД")
    e = ex.review(db, user, _expl(db, eid), body.accept, body.comment)
    db.commit()
    return ex.dto(db, e, user)



# ---------------------------------------------------------------- D-287: БДР, статьи бюджета, разнесение расходов
from ..core.roles import FINANCE_BOOKKEEPING  # noqa: E402
from ..services.finance import plan_pnl as pnl  # noqa: E402


def _bookkeeper(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not (user.can("fin_plan", 2) or (user.can("finance_section", 1) and user.has(*FINANCE_BOOKKEEPING))):
        raise HTTPException(403, "Статьи расходам присваивают бухгалтер, ФД и ЗГД")
    return user


@router.get("/pnl")
def pnl_report(year: Optional[int] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    today = msk_today()
    out = pnl.report(db, user, year or today.year, today)
    db.commit()   # запомненные статьи присвоены новым операциям
    return out


@router.get("/budget/items")
def budget_items(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    its = pnl.items(db, active_only=False)
    db.commit()
    return {"items": [{"code": i.code, "title": i.title, "kind": i.kind, "sort": i.sort, "is_active": i.is_active} for i in its],
            "can_edit": user.can("fin_plan", 2) and user.has(Role.FD, Role.GD)}


class ItemIn(BaseModel):
    code: str
    title: str
    kind: str = "opex"
    sort: int = 100
    is_active: bool = True


@router.put("/budget/items")
def budget_item_save(body: ItemIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    import re
    from ..models import FinBudgetItem
    if not user.has(Role.FD, Role.GD):
        raise HTTPException(403, "Справочник статей ведут ФД и ЗГД")
    code = body.code.strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,15}", code) or body.kind not in ("opex", "other") or not body.title.strip():
        raise HTTPException(422, "Код — латиница, цифры и «_» (до 16), вид — opex или other, название обязательно")
    pnl.ensure_items(db)
    it = db.get(FinBudgetItem, code)
    if it is None:
        it = FinBudgetItem(code=code, title=body.title.strip()[:255], kind=body.kind, sort=body.sort, is_active=body.is_active)
        db.add(it)
    else:
        it.title, it.kind, it.sort, it.is_active = body.title.strip()[:255], body.kind, body.sort, body.is_active
    db.commit()
    return {"code": it.code}


@router.get("/budget/unassigned")
def budget_unassigned(year: Optional[int] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(_bookkeeper)):
    out = pnl.unassigned(db, year or msk_today().year)
    db.commit()
    return out


class AssignIn(BaseModel):
    tx_ids: list[str] = Field(default_factory=list)
    item_code: str
    remember: bool = False


@router.post("/budget/assign")
def budget_assign(body: AssignIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_bookkeeper)):
    n = pnl.assign(db, user, body.tx_ids, body.item_code, body.remember)
    db.commit()
    return {"assigned": n}



# ---------------------------------------------------------------- D-288: бюджет движения денег (БДДС)
@router.get("/cash")
def cash_report(year: Optional[int] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    from ..services.finance import plan_cash
    if not user.can("finance_section", 1):
        raise HTTPException(403, "Движение денег — при доступе к разделу «Финансы»")
    today = msk_today()
    return plan_cash.report(db, user, year or today.year, today)


# ---------------------------------------------------------------- D-289: Excel
from fastapi import File, UploadFile  # noqa: E402
from fastapi.responses import Response  # noqa: E402


@router.get("/versions/{vid}/xlsx")
def version_xlsx(vid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    from urllib.parse import quote
    v = _version(db, vid)
    data = svc.to_xlsx(db, user, v)
    name = f"План {v.year} — {v.title}.xlsx"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@router.post("/versions/{vid}/xlsx")
async def version_xlsx_upload(vid: str, file: UploadFile = File(...), apply: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    """Сначала предпросмотр (apply=false): сколько ячеек изменится и ошибки; затем apply=true — запись в черновик. Ошибки — запись не выполняется."""
    data = await file.read()
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(413, "Файл больше 5 МБ")
    v = _version(db, vid)
    res = svc.from_xlsx(db, user, v, data)
    if apply:
        if res["errors"]:
            raise HTTPException(422, {"message": "В файле ошибки — исправьте и загрузите снова", "errors": res["errors"]})
        if not user.can("cost", 1) and any(c["metric"] == "cogs" for c in res["cells"]):
            raise HTTPException(403, "План себестоимости — при праве «Себестоимость»")
        svc.save_lines(db, user, v, res["cells"], None, None)
        db.commit()
    return {**res, "applied": bool(apply)}


# ---------------------------------------------------------------- D-290: реестр «УПД и акты», загрузка из 1С
from ..services.finance import sales_docs as sd  # noqa: E402


def _docs_viewer(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not sd.can_view(user):
        raise HTTPException(403, "Нет доступа к реестру УПД и актов")
    return user


@router.get("/documents")
def documents(year: Optional[int] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(_docs_viewer)):
    return {"items": sd.register(db, year or msk_today().year), "can_enter": sd.can_enter(user), "types": list(sd.DOC_TYPES)}


@router.get("/documents/deals")
def documents_deals(q: str = "", db: Session = Depends(get_db), user: CurrentUser = Depends(_docs_viewer)):
    return {"items": sd.deal_options(db, q)}


class DocIn(BaseModel):
    deal_id: str
    type: str = "УПД"
    number: str
    date: _date
    amount_net: str
    currency: str = "RUB"
    comment: str = ""


@router.post("/documents", status_code=201)
def document_create(body: DocIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_docs_viewer)):
    from ..services.finance import recognition as rec
    ev = sd.create(db, user, body.deal_id, body.type, body.number, body.date, body.amount_net, body.currency, body.comment)
    db.commit()
    return rec.dto(ev)


@router.post("/documents/{eid}/reverse")
def document_reverse(eid: str, body: dict, db: Session = Depends(get_db), user: CurrentUser = Depends(_docs_viewer)):
    from ..models import FinanceRecognitionEvent
    ev = db.get(FinanceRecognitionEvent, eid)
    if ev is None:
        raise HTTPException(404, "Документ не найден")
    sd.reverse(db, user, ev, str(body.get("reason") or ""))
    db.commit()
    return {"ok": True}


@router.post("/documents/import")
async def documents_import(file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(_docs_viewer)):
    """Предпросмотр загрузки из 1С: строки, подобранные сделки, «без сделки», уже загруженные, ошибки. Ничего не пишет."""
    if not sd.can_enter(user):
        raise HTTPException(403, "Загружает бухгалтерия, ФД или ЗГД")
    data = await file.read()
    if len(data) > 10 * 1024 * 1024:
        raise HTTPException(413, "Файл больше 10 МБ")
    return sd.rows_to_preview(db, sd.read_table(data, file.filename or ""))


class ImportApplyIn(BaseModel):
    rows: list[dict] = Field(default_factory=list)


@router.post("/documents/import/apply")
def documents_import_apply(body: ImportApplyIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_docs_viewer)):
    n = sd.apply(db, user, body.rows)
    db.commit()
    return {"created": n}



# ---------------------------------------------------------------- D-295: предложение бюджетного курса от ИИ
@router.post("/fx-suggest")
def fx_suggest(year: Optional[int] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    if not user.has(Role.FD, Role.GD):
        raise HTTPException(403, "Бюджетный курс утверждают ФД и ЗГД")
    today = msk_today()
    out = svc.fx_ai_suggest(db, user, year or today.year + 1, today)
    db.commit()   # учёт обращения к ИИ
    return out
