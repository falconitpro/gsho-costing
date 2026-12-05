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
    return {"items": [svc.version_dto(db, v) for v in db.scalars(q).all()], "can_edit": user.can("fin_plan", 2), "can_approve": user.has(Role.GD),
            "metrics": svc.METRICS, "lines": svc.LINES, "metric_lines": svc.METRIC_LINES, "months": svc.MONTHS}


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
def get_version(vid: str, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    v = _version(db, vid)
    grid = svc.plan_grid(db, v)
    return {"version": svc.version_dto(db, v), "grid": {m: {ln: [str(x) if x is not None else None for x in vals] for ln, vals in lines.items()} for m, lines in grid.items()},
            "can_edit": user.can("fin_plan", 2) and v.status == "draft", "can_approve": user.has(Role.GD) and v.status == "draft"}


class LinesIn(BaseModel):
    cells: list[dict] = Field(default_factory=list)
    fx_rates: Optional[dict] = None
    comment: Optional[str] = None


@router.put("/versions/{vid}")
def save(vid: str, body: LinesIn, db: Session = Depends(get_db), user: CurrentUser = Depends(_editor)):
    v = _version(db, vid)
    n = svc.save_lines(db, user, v, body.cells, body.fx_rates, body.comment)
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
def report(year: Optional[int] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    today = msk_today()
    return svc.report(db, user, year or today.year, today)


@router.get("/facts")
def facts(year: Optional[int] = None, metric: str = Query("revenue"), line: Optional[str] = None, month: Optional[int] = None,
          db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """Расшифровка факта: строки-первоисточники со ссылками (сделка, отгрузка, наряд, операция)."""
    if metric not in svc.METRICS:
        raise HTTPException(422, "Неизвестный показатель")
    y = year or msk_today().year
    rows = [r for r in svc.fact_rows(db, user, y) if r["metric"] == metric and (not line or r["line"] == line) and (not month or r["on"].month == month)]
    rows.sort(key=lambda r: (r["on"], r["title"]))
    return {"items": [{**r, "on": r["on"].isoformat(), "amount": str(r["amount"]) if r["amount"] is not None else None, "line_title": svc.LINES.get(r["line"], r["line"])}
                      for r in rows], "definition": svc.DEFINITIONS[metric]}


@router.get("/forecast")
def forecast(year: Optional[int] = None, db: Session = Depends(get_db), user: CurrentUser = Depends(_reader)):
    """D-284, этап 3: портфель и прогноз выполнения плана (три сценария), что влияет на выполнение квартала."""
    today = msk_today()
    return svc.forecast(db, user, year or today.year, today)
